"""Repositorio para la gestion logistica de ordenes del dia y muestras."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from ..database import db
from ..models import (
    CentroExtraccion,
    EstadoEstudio,
    Estudio,
    Muestra,
    OrdenDelDia,
    OrdenDelDiaParada,
    PosicionTransporte,
    Transportista,
    Turno,
)


class LogisticaRepo:
    """Acceso a datos para transporte terrestre y ordenes del dia."""

    @staticmethod
    def obtener_transportista_por_usuario(usuario_id: int) -> Transportista | None:
        stmt = select(Transportista).where(Transportista.usuario_id == usuario_id)
        return db.session.execute(stmt).scalar_one_or_none()

    @staticmethod
    def obtener_orden_del_dia(transportista_id: int, fecha: date) -> OrdenDelDia | None:
        stmt = (
            select(OrdenDelDia)
            .where(
                OrdenDelDia.transportista_id == transportista_id,
                OrdenDelDia.fecha == fecha,
            )
            .options(
                selectinload(OrdenDelDia.paradas).selectinload(OrdenDelDiaParada.centro),
                selectinload(OrdenDelDia.posiciones),
            )
        )
        return db.session.execute(stmt).scalar_one_or_none()

    @staticmethod
    def obtener_orden_por_id(orden_id: int) -> OrdenDelDia | None:
        stmt = (
            select(OrdenDelDia)
            .where(OrdenDelDia.id == orden_id)
            .options(
                selectinload(OrdenDelDia.transportista),
                selectinload(OrdenDelDia.paradas).selectinload(OrdenDelDiaParada.centro),
                selectinload(OrdenDelDia.posiciones),
            )
        )
        return db.session.execute(stmt).scalar_one_or_none()

    @staticmethod
    def obtener_transportista_y_orden(
        usuario_actual_id: int,
        orden_id: int,
    ) -> tuple[Transportista | None, OrdenDelDia | None]:
        """Obtiene el perfil de transportista del usuario y, si existe, la orden indicada."""
        transportista = LogisticaRepo.obtener_transportista_por_usuario(usuario_actual_id)
        if not transportista:
            return None, None
        orden = LogisticaRepo.obtener_orden_por_id(orden_id)
        return transportista, orden

    @staticmethod
    def obtener_parada_por_id(orden_id: int, parada_id: int) -> OrdenDelDiaParada | None:
        stmt = (
            select(OrdenDelDiaParada)
            .where(
                OrdenDelDiaParada.id == parada_id,
                OrdenDelDiaParada.orden_id == orden_id,
            )
            .options(selectinload(OrdenDelDiaParada.centro))
        )
        return db.session.execute(stmt).scalar_one_or_none()

    @staticmethod
    def listar_centros_con_muestras_listas(provincia: str) -> list[CentroExtraccion]:
        """Centros de la provincia que tienen muestras vigentes en Lista para retirar."""
        stmt = (
            select(CentroExtraccion)
            .join(Turno, Turno.centro_id == CentroExtraccion.id)
            .join(Muestra, Muestra.turno_id == Turno.id)
            .join(Estudio, Estudio.id == Muestra.estudio_id)
            .where(
                CentroExtraccion.provincia == provincia,
                Estudio.estado == EstadoEstudio.LISTA_PARA_RETIRAR,
                Muestra.motivo_descarte.is_(None),
                Muestra.llegada_lab_central.is_(None),
            )
            .distinct()
            .order_by(CentroExtraccion.id.asc())
        )
        return list(db.session.execute(stmt).scalars().all())

    @staticmethod
    def crear_orden_del_dia(
        transportista_id: int,
        fecha: date,
        centros_ordenados: list[CentroExtraccion],
    ) -> OrdenDelDia:
        orden = OrdenDelDia(transportista_id=transportista_id, fecha=fecha)
        db.session.add(orden)
        db.session.flush()

        for posicion, centro in enumerate(centros_ordenados, start=1):
            db.session.add(
                OrdenDelDiaParada(
                    orden_id=orden.id,
                    centro_id=centro.id,
                    posicion=posicion,
                )
            )
        db.session.flush()
        return orden

    @staticmethod
    def reemplazar_paradas_orden(
        orden_id: int,
        centros_ordenados: list[CentroExtraccion],
    ) -> None:
        """Reemplaza el orden de paradas pendientes cuando aun no hubo recogidas."""
        db.session.execute(
            delete(OrdenDelDiaParada).where(OrdenDelDiaParada.orden_id == orden_id)
        )
        db.session.flush()
        for posicion, centro in enumerate(centros_ordenados, start=1):
            db.session.add(
                OrdenDelDiaParada(
                    orden_id=orden_id,
                    centro_id=centro.id,
                    posicion=posicion,
                )
            )
        db.session.flush()

    @staticmethod
    def listar_muestras_por_centro_y_estado(
        centro_id: int,
        estado_estudio: EstadoEstudio,
    ) -> list[Muestra]:
        """Muestras vigentes provenientes de turnos en ese centro cuyo estudio esta en estado_estudio."""
        stmt = (
            select(Muestra)
            .join(Turno, Turno.id == Muestra.turno_id)
            .join(Estudio, Estudio.id == Muestra.estudio_id)
            .where(
                Turno.centro_id == centro_id,
                Estudio.estado == estado_estudio,
                Muestra.motivo_descarte.is_(None),
            )
            .options(selectinload(Muestra.estudio))
        )
        return list(db.session.execute(stmt).scalars().all())

    @staticmethod
    def obtener_estudio_para_mapa(estudio_id: int) -> Estudio | None:
        """Obtiene un estudio junto con su paciente y muestras para el mapa de seguimiento."""
        stmt = (
            select(Estudio)
            .where(Estudio.id == estudio_id)
            .options(
                selectinload(Estudio.paciente),
                selectinload(Estudio.muestras),
            )
        )
        return db.session.execute(stmt).scalar_one_or_none()

    @staticmethod
    def obtener_turno_con_centro(turno_id: int) -> Turno | None:
        """Obtiene un turno junto con su centro de extraccion de origen."""
        stmt = (
            select(Turno)
            .where(Turno.id == turno_id)
            .options(selectinload(Turno.centro))
        )
        return db.session.execute(stmt).scalar_one_or_none()

    @staticmethod
    def _buscar_ultima_parada(
        centro_id: int,
        *criterios: Any,
        orden_columnas: tuple[Any, ...] | None = None,
    ) -> OrdenDelDiaParada | None:
        criterios_orden = orden_columnas or (
            OrdenDelDiaParada.retirada_en.desc(),
            OrdenDelDiaParada.id.desc(),
        )
        stmt = (
            select(OrdenDelDiaParada)
            .where(
                OrdenDelDiaParada.centro_id == centro_id,
                OrdenDelDiaParada.retirada_en.is_not(None),
                *criterios,
            )
            .options(
                selectinload(OrdenDelDiaParada.orden)
                .selectinload(OrdenDelDia.transportista)
                .selectinload(Transportista.usuario),
                selectinload(OrdenDelDiaParada.orden)
                .selectinload(OrdenDelDia.paradas)
                .selectinload(OrdenDelDiaParada.centro),
            )
            .order_by(*criterios_orden)
            .limit(1)
        )
        return db.session.execute(stmt).scalar_one_or_none()

    @classmethod
    def obtener_parada_seguimiento(
        cls,
        centro_id: int,
        *,
        solo_en_camino: bool,
        llegada_muestra: datetime | None = None,
    ) -> OrdenDelDiaParada | None:
        """Localiza la parada de recogida asociada a un centro de extraccion."""
        if solo_en_camino:
            return cls._buscar_ultima_parada(
                centro_id,
                OrdenDelDiaParada.llegada_lab_central.is_(None),
            )

        if llegada_muestra is not None:
            exacta = cls._buscar_ultima_parada(
                centro_id,
                OrdenDelDiaParada.llegada_lab_central == llegada_muestra,
            )
            if exacta is not None:
                return exacta

        return cls._buscar_ultima_parada(
            centro_id,
            OrdenDelDiaParada.llegada_lab_central.is_not(None),
            orden_columnas=(
                OrdenDelDiaParada.llegada_lab_central.desc(),
                OrdenDelDiaParada.id.desc(),
            ),
        )

    @staticmethod
    def listar_posiciones_orden_desde(
        orden_id: int,
        desde: datetime,
        hasta: datetime | None = None,
    ) -> list[PosicionTransporte]:
        """Lista posiciones GPS de una orden desde la recogida en el centro (y hasta su llegada)."""
        stmt = select(PosicionTransporte).where(
            PosicionTransporte.orden_id == orden_id,
            PosicionTransporte.registrada_en >= desde,
        )
        if hasta is not None:
            stmt = stmt.where(PosicionTransporte.registrada_en <= hasta)
        stmt = stmt.order_by(
            PosicionTransporte.registrada_en.asc(),
            PosicionTransporte.id.asc(),
        )
        return list(db.session.execute(stmt).scalars().all())

    @staticmethod
    def registrar_posicion(
        orden_id: int,
        latitud: float,
        longitud: float,
        registrada_en: datetime | None = None,
    ) -> PosicionTransporte:
        pos = PosicionTransporte(
            orden_id=orden_id,
            latitud=latitud,
            longitud=longitud,
            registrada_en=registrada_en or datetime.now(),
        )
        db.session.add(pos)
        db.session.flush()
        return pos

    @staticmethod
    def guardar_cambios() -> None:
        db.session.commit()

    @staticmethod
    def deshacer_cambios() -> None:
        db.session.rollback()