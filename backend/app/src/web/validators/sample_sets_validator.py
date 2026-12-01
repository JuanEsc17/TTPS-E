"""Validadores de entrada HTTP para consulta y exportacion de SampleSets (Escenarios 12 y 13)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from src.core.models import EstadoSampleSet
from src.core.services.excepciones import ErrorDatosInvalidos, ErrorDominio


def validar_filtro_estado_sample_set(args: Any) -> EstadoSampleSet | None:
    """Valida el parametro opcional ?estado=... en GET /api/sample-sets."""
    estado_raw = args.get("estado") if hasattr(args, "get") else None
    if estado_raw is None or not str(estado_raw).strip():
        return None
    normalizado = str(estado_raw).strip().lower()
    try:
        return EstadoSampleSet(normalizado)
    except ValueError as exc:
        validos = ", ".join(e.value for e in EstadoSampleSet)
        raise ErrorDatosInvalidos(
            f"El filtro 'estado' es invalido. Valores permitidos: {validos}.",
            codigo="ESTADO_SAMPLE_SET_INVALIDO",
        ) from exc


def validar_programar_retiro_fedex(payload: Any) -> tuple[datetime, str]:
    """Valida fecha_retiro (YYYY-MM-DDTHH:mm[:ss]) y lugar_retiro para FedEx."""
    if not isinstance(payload, dict):
        raise ErrorDominio(
            "El cuerpo de la solicitud debe ser un objeto JSON valido.",
            codigo="DATOS_INVALIDOS",
            http_status=400,
        )

    fecha_raw = str(payload.get("fecha_retiro") or payload.get("fecha_programada") or "").strip()
    if not fecha_raw or "T" not in fecha_raw:
        raise ErrorDominio(
            "Debe indicar fecha_retiro valida en formato YYYY-MM-DDTHH:mm:ss.",
            codigo="HORARIO_RETIRO_FEDEX_INVALIDO",
            http_status=400,
        )

    try:
        fecha_retiro = datetime.fromisoformat(fecha_raw)
    except ValueError as exc:
        raise ErrorDominio(
            "El formato de fecha_retiro es invalido (esperado YYYY-MM-DDTHH:mm:ss).",
            codigo="HORARIO_RETIRO_FEDEX_INVALIDO",
            http_status=400,
        ) from exc

    if fecha_retiro.tzinfo is not None:
        raise ErrorDominio(
            "fecha_retiro debe enviarse sin sufijo horario ni zona horaria.",
            codigo="HORARIO_RETIRO_FEDEX_INVALIDO",
            http_status=400,
        )

    lugar = str(payload.get("lugar_retiro") or payload.get("lugar") or "").strip()
    if not lugar or len(lugar) > 255:
        raise ErrorDominio(
            "El lugar_retiro es obligatorio y debe tener hasta 255 caracteres.",
            codigo="LUGAR_RETIRO_FEDEX_INVALIDO",
            http_status=400,
        )

    return fecha_retiro.replace(microsecond=0), lugar
