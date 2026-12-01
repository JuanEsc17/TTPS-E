"""Blueprint de pagos particulares (Escenario 06)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, g, jsonify, request
from src.core.models import Rol
from src.core.services.economia_service import EconomiaService
from src.web.decorators.auth import requiere_sesion
from src.web.validators.pagos_validator import validar_iniciar_pago

pagos_bp = Blueprint("pagos", __name__, url_prefix="/api/v1")


@pagos_bp.post("/estudios/<int:estudio_id>/pagos")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_NOT_OWNER")
def iniciar_pago(estudio_id: int) -> tuple[Any, int]:
    """El Paciente inicia el pago de su estudio en 1 o N cuotas, con cupon opcional."""
    datos = validar_iniciar_pago(request.get_json(silent=True))
    resultado = EconomiaService.iniciar_pago(
        estudio_id=estudio_id,
        usuario_actual_id=g.usuario_actual.id,
        cantidad_cuotas=datos["cantidad_cuotas"],
        codigo_cupon=datos["codigo_cupon"],
    )
    return jsonify({"ok": True, "data": resultado}), 201