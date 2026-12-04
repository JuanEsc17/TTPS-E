"""Escenario 04: autorizar un estudio por obra social.

Flujo de negocio (transaccion, estados del Estudio, Pago, Aviso). Las llamadas a la
API de obras sociales viven en obra_social_service; aca solo se orquestan.
Spec: docs/specs/escenario-04-autorizar-un-estudio-por-obra-social.md
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from src.clients import ClienteError, EmailClient, ObraSocialClient
from src.clients.cupones_client import CuponesClient
from src.clients.exceptions import ClienteValidacionError
from src.core.models.economia import Autorizacion, Cupon, Pago
from src.core.models.enums import (
    CanalAviso,
    EntidadAuditable,
    EstadoEstudio,
    EstadoPago,
    MedioPago,
    ResultadoAutorizacion,
    TipoAccionAuditoria,
    TipoPago,
)
from src.core.models.estudios import Estudio
from src.core.repos.economia_repo import EconomiaRepo
from src.core.services import auditoria_service, obra_social_service
from src.core.services.economia_service import (
    CENTAVO,
    REINTENTOS_API_CUPONES,
    EconomiaService,
    _cupones_caida,
    _usd,
)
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


class AutorizacionService:
    """Bandeja, resolucion y seleccion de obra social del Escenario 04."""

    # ------------------------------------------------------------------ clientes externos
    @staticmethod
    def _cliente_obra_social() -> Any:
        """Cliente de la API de obras sociales; sin cliente no se puede operar."""
        cliente = EconomiaService._resolver_cliente("OBRA_SOCIAL_CLIENT", ObraSocialClient)
        if cliente is None:
            raise obra_social_service.error_api_caida()
        return cliente

    # ------------------------------------------------------------------ Handoff 3: bandeja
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

    # ------------------------------------------------------------------ Handoff 1: resolucion
    @staticmethod
    def _calcular_importes_obra_social(
        estudio: Estudio, codigo_cupon: str | None, porcentaje: Decimal | None = None
    ) -> tuple[Decimal, Decimal, Decimal, Cupon | None]:
        """STEP 2B: cobertura OS + cupon acumulable. Devuelve (cobertura, descuento, monto, cupon)."""
        total = estudio.presupuesto.monto_total_usd
        porcentaje = porcentaje if porcentaje is not None else estudio.obra_social.porcentaje_cobertura
        cobertura = (total * porcentaje / Decimal(100)).quantize(CENTAVO, rounding=ROUND_HALF_UP)

        cupon: Cupon | None = None
        descuento = Decimal("0.00")
        if codigo_cupon:
            try:
                cupon = EconomiaService._validar_cupon(codigo_cupon, estudio)
            except ErrorDatosInvalidos as exc:
                raise _error_cupon_no_vigente() from exc
            descuento_bruto = (total * cupon.descuento_porcentaje / Decimal(100)).quantize(
                CENTAVO, rounding=ROUND_HALF_UP)
            descuento = min(total - cobertura, descuento_bruto)

        monto = total - descuento
        return cobertura, descuento, monto, cupon

    @staticmethod
    def _consumir_cupon_obra_social(cupon: Cupon, estudio: Estudio) -> None:
        """STEP 3: marca el cupon usado y lo vence en la API (2 reintentos, backoff 1s/2s)."""
        cupon.usado = True
        cupon.usado_en = datetime.now()
        cliente = EconomiaService._resolver_cliente("CUPONES_CLIENT", CuponesClient)
        if cliente is None:
            return
        for intento in range(REINTENTOS_API_CUPONES + 1):
            try:
                cliente.canjear_cupon(paciente_id=str(estudio.paciente_id), codigo=cupon.codigo)
                return
            except ClienteValidacionError as exc:
                raise _error_cupon_no_vigente() from exc
            except (ClienteError, OSError) as exc:
                logger.warning("[autorizacion_service] STEP 3 canje cupon fallo intento=%s: %s",
                               intento + 1, type(exc).__name__)
                if intento < REINTENTOS_API_CUPONES:
                    time.sleep(BACKOFF_CUPONES_SEGUNDOS[intento])
        raise _cupones_caida()

    @staticmethod
    def _enviar_mail_autorizacion(estudio: Estudio, autorizada: bool, mensaje: str) -> bool:
        """STEP 4: mail no bloqueante. Si falla, el aviso MAIL queda enviado=False para reintento."""
        cliente = EconomiaService._resolver_cliente("EMAIL_CLIENT", EmailClient)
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
            logger.warning("[autorizacion_service] STEP 4 mail no enviado estudio_id=%s: %s",
                           estudio.id, type(exc).__name__)
            return False

    @classmethod
    def registrar_autorizacion(
        cls,
        *,
        estudio_id: int,
        usuario_actual_id: int,
        resultado: ResultadoAutorizacion,
        motivo_rechazo: str | None = None,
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
            logger.info("[autorizacion_service] STEP 1 iniciado estudio_id=%s resultado=%s admin_id=%s",
                        estudio.id, resultado.value, usuario_actual_id)

            # ---------- STEP 1.5: la decision se informa a la API de obras sociales ----------
            autorizacion = EconomiaRepo.obtener_autorizacion_pendiente(estudio.id)
            if autorizacion is None:
                autorizacion = EconomiaRepo.crear_autorizacion(
                    estudio_id=estudio.id, solicitud_externa_id=None)
            cliente_os = cls._cliente_obra_social()
            if not autorizacion.solicitud_externa_id:
                # La API estaba caida al elegir obra social: se da de alta la solicitud ahora.
                _, solicitud_id = EconomiaService._consultar_obra_social(estudio.obra_social, estudio)
                if not solicitud_id:
                    raise obra_social_service.error_api_caida()
                autorizacion.solicitud_externa_id = solicitud_id
            porcentaje_api = obra_social_service.resolver_solicitud(
                cliente_os, autorizacion.solicitud_externa_id, resultado, motivo_rechazo)
            logger.info("[autorizacion_service] STEP 1.5 estudio_id=%s solicitud=%s porcentaje_api=%s",
                        estudio.id, autorizacion.solicitud_externa_id, porcentaje_api)

            # ---------- STEP 2: importes (solo si fue autorizada) ----------
            cupon: Cupon | None = None
            cobertura = descuento = monto = Decimal("0.00")
            if autorizada:
                cobertura, descuento, monto, cupon = cls._calcular_importes_obra_social(
                    estudio, codigo_cupon, porcentaje_api)
                logger.info("[autorizacion_service] STEP 2 estudio_id=%s cobertura_usd=%s descuento_cupon_usd=%s",
                            estudio.id, cobertura, descuento)

            # ---------- STEP 3: autorizacion + estado + auditoria + pago ----------
            autorizacion.resultado = resultado
            autorizacion.registrada_por_id = usuario_actual_id
            autorizacion.fecha = datetime.now()

            estado_anterior = estudio.estado
            estudio.estado = EstadoEstudio.AUTORIZADO if autorizada else EstadoEstudio.RECHAZADO
            auditoria_service.registrar_modificacion(
                entidad_tipo=EntidadAuditable.ESTUDIO,
                entidad_id=estudio.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                usuario_id=usuario_actual_id,
                motivo=(f"Resolucion de la obra social: {resultado.value}"
                        + (f". Motivo: {motivo_rechazo}" if motivo_rechazo else "")),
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
            if not autorizada and motivo_rechazo:
                mensaje += f" Motivo informado por la obra social: {motivo_rechazo}"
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
            logger.error("[autorizacion_service] ABORT_CLEANUP db_error estudio_id=%s: %s",
                         estudio_id, type(exc).__name__)
            raise ErrorBaseDatos() from exc

        logger.info("[autorizacion_service] STEP 3 estudio_id=%s nuevo_estado=%s pago_id=%s",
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

    # ------------------------------------------------------------------ Handoff 2: seleccion
    @classmethod
    def seleccionar_obra_social(
        cls, *, estudio_id: int, usuario_actual_id: int, obra_social_rnos: str
    ) -> dict[str, Any]:
        """Subflujo A del Esc. 04: el Paciente elige su obra social (buscada en la API) y el estudio
        pasa de Creado a Pendiente de autorizacion con la solicitud dada de alta en la API."""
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

            cliente = cls._cliente_obra_social()
            externa = obra_social_service.obtener_por_rnos(cliente, obra_social_rnos)
            if externa is None:
                raise ErrorNoEncontrado("La obra social elegida no existe en el padrón de obras sociales.",
                                        codigo="OBRA_SOCIAL_NO_ENCONTRADA")
            porcentaje = obra_social_service.a_porcentaje(externa.get("porcentaje_cobertura"))
            if porcentaje is None:
                raise obra_social_service.error_api_caida()
            obra_social = EconomiaRepo.upsert_obra_social(
                rnos=str(externa["rnos_codigo"]).strip(),
                nombre=str(externa.get("nombre") or obra_social_rnos).strip(),
                porcentaje_cobertura=porcentaje,
            )

            # Si habia un plan particular sin pagar, se anula; si ya pago algo, 409.
            EconomiaService._liberar_pagos_previos(estudio.presupuesto.id)

            obra_social_anterior = estudio.obra_social_id
            estudio.obra_social_id = obra_social.id
            solicitud_externa_id = (
                obra_social_service.crear_solicitud(cliente, externa["id"], estudio)
                if externa.get("id") else None
            )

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
            "obra_social_nombre": obra_social.nombre,
            "estado_estudio": estudio.estado.value,
            "autorizacion_id": autorizacion.id,
            "resultado_autorizacion": autorizacion.resultado.value,
        }

    # ------------------------------------------------------------------ Handoff 4: busqueda
    @classmethod
    def buscar_obras_sociales(cls, *, texto: str) -> list[dict[str, Any]]:
        """Handoff 4: el Paciente busca su obra social en la API."""
        return obra_social_service.buscar(cls._cliente_obra_social(), texto)
