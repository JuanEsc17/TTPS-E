"""Repositorio append-only para registro_modificaciones (ADR-003 / Escenario 42)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import selectinload
from src.core.database import db
from src.core.models import (
    EntidadAuditable,
    Estudio,
    Paciente,
    PacienteMedicoAutorizado,
    RegistroModificacion,
    SampleSet,
    TipoAccionAuditoria,
    Usuario,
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
) -> RegistroModificacion:
    """Inserta un asiento inmutable en registro_modificaciones dentro de la sesion actual."""
    registro = RegistroModificacion(
        entidad_tipo=entidad_tipo,
        entidad_id=entidad_id,
        accion=accion,
        usuario_id=usuario_id,
        origen=origen,
        cambios=cambios,
        motivo=motivo,
        ip_origen=ip_origen,
    )
    db.session.add(registro)
    db.session.flush()
    return registro


def listar_cambios_estado_estudios(
    estudio_ids: list[int],
) -> dict[int, list[RegistroModificacion]]:
    """Devuelve las transiciones de estado registradas agrupadas por estudio_id."""
    if not estudio_ids:
        return {}
    stmt = (
        select(RegistroModificacion)
        .where(
            RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
            RegistroModificacion.entidad_id.in_(estudio_ids),
            RegistroModificacion.accion == TipoAccionAuditoria.CAMBIO_ESTADO,
        )
        .order_by(RegistroModificacion.fecha.asc(), RegistroModificacion.id.asc())
    )
    por_estudio: dict[int, list[RegistroModificacion]] = {}
    for reg in db.session.scalars(stmt).all():
        por_estudio.setdefault(reg.entidad_id, []).append(reg)
    return por_estudio


def existe_sample_set(sample_set_id: int) -> bool:
    """Verifica si un SampleSet existe en la base de datos."""
    stmt = select(SampleSet.id).where(SampleSet.id == sample_set_id).limit(1)
    return db.session.scalar(stmt) is not None


def obtener_paciente_basico(paciente_id: int) -> Paciente | None:
    """Obtiene un Paciente por ID para validar existencia y autorizacion."""
    stmt = select(Paciente).where(Paciente.id == paciente_id)
    return db.session.scalar(stmt)


def obtener_estudio_basico(estudio_id: int) -> Estudio | None:
    """Obtiene un Estudio junto con su Paciente para validar existencia y autorizacion."""
    stmt = (
        select(Estudio)
        .options(selectinload(Estudio.paciente))
        .where(Estudio.id == estudio_id)
    )
    return db.session.scalar(stmt)


def listar_modificaciones(
    *,
    entidad_tipo: EntidadAuditable | None = None,
    entidad_id: int | None = None,
    accion: TipoAccionAuditoria | None = None,
    usuario_id: int | None = None,
    origen: str | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
    medico_id_alcance: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[tuple[RegistroModificacion, Usuario | None]], int]:
    """Consulta paginada cronologica descendente sobre registro_modificaciones."""
    condiciones = []
    if entidad_tipo is not None:
        condiciones.append(RegistroModificacion.entidad_tipo == entidad_tipo)
    if entidad_id is not None:
        condiciones.append(RegistroModificacion.entidad_id == entidad_id)
    if accion is not None:
        condiciones.append(RegistroModificacion.accion == accion)
    if usuario_id is not None:
        condiciones.append(RegistroModificacion.usuario_id == usuario_id)
    if origen is not None:
        condiciones.append(RegistroModificacion.origen == origen)
    if desde is not None:
        condiciones.append(RegistroModificacion.fecha >= desde)
    if hasta is not None:
        condiciones.append(RegistroModificacion.fecha <= hasta)

    if medico_id_alcance is not None:
        tiene_aut_activa = exists(
            select(1).where(
                PacienteMedicoAutorizado.paciente_id == Paciente.id,
                PacienteMedicoAutorizado.medico_id == medico_id_alcance,
                PacienteMedicoAutorizado.activa.is_(True),
            )
        )
        sin_hist_aut = ~exists(
            select(1).where(PacienteMedicoAutorizado.paciente_id == Paciente.id)
        )
        pacientes_permitidos = select(Paciente.id).where(
            tiene_aut_activa | ((Paciente.medico_id == medico_id_alcance) & sin_hist_aut)
        )
        estudios_permitidos = select(Estudio.id).where(
            (Estudio.medico_id == medico_id_alcance)
            | Estudio.paciente_id.in_(pacientes_permitidos)
        )
        condiciones.append(
            or_(
                and_(
                    RegistroModificacion.entidad_tipo == EntidadAuditable.PACIENTE,
                    RegistroModificacion.entidad_id.in_(pacientes_permitidos),
                ),
                and_(
                    RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
                    RegistroModificacion.entidad_id.in_(estudios_permitidos),
                ),
            )
        )

    stmt_total = select(func.count(RegistroModificacion.id)).where(*condiciones)
    total = int(db.session.scalar(stmt_total) or 0)

    offset = (page - 1) * page_size
    stmt_items = (
        select(RegistroModificacion, Usuario)
        .outerjoin(Usuario, Usuario.id == RegistroModificacion.usuario_id)
        .where(*condiciones)
        .order_by(RegistroModificacion.fecha.desc(), RegistroModificacion.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    filas = [(reg, usr) for reg, usr in db.session.execute(stmt_items).all()]
    return filas, total
