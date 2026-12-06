"""Validadores de query params para consulta de auditoria (Escenario 42)."""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from src.core.models import EntidadAuditable, TipoAccionAuditoria
from src.core.services.excepciones import ErrorDatosInvalidos

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 50


def _parsear_entero_positivo(valor_raw: Any, campo: str) -> int | None:
    if valor_raw is None or not str(valor_raw).strip():
        return None
    try:
        numero = int(str(valor_raw).strip())
    except (ValueError, TypeError) as exc:
        raise ErrorDatosInvalidos(
            f"El parametro '{campo}' debe ser un entero positivo.",
            codigo="FILTRO_AUDITORIA_INVALIDO",
        ) from exc
    if numero <= 0:
        raise ErrorDatosInvalidos(
            f"El parametro '{campo}' debe ser un entero positivo.",
            codigo="FILTRO_AUDITORIA_INVALIDO",
        )
    return numero


def _parsear_enum(valor_raw: Any, enum_cls: Any, campo: str) -> Any:
    if valor_raw is None or not str(valor_raw).strip():
        return None
    normalizado = str(valor_raw).strip().lower()
    for miembro in enum_cls:
        if miembro.value == normalizado:
            return miembro
    permitidos = ", ".join(m.value for m in enum_cls)
    raise ErrorDatosInvalidos(
        f"El parametro '{campo}' es invalido. Valores permitidos: {permitidos}.",
        codigo="FILTRO_AUDITORIA_INVALIDO",
    )


def _parsear_fecha_limite(valor_raw: Any, campo: str, *, fin_dia: bool) -> datetime | None:
    if valor_raw is None or not str(valor_raw).strip():
        return None
    texto = str(valor_raw).strip()
    if len(texto) == 10 and "T" not in texto and " " not in texto:
        try:
            solo_fecha = date.fromisoformat(texto)
        except ValueError as exc:
            raise ErrorDatosInvalidos(
                f"El parametro '{campo}' debe tener formato YYYY-MM-DD o ISO-8601.",
                codigo="FILTRO_AUDITORIA_INVALIDO",
            ) from exc
        return datetime.combine(solo_fecha, time.max if fin_dia else time.min)

    texto_iso = texto[:-1] + "+00:00" if texto.endswith("Z") else texto
    try:
        dt = datetime.fromisoformat(texto_iso)
    except ValueError as exc:
        raise ErrorDatosInvalidos(
            f"El parametro '{campo}' debe tener formato YYYY-MM-DD o ISO-8601.",
            codigo="FILTRO_AUDITORIA_INVALIDO",
        ) from exc
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def validar_filtros_modificaciones(
    args: Any,
    *,
    permitir_entidad: bool = True,
) -> dict[str, Any]:
    """Valida filtros y paginacion de consulta sobre registro_modificaciones."""
    get = args.get if hasattr(args, "get") else (lambda _k, _d=None: None)

    entidad_tipo = (
        _parsear_enum(get("entidad_tipo"), EntidadAuditable, "entidad_tipo")
        if permitir_entidad
        else None
    )
    entidad_id = (
        _parsear_entero_positivo(get("entidad_id"), "entidad_id")
        if permitir_entidad
        else None
    )
    accion = _parsear_enum(get("accion"), TipoAccionAuditoria, "accion")
    usuario_id = _parsear_entero_positivo(get("usuario_id"), "usuario_id")

    origen_raw = get("origen")
    origen = str(origen_raw).strip() if origen_raw is not None and str(origen_raw).strip() else None

    desde = _parsear_fecha_limite(get("desde"), "desde", fin_dia=False)
    hasta = _parsear_fecha_limite(get("hasta"), "hasta", fin_dia=True)
    if desde is not None and hasta is not None and desde > hasta:
        raise ErrorDatosInvalidos(
            "La fecha 'desde' no puede ser posterior a 'hasta'.",
            codigo="FILTRO_AUDITORIA_INVALIDO",
        )

    page = _parsear_entero_positivo(get("page"), "page") or 1
    page_size = _parsear_entero_positivo(get("page_size"), "page_size") or DEFAULT_PAGE_SIZE
    if page_size > MAX_PAGE_SIZE:
        raise ErrorDatosInvalidos(
            f"El parametro 'page_size' no puede superar {MAX_PAGE_SIZE}.",
            codigo="FILTRO_AUDITORIA_INVALIDO",
        )

    return {
        "entidad_tipo": entidad_tipo,
        "entidad_id": entidad_id,
        "accion": accion,
        "usuario_id": usuario_id,
        "origen": origen,
        "desde": desde,
        "hasta": hasta,
        "page": page,
        "page_size": page_size,
    }
