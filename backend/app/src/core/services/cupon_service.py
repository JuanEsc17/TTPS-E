"""Servicio de cupones de descuento (Escenario 29: Crear un cupon)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from src.clients.cupones_client import CuponesClient
from src.clients.exceptions import (
    ClienteAutenticacionError,
    ClienteConexionError,
    ClienteServicioError,
    ClienteValidacionError,
)
from src.core.models import Cupon
from src.core.repos import cupon_repo
from src.core.services.excepciones import (
    ErrorBaseDatos,
    ErrorConflicto,
    ErrorDatosInvalidos,
    ErrorDominio,
)

logger = logging.getLogger(__name__)

CANTIDAD_MAXIMA_POR_LOTE = 20
DIAS_VIGENCIA_CUPON = 30  # la API de cupones vence los cupones a los 30 dias


def _validar_descuento(valor: Any) -> Decimal:
    """ Valida que el valor del descuento sea un Decimal entre 0 y 100 con maximo 2 decimales.
    Args:
        valor (Any): Valor a validar."""
    error = ErrorDatosInvalidos(
        "El porcentaje de descuento debe ser mayor a 0 y menor o igual a 100 (maximo 2 decimales).",
        codigo="DESCUENTO_INVALIDO",
    )
    if valor is None or isinstance(valor, bool):
        raise error
    try:
        descuento = Decimal(str(valor))
    except InvalidOperation as exc:
        raise error from exc
    if not descuento.is_finite() or descuento <= 0 or descuento > 100:
        raise error
    if descuento.as_tuple().exponent < -2:
        raise error
    return descuento.quantize(Decimal("0.01"))

def _validar_cantidad(valor: Any) -> int:
    """ Valida que la cantidad de cupones sea un entero entre 1 y CANTIDAD_MAXIMA_POR_LOTE."""
    if valor is None:
        return 1
    if isinstance(valor, bool) or not isinstance(valor, int) or not (1 <= valor <= CANTIDAD_MAXIMA_POR_LOTE):
        raise ErrorDatosInvalidos(
            f"La cantidad de cupones debe ser un entero entre 1 y {CANTIDAD_MAXIMA_POR_LOTE}.",
            codigo="CANTIDAD_INVALIDA",
        )
    return valor

def _extraer_codigos(respuesta: Any) -> list[str]:
    """ Extrae los codigos de cupones de la respuesta del cliente de cupones. """
    if not isinstance(respuesta, list) or not respuesta:
        raise _respuesta_invalida()
    codigos = []
    for item in respuesta:
        codigo = str(item.get("codigo_cupon", "")).strip() if isinstance(item, dict) else ""
        if not codigo:
            raise _respuesta_invalida()
        codigos.append(codigo)
    return codigos

def _respuesta_invalida() -> ErrorDominio:
    """ Genera un error de dominio indicando que la respuesta de la API de cupones es inválida. """
    return ErrorDominio(
        "La API de cupones devolvio una respuesta inesperada.",
        codigo="CUPONES_API_RESPUESTA_INVALIDA",
        http_status=502,
    )

def _emitir_en_api(cliente: CuponesClient, gerente_id: str, cantidad: int, descuento: Decimal) -> Any:
    """ Emite la solicitud de cupones a la API de cupones. """
    # gerente_id = matricula del gerente: estable entre entornos (la API admite un solo gerente por grupo)
    try:
        return cliente.generar_cupones_gerencia(
            gerente_id=gerente_id, cantidad=cantidad, porcentaje_descuento=float(descuento)
        )
    except ClienteConexionError as exc:
        # Ante timeout la API pudo haber creado los cupones igual ("consultar el estado primero").
        logger.warning(
            "POSIBLE_ORPHAN_VOUCHER gerente_id=%s cantidad=%s: timeout/conexion con la API de cupones",
            gerente_id, cantidad,
        )
        raise ErrorDominio(
            "No se pudo contactar al servicio de cupones. Intente nuevamente.",
            codigo="CUPONES_API_NO_DISPONIBLE", http_status=503, reintentable=True,
        ) from exc
    except ClienteServicioError as exc:
        raise ErrorDominio(
            "El servicio de cupones no esta disponible en este momento.",
            codigo="CUPONES_API_NO_DISPONIBLE", http_status=502, reintentable=True,
        ) from exc
    except ClienteAutenticacionError as exc:
        logger.error("[cupon_service] clave de API de cupones invalida: %s", exc)
        raise ErrorDominio(
            "Error de configuracion con el servicio de cupones.",
            codigo="CUPONES_API_CONFIGURACION", http_status=502,
        ) from exc
    except ClienteValidacionError as exc:
        if exc.codigo_http == 403:
            raise ErrorConflicto(
                "El grupo ya tiene otro gerente medico emisor de cupones.",
                codigo="GRUPO_CON_OTRO_GERENTE",
            ) from exc
        raise ErrorDominio(
            "El servicio de cupones rechazo la solicitud.",
            codigo="CUPONES_API_RECHAZO", http_status=502,
        ) from exc

def _serializar(cupon: Cupon) -> dict[str, Any]:
    """ Serializa un objeto Cupon a un diccionario para la respuesta de la API. """
    return {
        "id": cupon.id,
        "codigo": cupon.codigo,
        "qr_url": cupon.qr_url,
        "descuento_porcentaje": float(cupon.descuento_porcentaje),
        "gerente_id": cupon.gerente_id,
        "medico_id": cupon.medico_id,
        "paciente_id": cupon.paciente_id,
        "usado": bool(cupon.usado),
        "usado_en": cupon.usado_en.isoformat() if cupon.usado_en else None,
        "vigente_hasta": cupon.vigente_hasta.isoformat() if cupon.vigente_hasta else None,
    }

def crear_cupones(
    *,
    gerente_usuario_id: int,
    descuento_porcentaje: Any,
    cantidad: Any = None,
    cupones_client: CuponesClient | None = None,
) -> list[dict[str, Any]]:
    """ Crea cupones de descuento para un gerente medico. 
    Args:
        gerente_usuario_id (int): ID del usuario del gerente medico.
        descuento_porcentaje (Any): Porcentaje de descuento para los cupones.
        cantidad (Any, optional): Cantidad de cupones a crear. Defaults to None (1).
        cupones_client (CuponesClient | None, optional): Cliente de la API de cupones. Defaults to None.
    Returns:
        list[dict[str, Any]]: Lista de diccionarios con la información de los cupones creados.
    """
    # STEP 1: validacion
    descuento = _validar_descuento(descuento_porcentaje)
    cantidad_ok = _validar_cantidad(cantidad)
    gerente = cupon_repo.buscar_medico_por_usuario_id(gerente_usuario_id)
    if gerente is None:
        logger.error("[cupon_service] gerente sin perfil medico usuario_id=%s", gerente_usuario_id)
        raise ErrorConflicto(
            "El gerente medico no tiene perfil medico asociado.",
            codigo="PERFIL_GERENTE_INCOMPLETO",
        )
    logger.info(
        "[cupon_service] step=1_validacion usuario_id=%s descuento=%s cantidad=%s",
        gerente_usuario_id, descuento, cantidad_ok,
    )

    # STEP 2: emision en la API de cupones (sin reintentos: la API lo desaconseja)
    respuesta = _emitir_en_api(cupones_client or CuponesClient(), gerente.matricula, cantidad_ok, descuento)
    codigos = _extraer_codigos(respuesta)

    # STEP 3: persistencia local
    try:
        cupones = cupon_repo.crear_cupones(
            codigos=codigos,
            descuento_porcentaje=descuento,
            gerente_id=gerente.id,
            vigente_hasta=datetime.now() + timedelta(days=DIAS_VIGENCIA_CUPON),
        )
        cupon_repo.guardar_cambios()
    except IntegrityError as exc:
        cupon_repo.deshacer_cambios()
        _alertar_huerfanos(gerente.id, codigos, exc)
        raise ErrorConflicto(
            "El codigo de cupon devuelto ya estaba registrado.",
            codigo="CODIGO_CUPON_DUPLICADO",
        ) from exc
    except SQLAlchemyError as exc:
        cupon_repo.deshacer_cambios()
        _alertar_huerfanos(gerente.id, codigos, exc)
        raise ErrorBaseDatos() from exc

    logger.info("[cupon_service] step=3_persistencia_ok gerente_id=%s codigos=%s", gerente.id, codigos)
    return [_serializar(c) for c in cupones]

def _alertar_huerfanos(gerente_id: int, codigos: list[str], causa: Exception) -> None:
    # ABORT_CLEANUP: la API de cupones no expone anulacion, se deja alerta para conciliacion manual.
    logger.critical(
        "ORPHAN_VOUCHER_ALERT gerente_id=%s codigos=%s causa=%s", gerente_id, codigos, causa
    )