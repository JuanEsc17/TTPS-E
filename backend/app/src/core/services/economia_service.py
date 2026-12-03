"""Servicio de negocio para emitir el presupuesto de un estudio (Escenario 3)."""
from __future__ import annotations

import calendar
import logging
import os
import re
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

from flask import current_app, has_app_context
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from src.clients import ClienteError, EmailClient, MercadoPagoClient, ObraSocialClient
from src.clients.cupones_client import CuponesClient
from src.clients.exceptions import (
    ClienteConexionError,
    ClienteServicioError,
    ClienteValidacionError,
)
from src.core.models.economia import Autorizacion, Cuota, Cupon, ObraSocial, Pago, Presupuesto
from src.core.models.enums import (
    CanalAviso,
    EntidadAuditable,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    MedioPago,
    ResultadoAutorizacion,
    TipoAccionAuditoria,
    TipoPago,
)
from src.core.models.estudios import Estudio
from src.core.models.reglas import (
    GENES_INCLUIDOS,
    PRECIO_BASE_USD,
    PRECIO_GEN_ADICIONAL_USD,
    calcular_precio,
)
from src.core.repos.economia_repo import EconomiaRepo
from src.core.services import auditoria_service
from src.core.services.excepciones import (
    ErrorBaseDatos,
    ErrorConflicto,
    ErrorDatosInvalidos,
    ErrorDominio,
    ErrorNoAutenticado,
    ErrorNoEncontrado,
    ErrorSinPermiso,
)
from src.core.services.formato_correo import asunto_correo, formatear_correo

logger = logging.getLogger(__name__)


def _usd(valor: Decimal) -> str:
    """Formatea un monto como string con 2 decimales, segun el contrato de la spec."""
    return f"{Decimal(valor):.2f}"

CENTAVO = Decimal("0.01")
CUOTAS_MAXIMAS_DEFAULT = 12
REINTENTOS_API_CUPONES = 2
COTIZACION_USD_ARS_DEFAULT = Decimal("1200.00")
BACKOFF_MERCADOPAGO_SEGUNDOS = (1.0, 2.0)
_EXTERNAL_REFERENCE_RE = re.compile(r"^pago:(\d+):cuota:(\d+)$")
_ESTADOS_CUOTA_PAGABLES = (EstadoCuota.PENDIENTE, EstadoCuota.VENCIDA, EstadoCuota.RECHAZADA)


def _sumar_meses(base: date, meses: int) -> date:
    indice = base.month - 1 + meses
    anio = base.year + indice // 12
    mes = indice % 12 + 1
    return date(anio, mes, min(base.day, calendar.monthrange(anio, mes)[1]))


def _armar_plan_cuotas(monto_neto: Decimal, cantidad: int, hoy: date) -> list[tuple[int, Decimal, date]]:
    """N montos que suman exacto monto_neto; el ajuste de centavos va en la cuota 1.

    `base` se redondea hacia abajo para que la cuota 1 nunca quede negativa ni menor que las demas.
    """
    base = (monto_neto / cantidad).quantize(CENTAVO, rounding=ROUND_DOWN)
    if base <= 0:
        raise ErrorDatosInvalidos(
            "El monto a pagar es demasiado bajo para esa cantidad de cuotas.",
            codigo="CANTIDAD_CUOTAS_INVALIDA",
        )
    primera = monto_neto - base * (cantidad - 1)
    plan = [(1, primera, hoy)]
    plan += [(numero, base, _sumar_meses(hoy, numero - 1)) for numero in range(2, cantidad + 1)]
    return plan


def _error_cupon() -> ErrorDatosInvalidos:
    return ErrorDatosInvalidos(
        "El cupón ingresado no es válido, no está asignado a este paciente o ha vencido",
        codigo="CUPON_INVALIDO_O_VENCIDO",
    )


def _cupones_caida() -> ErrorDominio:
    return ErrorDominio(
        "La API de cupones no está disponible. Intente nuevamente.",
        codigo="CUPONES_API_UNAVAILABLE", http_status=502, reintentable=True,
    )


def _mercadopago_caido(http_status: int = 502) -> ErrorDominio:
    return ErrorDominio(
        "MercadoPago no está disponible en este momento. Intente nuevamente.",
        codigo="MERCADOPAGO_UNAVAILABLE",
        http_status=http_status,
        reintentable=True,
    )

BACKOFF_CUPONES_SEGUNDOS = (1.0, 2.0)

MENSAJE_OS_AUTORIZADO = (
    "Su estudio #{id} fue autorizado por la obra social. "
    "Ya puede solicitar su turno de extracción."
)
MENSAJE_OS_RECHAZADO = (
    "Su estudio #{id} fue rechazado por la obra social. Puede presentar una demanda "
    "con decisión judicial favorable en PDF para solicitar la reautorización."
)


def _error_cupon_no_vigente() -> ErrorDatosInvalidos:
    """Codigo propio del Esc. 04 (la spec pide CUPON_NO_VIGENTE, no el del 06)."""
    return ErrorDatosInvalidos(
        "El cupón no existe, pertenece a otro paciente o no está vigente.",
        codigo="CUPON_NO_VIGENTE",
    )


def _ultima_autorizacion_pendiente(estudio: Estudio) -> Autorizacion | None:
    pendientes = [a for a in estudio.autorizaciones if a.resultado == ResultadoAutorizacion.PENDIENTE]
    return max(pendientes, key=lambda a: a.id, default=None)
    
def _serializar_cuota(cuota: Cuota) -> dict[str, Any]:
    return {
        "cuota_id": cuota.id,
        "numero_cuota": cuota.numero_cuota,
        "monto_usd": _usd(cuota.monto_usd),
        "fecha_vencimiento": cuota.fecha_vencimiento.isoformat(),
        "estado": cuota.estado.value,
    }

