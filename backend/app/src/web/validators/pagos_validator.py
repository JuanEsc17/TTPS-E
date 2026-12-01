"""Validacion del cuerpo de POST /estudios/{id}/pagos (Escenario 06)."""
from __future__ import annotations

from typing import Any

from src.core.services.excepciones import ErrorDatosInvalidos

LARGO_MAXIMO_CUPON = 80


def validar_iniciar_pago(payload: Any) -> dict[str, Any]:
    """Devuelve solo cantidad_cuotas y codigo_cupon; cualquier otro campo se ignora."""
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ErrorDatosInvalidos("El cuerpo de la solicitud debe ser un objeto JSON valido.")

    cantidad = payload.get("cantidad_cuotas")
    if isinstance(cantidad, bool) or not isinstance(cantidad, int) or cantidad < 1:
        raise ErrorDatosInvalidos(
            "El campo 'cantidad_cuotas' debe ser un entero mayor o igual a 1.",
            codigo="CANTIDAD_CUOTAS_INVALIDA",
        )

    codigo = payload.get("codigo_cupon")
    if codigo is not None:
        if not isinstance(codigo, str) or not codigo.strip() or len(codigo.strip()) > LARGO_MAXIMO_CUPON:
            raise ErrorDatosInvalidos(
                "El cupón ingresado no es válido, no está asignado a este paciente o ha vencido",
                codigo="CUPON_INVALIDO_O_VENCIDO",
            )
        codigo = codigo.strip()

    return {"cantidad_cuotas": cantidad, "codigo_cupon": codigo}