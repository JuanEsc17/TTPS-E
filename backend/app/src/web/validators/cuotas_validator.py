"""Validación de query params de la consulta de cuotas del Administrativo (Escenario 39)."""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from src.core.models.enums import EstadoCuota
from src.core.services.excepciones import ErrorDominio

CODIGO_INVALIDO = "FILTROS_INVALIDOS"
LIMITE_MAXIMO = 100
LIMITE_POR_DEFECTO = 20
PATRON_DNI = re.compile(r"[0-9]{7,10}")          # mismo formato que el alta de pacientes
PATRON_ENTERO = re.compile(r"[0-9]{1,9}")
PATRON_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _error(mensaje: str) -> ErrorDominio:
    return ErrorDominio(mensaje, codigo=CODIGO_INVALIDO, http_status=400)


def _texto(args: Any, campo: str) -> str | None:
    valor = args.get(campo)
    if valor is None:
        return None
    limpio = str(valor).strip()
    return limpio or None


def _entero_positivo(args: Any, campo: str) -> int | None:
    texto = _texto(args, campo)
    if texto is None:
        return None
    if not PATRON_ENTERO.fullmatch(texto) or int(texto) == 0:
        raise _error(f"El parámetro '{campo}' debe ser un entero positivo.")
    return int(texto)


def _fecha(args: Any, campo: str) -> date | None:
    texto = _texto(args, campo)
    if texto is None:
        return None
    try:
        if not PATRON_FECHA.fullmatch(texto):
            raise ValueError(texto)
        return date.fromisoformat(texto)
    except ValueError as exc:
        raise _error(f"El parámetro '{campo}' debe tener formato YYYY-MM-DD.") from exc


def _estado(args: Any) -> EstadoCuota | None:
    texto = _texto(args, "estado")
    if texto is None:
        return None
    try:
        return EstadoCuota(texto.lower())
    except ValueError as exc:
        permitidos = ", ".join(e.value for e in EstadoCuota)
        raise _error(f"El parámetro 'estado' es inválido. Valores permitidos: {permitidos}.") from exc


def validar_filtros_cuotas(args: Any) -> dict[str, Any]:
    """Devuelve solo los filtros conocidos y validados; cualquier otro parámetro se ignora."""
    dni = _texto(args, "dni")
    if dni is not None and not PATRON_DNI.fullmatch(dni):
        raise _error("El DNI debe tener entre 7 y 10 dígitos numéricos.")

    fecha_desde = _fecha(args, "fecha_desde")
    fecha_hasta = _fecha(args, "fecha_hasta")
    if fecha_desde and fecha_hasta and fecha_desde > fecha_hasta:
        raise _error("La fecha 'fecha_desde' no puede ser posterior a 'fecha_hasta'.")

    limite = _entero_positivo(args, "limite") or LIMITE_POR_DEFECTO
    if limite > LIMITE_MAXIMO:
        raise _error(f"El parámetro 'limite' no puede superar {LIMITE_MAXIMO}.")

    return {
        "estado": _estado(args),
        "paciente_id": _entero_positivo(args, "paciente_id"),
        "estudio_id": _entero_positivo(args, "estudio_id"),
        "dni": dni,
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
        "pagina": _entero_positivo(args, "pagina") or 1,
        "limite": limite,
    }