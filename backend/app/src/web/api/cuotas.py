"""Blueprint de cuotas de estudios particulares (Escenario 38)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, g, jsonify, make_response
from src.core.models import Rol
from src.core.services.economia_service import EconomiaService
from src.web.decorators.auth import requiere_sesion

cuotas_bp = Blueprint("cuotas", __name__, url_prefix="/api/v1")


@cuotas_bp.get("/estudios/<int:estudio_id>/cuotas")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_NOT_OWNER")
def listar_cuotas_estudio(estudio_id: int) -> Any:
    """Consulta las cuotas del pago vigente de un estudio para el Paciente titular."""
    resultado = EconomiaService.listar_cuotas_estudio(
        estudio_id=estudio_id,
        usuario_actual_id=g.usuario_actual.id,
    )
    resp = make_response(jsonify({"ok": True, "data": resultado}), 200)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@cuotas_bp.post("/cuotas/<int:cuota_id>/pagar")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_NOT_OWNER")
def pagar_cuota(cuota_id: int) -> tuple[Any, int]:
    """Genera una preferencia en MercadoPago para abonar una cuota >= 2."""
    resultado = EconomiaService.pagar_cuota(
        cuota_id=cuota_id,
        usuario_actual_id=g.usuario_actual.id,
    )
    return jsonify({"ok": True, "data": resultado}), 200
