"""Servicio de cupones de descuento (Escenario 29: Crear un cupon)."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from src.clients.cupones_client import CuponesClient
from src.clients.exceptions import (
    ClienteAutenticacionError,
    ClienteConexionError,
    ClienteError,
    ClienteServicioError,
    ClienteValidacionError,
)
from src.core.models import Cupon, Rol
from src.core.repos import cupon_repo
from src.core.services.excepciones import (
    ErrorBaseDatos,
    ErrorConflicto,
    ErrorDatosInvalidos,
    ErrorDominio,
    ErrorNoEncontrado,
    ErrorServicioExterno,
    ErrorServicioNoDisponible,
    ErrorSinPermiso,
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
    return ErrorServicioExterno("La API de cupones devolvio una respuesta inesperada.",
                                codigo="CUPONES_API_RESPUESTA_INVALIDA")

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
        "estado": _estado(cupon),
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

def _estado(cupon: Cupon) -> str:
    if cupon.usado:
        return "usado"
    if cupon.vigente_hasta is not None and cupon.vigente_hasta < datetime.now():
        return "vencido"
    if cupon.paciente_id is not None:
        return "paciente"
    if cupon.medico_id is not None:
        return "medico"
    return "disponible"

def _traducir_error_api(exc: ClienteError, errores_por_status: dict[int, ErrorDominio] | None = None) -> ErrorDominio:
    """Convierte un error del CuponesClient en un ErrorDominio.
    errores_por_status: los 4xx que en esa operacion son una regla de negocio."""
    if isinstance(exc, ClienteConexionError):
        return ErrorServicioNoDisponible("No se pudo contactar al servicio de cupones. Intente nuevamente.",
                                         codigo="CUPONES_API_NO_DISPONIBLE")
    if isinstance(exc, ClienteServicioError):
        return ErrorServicioExterno("El servicio de cupones no esta disponible en este momento.",
                                    codigo="CUPONES_API_NO_DISPONIBLE", reintentable=True)
    if isinstance(exc, ClienteAutenticacionError):
        logger.error("[cupon_service] clave de API de cupones invalida: %s", exc)
        return ErrorServicioExterno("Error de configuracion con el servicio de cupones.",
                                    codigo="CUPONES_API_CONFIGURACION")
    especial = (errores_por_status or {}).get(getattr(exc, "codigo_http", None))
    return especial or ErrorServicioExterno("El servicio de cupones rechazo la solicitud.",
                                            codigo="CUPONES_API_RECHAZO")

def _guardar_asignacion(cupon_id: int, paso: str) -> None:
    try:
        cupon_repo.guardar_cambios()
    except SQLAlchemyError as exc:
        cupon_repo.deshacer_cambios()
        logger.critical("VOUCHER_DESYNC_ALERT cupon_id=%s paso=%s causa=%s", cupon_id, paso, exc)
        raise ErrorBaseDatos() from exc

def _cupon_o_404(cupon_id: int) -> Cupon:
    cupon = cupon_repo.buscar_cupon_para_asignar(cupon_id)
    if cupon is None:
        raise ErrorNoEncontrado("El cupon no existe.", codigo="CUPON_NO_ENCONTRADO")
    return cupon


def _no_disponible() -> ErrorConflicto:
    return ErrorConflicto("El cupon ya fue asignado, usado o esta vencido.", codigo="CUPON_NO_DISPONIBLE")

def asignar_cupon_a_medico(*, gerente_usuario_id: int, cupon_id: int, medico_id: int) -> dict[str, Any]:
    # STEP A1: validacion (ninguna falla llama a la API)
    gerente = cupon_repo.buscar_medico_por_usuario_id(gerente_usuario_id)
    if gerente is None:
        raise ErrorConflicto("El gerente medico no tiene perfil medico asociado.",
                             codigo="PERFIL_GERENTE_INCOMPLETO")
    cupon = _cupon_o_404(cupon_id)
    if cupon.gerente_id != gerente.id:
        raise ErrorSinPermiso("El cupon no pertenece a este gerente medico.",
                              codigo="CUPON_NO_PERTENECE_AL_GERENTE")
    if _estado(cupon) != "disponible":
        raise _no_disponible()
    medico = cupon_repo.buscar_medico_por_id(medico_id)
    if medico is None:
        raise ErrorNoEncontrado("El medico no existe.", codigo="MEDICO_NO_ENCONTRADO")
    logger.info("[cupon_service] step=A1_validacion cupon_id=%s medico_id=%s", cupon.id, medico.id)

    # STEP A2: API -> BD
    _asignar_en_api("A2", lambda: CuponesClient().asignar_cupon_a_medico(
        gerente_id=gerente.matricula, medico_id=medico.matricula, codigo=cupon.codigo))
    cupon.medico_id = medico.id
    _guardar_asignacion(cupon.id, "A2")
    logger.info("[cupon_service] step=A2_asignado cupon_id=%s medico_id=%s", cupon.id, medico.id)
    return _serializar(cupon)

def asignar_cupon_a_paciente(*, medico_usuario_id: int, cupon_id: int, paciente_id: int) -> dict[str, Any]:
    # STEP B1: validacion
    medico = cupon_repo.buscar_medico_por_usuario_id(medico_usuario_id)
    if medico is None:
        raise ErrorConflicto("El usuario no tiene perfil medico asociado.",
                             codigo="PERFIL_MEDICO_INCOMPLETO")
    cupon = _cupon_o_404(cupon_id)
    if cupon.medico_id != medico.id:
        raise ErrorSinPermiso("El cupon no esta asignado a este medico.",
                              codigo="CUPON_NO_PERTENECE_AL_MEDICO")
    if _estado(cupon) != "medico":
        raise _no_disponible()
    paciente = cupon_repo.buscar_paciente_por_id(paciente_id)
    if paciente is None:
        raise ErrorNoEncontrado("El paciente no existe.", codigo="PACIENTE_NO_ENCONTRADO")
    if paciente.medico_id != medico.id and not cupon_repo.existe_estudio_del_medico(paciente.id, medico.id):
        raise ErrorSinPermiso("El paciente no esta vinculado a este medico.",
                              codigo="PACIENTE_NO_VINCULADO")
    if cupon_repo.paciente_tiene_cupon(paciente.id):
        raise ErrorConflicto("El paciente ya tiene un cupon asignado.", codigo="PACIENTE_YA_TIENE_CUPON")
    logger.info("[cupon_service] step=B1_validacion cupon_id=%s paciente_id=%s", cupon.id, paciente.id)

    # STEP B2: API -> cupon + aviso -> un solo commit
    _asignar_en_api("B2", lambda: CuponesClient().asignar_cupon_a_paciente(
        medico_id=medico.matricula, paciente_id=str(paciente.id), codigo=cupon.codigo))
    cupon.paciente_id = paciente.id
    cupon_repo.crear_aviso(
        usuario_id=paciente.usuario_id,
        mensaje=(f"Tenes un cupon de descuento del {float(cupon.descuento_porcentaje):g}% para el pago "
                 "de tu estudio. Lo vas a encontrar al momento de pagar."),
    )
    _guardar_asignacion(cupon.id, "B2")
    logger.info("[cupon_service] step=B2_asignado cupon_id=%s paciente_id=%s", cupon.id, paciente.id)
    return _serializar(cupon)

def listar_cupones(*, usuario_id: int, rol: Rol) -> list[dict[str, Any]]:
    medico = cupon_repo.buscar_medico_por_usuario_id(usuario_id)
    if medico is None:
        return []
    cupones = cupon_repo.listar_cupones_de_medico(medico.id, incluir_creados=rol == Rol.GERENTE_MEDICO)
    return [_serializar(c) for c in cupones]


def listar_mis_cupones(*, paciente_usuario_id: int) -> list[dict[str, Any]]:
    paciente = cupon_repo.buscar_paciente_por_usuario_id(paciente_usuario_id)
    if paciente is None:
        return []
    return [
        {
            "id": c.id,
            "codigo": c.codigo,
            "descuento_porcentaje": float(c.descuento_porcentaje),
            "vigente_hasta": c.vigente_hasta.isoformat() if c.vigente_hasta else None,
        }
        for c in cupon_repo.listar_cupones_sin_usar_de_paciente(paciente.id)
    ]

def _asignar_en_api(paso: str, llamada: Callable[[], bool]) -> None:
    try:
        ok = llamada()
    except ClienteError as exc:
        if isinstance(exc, ClienteConexionError):
            logger.warning("[cupon_service] step=%s posible asignacion aplicada en la API (timeout)", paso)
        especiales = {409: ErrorConflicto("El paciente ya tiene un cupon asignado.",
                                          codigo="PACIENTE_YA_TIENE_CUPON")} if paso == "B2" else None
        raise _traducir_error_api(exc, especiales) from exc
    if not ok:
        raise ErrorServicioExterno("El servicio de cupones rechazo la asignacion.",
                                   codigo="CUPONES_API_RECHAZO")

def listar_medicos_asignables(*, gerente_usuario_id: int) -> list[dict[str, Any]]:
    return [
        {
            "id": m.id,
            "nombre": m.usuario.nombre,
            "apellido": m.usuario.apellido,
            "matricula": m.matricula,
            "es_usuario_actual": m.usuario_id == gerente_usuario_id,
        }
        for m in cupon_repo.listar_medicos()
    ]