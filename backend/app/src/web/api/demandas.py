"""Blueprint de demandas judiciales para reautorizar un estudio rechazado (Escenario 05)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, Response, g, jsonify, request
from src.core.models import Rol
from src.core.services.autorizacion_service import AutorizacionService
from src.web.decorators.auth import requiere_sesion
from src.web.validators.autorizaciones_validator import validar_archivo_demanda

demandas_bp = Blueprint("demandas", __name__, url_prefix="/api/v1")


@demandas_bp.post("/estudios/<int:estudio_id>/demandas")
@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_ROLE")
def cargar_demanda(estudio_id: int) -> tuple[Any, int]:
    """El Paciente sube el PDF de la decision judicial favorable."""
    contenido = validar_archivo_demanda(request.files, request.content_length)
    resultado = AutorizacionService.cargar_demanda(
        estudio_id=estudio_id,
        usuario_actual_id=g.usuario_actual.id,
        contenido=contenido,
    )
    return jsonify({"ok": True, "data": resultado}), 201


@demandas_bp.get("/estudios/<int:estudio_id>/demandas/<int:demanda_id>/pdf")
@requiere_sesion(roles=[Rol.PACIENTE, Rol.ADMINISTRATIVO], codigo_rol_denegado="FORBIDDEN_ROLE")
def descargar_pdf_demanda(estudio_id: int, demanda_id: int) -> Response:
    """Descarga del PDF de la demanda (Administrativo o Paciente titular)."""
    contenido = AutorizacionService.obtener_pdf_demanda(
        estudio_id=estudio_id, demanda_id=demanda_id, usuario=g.usuario_actual)
    return Response(
        contenido,
        status=200,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="demanda_estudio_{estudio_id}.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
