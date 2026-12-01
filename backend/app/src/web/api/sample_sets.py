"""Blueprint de endpoints para consulta de SampleSets (Escenario 12)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, Response, g, jsonify, request
from src.core.models import Rol
from src.core.services.exportacion_corea_service import ExportacionCoreaService
from src.core.services.sample_set_service import SampleSetService
from src.web.decorators.auth import requiere_sesion
from src.web.validators.sample_sets_validator import (
    validar_filtro_estado_sample_set,
    validar_programar_retiro_fedex,
)

sample_sets_bp = Blueprint("sample_sets", __name__, url_prefix="/api/sample-sets")


@sample_sets_bp.get("")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO])
def listar_sample_sets() -> tuple[Any, int]:
    """Lista los SampleSets del laboratorio central filtrables por estado."""
    estado = validar_filtro_estado_sample_set(request.args)
    lotes = SampleSetService.listar_sample_sets(estado=estado)
    return jsonify({"ok": True, "sample_sets": lotes}), 200


@sample_sets_bp.get("/<int:sample_set_id>")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO])
def obtener_sample_set(sample_set_id: int) -> tuple[Any, int]:
    """Devuelve el detalle de un SampleSet con sus muestras y estudios."""
    lote = SampleSetService.obtener_sample_set(sample_set_id)
    return jsonify({"ok": True, "sample_set": lote}), 200


@sample_sets_bp.get("/<int:sample_set_id>/csv")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO])
def descargar_csv_sample_set(sample_set_id: int) -> Any:
    """Descarga el archivo CSV de pacientes/muestras de un SampleSet cerrado."""
    csv_bytes, nombre_archivo = SampleSetService.descargar_csv_sample_set(sample_set_id)
    return Response(
        csv_bytes,
        status=200,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{nombre_archivo}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@sample_sets_bp.post("/<int:sample_set_id>/retiro-fedex")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO])
def programar_retiro_fedex(sample_set_id: int) -> tuple[Any, int]:
    """Programa el retiro internacional con FedEx para un SampleSet cerrado (Escenario 13)."""
    fecha_retiro, lugar_retiro = validar_programar_retiro_fedex(
        request.get_json(silent=True)
    )
    lote = ExportacionCoreaService.programar_retiro_fedex(
        sample_set_id,
        fecha_retiro=fecha_retiro,
        lugar_retiro=lugar_retiro,
        usuario_id=g.usuario_actual.id,
    )
    return jsonify({"ok": True, "sample_set": lote}), 200


@sample_sets_bp.post("/<int:sample_set_id>/sincronizar-fedex")
@requiere_sesion(roles=[Rol.ADMINISTRATIVO])
def sincronizar_retiro_fedex(sample_set_id: int) -> tuple[Any, int]:
    """Consulta el estado del retiro en FedEx y transiciona a En viaje a Corea si fue RETIRADO."""
    resultado = ExportacionCoreaService.sincronizar_estado_fedex(
        sample_set_id,
        usuario_id=g.usuario_actual.id,
        origen="usuario",
    )
    return jsonify({"ok": True, **resultado}), 200

