"""Validacion de los parametros de presupuestos (Escenario 3).
La emision no lleva body: la obra social la elige el Paciente (Esc 04, subflujo A)."""
from __future__ import annotations

from typing import Any

from src.core.services.excepciones import ErrorDatosInvalidos


def validar_filtros_pendientes_presupuesto(args: Any) -> dict[str, Any]:
    """Filtro opcional por DNI: solo digitos."""
    dni = str(args.get("dni") or "").strip()
    if dni and not dni.isdigit():
        raise ErrorDatosInvalidos(
            "El parametro 'dni' debe contener solo numeros.", codigo="DNI_INVALIDO"
        )
    return {"dni": dni or None}