"""Blueprint de cupones de descuento (/api/v1/cupones)."""
from flask import Blueprint, g, jsonify, request
from src.core.models import Rol
from src.core.services import cupon_service
from src.web.decorators.auth import requiere_sesion
from src.web.validators.cupones_validator import validar_id_positivo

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

@cupones_bp.post("/cupones/<int:cupon_id>/asignar-medico")
@requiere_sesion(roles=(Rol.GERENTE_MEDICO,), codigo_rol_denegado="FORBIDDEN_ROLE")
def asignar_cupon_a_medico(cupon_id: int):
    medico_id = validar_id_positivo(request.get_json(silent=True), "medico_id", "MEDICO_ID_INVALIDO")
    cupon = cupon_service.asignar_cupon_a_medico(
        gerente_usuario_id=g.usuario_actual.id, cupon_id=cupon_id, medico_id=medico_id)
    return jsonify({"ok": True, "data": cupon}), 200


@cupones_bp.post("/cupones/<int:cupon_id>/asignar-paciente")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO), codigo_rol_denegado="FORBIDDEN_ROLE")
def asignar_cupon_a_paciente(cupon_id: int):
    paciente_id = validar_id_positivo(request.get_json(silent=True), "paciente_id", "PACIENTE_ID_INVALIDO")
    cupon = cupon_service.asignar_cupon_a_paciente(
        medico_usuario_id=g.usuario_actual.id, cupon_id=cupon_id, paciente_id=paciente_id)
    return jsonify({"ok": True, "data": cupon}), 200


@cupones_bp.get("/cupones")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO), codigo_rol_denegado="FORBIDDEN_ROLE")
def listar_cupones():
    cupones = cupon_service.listar_cupones(usuario_id=g.usuario_actual.id, rol=g.usuario_actual.rol)
    return jsonify({"ok": True, "data": cupones}), 200

@cupones_bp.get("/cupones/medicos")
@requiere_sesion(roles=(Rol.GERENTE_MEDICO,), codigo_rol_denegado="FORBIDDEN_ROLE")
def listar_medicos_asignables():
    medicos = cupon_service.listar_medicos_asignables(gerente_usuario_id=g.usuario_actual.id)
    return jsonify({"ok": True, "data": medicos}), 200