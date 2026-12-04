"""Repositorio de cupones de descuento (Escenario 29)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import contains_eager
from src.core.database import db
from src.core.models import Aviso, CanalAviso, Cupon, Estudio, Medico, Paciente, Usuario


def buscar_medico_por_usuario_id(usuario_id: int) -> Medico | None:
    return db.session.scalar(select(Medico).where(Medico.usuario_id == usuario_id))

def crear_cupones(
    *, codigos: list[str], descuento_porcentaje: Decimal, gerente_id: int, vigente_hasta: datetime
) -> list[Cupon]:
    cupones = [
        Cupon(
            codigo=codigo,
            descuento_porcentaje=descuento_porcentaje,
            gerente_id=gerente_id,
            usado=False,
            vigente_hasta=vigente_hasta,
        )
        for codigo in codigos
    ]
    db.session.add_all(cupones)
    db.session.flush()
    return cupones

def buscar_cupon_para_asignar(cupon_id: int) -> Cupon | None:
    return db.session.scalar(select(Cupon).where(Cupon.id == cupon_id).with_for_update())

def buscar_medico_por_id(medico_id: int) -> Medico | None:
    return db.session.get(Medico, medico_id)


def buscar_paciente_por_id(paciente_id: int) -> Paciente | None:
    return db.session.get(Paciente, paciente_id)

def buscar_paciente_por_usuario_id(usuario_id: int) -> Paciente | None:
    return db.session.scalar(select(Paciente).where(Paciente.usuario_id == usuario_id))

def existe_estudio_del_medico(paciente_id: int, medico_id: int) -> bool:
    return bool(db.session.scalar(select(
        exists().where(Estudio.paciente_id == paciente_id, Estudio.medico_id == medico_id)
    )))

def listar_cupones_de_medico(medico_id: int, *, incluir_creados: bool) -> list[Cupon]:
    condicion = Cupon.medico_id == medico_id
    if incluir_creados:
        condicion = or_(condicion, Cupon.gerente_id == medico_id)
    return list(db.session.scalars(select(Cupon).where(condicion).order_by(Cupon.id.desc())))


def listar_cupones_sin_usar_de_paciente(paciente_id: int) -> list[Cupon]:
    stmt = (select(Cupon)
            .where(Cupon.paciente_id == paciente_id, Cupon.usado.is_(False))
            .order_by(Cupon.id.desc()))
    return list(db.session.scalars(stmt))

def crear_aviso(*, usuario_id: int, mensaje: str) -> Aviso:
    aviso = Aviso(usuario_id=usuario_id, mensaje=mensaje[:500], canal=CanalAviso.APP,
                  enviado=True, enviado_en=datetime.now())
    db.session.add(aviso)
    return aviso


def paciente_tiene_cupon(paciente_id: int) -> bool:
    return bool(db.session.scalar(select(exists().where(Cupon.paciente_id == paciente_id))))

def listar_medicos() -> list[Medico]:
    stmt = (select(Medico)
            .join(Medico.usuario)
            .options(contains_eager(Medico.usuario))
            .order_by(Usuario.apellido, Usuario.nombre))
    return list(db.session.scalars(stmt))


def guardar_cambios() -> None:
    db.session.commit()


def deshacer_cambios() -> None:
    db.session.rollback()