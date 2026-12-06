"""Escenario 39: consulta administrativa de las cuotas de los pacientes (solo lectura).

Separado de economia_service (flujo de pago) porque no altera estados y tiene sus propias
reglas de minimización de datos. Spec: docs/specs/escenario-39-consultar-cuotas-de-pacientes.md (v1.1)
"""
from __future__ import annotations

import logging
import time
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from src.core.models.economia import Cuota
from src.core.models.enums import EstadoCuota
from src.core.repos.economia_repo import EconomiaRepo
from src.core.services.economia_service import _serializar_cuota, _usd
from src.core.services.excepciones import ErrorNoEncontrado, ErrorServicioNoDisponible

logger = logging.getLogger(__name__)

ESPERA_REINTENTO_SEGUNDOS = 0.5
SIN_CUOTAS = (Decimal(0), 0)


def _serializar_cuota_admin(cuota: Cuota) -> dict[str, Any]:
    """Lista blanca explícita: sin mp_status_detail ni datos clínicos del estudio."""
    pago = cuota.pago
    estudio = pago.presupuesto.estudio
    paciente = estudio.paciente
    return {
        **_serializar_cuota(cuota),
        "pago_id": pago.id,
        "estudio_id": estudio.id,
        "paciente": {
            "id": paciente.id,
            "dni": paciente.dni,
            "nombre": paciente.usuario.nombre,
            "apellido": paciente.usuario.apellido,
        },
        "cantidad_cuotas": pago.cantidad_cuotas,
        "pagada_en": cuota.pagada_en.isoformat() if cuota.pagada_en else None,
        "mp_preference_id": cuota.mp_preference_id,
        "mp_payment_id": cuota.mp_payment_id,
        "pago_anulado": pago.anulado,
    }


def _enmascarar_dni(dni: str | None) -> str | None:
    """Para logs: deja solo los últimos 3 dígitos (p. ej. ***456)."""
    return f"***{dni[-3:]}" if dni else None


def _consultar(
    filtros: dict[str, Any], paciente_id: int | None
) -> tuple[list[Cuota], int, dict[EstadoCuota, tuple[Decimal, int]]]:
    """Lecturas del STEP 2, juntas para poder reintentarlas en bloque si falla la base."""
    if paciente_id is not None and not EconomiaRepo.existe_paciente(paciente_id):
        raise ErrorNoEncontrado(f"El paciente #{paciente_id} no existe.", codigo="PACIENTE_NO_ENCONTRADO")
    cuotas, total = EconomiaRepo.listar_cuotas_administracion(filtros)
    por_estado = EconomiaRepo.resumen_cuotas_administracion(filtros)
    return cuotas, total, por_estado


def listar_cuotas_administracion(
    *, filtros: dict[str, Any], usuario_actual_id: int, paciente_id: int | None = None
) -> dict[str, Any]:
    """Cuotas de todos los pacientes (o de uno) con resumen financiero."""
    if paciente_id is not None:
        filtros = {**filtros, "paciente_id": paciente_id}   # el id de la ruta manda sobre el query param
    logger.info(
        "[cuotas_service] STEP 1 consulta_cuotas_admin usuario_id=%s filtros=%s",
        usuario_actual_id,
        {**filtros, "dni": _enmascarar_dni(filtros.get("dni"))},
    )

    try:
        cuotas, total, por_estado = _consultar(filtros, paciente_id)
    except SQLAlchemyError:
        EconomiaRepo.deshacer_cambios()
        logger.warning("[cuotas_service] STEP 2 fallo de base, reintento en %ss", ESPERA_REINTENTO_SEGUNDOS)
        time.sleep(ESPERA_REINTENTO_SEGUNDOS)
        try:
            cuotas, total, por_estado = _consultar(filtros, paciente_id)
        except SQLAlchemyError as exc:
            EconomiaRepo.deshacer_cambios()
            logger.error("[cuotas_service] ABORT_CLEANUP consulta_cuotas_admin: %s", type(exc).__name__)
            raise ErrorServicioNoDisponible(
                "No se pudieron consultar las cuotas. Intente nuevamente.",
                codigo="BASE_DATOS_NO_DISPONIBLE",
            ) from exc

    vencidas = por_estado.get(EstadoCuota.VENCIDA, SIN_CUOTAS)[1]
    logger.info("[cuotas_service] STEP 2 consulta_cuotas_ok total=%s vencidas=%s", total, vencidas)
    return {
        "items": [_serializar_cuota_admin(c) for c in cuotas],
        "resumen": {
            "total_pagado_usd": _usd(por_estado.get(EstadoCuota.PAGADA, SIN_CUOTAS)[0]),
            "total_pendiente_usd": _usd(por_estado.get(EstadoCuota.PENDIENTE, SIN_CUOTAS)[0]),
            "total_vencido_usd": _usd(por_estado.get(EstadoCuota.VENCIDA, SIN_CUOTAS)[0]),
            "cantidad_cuotas_vencidas": vencidas,
        },
        "paginacion": {"pagina": filtros["pagina"], "limite": filtros["limite"], "total": total},
    }