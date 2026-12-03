"""Servicio de negocio para emitir el presupuesto de un estudio (Escenario 3)."""
from __future__ import annotations

import calendar
import logging
from collections.abc import Callable
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

from flask import current_app, has_app_context
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from src.clients import ClienteError, EmailClient, ObraSocialClient
from src.clients.cupones_client import CuponesClient
from src.clients.exceptions import ClienteValidacionError
from src.core.models.economia import Cuota, Cupon, ObraSocial, Pago, Presupuesto
from src.core.models.enums import (
    CanalAviso,
    EntidadAuditable,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    MedioPago,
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

    # ================================================================== Escenario 06
    @staticmethod
    def generar_checkout_cuota(cuota: Cuota) -> dict[str, str]:
        """Escenario 38 (ADR-005): crea la preferencia de MercadoPago de la cuota, guarda
        cuota.mp_preference_id y devuelve {mp_preference_id, init_point}. No hace commit."""
        raise ErrorDominio(
            "La integración con MercadoPago todavía no está disponible.",
            codigo="MERCADOPAGO_UNAVAILABLE", http_status=502, reintentable=True,
        )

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