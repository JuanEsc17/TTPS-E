"""Blueprint de estudios de exoma, consulta de genes y seguimiento anual VUS (/api/v1)."""
from flask import Blueprint, g, jsonify, make_response, request
from src.core.models import Rol
from src.core.services import estudio_service
from src.web.decorators.auth import requiere_sesion
from src.web.validators.estudios_validator import (
    AltaEstudioSchema,
    ConsultaSeguimientoVusSchema,
)

estudios_bp = Blueprint("estudios", __name__, url_prefix="/api/v1")


@estudios_bp.get("/estudios/seguimiento-vus")
@requiere_sesion(
    roles=(
        Rol.PACIENTE,
        Rol.MEDICO,
        Rol.GERENTE_MEDICO,
        Rol.ADMINISTRATIVO,
        Rol.ADMIN_GENERAL,
    )
)
def consultar_seguimiento_vus():
    filtros = ConsultaSeguimientoVusSchema().load(request.args.to_dict())
    resultado = estudio_service.consultar_seguimiento_vus(
        usuario=g.usuario_actual,
        desde=filtros["desde"],
        hasta=filtros["hasta"],
        estado_plazo=filtros["estado_plazo"],
    )
    resp = make_response(jsonify({"ok": True, "data": resultado}), 200)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@estudios_bp.get("/estudios")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO))
def listar_estudios():
    estudios = estudio_service.listar_estudios_medico(g.usuario_actual.id)
    return jsonify({"ok": True, "data": estudios}), 200


@estudios_bp.post("/estudios")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO))
def dar_de_alta_estudio():
    payload = request.get_json(silent=True) or {}
    datos = AltaEstudioSchema().load(payload)
    resultado = estudio_service.dar_de_alta_estudio(
        usuario_actual_id=g.usuario_actual.id,
        datos=datos,
    )
    return jsonify({"ok": True, "data": resultado}), 201


@estudios_bp.get("/patologias/<int:patologia_id>/genes")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO))
def obtener_genes_patologia(patologia_id: int):
    incluir_sec = request.args.get("incluir_secundarios", "false").lower() == "true"
    resultado = estudio_service.obtener_genes_para_estudio(
        patologia_id=patologia_id,
        incluir_secundarios=incluir_sec,
    )
    return jsonify({"ok": True, "data": resultado}), 200


@estudios_bp.get("/bioinformatica/genes")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO))
def buscar_genes():
    q = request.args.get("q", "")
    resultado = estudio_service.buscar_genes_manuales(q=q)
    return jsonify({"ok": True, "data": resultado}), 200


@estudios_bp.get("/obras-sociales")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO, Rol.PACIENTE))
def listar_obras_sociales():
    resultado = estudio_service.listar_obras_sociales()
    return jsonify({"ok": True, "data": resultado}), 200

@estudios_bp.get("/estudios/<int:estudio_id>/familiares-vinculados")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO))
def listar_estudios_familiares_vinculados(estudio_id: int):
    vinculos = estudio_service.listar_estudios_familiares_vinculados(
        usuario_actual_id=g.usuario_actual.id,
        estudio_id=estudio_id,
    )
    return jsonify({"ok": True, "data": vinculos}), 200


@estudios_bp.get("/estudios/<int:estudio_id>/familiares-vinculados/<int:estudio_relacionado_id>")
@requiere_sesion(roles=(Rol.MEDICO, Rol.GERENTE_MEDICO))
def consultar_estudio_familiar_vinculado(estudio_id: int, estudio_relacionado_id: int):
    detalle = estudio_service.consultar_estudio_familiar_vinculado(
        usuario_actual_id=g.usuario_actual.id,
        estudio_id=estudio_id,
        estudio_relacionado_id=estudio_relacionado_id,
    )
    return jsonify({"ok": True, "data": detalle}), 200