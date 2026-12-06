"""Blueprint de autorizaciones por obra social (Escenario 04)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, g, jsonify, request
from src.core.models import Rol
from src.core.services.autorizacion_service import AutorizacionService
from src.web.decorators.auth import requiere_sesion
from src.web.validators.autorizaciones_validator import (
    validar_buscar_obras_sociales,
    validar_registrar_autorizacion,
    validar_seleccionar_obra_social,
)
from src.web.validators.presupuestos_validator import (
    validar_filtros_pendientes_presupuesto,
)

autorizaciones_bp = Blueprint("autorizaciones", __name__, url_prefix="/api/v1")


@autorizaciones_bp.get("/autorizaciones/pendientes")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO], codigo_rol_denegado="FORBIDDEN_ROLE")
def listar_pendientes_autorizacion() -> tuple[Any, int]:
    """Bandeja del Administrativo: estudios en Pendiente de autorizacion."""
    filtros = validar_filtros_pendientes_presupuesto(request.args)
    resultado = AutorizacionService.listar_pendientes_autorizacion(dni=filtros["dni"])
    return jsonify({"ok": True, "data": resultado}), 200


@autorizaciones_bp.post("/estudios/<int:estudio_id>/autorizaciones")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO], codigo_rol_denegado="FORBIDDEN_ROLE")
def registrar_autorizacion(estudio_id: int) -> tuple[Any, int]:
    """El Administrativo registra si la obra social autorizo o rechazo el estudio."""
    datos = validar_registrar_autorizacion(request.get_json(silent=True))
    resultado = AutorizacionService.registrar_autorizacion(
        estudio_id=estudio_id,
        usuario_actual_id=g.usuario_actual.id,
        resultado=datos["resultado"],
        motivo_rechazo=datos["motivo_rechazo"],
        codigo_cupon=datos["codigo_cupon"],
        demanda_id=datos["demanda_id"],
        porcentaje_cobertura=datos["porcentaje_cobertura"],
    )

    return jsonify({"ok": True, "data": resultado}), 200


@autorizaciones_bp.post("/estudios/<int:estudio_id>/obra-social")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_ROLE")
def seleccionar_obra_social(estudio_id: int) -> tuple[Any, int]:
    """El Paciente elige tramitar su estudio por obra social (Subflujo A)."""
    datos = validar_seleccionar_obra_social(request.get_json(silent=True))
    resultado = AutorizacionService.seleccionar_obra_social(
        estudio_id=estudio_id,
        usuario_actual_id=g.usuario_actual.id,
        obra_social_rnos=datos["obra_social_rnos"],
    )
    return jsonify({"ok": True, "data": resultado}), 200

@autorizaciones_bp.get("/obras-sociales/buscar")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_ROLE")
def buscar_obras_sociales() -> tuple[Any, int]:
    """El Paciente tipea y se busca en la API de obras sociales (Handoff 4)."""
    datos = validar_buscar_obras_sociales(request.args)
    resultado = AutorizacionService.buscar_obras_sociales(texto=datos["texto"])
    return jsonify({"ok": True, "data": resultado}), 200