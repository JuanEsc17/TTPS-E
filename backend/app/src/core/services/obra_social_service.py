"""Integracion con la API de obras sociales (Escenario 04).

Funciones sin acceso a la base: reciben el cliente HTTP, devuelven datos o lanzan errores
de dominio. La transaccion y el estado del Estudio quedan en economia_service.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from src.clients import ClienteError
from src.clients.exceptions import ClienteValidacionError
from src.core.models.enums import ResultadoAutorizacion
from src.core.models.estudios import Estudio
from src.core.services.excepciones import (
    ErrorConflicto,
    ErrorDominio,
    ErrorServicioExterno,
)

logger = logging.getLogger(__name__)

ESTADOS_SIN_RESOLVER = ("pendiente", "demanda_en_curso")
ESTADO_DEMANDA_EN_CURSO = "demanda_en_curso"


def error_api_caida() -> ErrorServicioExterno:
    return ErrorServicioExterno(
        "La API de obras sociales no está disponible. Intente nuevamente.",
        codigo="OBRAS_SOCIALES_API_UNAVAILABLE", reintentable=True,
    )


def a_porcentaje(valor: Any) -> Decimal | None:
    """Convierte el porcentaje que manda la API; None si no viene o es invalido."""
    if valor is None:
        return None
    try:
        return Decimal(str(valor))
    except InvalidOperation:
        return None


def buscar(cliente: Any, texto: str) -> list[dict[str, Any]]:
    """Handoff 4: busca por nombre, sigla o RNOS y devuelve solo lo que necesita el front."""
    try:
        respuesta = cliente.listar_obras_sociales(buscar=texto, por_pagina=20)
    except (ClienteError, OSError) as exc:
        logger.warning("[obra_social_service] API caida buscando obras sociales: %s", exc)
        raise error_api_caida() from exc
    resultado: list[dict[str, Any]] = []
    for item in respuesta.get("datos", []):
        porcentaje = a_porcentaje(item.get("porcentaje_cobertura"))
        if not item.get("rnos_codigo") or porcentaje is None:
            continue
        resultado.append({
            "rnos": item["rnos_codigo"],
            "nombre": item.get("nombre"),
            "sigla": item.get("sigla"),
            "porcentaje_cobertura": f"{porcentaje:.2f}",
        })
    return resultado


def obtener_por_rnos(cliente: Any, rnos: str) -> dict[str, Any] | None:
    """Vuelve a buscar en la API el RNOS elegido y devuelve solo la coincidencia exacta."""
    try:
        respuesta = cliente.listar_obras_sociales(buscar=rnos, por_pagina=20)
    except (ClienteError, OSError) as exc:
        logger.warning("[obra_social_service] API caida buscando rnos=%s: %s", rnos, exc)
        raise error_api_caida() from exc
    for item in respuesta.get("datos", []):
        if str(item.get("rnos_codigo", "")).strip().lower() == rnos.strip().lower():
            return item
    return None


def crear_solicitud(cliente: Any, id_externo: str, estudio: Estudio) -> str | None:
    """POST /solicitudes. Devuelve el id o None si la API falla (no corta la seleccion)."""
    u_pac = estudio.paciente.usuario
    try:
        solicitud = cliente.crear_solicitud(
            obra_social_id=str(id_externo),
            paciente_nombre=f"{u_pac.nombre} {u_pac.apellido}",
            fecha=date.today(),
            referencia_externa=str(estudio.id),
        )
    except (ClienteError, OSError) as exc:
        logger.warning("[obra_social_service] no se pudo crear la solicitud estudio_id=%s: %s",
                       estudio.id, exc)
        return None
    solicitud_id = solicitud.get("id") if isinstance(solicitud, dict) else None
    return str(solicitud_id) if solicitud_id else None


def resolver_solicitud(
    cliente: Any,
    solicitud_id: str,
    resultado: ResultadoAutorizacion,
    motivo_rechazo: str | None,
    porcentaje: Decimal | None = None,
) -> Decimal | None:
    """STEP 1.5 (Esc. 04) / STEP 4 (Esc. 05): informa la decision a la API y devuelve el % confirmado.

    Una solicitud sin resolver esta en 'pendiente' (autorizacion inicial) o en 'demanda_en_curso'
    (reautorizacion por demanda). En una demanda la API exige el porcentaje en el body.
    """
    pedido = resultado.value  # "autorizada" | "rechazada": mismos valores que la API
    try:
        solicitud = cliente.consultar_solicitud(solicitud_id)
        if solicitud.get("estado") in ESTADOS_SIN_RESOLVER:
            urls = solicitud.get("urls_simulacion") or {}
            autorizar = resultado == ResultadoAutorizacion.AUTORIZADA
            url = urls.get("autorizar" if autorizar else "rechazar")
            if not url:
                raise error_api_caida()
            if autorizar and porcentaje is not None:
                cliente.simular_autorizacion(url, porcentaje=float(porcentaje))
            elif autorizar:
                cliente.simular_autorizacion(url)
            else:
                cliente.simular_rechazo(url, motivo_rechazo or "")
            solicitud = cliente.consultar_solicitud(solicitud_id)
    except ClienteValidacionError as exc:
        raise ErrorConflicto("La obra social no aceptó la resolución para esta solicitud.",
                             codigo="RESULTADO_DISTINTO_EN_OBRA_SOCIAL") from exc
    except (ClienteError, OSError) as exc:
        logger.warning("[obra_social_service] API caida resolviendo solicitud=%s: %s", solicitud_id, exc)
        raise error_api_caida() from exc

    estado_api = solicitud.get("estado")
    if estado_api != pedido:
        raise ErrorConflicto(
            f"La obra social tiene la solicitud en estado '{estado_api}', no '{pedido}'.",
            codigo="RESULTADO_DISTINTO_EN_OBRA_SOCIAL",
        )
    return a_porcentaje(solicitud.get("porcentaje_cobertura"))

def presentar_demanda(cliente: Any, solicitud_id: str, contenido: bytes) -> None:
    """STEP 2.5 (Esc. 05): presenta el PDF en POST /solicitudes/{id}/demanda.

    D1: si la API responde 409 y la solicitud esta en 'demanda_en_curso', la demanda ya habia
    llegado en un intento anterior que fallo al guardarse localmente: se toma como presentada.
    """
    try:
        cliente.presentar_demanda(solicitud_id, contenido, "demanda.pdf")
        return
    except ClienteValidacionError as exc:
        if exc.codigo_http != 409:
            raise ErrorDominio("La obra social rechazó el archivo de la demanda.",
                               codigo="PDF_DEMANDA_INVALIDO", http_status=400) from exc
        conflicto = exc
    except (ClienteError, OSError) as exc:
        logger.warning("[obra_social_service] API caida presentando demanda solicitud=%s: %s",
                       solicitud_id, exc)
        raise error_api_caida() from exc

    try:
        estado = cliente.consultar_solicitud(solicitud_id).get("estado")
    except (ClienteError, OSError) as exc:
        raise error_api_caida() from exc
    if estado != ESTADO_DEMANDA_EN_CURSO:
        raise ErrorConflicto(
            f"La obra social tiene la solicitud en estado '{estado}'; no se puede presentar la demanda.",
            codigo="RESULTADO_DISTINTO_EN_OBRA_SOCIAL",
        ) from conflicto
    logger.warning("[obra_social_service] STEP 2.5 conciliacion: demanda ya presente en API solicitud=%s",
                   solicitud_id)

