"""Blueprint de cuotas: pago del Paciente (Escenario 38) y consulta del Administrativo (Escenario 39)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, g, jsonify, make_response, request
from src.core.models import Rol
from src.core.services import cuotas_service
from src.core.services.economia_service import EconomiaService
from src.web.decorators.auth import requiere_sesion
from src.web.validators.cuotas_validator import validar_filtros_cuotas

cuotas_bp = Blueprint("cuotas", __name__, url_prefix="/api/v1")


def _respuesta_privada(data: Any) -> Any:
    """200 con datos financieros y PII: que no quede en la caché del navegador ni de proxies."""
    resp = make_response(jsonify({"ok": True, "data": data}), 200)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp

@cuotas_bp.get("/estudios/<int:estudio_id>/cuotas")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_NOT_OWNER")
def listar_cuotas_estudio(estudio_id: int) -> Any:
    """Consulta las cuotas del pago vigente de un estudio para el Paciente titular."""
    resultado = EconomiaService.listar_cuotas_estudio(
        estudio_id=estudio_id,
        usuario_actual_id=g.usuario_actual.id,
    )
    return _respuesta_privada(resultado)


@cuotas_bp.post("/cuotas/<int:cuota_id>/pagar")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_NOT_OWNER")
def pagar_cuota(cuota_id: int) -> tuple[Any, int]:
    """Genera una preferencia en MercadoPago para abonar una cuota >= 2."""
    resultado = EconomiaService.pagar_cuota(
        cuota_id=cuota_id,
        usuario_actual_id=g.usuario_actual.id,
    )
    return jsonify({"ok": True, "data": resultado}), 200



# ================================================================== Escenario 39
@cuotas_bp.get("/administracion/cuotas")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO], codigo_rol_denegado="FORBIDDEN_ROLE")
def listar_cuotas_administracion() -> Any:
    """El Administrativo consulta y filtra las cuotas de todos los pacientes."""
    filtros = validar_filtros_cuotas(request.args)
    resultado = cuotas_service.listar_cuotas_administracion(
        filtros=filtros,
        usuario_actual_id=g.usuario_actual.id,
    )
    return _respuesta_privada(resultado)


@cuotas_bp.get("/pacientes/<int:paciente_id>/cuotas")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO], codigo_rol_denegado="FORBIDDEN_ROLE")
def listar_cuotas_paciente(paciente_id: int) -> Any:
    """Cuotas de un paciente, solo para el Administrativo (el Paciente usa el Escenario 38)."""
    filtros = validar_filtros_cuotas(request.args)
    resultado = cuotas_service.listar_cuotas_administracion(
        filtros=filtros,
        usuario_actual_id=g.usuario_actual.id,
        paciente_id=paciente_id,
    )
    return _respuesta_privada(resultado)