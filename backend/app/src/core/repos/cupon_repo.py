"""Repositorio de cupones de descuento (Escenario 29)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from src.core.database import db
from src.core.models import Cupon, Medico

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


def guardar_cambios() -> None:
    db.session.commit()


def deshacer_cambios() -> None:
    db.session.rollback()