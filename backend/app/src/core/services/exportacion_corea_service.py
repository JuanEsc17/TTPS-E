"""Servicio de orquestacion de exportacion a Corea y programacion con FedEx (Escenario 13)."""
from __future__ import annotations

import logging
import time as time_mod
from datetime import date, datetime, time
from typing import Any

from flask import current_app, has_app_context
from sqlalchemy.exc import SQLAlchemyError
from src.clients import (
    ClienteAutenticacionError,
    ClienteConexionError,
    ClienteError,
    ClienteServicioError,
    ClienteValidacionError,
    FedexClient,
)
from src.core.database import db
from src.core.models import (
    EntidadAuditable,
    EstadoEstudio,
    EstadoSampleSet,
    TipoAccionAuditoria,
)
from src.core.repos.sample_set_repo import SampleSetRepo
from src.core.services import auditoria_service
from src.core.services.excepciones import (
    ErrorBaseDatos,
    ErrorConflicto,
    ErrorDominio,
    ErrorNoEncontrado,
)
from src.core.services.sample_set_service import SampleSetService

logger = logging.getLogger(__name__)

_HORA_INICIO_RETIRO = time(9, 0)
_HORA_FIN_RETIRO = time(18, 0)
_BACKOFFS_FEDEX = (1.0, 1.0)
_FERIADOS_FIJOS_AR = frozenset(
    {
        (1, 1),   # Ano Nuevo
        (3, 24),  # Dia Nacional de la Memoria
        (4, 2),   # Veteranos de Malvinas
        (5, 1),   # Dia del Trabajador
        (5, 25),  # Revolucion de Mayo
        (6, 20),  # Paso a la Inmortalidad de Belgrano
        (7, 9),   # Dia de la Independencia
        (12, 8),  # Inmaculada Concepcion
        (12, 25), # Navidad
    }
)


class ExportacionCoreaService:
    """Gestiona la programacion de retiros FedEx y despacho internacional de SampleSets."""

    @staticmethod
    def _resolver_fedex_client(client: Any | None = None) -> FedexClient:
        if client is not None:
            return client
        if has_app_context():
            configurado = current_app.config.get("FEDEX_CLIENT")
            if configurado is not None:
                return configurado
        return FedexClient()

    @staticmethod
    def _es_feriado(fecha: date) -> bool:
        if (fecha.month, fecha.day) in _FERIADOS_FIJOS_AR:
            return True
        if has_app_context():
            adicionales = current_app.config.get("FERIADOS_AR") or ()
            if fecha in adicionales or fecha.isoformat() in adicionales:
                return True
        return False

    @classmethod
    def _validar_horario_retiro_fedex(
        cls,
        fecha_retiro: datetime,
        *,
        ahora: datetime | None = None,
    ) -> datetime:
        if fecha_retiro.tzinfo is not None:
            raise ErrorDominio(
                "La fecha de retiro debe informarse en horario argentino sin zona horaria.",
                codigo="HORARIO_RETIRO_FEDEX_INVALIDO",
                http_status=400,
            )
        fecha_norm = fecha_retiro.replace(microsecond=0)
        referencia = (ahora or datetime.now()).replace(microsecond=0)

        if fecha_norm <= referencia:
            raise ErrorDominio(
                "La fecha y hora de retiro con FedEx debe ser posterior al momento actual.",
                codigo="HORARIO_RETIRO_FEDEX_INVALIDO",
                http_status=400,
            )
        if fecha_norm.weekday() >= 5 or cls._es_feriado(fecha_norm.date()):
            raise ErrorDominio(
                "El retiro con FedEx solo puede programarse en dias habiles (lunes a viernes, no feriados).",
                codigo="HORARIO_RETIRO_FEDEX_INVALIDO",
                http_status=400,
            )
        if not (_HORA_INICIO_RETIRO <= fecha_norm.time() <= _HORA_FIN_RETIRO):
            raise ErrorDominio(
                "El horario de retiro debe estar comprendido entre las 09:00 y las 18:00.",
                codigo="HORARIO_RETIRO_FEDEX_INVALIDO",
                http_status=400,
            )
        return fecha_norm

    @classmethod
    def _llamar_fedex_con_reintentos(
        cls,
        cliente: Any,
        *,
        sample_set_id: int,
        lugar: str,
        fecha_retiro: datetime,
    ) -> dict[str, Any]:
        ultimo_error: Exception | None = None
        for intento in range(len(_BACKOFFS_FEDEX) + 1):
            try:
                respuesta = cliente.programar_retiro(lugar, fecha_retiro)
                if not isinstance(respuesta, dict):
                    raise ClienteServicioError("Respuesta inesperada de la API de FedEx.")
                return respuesta
            except ClienteValidacionError as exc:
                raise ErrorDominio(
                    f"FedEx rechazo los datos del retiro para el sample-set #{sample_set_id}: {exc!s}",
                    codigo="DATOS_RETIRO_FEDEX_INVALIDOS",
                    http_status=400,
                ) from exc
            except ClienteAutenticacionError as exc:
                raise ErrorDominio(
                    "Credenciales invalidas o faltantes al autenticar contra la API de FedEx.",
                    codigo="FEDEX_NO_AUTENTICADO",
                    http_status=502,
                    reintentable=False,
                ) from exc
            except (ClienteConexionError, ClienteServicioError) as exc:
                ultimo_error = exc
                if intento < len(_BACKOFFS_FEDEX):
                    time_mod.sleep(_BACKOFFS_FEDEX[intento])
            except ClienteError as exc:
                raise ErrorDominio(
                    f"No se pudo programar el retiro en FedEx: {exc!s}",
                    codigo="FEDEX_ERROR",
                    http_status=502,
                ) from exc

        raise ErrorDominio(
            f"La API de FedEx no se encuentra disponible en este momento: {ultimo_error!s}",
            codigo="FEDEX_NO_DISPONIBLE",
            http_status=502,
            reintentable=True,
        ) from ultimo_error

    @classmethod
    def programar_retiro_fedex(
        cls,
        sample_set_id: int,
        *,
        fecha_retiro: datetime,
        lugar_retiro: str,
        usuario_id: int | None = None,
        cliente_fedex: Any | None = None,
        ahora: datetime | None = None,
    ) -> dict[str, Any]:
        """Programa el retiro de un SampleSet cerrado con FedEx y persiste su seguimiento."""
        lote = SampleSetRepo.obtener_por_id(sample_set_id, bloquear=True)
        if lote is None:
            raise ErrorNoEncontrado(
                f"El sample-set #{sample_set_id} no existe.",
                codigo="SAMPLE_SET_NO_ENCONTRADO",
            )
        if lote.estado != EstadoSampleSet.CERRADO or not lote.csv_path:
            raise ErrorConflicto(
                f"El sample-set #{sample_set_id} debe estar cerrado y con CSV generado para programar el retiro con FedEx.",
                codigo="SAMPLE_SET_NO_HABILITADO_FEDEX",
            )
        if lote.retiro_fedex_pedido_id:
            raise ErrorConflicto(
                f"El sample-set #{sample_set_id} ya tiene un retiro programado con FedEx (#{lote.retiro_fedex_pedido_id}).",
                codigo="RETIRO_FEDEX_YA_PROGRAMADO",
            )

        lugar_limpio = str(lugar_retiro or "").strip()
        if not lugar_limpio or len(lugar_limpio) > 255:
            raise ErrorDominio(
                "El lugar de retiro debe tener entre 1 y 255 caracteres.",
                codigo="LUGAR_RETIRO_FEDEX_INVALIDO",
                http_status=400,
            )

        fecha_norm = cls._validar_horario_retiro_fedex(fecha_retiro, ahora=ahora)
        cliente = cls._resolver_fedex_client(cliente_fedex)
        respuesta = cls._llamar_fedex_con_reintentos(
            cliente,
            sample_set_id=lote.id,
            lugar=lugar_limpio,
            fecha_retiro=fecha_norm,
        )

        retiro_data = respuesta.get("retiro") if isinstance(respuesta.get("retiro"), dict) else {}
        pedido_id = retiro_data.get("id") or respuesta.get("pedido_id")
        if not pedido_id:
            raise ErrorDominio(
                "La API de FedEx no devolvio el identificador del pedido de retiro.",
                codigo="FEDEX_RESPUESTA_INCOMPLETA",
                http_status=502,
                reintentable=True,
            )
        url_seguimiento = retiro_data.get("url_seguimiento") or respuesta.get("url_seguimiento")

        try:
            anteriores = {
                "retiro_fedex_pedido_id": lote.retiro_fedex_pedido_id,
                "retiro_fedex_fecha": (
                    lote.retiro_fedex_fecha.isoformat() if lote.retiro_fedex_fecha else None
                ),
                "retiro_fedex_lugar": lote.retiro_fedex_lugar,
                "retiro_fedex_url": lote.retiro_fedex_url,
            }
            lote.retiro_fedex_pedido_id = str(pedido_id)
            lote.retiro_fedex_fecha = fecha_norm
            lote.retiro_fedex_lugar = lugar_limpio
            lote.retiro_fedex_url = str(url_seguimiento) if url_seguimiento else None
            db.session.flush()

            auditoria_service.registrar_modificacion(
                entidad_tipo=EntidadAuditable.SAMPLE_SET,
                entidad_id=lote.id,
                accion=TipoAccionAuditoria.MODIFICACION,
                usuario_id=usuario_id,
                origen="usuario",
                motivo="Programacion de retiro internacional con FedEx",
                cambios={
                    "retiro_fedex_pedido_id": {
                        "anterior": anteriores["retiro_fedex_pedido_id"],
                        "nuevo": lote.retiro_fedex_pedido_id,
                    },
                    "retiro_fedex_fecha": {
                        "anterior": anteriores["retiro_fedex_fecha"],
                        "nuevo": fecha_norm.isoformat(),
                    },
                    "retiro_fedex_lugar": {
                        "anterior": anteriores["retiro_fedex_lugar"],
                        "nuevo": lote.retiro_fedex_lugar,
                    },
                    "retiro_fedex_url": {
                        "anterior": anteriores["retiro_fedex_url"],
                        "nuevo": lote.retiro_fedex_url,
                    },
                },
            )
            SampleSetRepo.guardar_cambios()
        except SQLAlchemyError as exc:
            SampleSetRepo.deshacer_cambios()
            raise ErrorBaseDatos(
                f"No se pudo guardar el retiro de FedEx para el sample-set #{lote.id}: {exc!s}"
            ) from exc

        logger.info(
            '[fedex_client] retiro_programado sample_set_id=%s pedido_id="%s" fecha="%s"',
            lote.id,
            lote.retiro_fedex_pedido_id,
            fecha_norm.isoformat(),
        )
        return SampleSetService.serializar_detalle_sample_set(lote)

    @classmethod
    def _consultar_retiro_fedex(
        cls,
        cliente: Any,
        *,
        sample_set_id: int,
        pedido_id: str,
    ) -> dict[str, Any]:
        ultimo_error: Exception | None = None
        for intento in range(len(_BACKOFFS_FEDEX) + 1):
            try:
                respuesta = cliente.consultar_retiro(pedido_id)
                if not isinstance(respuesta, dict):
                    raise ClienteServicioError("Respuesta inesperada al consultar FedEx.")
                return respuesta
            except ClienteValidacionError as exc:
                if exc.codigo_http == 404:
                    raise ErrorNoEncontrado(
                        f"El retiro FedEx '{pedido_id}' no existe en el servicio externo.",
                        codigo="FEDEX_RETIRO_NO_ENCONTRADO",
                    ) from exc
                raise ErrorDominio(
                    f"Error al consultar el retiro FedEx del sample-set #{sample_set_id}: {exc!s}",
                    codigo="DATOS_CONSULTA_FEDEX_INVALIDOS",
                    http_status=400,
                ) from exc
            except (ClienteConexionError, ClienteServicioError) as exc:
                ultimo_error = exc
                if intento < len(_BACKOFFS_FEDEX):
                    time_mod.sleep(_BACKOFFS_FEDEX[intento])
            except ClienteError as exc:
                raise ErrorDominio(
                    f"No se pudo consultar el estado en FedEx: {exc!s}",
                    codigo="FEDEX_ERROR",
                    http_status=502,
                ) from exc

        raise ErrorDominio(
            f"La API de FedEx no se encuentra disponible para consultar seguimiento: {ultimo_error!s}",
            codigo="FEDEX_NO_DISPONIBLE",
            http_status=502,
            reintentable=True,
        ) from ultimo_error

    @classmethod
    def sincronizar_estado_fedex(
        cls,
        sample_set_id: int,
        *,
        usuario_id: int | None = None,
        origen: str = "usuario",
        cliente_fedex: Any | None = None,
    ) -> dict[str, Any]:
        """Consulta el seguimiento en FedEx y pasa a EN_VIAJE_COREA si figura RETIRADO."""
        lote = SampleSetRepo.obtener_por_id(sample_set_id, bloquear=True)
        if lote is None:
            raise ErrorNoEncontrado(
                f"El sample-set #{sample_set_id} no existe.",
                codigo="SAMPLE_SET_NO_ENCONTRADO",
            )

        if lote.estado == EstadoSampleSet.EN_VIAJE_COREA:
            return {
                "sample_set": SampleSetService.serializar_detalle_sample_set(lote),
                "retiro_fedex_estado": "RETIRADO",
                "transicion_realizada": False,
                "estudios_actualizados_ids": [],
            }

        if lote.estado != EstadoSampleSet.CERRADO or not lote.retiro_fedex_pedido_id:
            raise ErrorConflicto(
                f"El sample-set #{sample_set_id} aun no tiene un retiro programado con FedEx.",
                codigo="RETIRO_FEDEX_NO_PROGRAMADO",
            )

        cliente = cls._resolver_fedex_client(cliente_fedex)
        respuesta = cls._consultar_retiro_fedex(
            cliente,
            sample_set_id=lote.id,
            pedido_id=lote.retiro_fedex_pedido_id,
        )
        estado_fedex = str(respuesta.get("estado") or "").strip().upper() or "PROGRAMADO"

        if estado_fedex != "RETIRADO":
            return {
                "sample_set": SampleSetService.serializar_detalle_sample_set(lote),
                "retiro_fedex_estado": estado_fedex,
                "transicion_realizada": False,
                "estudios_actualizados_ids": [],
                "mensaje": (
                    f"El retiro #{lote.retiro_fedex_pedido_id} aun figura como {estado_fedex} en FedEx."
                ),
            }

        estudios_actualizados_ids: list[int] = []
        try:
            estado_anterior_lote = lote.estado
            lote.estado = EstadoSampleSet.EN_VIAJE_COREA
            db.session.flush()

            auditoria_service.registrar_modificacion(
                entidad_tipo=EntidadAuditable.SAMPLE_SET,
                entidad_id=lote.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                usuario_id=usuario_id,
                origen=origen,
                motivo=f"Confirmacion de retiro por FedEx (pedido {lote.retiro_fedex_pedido_id})",
                cambios={
                    "estado": {
                        "anterior": estado_anterior_lote.value,
                        "nuevo": EstadoSampleSet.EN_VIAJE_COREA.value,
                    },
                    "retiro_fedex_pedido_id": {
                        "anterior": lote.retiro_fedex_pedido_id,
                        "nuevo": lote.retiro_fedex_pedido_id,
                    },
                },
            )

            for muestra in sorted(lote.muestras, key=lambda m: m.id):
                estudio = muestra.estudio
                if estudio is None or estudio.estado != EstadoEstudio.EN_ESPERA_RETIRO:
                    continue
                estado_previo_est = estudio.estado
                estudio.estado = EstadoEstudio.EN_VIAJE_COREA
                db.session.flush()
                auditoria_service.registrar_modificacion(
                    entidad_tipo=EntidadAuditable.ESTUDIO,
                    entidad_id=estudio.id,
                    accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                    usuario_id=usuario_id,
                    origen=origen,
                    motivo=f"SampleSet #{lote.id} retirado por FedEx rumbo a Corea",
                    cambios={
                        "estado": {
                            "anterior": estado_previo_est.value,
                            "nuevo": EstadoEstudio.EN_VIAJE_COREA.value,
                        }
                    },
                )
                estudios_actualizados_ids.append(estudio.id)

            mensaje_aviso = (
                f"SampleSet #{lote.id} fue retirado por FedEx "
                f"(pedido {lote.retiro_fedex_pedido_id}) y pasó a En viaje a Corea."
            )
            for admin_uid in SampleSetRepo.listar_usuarios_administrativos_ids():
                SampleSetRepo.crear_aviso(usuario_id=admin_uid, mensaje=mensaje_aviso)

            SampleSetRepo.guardar_cambios()
        except SQLAlchemyError as exc:
            SampleSetRepo.deshacer_cambios()
            raise ErrorBaseDatos(
                f"No se pudo actualizar el estado del sample-set #{lote.id} a En viaje a Corea: {exc!s}"
            ) from exc

        logger.info(
            '[fedex_client] sample_set_en_viaje_a_corea sample_set_id=%s pedido_id="%s" estudios=%s',
            lote.id,
            lote.retiro_fedex_pedido_id,
            estudios_actualizados_ids,
        )
        return {
            "sample_set": SampleSetService.serializar_detalle_sample_set(lote),
            "retiro_fedex_estado": "RETIRADO",
            "transicion_realizada": True,
            "estudios_actualizados_ids": estudios_actualizados_ids,
        }
