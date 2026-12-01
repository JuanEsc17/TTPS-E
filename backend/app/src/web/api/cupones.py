"""Blueprint de cupones de descuento (/api/v1/cupones)."""
from flask import Blueprint, g, jsonify, request
from src.core.models import Rol
from src.core.services import cupon_service
from src.web.decorators.auth import requiere_sesion

cupones_bp = Blueprint("cupones", __name__, url_prefix="/api/v1")


@cupones_bp.post("/cupones")
@requiere_sesion(roles=(Rol.GERENTE_MEDICO,))
def crear_cupones():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    cupones = cupon_service.crear_cupones(
        gerente_usuario_id=g.usuario_actual.id,
        descuento_porcentaje=payload.get("descuento_porcentaje"),
        cantidad=payload.get("cantidad"),
    )
    return jsonify({"ok": True, "data": cupones}), 201