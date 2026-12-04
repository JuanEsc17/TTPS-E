"""Validacion de payloads de cupones (Escenario 30)."""
from __future__ import annotations

from typing import Any

from src.core.services.excepciones import ErrorDatosInvalidos


def validar_id_positivo(payload: Any, campo: str, codigo_error: str) -> int:
    valor = payload.get(campo) if isinstance(payload, dict) else None
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ErrorDatosInvalidos(f"El campo '{campo}' debe ser un entero positivo.", codigo=codigo_error)
    return valor