class EconomiaService:
    """Coordina la emision del presupuesto: calculo, obra social, aviso y mail."""

    # ------------------------------------------------------------------ clientes externos
    @staticmethod
    def _resolver_cliente(clave_config: str, fabrica: Callable[[], Any]) -> Any | None:
        """Usa el cliente inyectado en app.config; en tests sin cliente devuelve None."""
        if has_app_context():
            configurado = current_app.config.get(clave_config)
            if configurado is not None:
                return configurado
            if current_app.config.get("TESTING"):
                return None
        return fabrica()

    @staticmethod
    def _buscar_obra_social_externa(datos: list[dict[str, Any]], obra_social: ObraSocial) -> dict | None:
        for item in datos:
            if obra_social.rnos and str(item.get("rnos")) == obra_social.rnos:
                return item
            if str(item.get("nombre", "")).strip().lower() == obra_social.nombre.strip().lower():
                return item
        return None

    @classmethod
    def _consultar_obra_social(
        cls, obra_social: ObraSocial, estudio: Estudio
    ) -> tuple[Decimal, str | None]:
        """STEP 2: refresca cobertura y da de alta la solicitud. Si la API falla, usa la copia local."""
        cliente = cls._resolver_cliente("OBRA_SOCIAL_CLIENT", ObraSocialClient)
        if cliente is None:
            return obra_social.porcentaje_cobertura, None

        try:
            respuesta = cliente.listar_obras_sociales(buscar=obra_social.nombre)
            externa = cls._buscar_obra_social_externa(respuesta.get("datos", []), obra_social)
            if externa is None:
                return obra_social.porcentaje_cobertura, None
            if externa.get("porcentaje_cobertura") is not None:
                obra_social.porcentaje_cobertura = Decimal(str(externa["porcentaje_cobertura"]))
            id_externo = externa.get("id")
        except (ClienteError, OSError, AttributeError, InvalidOperation) as exc:
            logger.warning(
                "[economia_service] API obras sociales no disponible, uso copia local obra_social_id=%s: %s",
                obra_social.id, exc,
            )
            return obra_social.porcentaje_cobertura, None

        if not id_externo:
            return obra_social.porcentaje_cobertura, None

        u_pac = estudio.paciente.usuario
        try:
            solicitud = cliente.crear_solicitud(
                obra_social_id=str(id_externo),
                paciente_nombre=f"{u_pac.nombre} {u_pac.apellido}",
                fecha=date.today(),
                referencia_externa=str(estudio.id),
            )
            solicitud_id = solicitud.get("id")
        except (ClienteError, OSError, AttributeError) as exc:
            logger.warning(
                "[economia_service] no se pudo crear la solicitud externa estudio_id=%s: %s",
                estudio.id, exc,
            )
            solicitud_id = None

        return obra_social.porcentaje_cobertura, (str(solicitud_id) if solicitud_id else None)

    @classmethod
    def _notificar_paciente_por_mail(
        cls, estudio: Estudio, presupuesto: Presupuesto, por_obra_social: bool
    ) -> None:
        """Envio obligatorio: si falla se aborta toda la emision (TC-08)."""
        cliente = cls._resolver_cliente("EMAIL_CLIENT", EmailClient)
        u_pac = estudio.paciente.usuario
        if cliente is None or not u_pac.email:
            return

        siguiente_paso = (
            "Su obra social debe autorizar el estudio. Le avisaremos cuando responda."
            if por_obra_social
            else "Puede abonarlo desde el portal en un solo pago o en cuotas con MercadoPago."
        )
        cuerpo = formatear_correo(
            titulo="Presupuesto disponible",
            saludo=f"Estimado/a {u_pac.nombre} {u_pac.apellido},",
            introduccion=f"Ya está disponible el presupuesto de su Estudio #{estudio.id}.",
            destacado=[
                f"Cantidad de genes: {presupuesto.cantidad_genes}",
                f"Monto total: USD {_usd(presupuesto.monto_total_usd)}",
                f"Estado del estudio: {estudio.estado.value}",
            ],
            secciones=[("Cómo continuar", [siguiente_paso])],
        )
        try:
            cliente.enviar_aviso(
                asunto=asunto_correo(f"Presupuesto disponible · Estudio #{estudio.id}"),
                mensaje=cuerpo,
                destinatarios=[u_pac.email],
                referencia=f"PRESUPUESTO-{presupuesto.id}",
                idempotency_key=f"presupuesto-{presupuesto.id}",
            )
        except (ClienteError, OSError) as exc:
            raise ErrorDominio(
                f"No se pudo enviar el correo del presupuesto al paciente: {exc!s}",
                codigo="ERROR_ENVIO_EMAIL",
                http_status=502,
                reintentable=True,
            ) from exc

    # ------------------------------------------------------------------ caso de uso
    @staticmethod
    def listar_pendientes_presupuesto(*, dni: str | None = None) -> list[dict[str, Any]]:
        """STEP 0: bandeja de estudios en Creado sin presupuesto, con desglose estimado."""
        resultado: list[dict[str, Any]] = []
        for estudio, cantidad_genes in EconomiaRepo.listar_estudios_pendientes_presupuesto(dni=dni):
            u_pac = estudio.paciente.usuario
            u_med = estudio.medico.usuario if estudio.medico else None
            obra_social = estudio.obra_social
            genes_adicionales = max(0, cantidad_genes - GENES_INCLUIDOS)
            resultado.append(
                {
                    "estudio_id": estudio.id,
                    "estado_estudio": estudio.estado.value,
                    "es_pompe_urgente": estudio.es_pompe_urgente,
                    "creado_en": estudio.created_at.isoformat() if estudio.created_at else None,
                    "paciente_nombre": f"{u_pac.nombre} {u_pac.apellido}".strip(),
                    "paciente_dni": estudio.paciente.dni,
                    "medico_nombre": f"{u_med.nombre} {u_med.apellido}".strip() if u_med else None,
                    "patologia_nombre": (
                        estudio.patologia_sospechada.nombre if estudio.patologia_sospechada else None
                    ),
                    "cantidad_genes": cantidad_genes,
                    "precio_base_usd": _usd(PRECIO_BASE_USD),
                    "genes_adicionales": genes_adicionales,
                    "costo_adicional_usd": _usd(PRECIO_GEN_ADICIONAL_USD * genes_adicionales),
                    "monto_estimado_usd": (
                        _usd(calcular_precio(cantidad_genes)) if cantidad_genes > 0 else None
                    ),
                    "obra_social": (
                        {
                            "id": obra_social.id,
                            "nombre": obra_social.nombre,
                            "porcentaje_cobertura": _usd(obra_social.porcentaje_cobertura),
                        }
                        if obra_social
                        else None
                    ),
                }
            )
        return resultado
    @classmethod
    def emitir_presupuesto(
        cls, *, estudio_id: int, usuario_actual_id: int, obra_social_id: int | None = None
    ) -> dict[str, Any]:
        # ---------- STEP 1: validaciones ----------
        estudio = EconomiaRepo.obtener_estudio_para_presupuesto(estudio_id)
        if estudio is None:
            raise ErrorNoEncontrado(f"El estudio #{estudio_id} no existe.", codigo="ESTUDIO_NO_ENCONTRADO")

        if estudio.presupuesto is not None:
            raise ErrorConflicto(
                "El estudio ya posee un presupuesto emitido", codigo="PRESUPUESTO_YA_EMITIDO"
            )

        if estudio.estado != EstadoEstudio.CREADO:
            raise ErrorConflicto(
                f"El estudio #{estudio.id} en estado '{estudio.estado.value}' no admite emitir presupuesto.",
                codigo="ESTADO_ESTUDIO_INVALIDO",
            )

        cantidad_genes = EconomiaRepo.contar_genes(estudio.id)
        if cantidad_genes == 0:
            raise ErrorDatosInvalidos(
                f"El estudio #{estudio.id} no tiene genes asociados.", codigo="ESTUDIO_SIN_GENES"
            )

        if obra_social_id is not None:
            obra_social = EconomiaRepo.obtener_obra_social(obra_social_id)
            if obra_social is None:
                raise ErrorNoEncontrado(
                    f"La obra social #{obra_social_id} no existe.", codigo="OBRA_SOCIAL_NO_ENCONTRADA"
                )
        else:
            obra_social = estudio.obra_social

        logger.info(
            "[economia_service] STEP 1 iniciado estudio_id=%s administrativo_id=%s cantidad_genes=%s",
            estudio.id, usuario_actual_id, cantidad_genes,
        )

        # ---------- STEP 2: calculo ----------
        monto_total_usd = calcular_precio(cantidad_genes)
        genes_adicionales = max(0, cantidad_genes - GENES_INCLUIDOS)
        costo_adicional_usd = PRECIO_GEN_ADICIONAL_USD * genes_adicionales

        try:
            if obra_social is not None and estudio.obra_social_id != obra_social.id:
                estudio.obra_social_id = obra_social.id

            porcentaje_cobertura: Decimal | None = None
            solicitud_externa_id: str | None = None
            if obra_social is not None:
                porcentaje_cobertura, solicitud_externa_id = cls._consultar_obra_social(obra_social, estudio)

            logger.info(
                "[economia_service] STEP 2 monto_total_usd=%s cantidad_genes=%s obra_social_id=%s",
                monto_total_usd, cantidad_genes, obra_social.id if obra_social else None,
            )

            # ---------- STEP 3: persistencia ----------
            presupuesto = EconomiaRepo.crear_presupuesto(
                estudio_id=estudio.id,
                emitido_por_id=usuario_actual_id,
                cantidad_genes=cantidad_genes,
                monto_total_usd=monto_total_usd,
            )

            if obra_social is not None:
                estado_anterior = estudio.estado
                estudio.estado = EstadoEstudio.PENDIENTE_AUTORIZACION
                auditoria_service.registrar_modificacion(
                    entidad_tipo=EntidadAuditable.ESTUDIO,
                    entidad_id=estudio.id,
                    accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                    usuario_id=usuario_actual_id,
                    motivo="Emision de presupuesto con obra social",
                    cambios={
                        "estado": {
                            "anterior": estado_anterior.value,
                            "nuevo": EstadoEstudio.PENDIENTE_AUTORIZACION.value,
                        }
                    },
                )
                EconomiaRepo.crear_autorizacion(
                    estudio_id=estudio.id, solicitud_externa_id=solicitud_externa_id
                )

            EconomiaRepo.crear_aviso(
                usuario_id=estudio.paciente.usuario_id,
                mensaje=(
                    f"El presupuesto de su Estudio #{estudio.id} ya está disponible: "
                    f"USD {_usd(monto_total_usd)}."
                ),
            )

            cls._notificar_paciente_por_mail(estudio, presupuesto, por_obra_social=obra_social is not None)

            EconomiaRepo.guardar_cambios()
        except ErrorDominio:
            EconomiaRepo.deshacer_cambios()
            raise
        except IntegrityError as exc:
            EconomiaRepo.deshacer_cambios()
            raise ErrorConflicto(
                "El estudio ya posee un presupuesto emitido", codigo="PRESUPUESTO_YA_EMITIDO"
            ) from exc
        except SQLAlchemyError as exc:
            EconomiaRepo.deshacer_cambios()
            raise ErrorBaseDatos(f"Error al emitir el presupuesto: {exc!s}") from exc

        logger.info(
            "[economia_repo] STEP 3 presupuesto_id=%s estudio_id=%s monto_usd=%s estado_estudio=%s",
            presupuesto.id, estudio.id, monto_total_usd, estudio.estado.value,
        )
        return {
            "presupuesto_id": presupuesto.id,
            "estudio_id": estudio.id,
            "emitido_por_id": usuario_actual_id,
            "cantidad_genes": cantidad_genes,
            "precio_base_usd": _usd(PRECIO_BASE_USD),
            "genes_adicionales": genes_adicionales,
            "costo_adicional_usd": _usd(costo_adicional_usd),
            "monto_total_usd": _usd(monto_total_usd),
            "estado_estudio": estudio.estado.value,
            "porcentaje_cobertura_obra_social": (
                _usd(porcentaje_cobertura) if porcentaje_cobertura is not None else None
            ),
        }

    # ================================================================== Escenario 06 / 38
    @staticmethod
    def _config_o_env(clave: str, default: str = "") -> str:
        if has_app_context():
            valor = current_app.config.get(clave)
            if valor is not None:
                return str(valor).strip()
        return os.environ.get(clave, default).strip()

    @staticmethod
    def _cotizacion_usd_ars() -> Decimal:
        valor = EconomiaRepo.obtener_configuracion("cotizacion_usd_ars")
        if valor is None:
            return COTIZACION_USD_ARS_DEFAULT
        try:
            cotizacion = Decimal(str(valor).strip())
            if cotizacion > 0:
                return cotizacion
        except (InvalidOperation, ValueError):
            pass
        logger.warning(
            "[economia_service] configuracion cotizacion_usd_ars invalida (%r): uso %s",
            valor,
            COTIZACION_USD_ARS_DEFAULT,
        )
        return COTIZACION_USD_ARS_DEFAULT

    @classmethod
    def _monto_ars(cls, monto_usd: Decimal) -> Decimal:
        return (Decimal(monto_usd) * cls._cotizacion_usd_ars()).quantize(
            CENTAVO, rounding=ROUND_HALF_UP
        )

    @classmethod
    def generar_checkout_cuota(cls, cuota: Cuota) -> dict[str, str]:
        """Escenario 38 STEP 2 (ADR-005): crea preferencia MP, actualiza cuota y NO hace commit."""
        cliente = cls._resolver_cliente("MERCADOPAGO_CLIENT", MercadoPagoClient)
        if cliente is None:
            raise _mercadopago_caido()

        pago = cuota.pago
        estudio = pago.presupuesto.estudio
        titulo = f"Estudio #{estudio.id} - Cuota {cuota.numero_cuota}/{pago.cantidad_cuotas}"
        monto_ars = cls._monto_ars(cuota.monto_usd)
        external_reference = f"pago:{pago.id}:cuota:{cuota.id}"
        notification_url = cls._config_o_env("MERCADOPAGO_NOTIFICATION_URL")
        frontend_url = cls._config_o_env("FRONTEND_URL", "http://localhost:5173").rstrip("/")
        retorno = f"{frontend_url}/paciente/estudios/{estudio.id}/pago/retorno?cuota_id={cuota.id}"
        back_urls = {"success": retorno, "failure": retorno, "pending": retorno}

        en_testing = has_app_context() and bool(current_app.config.get("TESTING"))
        preferencia: dict[str, str] | None = None
        ultimo_error: Exception | None = None

        for intento in range(len(BACKOFF_MERCADOPAGO_SEGUNDOS) + 1):
            try:
                preferencia = cliente.crear_preferencia(
                    titulo=titulo,
                    monto=monto_ars,
                    external_reference=external_reference,
                    notification_url=notification_url,
                    back_urls=back_urls,
                )
                break
            except (ClienteConexionError, ClienteServicioError, OSError) as exc:
                ultimo_error = exc
                logger.warning(
                    "[mercadopago_client] STEP 2 fallo transitorio cuota_id=%s intento=%s: %s",
                    cuota.id,
                    intento + 1,
                    type(exc).__name__,
                )
                if intento < len(BACKOFF_MERCADOPAGO_SEGUNDOS) and not en_testing:
                    time.sleep(BACKOFF_MERCADOPAGO_SEGUNDOS[intento])
            except ClienteError as exc:
                logger.error(
                    "[mercadopago_client] STEP 2 error no transitorio cuota_id=%s: %s",
                    cuota.id,
                    exc,
                )
                raise _mercadopago_caido() from exc

        if preferencia is None:
            raise _mercadopago_caido() from ultimo_error

        cuota.mp_preference_id = preferencia["id"]
        if cuota.estado == EstadoCuota.RECHAZADA:
            cuota.estado = EstadoCuota.PENDIENTE
        logger.info(
            "[mercadopago_client] STEP 2 preferencia_cuota_creada cuota_id=%s pref=%s",
            cuota.id,
            cuota.mp_preference_id,
        )
        return {"mp_preference_id": preferencia["id"], "init_point": preferencia["init_point"]}

    @staticmethod
    def _cuotas_maximas() -> int:
        valor = EconomiaRepo.obtener_configuracion("cuotas_maximas")
        try:
            return int(valor) if valor is not None else CUOTAS_MAXIMAS_DEFAULT
        except ValueError:
            logger.warning("[economia_service] configuracion cuotas_maximas invalida: uso %s",
                           CUOTAS_MAXIMAS_DEFAULT)
            return CUOTAS_MAXIMAS_DEFAULT

    @staticmethod
    def _item_cupon_vigente(item: dict[str, Any], codigo: str) -> bool:
        """El ítem es el cupón buscado y no está vencido según la API."""
        if str(item.get("codigo_cupon") or item.get("codigo")) != codigo:
            return False
        vence = item.get("fecha_vencimiento") or item.get("vencimiento") or item.get("vigente_hasta")
        if not vence:
            return True
        try:
            vencimiento = datetime.fromisoformat(str(vence)).replace(tzinfo=None)
            return vencimiento >= datetime.now()
        except ValueError:
            logger.warning("[economia_service] STEP 2 fecha de vencimiento ilegible en la API de cupones")
            return True

    @classmethod
    def _cupon_vigente_en_api(cls, cliente: Any, codigo: str) -> bool:
        """Consulta de solo lectura: NO consume el cupon (eso pasa en confirmar_primera_cuota)."""
        offset, limite = 0, 100
        while True:
            respuesta = None
            for intento in range(REINTENTOS_API_CUPONES + 1):
                try:
                    respuesta = cliente.listar_cupones(estado="paciente", limit=limite, offset=offset)
                    break
                except (ClienteError, OSError) as exc:
                    logger.warning("[economia_service] STEP 2 API cupones fallo intento=%s: %s",
                                   intento + 1, type(exc).__name__)
            if respuesta is None:
                raise _cupones_caida()
            items = respuesta.get("items", []) if isinstance(respuesta, dict) else []
            if any(cls._item_cupon_vigente(i, codigo) for i in items):
                return True
            offset += limite
            if not items or offset >= int(respuesta.get("total", 0)):
                return False

    @classmethod
    def _validar_cupon(cls, codigo: str, estudio: Estudio) -> Cupon:
        cupon = EconomiaRepo.buscar_cupon_por_codigo(codigo)
        if (
            cupon is None
            or cupon.usado
            or cupon.paciente_id != estudio.paciente_id
            or (cupon.vigente_hasta is not None and cupon.vigente_hasta < datetime.now())
            or EconomiaRepo.existe_pago_vigente_con_cupon(cupon.id, estudio.presupuesto.id)
        ):
            raise _error_cupon()
        cliente = cls._resolver_cliente("CUPONES_CLIENT", CuponesClient)
        if cliente is not None and not cls._cupon_vigente_en_api(cliente, cupon.codigo):
            raise _error_cupon()
        return cupon

    @staticmethod
    def _liberar_pagos_previos(presupuesto_id: int) -> None:
        previos = EconomiaRepo.listar_pagos_vigentes(presupuesto_id)
        for pago in previos:
            confirmado = pago.estado in (EstadoPago.PAGADO, EstadoPago.PARCIAL)
            if confirmado or any(c.estado == EstadoCuota.PAGADA for c in pago.cuotas):
                raise ErrorConflicto(
                    "El estudio ya tiene un pago registrado.", codigo="PAGO_YA_REGISTRADO")
        for pago in previos:
            pago.anulado = True
            for cuota in pago.cuotas:
                if cuota.estado != EstadoCuota.PAGADA:
                    cuota.estado = EstadoCuota.ANULADA
            logger.info("[economia_service] STEP 1 pago_previo_anulado pago_id=%s", pago.id)

    @classmethod
    def iniciar_pago(cls, *, estudio_id: int, usuario_actual_id: int, cantidad_cuotas: int,
                     codigo_cupon: str | None = None) -> dict[str, Any]:
        try:
            # ---------- STEP 1: titularidad, estado, presupuesto, cuotas, pago previo ----------
            estudio = EconomiaRepo.obtener_estudio_para_presupuesto(estudio_id)
            if estudio is None:
                raise ErrorNoEncontrado(f"El estudio #{estudio_id} no existe.",
                                        codigo="ESTUDIO_NO_ENCONTRADO")
            if estudio.paciente.usuario_id != usuario_actual_id:
                raise ErrorSinPermiso("No es titular de este estudio.", codigo="FORBIDDEN_NOT_OWNER")
            if estudio.estado != EstadoEstudio.CREADO:
                raise ErrorConflicto(
                    f"El estudio #{estudio.id} en estado '{estudio.estado.value}' no admite pagos.",
                    codigo="ESTADO_ESTUDIO_INVALIDO",
                )
            presupuesto = estudio.presupuesto
            if presupuesto is None:
                raise ErrorDatosInvalidos("El estudio no tiene presupuesto emitido.",
                                          codigo="SIN_PRESUPUESTO")
            maximo = cls._cuotas_maximas()
            if cantidad_cuotas > maximo:
                raise ErrorDatosInvalidos(f"La cantidad de cuotas debe estar entre 1 y {maximo}.",
                                          codigo="CANTIDAD_CUOTAS_INVALIDA")
            cls._liberar_pagos_previos(presupuesto.id)
            logger.info("[economia_service] STEP 1 pago_iniciado estudio_id=%s cuotas=%s",
                        estudio.id, cantidad_cuotas)

            # ---------- STEP 2: cupon y calculo ----------
            cupon = cls._validar_cupon(codigo_cupon, estudio) if codigo_cupon else None
            total = presupuesto.monto_total_usd
            descuento = Decimal("0.00")
            if cupon is not None:
                descuento = (total * cupon.descuento_porcentaje / Decimal(100)).quantize(
                    CENTAVO, rounding=ROUND_HALF_UP)
            neto = max(Decimal("0.00"), total - descuento)
            logger.info("[economia_service] STEP 2 plan_calculado monto_neto=%s cuotas=%s cupon_id=%s",
                        neto, cantidad_cuotas, cupon.id if cupon else None)

            # ---------- STEP 3: persistencia + checkout de la cuota 1 ----------
            pago = EconomiaRepo.crear_pago(
                presupuesto_id=presupuesto.id,
                tipo=TipoPago.PARTICULAR,
                medio_pago=MedioPago.MERCADOPAGO,
                estado=EstadoPago.PENDIENTE,
                cantidad_cuotas=cantidad_cuotas,
                monto_usd=neto,
                cupon_id=cupon.id if cupon else None,
                descuento_cupon_usd=descuento,
                anulado=False,
                mp_external_reference=f"estudio:{estudio.id}:pago:{uuid4().hex}",
            )
            hoy = date.today()
            init_point = None
            if neto == Decimal("0.00"):
                # STEP 2.3: cupon 100%, no pasa por MercadoPago
                pago.estado = EstadoPago.PAGADO
                pago.cantidad_cuotas = 1
                cuotas = EconomiaRepo.crear_cuotas(
                    pago_id=pago.id, plan=[(1, Decimal("0.00"), hoy)],
                    estado=EstadoCuota.PAGADA, pagada_en=datetime.now())
                cls.confirmar_primera_cuota(pago, cuotas[0], origen="cupon_100")
            else:
                cuotas = EconomiaRepo.crear_cuotas(
                    pago_id=pago.id, plan=_armar_plan_cuotas(neto, cantidad_cuotas, hoy))
                checkout = cls.generar_checkout_cuota(cuotas[0])
                pago.mp_preference_id = checkout["mp_preference_id"]
                init_point = checkout["init_point"]

            EconomiaRepo.guardar_cambios()
        except ErrorDominio:
            EconomiaRepo.deshacer_cambios()
            raise
        except (ClienteError, OSError) as exc:
            EconomiaRepo.deshacer_cambios()
            logger.error("[economia_service] ABORT_CLEANUP API cupones estudio_id=%s: %s",
                         estudio_id, type(exc).__name__)
            raise _cupones_caida() from exc
        except SQLAlchemyError as exc:
            EconomiaRepo.deshacer_cambios()
            logger.error("[economia_service] ABORT_CLEANUP db_error estudio_id=%s: %s",
                         estudio_id, type(exc).__name__)
            raise ErrorBaseDatos() from exc

        logger.info("[economia_service] STEP 3 plan_persistido pago_id=%s cuotas=%s mp_preference_id=%s",
                    pago.id, len(cuotas), pago.mp_preference_id)
        return cls._serializar_pago(pago, estudio, presupuesto, cuotas, init_point)

    @classmethod
    def confirmar_primera_cuota(cls, pago: Pago, cuota: Cuota, *,
                                origen: str = "webhook_mercadopago") -> None:
        """STEP 4. La invoca el webhook del Esc. 38 dentro de su transaccion, antes del commit."""
        estudio = pago.presupuesto.estudio
        paciente = estudio.paciente

        # 1. Consumir el cupon
        if pago.cupon_id is not None:
            cupon = pago.cupon
            if cupon.usado:
                logger.critical("[economia_service] VOUCHER_DESYNC_ALERT pago_id=%s cupon_id=%s",
                                pago.id, cupon.id)
            else:
                cupon.usado = True
                cupon.usado_en = datetime.now()
                cliente = cls._resolver_cliente("CUPONES_CLIENT", CuponesClient)
                if cliente is not None:
                    try:
                        cliente.canjear_cupon(paciente_id=str(paciente.id), codigo=cupon.codigo)
                    except ClienteValidacionError as exc:
                        # Error de negocio (400/404/409): el pago ya se cobró; alertar y seguir.
                        logger.critical(
                            "[economia_service] VOUCHER_DESYNC_ALERT pago_id=%s cupon_id=%s http=%s",
                            pago.id, cupon.id, exc.codigo_http,
                        )

        # 2. Reiniciar ausencias de un ciclo perdido
        ausencias_reiniciadas = estudio.ausencias > 0
        if ausencias_reiniciadas:
            anterior = estudio.ausencias
            estudio.ausencias = 0
            auditoria_service.registrar_modificacion(
                entidad_tipo=EntidadAuditable.ESTUDIO,
                entidad_id=estudio.id,
                accion=TipoAccionAuditoria.MODIFICACION,
                origen=origen,
                motivo="Pago de la cuota 1 confirmado",
                cambios={"ausencias": {"anterior": anterior, "nuevo": 0}},
            )

        # 3. Avisar al paciente (APP + MAIL)
        mensaje = (f"Se confirmó el pago de su Estudio #{estudio.id}. "
                   "Ya puede sacar turno de extracción.")
        EconomiaRepo.crear_aviso(usuario_id=paciente.usuario_id, mensaje=mensaje, canal=CanalAviso.APP)
        enviado = cls._enviar_mail_pago_confirmado(estudio, pago, mensaje)
        EconomiaRepo.crear_aviso(usuario_id=paciente.usuario_id, mensaje=mensaje,
                                 canal=CanalAviso.MAIL, enviado=enviado)

        logger.info("[economia_service] STEP 4 primera_cuota_confirmada pago_id=%s cupon_id=%s "
                    "ausencias_reiniciadas=%s", pago.id, pago.cupon_id, ausencias_reiniciadas)

    @classmethod
    def _enviar_mail_pago_confirmado(cls, estudio: Estudio, pago: Pago, mensaje: str) -> bool:
        cliente = cls._resolver_cliente("EMAIL_CLIENT", EmailClient)
        u_pac = estudio.paciente.usuario
        if cliente is None or not u_pac.email:
            return False
        cuerpo = formatear_correo(
            titulo="Pago confirmado",
            saludo=f"Estimado/a {u_pac.nombre} {u_pac.apellido},",
            introduccion=mensaje,
            destacado=[f"Cuotas del plan: {pago.cantidad_cuotas}"],
            secciones=[("Cómo continuar", ["Ingrese al portal para sacar su turno de extracción."])],
        )
        try:
            cliente.enviar_aviso(
                asunto=asunto_correo(f"Pago confirmado · Estudio #{estudio.id}"),
                mensaje=cuerpo,
                destinatarios=[u_pac.email],
                referencia=f"PAGO-{pago.id}",
                idempotency_key=f"pago-confirmado-{pago.id}",
            )
            return True
        except (ClienteError, OSError) as exc:
            logger.warning("[economia_service] STEP 4 mail no enviado pago_id=%s: %s",
                           pago.id, type(exc).__name__)
            return False

    @staticmethod
    def _serializar_pago(pago: Pago, estudio: Estudio, presupuesto: Presupuesto,
                         cuotas: list[Cuota], init_point: str | None) -> dict[str, Any]:
        return {
            "pago_id": pago.id,
            "estudio_id": estudio.id,
            "presupuesto_id": presupuesto.id,
            "medio_pago": pago.medio_pago.value,
            "estado": pago.estado.value,
            "cantidad_cuotas": pago.cantidad_cuotas,
            "monto_presupuesto_usd": _usd(presupuesto.monto_total_usd),
            "descuento_cupon_usd": _usd(pago.descuento_cupon_usd),
            "monto_neto_usd": _usd(pago.monto_usd),
            "mp_preference_id": pago.mp_preference_id,
            "init_point": init_point,
            "cuotas": [_serializar_cuota(c) for c in cuotas],
        }
    @classmethod
    def obtener_resumen_pago(cls, *, estudio_id: int, usuario_actual_id: int) -> dict[str, Any]:
        """Handoff 3: monto, maximo de cuotas y pago vigente para la pantalla del Paciente."""
        estudio = EconomiaRepo.obtener_estudio(estudio_id)
        if estudio is None:
            raise ErrorNoEncontrado(f"El estudio #{estudio_id} no existe.",
                                    codigo="ESTUDIO_NO_ENCONTRADO")
        if estudio.paciente.usuario_id != usuario_actual_id:
            raise ErrorSinPermiso("No es titular de este estudio.", codigo="FORBIDDEN_NOT_OWNER")

        presupuesto = estudio.presupuesto
        pago = EconomiaRepo.obtener_pago_vigente(presupuesto.id) if presupuesto else None
        confirmado = pago is not None and pago.estado in (EstadoPago.PAGADO, EstadoPago.PARCIAL)
        return {
            "estudio_id": estudio.id,
            "estado_estudio": estudio.estado.value,
            "presupuesto": (
                {"presupuesto_id": presupuesto.id, "monto_total_usd": _usd(presupuesto.monto_total_usd)}
                if presupuesto else None
            ),
            "cuotas_maximas": cls._cuotas_maximas(),
            "pago_vigente": (
                {
                    "pago_id": pago.id,
                    "estado": pago.estado.value,
                    "cantidad_cuotas": pago.cantidad_cuotas,
                    "descuento_cupon_usd": _usd(pago.descuento_cupon_usd),
                    "monto_neto_usd": _usd(pago.monto_usd),
                    "cuotas": [_serializar_cuota(c) for c in pago.cuotas],
                }
                if pago else None
            ),
            "habilitado_sacar_turno": confirmado,
        }

    # ================================================================== Escenario 38
    @classmethod
    def listar_cuotas_estudio(cls, *, estudio_id: int, usuario_actual_id: int) -> dict[str, Any]:
        """GET /api/v1/estudios/{estudio_id}/cuotas para el Paciente titular."""
        estudio = EconomiaRepo.obtener_estudio(estudio_id)
        if estudio is None:
            raise ErrorNoEncontrado(
                f"El estudio #{estudio_id} no existe.",
                codigo="ESTUDIO_NO_ENCONTRADO",
            )
        if estudio.paciente.usuario_id != usuario_actual_id:
            raise ErrorSinPermiso("No es titular de este estudio.", codigo="FORBIDDEN_NOT_OWNER")

        pago = EconomiaRepo.obtener_pago_vigente(estudio.presupuesto.id) if estudio.presupuesto else None
        return {
            "estudio_id": estudio.id,
            "pago_id": pago.id if pago else None,
            "estado_pago": pago.estado.value if pago else None,
            "cantidad_cuotas": pago.cantidad_cuotas if pago else 0,
            "cuotas": [_serializar_cuota(c) for c in pago.cuotas] if pago else [],
        }

    @classmethod
    def pagar_cuota(cls, *, cuota_id: int, usuario_actual_id: int) -> dict[str, Any]:
        """Escenario 38 STEP 1 + STEP 2: inicia pago en MercadoPago de una cuota >= 2."""
        try:
            cuota = EconomiaRepo.obtener_cuota_bloqueada(cuota_id)
            if cuota is None:
                raise ErrorNoEncontrado(
                    f"La cuota #{cuota_id} no existe.",
                    codigo="CUOTA_NO_ENCONTRADA",
                )
            pago = EconomiaRepo.obtener_pago_bloqueado(cuota.pago_id)
            estudio = pago.presupuesto.estudio
            if estudio.paciente.usuario_id != usuario_actual_id:
                raise ErrorSinPermiso("No es titular de esta cuota.", codigo="FORBIDDEN_NOT_OWNER")

            if (
                pago.anulado
                or pago.estado != EstadoPago.PARCIAL
                or cuota.numero_cuota < 2
                or cuota.estado not in _ESTADOS_CUOTA_PAGABLES
            ):
                raise ErrorConflicto(
                    "La cuota no se encuentra disponible para el pago.",
                    codigo="CUOTA_NO_PAGABLE",
                )

            logger.info(
                "[economia_service] STEP 1 cuota_pago_iniciado cuota_id=%s pago_id=%s",
                cuota.id,
                pago.id,
            )
            checkout = cls.generar_checkout_cuota(cuota)
            EconomiaRepo.guardar_cambios()
        except ErrorDominio:
            EconomiaRepo.deshacer_cambios()
            raise
        except SQLAlchemyError as exc:
            EconomiaRepo.deshacer_cambios()
            logger.error(
                "[economia_service] ABORT_CLEANUP db_error cuota_id=%s: %s",
                cuota_id,
                type(exc).__name__,
            )
            raise ErrorBaseDatos() from exc

        return {
            "cuota_id": cuota.id,
            "pago_id": pago.id,
            "numero_cuota": cuota.numero_cuota,
            "monto_usd": _usd(cuota.monto_usd),
            "mp_preference_id": checkout["mp_preference_id"],
            "init_point": checkout["init_point"],
        }

    @classmethod
    def _registrar_aviso_cuota(
        cls,
        *,
        estudio: Estudio,
        asunto: str,
        titulo: str,
        mensaje: str,
        destacado: list[str],
        siguiente_paso: str,
        referencia: str,
        idempotency_key: str,
    ) -> None:
        u_pac = estudio.paciente.usuario
        EconomiaRepo.crear_aviso(usuario_id=u_pac.id, mensaje=mensaje, canal=CanalAviso.APP)

        enviado = False
        cliente_mail = cls._resolver_cliente("EMAIL_CLIENT", EmailClient)
        if cliente_mail is not None and u_pac.email:
            cuerpo = formatear_correo(
                titulo=titulo,
                saludo=f"Estimado/a {u_pac.nombre} {u_pac.apellido},",
                introduccion=mensaje,
                destacado=destacado,
                secciones=[("Cómo continuar", [siguiente_paso])],
            )
            try:
                cliente_mail.enviar_aviso(
                    asunto=asunto_correo(asunto),
                    mensaje=cuerpo,
                    destinatarios=[u_pac.email],
                    referencia=referencia,
                    idempotency_key=idempotency_key,
                )
                enviado = True
            except (ClienteError, OSError) as exc:
                logger.warning(
                    "[economia_service] mail de cuota no enviado referencia=%s: %s",
                    referencia,
                    type(exc).__name__,
                )

        EconomiaRepo.crear_aviso(
            usuario_id=u_pac.id,
            mensaje=mensaje,
            canal=CanalAviso.MAIL,
            enviado=enviado,
        )

    @classmethod
    def procesar_webhook_mercadopago(
        cls,
        *,
        headers: Mapping[str, str],
        payload: dict[str, Any] | None,
        query_params: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Escenario 38 STEP 3: webhook unico para todas las cuotas con firma HMAC e idempotencia."""
        cuerpo = payload if isinstance(payload, dict) else {}
        query = query_params or {}
        datos_evento = cuerpo.get("data") if isinstance(cuerpo.get("data"), dict) else {}

        tipo_evento = str(
            cuerpo.get("type")
            or cuerpo.get("topic")
            or query.get("type")
            or query.get("topic")
            or ""
        ).strip().lower()
        data_id_raw = query.get("data.id") or datos_evento.get("id") or query.get("id") or ""
        data_id = str(data_id_raw).strip() if data_id_raw is not None else ""

        cliente = cls._resolver_cliente("MERCADOPAGO_CLIENT", MercadoPagoClient)
        if cliente is None:
            raise _mercadopago_caido(http_status=503)

        if not cliente.validar_firma(headers, data_id):
            encabezados_lower = {k.lower(): v for k, v in headers.items()}
            logger.warning(
                "[economia_service] STEP 3 firma_invalida tipo=%s data_id=%s "
                "tiene_x_signature=%s tiene_x_request_id=%s",
                tipo_evento or "desconocido",
                data_id or "-",
                bool(encabezados_lower.get("x-signature")),
                bool(encabezados_lower.get("x-request-id")),
            )
            raise ErrorNoAutenticado(
                "La firma del webhook de MercadoPago es inválida.",
                codigo="INVALID_MERCADOPAGO_SIGNATURE",
            )

        if tipo_evento != "payment" or not data_id:
            logger.info(
                "[economia_service] STEP 3 webhook_ignorado tipo=%s",
                tipo_evento or "desconocido",
            )
            return {"ignorado": True}

        try:
            pago_mp = cliente.obtener_pago(data_id)
        except (ClienteError, OSError) as exc:
            logger.error(
                "[economia_service] STEP 3 error_consultar_pago payment_id=%s: %s",
                data_id,
                type(exc).__name__,
            )
            raise _mercadopago_caido(http_status=503) from exc

        mp_payment_id = str(pago_mp.get("id") or data_id)
        status = str(pago_mp.get("status") or "").strip().lower()
        status_detail = str(pago_mp.get("status_detail") or "").strip() or None
        ext_ref = str(pago_mp.get("external_reference") or "").strip()

        coincidencia = _EXTERNAL_REFERENCE_RE.fullmatch(ext_ref)
        if not coincidencia:
            logger.error(
                "[economia_service] ORPHAN_MP_PAYMENT_ALERT payment_id=%s external_reference=%r",
                mp_payment_id,
                ext_ref,
            )
            return {"huerfano": True}

        ref_pago_id, ref_cuota_id = int(coincidencia.group(1)), int(coincidencia.group(2))

        try:
            cuota = EconomiaRepo.obtener_cuota_bloqueada(ref_cuota_id)
            if cuota is None or cuota.pago_id != ref_pago_id:
                logger.error(
                    "[economia_service] ORPHAN_MP_PAYMENT_ALERT payment_id=%s pago_id=%s cuota_id=%s",
                    mp_payment_id,
                    ref_pago_id,
                    ref_cuota_id,
                )
                return {"huerfano": True}

            pago = EconomiaRepo.obtener_pago_bloqueado(cuota.pago_id)
            estudio = EconomiaRepo.obtener_estudio_para_presupuesto(pago.presupuesto.estudio_id)

            if cuota.estado == EstadoCuota.PAGADA:
                logger.info(
                    "[economia_service] STEP 3 webhook_idempotente payment_id=%s cuota_id=%s",
                    mp_payment_id,
                    cuota.id,
                )
                return {"duplicado": True}

            if pago.anulado or cuota.estado == EstadoCuota.ANULADA:
                logger.warning(
                    "[economia_service] ORPHAN_MP_PAYMENT_ALERT cuota_anulada payment_id=%s cuota_id=%s",
                    mp_payment_id,
                    cuota.id,
                )
                return {"huerfano": True}

            if status == "approved":
                cuota.estado = EstadoCuota.PAGADA
                cuota.mp_payment_id = mp_payment_id
                cuota.mp_status_detail = status_detail
                cuota.pagada_en = datetime.now()
                if cuota.numero_cuota == 1:
                    pago.mp_payment_id = mp_payment_id

                todas_cuotas = EconomiaRepo.listar_cuotas_de_pago(pago.id)
                if all(c.estado == EstadoCuota.PAGADA for c in todas_cuotas):
                    pago.estado = EstadoPago.PAGADO
                else:
                    pago.estado = EstadoPago.PARCIAL

                if cuota.numero_cuota == 1:
                    cls.confirmar_primera_cuota(pago, cuota)
                else:
                    mensaje = (
                        f"Se confirmó el pago de la cuota #{cuota.numero_cuota}/{pago.cantidad_cuotas} "
                        f"de su Estudio #{estudio.id} (USD {_usd(cuota.monto_usd)})."
                    )
                    cls._registrar_aviso_cuota(
                        estudio=estudio,
                        asunto=f"Cuota #{cuota.numero_cuota} confirmada · Estudio #{estudio.id}",
                        titulo="Pago de cuota confirmado",
                        mensaje=mensaje,
                        destacado=[
                            f"Cuota: #{cuota.numero_cuota} de {pago.cantidad_cuotas}",
                            f"Monto: USD {_usd(cuota.monto_usd)}",
                            f"Estado del plan: {pago.estado.value}",
                        ],
                        siguiente_paso="Puede consultar el estado actualizado de sus cuotas en el portal.",
                        referencia=f"CUOTA-{cuota.id}-PAGADA",
                        idempotency_key=f"cuota-pagada-{cuota.id}-{mp_payment_id}",
                    )
            elif status in ("rejected", "cancelled"):
                cuota.estado = EstadoCuota.RECHAZADA
                cuota.mp_payment_id = mp_payment_id
                cuota.mp_status_detail = status_detail
                if cuota.numero_cuota == 1:
                    pago.estado = EstadoPago.RECHAZADO
                mensaje = (
                    f"El pago de la cuota #{cuota.numero_cuota}/{pago.cantidad_cuotas} "
                    f"de su Estudio #{estudio.id} fue rechazado por MercadoPago."
                )
                cls._registrar_aviso_cuota(
                    estudio=estudio,
                    asunto=f"Pago rechazado · Cuota #{cuota.numero_cuota} · Estudio #{estudio.id}",
                    titulo="Pago rechazado",
                    mensaje=mensaje,
                    destacado=[
                        f"Cuota: #{cuota.numero_cuota} de {pago.cantidad_cuotas}",
                        f"Monto: USD {_usd(cuota.monto_usd)}",
                    ],
                    siguiente_paso="Ingrese al portal para reintentar el pago con MercadoPago.",
                    referencia=f"CUOTA-{cuota.id}-RECHAZADA",
                    idempotency_key=f"cuota-rechazada-{cuota.id}-{mp_payment_id}",
                )
            elif status in ("in_process", "pending"):
                cuota.mp_payment_id = mp_payment_id
                cuota.mp_status_detail = status_detail
            else:
                logger.warning(
                    "[economia_service] STEP 3 estado_mp_no_manejado payment_id=%s status=%s cuota_id=%s",
                    mp_payment_id,
                    status,
                    cuota.id,
                )
                return {"ignorado": True}

            EconomiaRepo.guardar_cambios()
        except ErrorDominio:
            EconomiaRepo.deshacer_cambios()
            raise
        except Exception as exc:
            EconomiaRepo.deshacer_cambios()
            logger.error(
                "[economia_service] ABORT_CLEANUP webhook payment_id=%s cuota_id=%s: %s",
                mp_payment_id,
                ref_cuota_id,
                type(exc).__name__,
            )
            raise ErrorDominio(
                "Error temporal al procesar el webhook de MercadoPago.",
                codigo="WEBHOOK_PROCESSING_ERROR",
                http_status=503,
                reintentable=True,
            ) from exc

        logger.info(
            "[economia_service] STEP 3 webhook_mercadopago payment_id=%s status=%s "
            "cuota_id=%s pago_id=%s estado_pago=%s",
            mp_payment_id,
            status,
            cuota.id,
            pago.id,
            pago.estado.value,
        )
        return {
            "procesado": True,
            "cuota_id": cuota.id,
            "pago_id": pago.id,
            "estado_cuota": cuota.estado.value,
            "estado_pago": pago.estado.value,
        }

    @classmethod
    def marcar_cuotas_vencidas(cls, *, hoy: date | None = None) -> dict[str, Any]:
        """Escenario 38 STEP 4: marca como vencidas las cuotas impagas cuya fecha ya expiro."""
        fecha_corte = hoy or date.today()
        try:
            cuotas = EconomiaRepo.listar_cuotas_vencibles(fecha_corte)
            for cuota in cuotas:
                cuota.estado = EstadoCuota.VENCIDA
                pago = cuota.pago
                estudio = pago.presupuesto.estudio
                mensaje = (
                    f"La cuota #{cuota.numero_cuota}/{pago.cantidad_cuotas} de su Estudio #{estudio.id} "
                    f"(USD {_usd(cuota.monto_usd)}) venció el {cuota.fecha_vencimiento.isoformat()}. "
                    "Puede abonarla desde el portal con MercadoPago."
                )
                cls._registrar_aviso_cuota(
                    estudio=estudio,
                    asunto=f"Cuota #{cuota.numero_cuota} vencida · Estudio #{estudio.id}",
                    titulo="Recordatorio de cuota vencida",
                    mensaje=mensaje,
                    destacado=[
                        f"Cuota: #{cuota.numero_cuota} de {pago.cantidad_cuotas}",
                        f"Monto: USD {_usd(cuota.monto_usd)}",
                        f"Vencimiento: {cuota.fecha_vencimiento.isoformat()}",
                    ],
                    siguiente_paso="Ingrese al portal para abonar la cuota pendiente con MercadoPago.",
                    referencia=f"CUOTA-{cuota.id}-VENCIDA",
                    idempotency_key=f"cuota-vencida-{cuota.id}-{fecha_corte.isoformat()}",
                )
            EconomiaRepo.guardar_cambios()
        except SQLAlchemyError as exc:
            EconomiaRepo.deshacer_cambios()
            logger.error(
                "[economia_service] ABORT_CLEANUP marcar_cuotas_vencidas: %s",
                type(exc).__name__,
            )
            raise ErrorBaseDatos() from exc

        logger.info(
            "[economia_service] STEP 4 cuotas_vencidas_procesadas total=%s fecha_corte=%s",
            len(cuotas),
            fecha_corte.isoformat(),
        )
        return {"procesadas": len(cuotas), "fecha_corte": fecha_corte.isoformat()}

    # ================================================================== Escenario 04
    @staticmethod
    def listar_pendientes_autorizacion(*, dni: str | None = None) -> list[dict[str, Any]]:
        """Bandeja del Administrativo: estudios en Pendiente de autorizacion."""
        resultado: list[dict[str, Any]] = []
        for estudio in EconomiaRepo.listar_estudios_pendientes_autorizacion(dni=dni):
            u_pac = estudio.paciente.usuario
            obra_social = estudio.obra_social
            presupuesto = estudio.presupuesto
            autorizacion = _ultima_autorizacion_pendiente(estudio)
            cobertura = None
            if obra_social is not None and presupuesto is not None:
                cobertura = (
                    presupuesto.monto_total_usd * obra_social.porcentaje_cobertura / Decimal(100)
                ).quantize(CENTAVO, rounding=ROUND_HALF_UP)
            resultado.append({
                "estudio_id": estudio.id,
                "es_pompe_urgente": estudio.es_pompe_urgente,
                "paciente_nombre": f"{u_pac.nombre} {u_pac.apellido}".strip(),
                "paciente_dni": estudio.paciente.dni,
                "obra_social": (
                    {
                        "id": obra_social.id,
                        "nombre": obra_social.nombre,
                        "porcentaje_cobertura": _usd(obra_social.porcentaje_cobertura),
                    }
                    if obra_social else None
                ),
                "presupuesto_id": presupuesto.id if presupuesto else None,
                "monto_total_usd": _usd(presupuesto.monto_total_usd) if presupuesto else None,
                "cobertura_estimada_usd": _usd(cobertura) if cobertura is not None else None,
                "autorizacion_id": autorizacion.id if autorizacion else None,
                "solicitud_externa_id": autorizacion.solicitud_externa_id if autorizacion else None,
                "solicitada_en": autorizacion.fecha.isoformat() if autorizacion and autorizacion.fecha else None,
            })
        return resultado

    @classmethod
    def _calcular_importes_obra_social(
        cls, estudio: Estudio, codigo_cupon: str | None
    ) -> tuple[Decimal, Decimal, Decimal, Cupon | None]:
        """STEP 2B: cobertura OS + cupon acumulable. Devuelve (cobertura, descuento, monto, cupon)."""
        total = estudio.presupuesto.monto_total_usd
        porcentaje = estudio.obra_social.porcentaje_cobertura
        cobertura = (total * porcentaje / Decimal(100)).quantize(CENTAVO, rounding=ROUND_HALF_UP)

        cupon: Cupon | None = None
        descuento = Decimal("0.00")
        if codigo_cupon:
            try:
                cupon = cls._validar_cupon(codigo_cupon, estudio)
            except ErrorDatosInvalidos as exc:
                raise _error_cupon_no_vigente() from exc
            descuento_bruto = (total * cupon.descuento_porcentaje / Decimal(100)).quantize(
                CENTAVO, rounding=ROUND_HALF_UP)
            descuento = min(total - cobertura, descuento_bruto)

        monto = total - descuento
        return cobertura, descuento, monto, cupon

    @classmethod
    def _consumir_cupon_obra_social(cls, cupon: Cupon, estudio: Estudio) -> None:
        """STEP 3: marca el cupon usado y lo vence en la API (2 reintentos, backoff 1s/2s)."""
        cupon.usado = True
        cupon.usado_en = datetime.now()
        cliente = cls._resolver_cliente("CUPONES_CLIENT", CuponesClient)
        if cliente is None:
            return
        for intento in range(REINTENTOS_API_CUPONES + 1):
            try:
                cliente.canjear_cupon(paciente_id=str(estudio.paciente_id), codigo=cupon.codigo)
                return
            except ClienteValidacionError as exc:
                raise _error_cupon_no_vigente() from exc
            except (ClienteError, OSError) as exc:
                logger.warning("[economia_service] STEP 3 canje cupon fallo intento=%s: %s",
                               intento + 1, type(exc).__name__)
                if intento < REINTENTOS_API_CUPONES:
                    time.sleep(BACKOFF_CUPONES_SEGUNDOS[intento])
        raise _cupones_caida()

    @classmethod
    def _enviar_mail_autorizacion(cls, estudio: Estudio, autorizada: bool, mensaje: str) -> bool:
        """STEP 4: mail no bloqueante. Si falla, el aviso MAIL queda enviado=False para reintento."""
        cliente = cls._resolver_cliente("EMAIL_CLIENT", EmailClient)
        u_pac = estudio.paciente.usuario
        if cliente is None or not u_pac.email:
            return False
        titulo = "Estudio autorizado" if autorizada else "Estudio rechazado por la obra social"
        siguiente_paso = (
            "Ingrese al portal para sacar su turno de extracción."
            if autorizada
            else "Desde el portal puede cargar la decisión judicial favorable (PDF) para pedir la reautorización."
        )
        cuerpo = formatear_correo(
            titulo=titulo,
            saludo=f"Estimado/a {u_pac.nombre} {u_pac.apellido},",
            introduccion=mensaje,
            destacado=[f"Obra social: {estudio.obra_social.nombre}", f"Estado: {estudio.estado.value}"],
            secciones=[("Cómo continuar", [siguiente_paso])],
        )
        try:
            cliente.enviar_aviso(
                asunto=asunto_correo(f"{titulo} · Estudio #{estudio.id}"),
                mensaje=cuerpo,
                destinatarios=[u_pac.email],
                referencia=f"AUTORIZACION-{estudio.id}",
                idempotency_key=f"autorizacion-{estudio.id}-{estudio.estado.value}",
            )
            return True
        except (ClienteError, OSError) as exc:
            logger.warning("[economia_service] STEP 4 mail no enviado estudio_id=%s: %s",
                           estudio.id, type(exc).__name__)
            return False

    @classmethod
    def registrar_autorizacion(
        cls,
        *,
        estudio_id: int,
        usuario_actual_id: int,
        resultado: ResultadoAutorizacion,
        solicitud_externa_id: str | None = None,
        codigo_cupon: str | None = None,
    ) -> dict[str, Any]:
        """Escenario 04: el Administrativo carga la decision de la obra social."""
        autorizada = resultado == ResultadoAutorizacion.AUTORIZADA
        try:
            # ---------- STEP 1: validaciones con lock ----------
            estudio = EconomiaRepo.obtener_estudio_para_presupuesto(estudio_id)
            if estudio is None:
                raise ErrorNoEncontrado(f"El estudio #{estudio_id} no existe.",
                                        codigo="ESTUDIO_NO_ENCONTRADO")
            if estudio.presupuesto is None or estudio.obra_social is None:
                raise ErrorDatosInvalidos(
                    "El estudio no tiene presupuesto emitido u obra social asociada.",
                    codigo="DATOS_AUTORIZACION_INVALIDOS",
                )
            if estudio.estado != EstadoEstudio.PENDIENTE_AUTORIZACION:
                raise ErrorConflicto(
                    "El estudio no se encuentra en estado Pendiente de autorización",
                    codigo="ESTADO_ESTUDIO_INVALIDO",
                )
            logger.info("[economia_service] STEP 1 iniciado estudio_id=%s resultado=%s admin_id=%s",
                        estudio.id, resultado.value, usuario_actual_id)

            # ---------- STEP 2: importes (solo si fue autorizada) ----------
            cupon: Cupon | None = None
            cobertura = descuento = monto = Decimal("0.00")
            if autorizada:
                cobertura, descuento, monto, cupon = cls._calcular_importes_obra_social(
                    estudio, codigo_cupon)
                logger.info("[economia_service] STEP 2 estudio_id=%s cobertura_usd=%s descuento_cupon_usd=%s",
                            estudio.id, cobertura, descuento)

            # ---------- STEP 3: autorizacion + estado + auditoria + pago ----------
            autorizacion = EconomiaRepo.obtener_autorizacion_pendiente(estudio.id)
            if autorizacion is None:
                autorizacion = EconomiaRepo.crear_autorizacion(
                    estudio_id=estudio.id, solicitud_externa_id=None)
            autorizacion.resultado = resultado
            autorizacion.registrada_por_id = usuario_actual_id
            autorizacion.fecha = datetime.now()
            if solicitud_externa_id:
                autorizacion.solicitud_externa_id = solicitud_externa_id

            estado_anterior = estudio.estado
            estudio.estado = EstadoEstudio.AUTORIZADO if autorizada else EstadoEstudio.RECHAZADO
            auditoria_service.registrar_modificacion(
                entidad_tipo=EntidadAuditable.ESTUDIO,
                entidad_id=estudio.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                usuario_id=usuario_actual_id,
                motivo=f"Resolucion de la obra social: {resultado.value}",
                cambios={"estado": {"anterior": estado_anterior.value, "nuevo": estudio.estado.value}},
            )

            pago: Pago | None = None
            if autorizada:
                pago = EconomiaRepo.crear_pago(
                    presupuesto_id=estudio.presupuesto.id,
                    tipo=TipoPago.OBRA_SOCIAL,
                    medio_pago=MedioPago.OBRA_SOCIAL,
                    estado=EstadoPago.PAGADO,
                    cantidad_cuotas=1,
                    monto_usd=monto,
                    cupon_id=cupon.id if cupon else None,
                    descuento_cupon_usd=descuento,
                    cobertura_obra_social_usd=cobertura,
                    anulado=False,
                )
                if cupon is not None:
                    cls._consumir_cupon_obra_social(cupon, estudio)

            # ---------- STEP 4: avisos (APP + MAIL) ----------
            plantilla = MENSAJE_OS_AUTORIZADO if autorizada else MENSAJE_OS_RECHAZADO
            mensaje = plantilla.format(id=estudio.id)
            usuario_paciente_id = estudio.paciente.usuario_id
            EconomiaRepo.crear_aviso(usuario_id=usuario_paciente_id, mensaje=mensaje, canal=CanalAviso.APP)
            enviado = cls._enviar_mail_autorizacion(estudio, autorizada, mensaje)
            EconomiaRepo.crear_aviso(usuario_id=usuario_paciente_id, mensaje=mensaje,
                                     canal=CanalAviso.MAIL, enviado=enviado)

            EconomiaRepo.guardar_cambios()
        except ErrorDominio:
            EconomiaRepo.deshacer_cambios()
            raise
        except SQLAlchemyError as exc:
            EconomiaRepo.deshacer_cambios()
            logger.error("[economia_service] ABORT_CLEANUP db_error estudio_id=%s: %s",
                         estudio_id, type(exc).__name__)
            raise ErrorBaseDatos() from exc

        logger.info("[economia_repo] STEP 3 estudio_id=%s nuevo_estado=%s pago_id=%s",
                    estudio.id, estudio.estado.value, pago.id if pago else None)
        return {
            "autorizacion_id": autorizacion.id,
            "estudio_id": estudio.id,
            "resultado": autorizacion.resultado.value,
            "estado_estudio": estudio.estado.value,
            "registrada_por_id": usuario_actual_id,
            "pago": (
                {
                    "pago_id": pago.id,
                    "presupuesto_id": pago.presupuesto_id,
                    "tipo": pago.tipo.value,
                    "monto_usd": _usd(pago.monto_usd),
                    "cobertura_obra_social_usd": _usd(pago.cobertura_obra_social_usd),
                    "descuento_cupon_usd": _usd(pago.descuento_cupon_usd),
                    "anulado": pago.anulado,
                }
                if pago else None
            ),
        }

    @classmethod
    def seleccionar_obra_social(
        cls, *, estudio_id: int, usuario_actual_id: int, obra_social_id: int
    ) -> dict[str, Any]:
        """Subflujo A del Esc. 04: el Paciente pasa su estudio de Creado a Pendiente de autorizacion."""
        try:
            estudio = EconomiaRepo.obtener_estudio_para_presupuesto(estudio_id)
            if estudio is None:
                raise ErrorNoEncontrado(f"El estudio #{estudio_id} no existe.",
                                        codigo="ESTUDIO_NO_ENCONTRADO")
            if estudio.paciente.usuario_id != usuario_actual_id:
                raise ErrorSinPermiso("No es titular de este estudio.", codigo="FORBIDDEN_NOT_OWNER")
            if estudio.estado != EstadoEstudio.CREADO:
                raise ErrorConflicto(
                    "Solo se puede seleccionar obra social para un estudio en estado Creado",
                    codigo="ESTADO_ESTUDIO_INVALIDO",
                )
            if estudio.presupuesto is None:
                raise ErrorDatosInvalidos("El estudio no tiene presupuesto emitido.",
                                          codigo="SIN_PRESUPUESTO")
            obra_social = EconomiaRepo.obtener_obra_social(obra_social_id)
            if obra_social is None:
                raise ErrorNoEncontrado(f"La obra social #{obra_social_id} no existe.",
                                        codigo="OBRA_SOCIAL_NO_ENCONTRADA")

            # Si habia un plan particular sin pagar, se anula; si ya pago algo, 409.
            cls._liberar_pagos_previos(estudio.presupuesto.id)

            obra_social_anterior = estudio.obra_social_id
            estudio.obra_social_id = obra_social.id
            _, solicitud_externa_id = cls._consultar_obra_social(obra_social, estudio)

            estado_anterior = estudio.estado
            estudio.estado = EstadoEstudio.PENDIENTE_AUTORIZACION
            auditoria_service.registrar_modificacion(
                entidad_tipo=EntidadAuditable.ESTUDIO,
                entidad_id=estudio.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                usuario_id=usuario_actual_id,
                motivo="El paciente eligio tramitar el estudio por obra social",
                cambios={
                    "obra_social_id": {"anterior": obra_social_anterior, "nuevo": obra_social.id},
                    "estado": {"anterior": estado_anterior.value, "nuevo": estudio.estado.value},
                },
            )
            autorizacion = EconomiaRepo.crear_autorizacion(
                estudio_id=estudio.id, solicitud_externa_id=solicitud_externa_id)
            EconomiaRepo.guardar_cambios()
        except ErrorDominio:
            EconomiaRepo.deshacer_cambios()
            raise
        except SQLAlchemyError as exc:
            EconomiaRepo.deshacer_cambios()
            raise ErrorBaseDatos() from exc

        return {
            "estudio_id": estudio.id,
            "obra_social_id": obra_social.id,
            "estado_estudio": estudio.estado.value,
            "autorizacion_id": autorizacion.id,
            "resultado_autorizacion": autorizacion.resultado.value,
        }