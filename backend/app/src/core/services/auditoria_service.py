"""Servicio transversal de auditoria inmutable (ADR-003 / Escenario 42)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from flask import has_request_context, request
from src.core.models import (
    EntidadAuditable,
    RegistroModificacion,
    Rol,
    TipoAccionAuditoria,
    Usuario,
)
from src.core.repos import auditoria_repo, paciente_repo
from src.core.services.excepciones import (
    ErrorDatosInvalidos,
    ErrorNoEncontrado,
    ErrorSinPermiso,
)

logger = logging.getLogger(__name__)

_ROLES_AUDITORIA_TOTAL = frozenset(
    {Rol.ADMINISTRATIVO, Rol.GERENTE_MEDICO, Rol.ADMIN_GENERAL}
)
_ROLES_REDACCION_HC = frozenset({Rol.ADMINISTRATIVO, Rol.ADMIN_GENERAL})
_TEXTO_HC_REDACTADA = "[HISTORIA CLÍNICA ACTUALIZADA]"
_CAMPOS_SENSIBLES_PROHIBIDOS = frozenset(
    {"password_hash", "password", "codigo_hash", "token", "tokens"}
)


def registrar_modificacion(
    *,
    entidad_tipo: EntidadAuditable,
    entidad_id: int,
    accion: TipoAccionAuditoria,
    cambios: dict[str, Any],
    usuario_id: int | None = None,
    origen: str = "usuario",
    motivo: str | None = None,
    ip_origen: str | None = None,
):
    """Registra de forma atomica una modificacion dentro de la transaccion activa."""
    if not cambios and accion != TipoAccionAuditoria.CREACION:
        return None

    ip_resuelta = ip_origen
    if ip_resuelta is None and has_request_context():
        ip_resuelta = request.remote_addr

    registro = auditoria_repo.registrar_modificacion(
        entidad_tipo=entidad_tipo,
        entidad_id=entidad_id,
        accion=accion,
        cambios=cambios,
        usuario_id=usuario_id,
        origen=origen,
        motivo=motivo,
        ip_origen=ip_resuelta,
    )
    logger.info(
        "[auditoria_service] STEP 1 modificacion_registrada tipo=%s id=%s accion=%s",
        entidad_tipo.value,
        entidad_id,
        accion.value,
    )
    return registro


def _redactar_cambios_para_rol(cambios: dict[str, Any] | None, rol: Rol) -> dict[str, Any]:
    """Filtra credenciales y enmascara historia_clinica para Administrativo/Admin general."""
    if not isinstance(cambios, dict):
        return {}

    resultado: dict[str, Any] = {}
    for clave, valor in cambios.items():
        if clave in _CAMPOS_SENSIBLES_PROHIBIDOS:
            continue
        if clave == "historia_clinica" and rol in _ROLES_REDACCION_HC:
            if isinstance(valor, dict):
                resultado[clave] = {
                    "anterior": (
                        _TEXTO_HC_REDACTADA if valor.get("anterior") is not None else None
                    ),
                    "nuevo": (
                        _TEXTO_HC_REDACTADA if valor.get("nuevo") is not None else None
                    ),
                }
            else:
                resultado[clave] = _TEXTO_HC_REDACTADA
        else:
            resultado[clave] = valor
    return resultado


def _serializar_modificacion(
    registro: RegistroModificacion,
    usuario_responsable: Usuario | None,
    *,
    rol_consulta: Rol,
) -> dict[str, Any]:
    responsable: dict[str, Any] | None = None
    if registro.origen == "usuario" and usuario_responsable is not None:
        responsable = {
            "usuario_id": usuario_responsable.id,
            "nombre_completo": (
                f"{usuario_responsable.nombre} {usuario_responsable.apellido}".strip()
            ),
            "rol": usuario_responsable.rol.value,
        }

    return {
        "id": registro.id,
        "entidad_tipo": registro.entidad_tipo.value,
        "entidad_id": registro.entidad_id,
        "accion": registro.accion.value,
        "fecha": registro.fecha.isoformat() if registro.fecha else None,
        "responsable": responsable,
        "origen": registro.origen,
        "motivo": registro.motivo,
        "ip_origen": registro.ip_origen,
        "cambios": _redactar_cambios_para_rol(registro.cambios, rol_consulta),
    }


def _validar_entidad_y_permiso(
    *,
    usuario: Usuario,
    entidad_tipo: EntidadAuditable | None,
    entidad_id: int | None,
    exigir_existencia: bool,
) -> int | None:
    """Valida permiso de lectura por rol y devuelve medico_id de alcance si aplica."""
    if usuario.rol not in _ROLES_AUDITORIA_TOTAL and usuario.rol != Rol.MEDICO:
        raise ErrorSinPermiso(
            "No tiene permisos para consultar el registro de modificaciones.",
            codigo="AUDITORIA_NO_AUTORIZADA",
        )

    medico_id_alcance: int | None = None
    if usuario.rol == Rol.MEDICO:
        if entidad_tipo == EntidadAuditable.SAMPLE_SET:
            raise ErrorSinPermiso(
                "Los medicos no pueden consultar auditoria de sample-sets.",
                codigo="AUDITORIA_NO_AUTORIZADA",
            )
        medico = paciente_repo.buscar_medico_por_usuario_id(usuario.id)
        if medico is None:
            raise ErrorSinPermiso(
                "Perfil de medico inexistente para consultar auditoria.",
                codigo="AUDITORIA_NO_AUTORIZADA",
            )
        medico_id_alcance = medico.id

    if entidad_id is not None and (exigir_existencia or usuario.rol == Rol.MEDICO):
        if entidad_tipo == EntidadAuditable.SAMPLE_SET:
            if not auditoria_repo.existe_sample_set(entidad_id):
                raise ErrorNoEncontrado(
                    f"El sample-set #{entidad_id} no existe.",
                    codigo="SAMPLE_SET_NO_ENCONTRADO",
                )
        elif entidad_tipo == EntidadAuditable.PACIENTE:
            paciente = auditoria_repo.obtener_paciente_basico(entidad_id)
            if paciente is None:
                raise ErrorNoEncontrado(
                    f"El paciente #{entidad_id} no existe.",
                    codigo="PACIENTE_NO_ENCONTRADO",
                )
            if medico_id_alcance is not None and not paciente_repo.medico_esta_autorizado_historia_clinica(
                paciente, medico_id_alcance
            ):
                raise ErrorSinPermiso(
                    "No posee autorizacion vigente para consultar la auditoria de este paciente.",
                    codigo="AUDITORIA_NO_AUTORIZADA",
                )
        elif entidad_tipo == EntidadAuditable.ESTUDIO:
            estudio = auditoria_repo.obtener_estudio_basico(entidad_id)
            if estudio is None:
                raise ErrorNoEncontrado(
                    f"El estudio #{entidad_id} no existe.",
                    codigo="ESTUDIO_NO_ENCONTRADO",
                )
            if medico_id_alcance is not None:
                es_propio = estudio.medico_id == medico_id_alcance
                pac_aut = (
                    estudio.paciente is not None
                    and paciente_repo.medico_esta_autorizado_historia_clinica(
                        estudio.paciente, medico_id_alcance
                    )
                )
                if not es_propio and not pac_aut:
                    raise ErrorSinPermiso(
                        "No posee autorizacion vigente para consultar la auditoria de este estudio.",
                        codigo="AUDITORIA_NO_AUTORIZADA",
                    )

    return medico_id_alcance


def listar_modificaciones(
    *,
    usuario: Usuario,
    entidad_tipo: EntidadAuditable | None = None,
    entidad_id: int | None = None,
    accion: TipoAccionAuditoria | None = None,
    usuario_id: int | None = None,
    origen: str | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
    exigir_existencia_entidad: bool = False,
) -> dict[str, Any]:
    """STEP 2 y 3: valida autorizacion por rol y retorna historial paginado cronologico."""
    if desde is not None and hasta is not None and desde > hasta:
        raise ErrorDatosInvalidos(
            "La fecha 'desde' no puede ser posterior a 'hasta'.",
            codigo="FILTRO_AUDITORIA_INVALIDO",
        )

    medico_id_alcance = _validar_entidad_y_permiso(
        usuario=usuario,
        entidad_tipo=entidad_tipo,
        entidad_id=entidad_id,
        exigir_existencia=exigir_existencia_entidad,
    )

    logger.info(
        "[auditoria_service] STEP 2 consulta_autorizada rol=%s user_id=%s",
        usuario.rol.value,
        usuario.id,
    )

    filas, total = auditoria_repo.listar_modificaciones(
        entidad_tipo=entidad_tipo,
        entidad_id=entidad_id,
        accion=accion,
        usuario_id=usuario_id,
        origen=origen,
        desde=desde,
        hasta=hasta,
        medico_id_alcance=medico_id_alcance,
        page=page,
        page_size=page_size,
    )

    items = [
        _serializar_modificacion(reg, usr, rol_consulta=usuario.rol)
        for reg, usr in filas
    ]
    logger.info("[auditoria_service] STEP 3 modificaciones_listadas total=%s", total)

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }
