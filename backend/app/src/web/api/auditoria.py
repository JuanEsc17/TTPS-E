"""Blueprint de solo lectura para consulta del registro de modificaciones (Escenario 42)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, g, jsonify, make_response, request
from src.core.models import EntidadAuditable, Rol
from src.core.services import auditoria_service
from src.web.decorators.auth import requiere_sesion
from src.web.validators.auditoria_validator import validar_filtros_modificaciones

auditoria_bp = Blueprint("auditoria", __name__, url_prefix="/api/v1")

_ROLES_AUDITORIA = (
    Rol.ADMINISTRATIVO,
    Rol.GERENTE_MEDICO,
    Rol.ADMIN_GENERAL,
    Rol.MEDICO,
)


def _respuesta_auditoria(resultado: dict[str, Any]) -> Any:
    resp = make_response(jsonify({"ok": True, "data": resultado}), 200)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _consultar_por_entidad(entidad_tipo: EntidadAuditable, entidad_id: int) -> Any:
    filtros = validar_filtros_modificaciones(request.args, permitir_entidad=False)
    resultado = auditoria_service.listar_modificaciones(
        usuario=g.usuario_actual,
        entidad_tipo=entidad_tipo,
        entidad_id=entidad_id,
        accion=filtros["accion"],
        usuario_id=filtros["usuario_id"],
        origen=filtros["origen"],
        desde=filtros["desde"],
        hasta=filtros["hasta"],
        page=filtros["page"],
        page_size=filtros["page_size"],
        exigir_existencia_entidad=True,
    )
    return _respuesta_auditoria(resultado)


@auditoria_bp.get("/auditoria/modificaciones")
@requiere_sesion(roles=_ROLES_AUDITORIA, codigo_rol_denegado="AUDITORIA_NO_AUTORIZADA")
def listar_modificaciones_generales() -> Any:
    """Consulta global paginada del registro de modificaciones filtrable."""
    filtros = validar_filtros_modificaciones(request.args, permitir_entidad=True)
    resultado = auditoria_service.listar_modificaciones(
        usuario=g.usuario_actual,
        **filtros,
    )
    return _respuesta_auditoria(resultado)


@auditoria_bp.get("/sample-sets/<int:sample_set_id>/modificaciones")
@requiere_sesion(roles=_ROLES_AUDITORIA, codigo_rol_denegado="AUDITORIA_NO_AUTORIZADA")
def listar_modificaciones_sample_set(sample_set_id: int) -> Any:
    """Historial cronologico de modificaciones de un SampleSet especifico."""
    return _consultar_por_entidad(EntidadAuditable.SAMPLE_SET, sample_set_id)


@auditoria_bp.get("/pacientes/<int:paciente_id>/modificaciones")
@requiere_sesion(roles=_ROLES_AUDITORIA, codigo_rol_denegado="AUDITORIA_NO_AUTORIZADA")
def listar_modificaciones_paciente(paciente_id: int) -> Any:
    """Historial cronologico de modificaciones de un Paciente especifico."""
    return _consultar_por_entidad(EntidadAuditable.PACIENTE, paciente_id)


@auditoria_bp.get("/estudios/<int:estudio_id>/modificaciones")
@requiere_sesion(roles=_ROLES_AUDITORIA, codigo_rol_denegado="AUDITORIA_NO_AUTORIZADA")
def listar_modificaciones_estudio(estudio_id: int) -> Any:
    """Historial cronologico de modificaciones de un Estudio especifico."""
    return _consultar_por_entidad(EntidadAuditable.ESTUDIO, estudio_id)
