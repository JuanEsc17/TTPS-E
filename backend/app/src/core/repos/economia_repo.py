"""Repositorio de acceso a datos para presupuestos y autorizaciones (Escenario 3)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import contains_eager, joinedload, selectinload
from src.core.database import db
from src.core.models.configuracion import Configuracion
from src.core.models.economia import (
    Autorizacion,
    Cuota,
    Cupon,
    Demanda,
    ObraSocial,
    Pago,
    Presupuesto,
)
from src.core.models.enums import (
    CanalAviso,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    ResultadoAutorizacion,
)
from src.core.models.estudios import Estudio, EstudioGen
from src.core.models.perfiles import Medico, Paciente
from src.core.models.usuarios import Aviso


class EconomiaRepo:
    """Unico lugar donde se consulta o escribe la base para el flujo de presupuestos."""

    @staticmethod
    def obtener_estudio_para_presupuesto(estudio_id: int) -> Estudio | None:
        """Obtiene el estudio con bloqueo de fila (SELECT ... FOR UPDATE)."""
        stmt = select(Estudio).where(Estudio.id == estudio_id).with_for_update()
        return db.session.execute(stmt).scalars().first()

    @staticmethod
    def contar_genes(estudio_id: int) -> int:
        """Cuenta todos los genes asociados al estudio (cualquier origen)."""
        stmt = select(func.count()).select_from(EstudioGen).where(EstudioGen.estudio_id == estudio_id)
        return db.session.scalar(stmt) or 0


    @staticmethod
    def listar_estudios_pendientes_presupuesto(dni: str | None = None) -> list[tuple[Estudio, int]]:
        """Estudios en Creado sin presupuesto, con su cantidad de genes en la misma consulta."""
        cantidad_genes = (
            select(func.count())
            .select_from(EstudioGen)
            .where(EstudioGen.estudio_id == Estudio.id)
            .correlate(Estudio)
            .scalar_subquery()
        )
        tiene_presupuesto = select(Presupuesto.id).where(Presupuesto.estudio_id == Estudio.id).exists()

        stmt = (
            select(Estudio, cantidad_genes.label("cantidad_genes"))
            .join(Estudio.paciente)
            .options(
                contains_eager(Estudio.paciente).joinedload(Paciente.usuario),
                joinedload(Estudio.medico).joinedload(Medico.usuario),
                joinedload(Estudio.patologia_sospechada),
                joinedload(Estudio.obra_social),
            )
            .where(Estudio.estado == EstadoEstudio.CREADO, ~tiene_presupuesto)
            .order_by(Estudio.es_pompe_urgente.desc(), Estudio.created_at.asc(), Estudio.id.asc())
        )
        if dni:
            stmt = stmt.where(Paciente.dni.contains(dni))
        return [(estudio, total) for estudio, total in db.session.execute(stmt).all()]

    @staticmethod
    def obtener_obra_social(obra_social_id: int) -> ObraSocial | None:
        return db.session.get(ObraSocial, obra_social_id)

    @staticmethod
    def upsert_obra_social(*, rnos: str, nombre: str, porcentaje_cobertura: Decimal) -> ObraSocial:
        """Copia local de una obra social de la API: busca por RNOS, si no por nombre; crea o actualiza."""
        obra_social = db.session.scalar(select(ObraSocial).where(ObraSocial.rnos == rnos))
        if obra_social is None:
            obra_social = db.session.scalar(
                select(ObraSocial).where(func.lower(ObraSocial.nombre) == nombre.lower()))
        if obra_social is None:
            obra_social = ObraSocial(nombre=nombre, rnos=rnos, porcentaje_cobertura=porcentaje_cobertura)
            db.session.add(obra_social)
        else:
            obra_social.rnos = rnos
            obra_social.porcentaje_cobertura = porcentaje_cobertura
        db.session.flush()
        return obra_social

    @staticmethod
    def crear_presupuesto(
        *, estudio_id: int, emitido_por_id: int, cantidad_genes: int, monto_total_usd: Decimal
    ) -> Presupuesto:
        presupuesto = Presupuesto(
            estudio_id=estudio_id,
            emitido_por_id=emitido_por_id,
            cantidad_genes=cantidad_genes,
            monto_total_usd=monto_total_usd,
        )
        db.session.add(presupuesto)
        db.session.flush()
        return presupuesto

    @staticmethod
    def crear_autorizacion(
        *, estudio_id: int, solicitud_externa_id: str | None, demanda_id: int | None = None
    ) -> Autorizacion:
        autorizacion = Autorizacion(
            estudio_id=estudio_id,
            resultado=ResultadoAutorizacion.PENDIENTE,
            solicitud_externa_id=solicitud_externa_id,
            demanda_id=demanda_id,
        )
        db.session.add(autorizacion)
        db.session.flush()
        return autorizacion

    @staticmethod
    def crear_aviso(*, usuario_id: int, mensaje: str, canal: CanalAviso = CanalAviso.APP,
                    enviado: bool = True) -> Aviso:
        aviso = Aviso(
            usuario_id=usuario_id,
            mensaje=mensaje,
            canal=canal,
            enviado=enviado,
            enviado_en=datetime.now() if enviado else None,
        )
        db.session.add(aviso)
        db.session.flush()
        return aviso

    @staticmethod
    def obtener_configuracion(clave: str) -> str | None:
        fila = db.session.get(Configuracion, clave)
        return fila.valor if fila else None
    
    @staticmethod
    def listar_pagos_vigentes(presupuesto_id: int) -> list[Pago]:
        """Pagos no anulados del presupuesto, bloqueados para evitar dos planes simultaneos."""
        stmt = (
            select(Pago)
            .where(Pago.presupuesto_id == presupuesto_id, Pago.anulado.is_(False))
            .with_for_update()
        )
        return list(db.session.scalars(stmt).all())

    @staticmethod
    def buscar_cupon_por_codigo(codigo: str) -> Cupon | None:
        """Consulta parametrizada (sin SQL injection) y bloqueada (sin doble uso concurrente)."""
        stmt = select(Cupon).where(Cupon.codigo == codigo).with_for_update()
        return db.session.scalars(stmt).first()

    @staticmethod
    def existe_pago_vigente_con_cupon(cupon_id: int, excluir_presupuesto_id: int) -> bool:
        """True si el cupon ya esta reservado por un pago no anulado de otro presupuesto."""
        stmt = (
            select(Pago.id)
            .where(
                Pago.cupon_id == cupon_id,
                Pago.presupuesto_id != excluir_presupuesto_id,
                Pago.anulado.is_(False),
                Pago.estado.in_((EstadoPago.PENDIENTE, EstadoPago.PARCIAL, EstadoPago.PAGADO)),
            )
            .limit(1)
        )
        return db.session.scalar(stmt) is not None

    @staticmethod
    def crear_pago(**campos) -> Pago:
        pago = Pago(**campos)
        db.session.add(pago)
        db.session.flush()
        return pago

    @staticmethod
    def crear_cuotas(*, pago_id: int, plan: list[tuple[int, Decimal, date]],
                     estado: EstadoCuota = EstadoCuota.PENDIENTE,
                     pagada_en: datetime | None = None) -> list[Cuota]:
        cuotas = [
            Cuota(pago_id=pago_id, numero_cuota=numero, monto_usd=monto,
                  fecha_vencimiento=vencimiento, estado=estado, pagada_en=pagada_en)
            for numero, monto, vencimiento in plan
        ]
        db.session.add_all(cuotas)
        db.session.flush()
        return cuotas

    @staticmethod
    def obtener_estudio(estudio_id: int) -> Estudio | None:
        """Lectura sin bloqueo (para consultas)."""
        return db.session.get(Estudio, estudio_id)

    @staticmethod
    def obtener_pago_vigente(presupuesto_id: int) -> Pago | None:
        """Ultimo pago no anulado del presupuesto, sin bloqueo (para consultas)."""
        stmt = (
            select(Pago)
            .where(Pago.presupuesto_id == presupuesto_id, Pago.anulado.is_(False))
            .order_by(Pago.id.desc())
        )
        return db.session.scalars(stmt).first()

    @staticmethod
    def obtener_cuota_bloqueada(cuota_id: int) -> Cuota | None:
        """Obtiene una cuota con bloqueo de fila (SELECT ... FOR UPDATE)."""
        stmt = select(Cuota).where(Cuota.id == cuota_id).with_for_update()
        return db.session.scalars(stmt).first()

    @staticmethod
    def obtener_pago_bloqueado(pago_id: int) -> Pago | None:
        """Obtiene un pago con bloqueo de fila (SELECT ... FOR UPDATE)."""
        stmt = select(Pago).where(Pago.id == pago_id).with_for_update()
        return db.session.scalars(stmt).first()

    @staticmethod
    def listar_cuotas_de_pago(pago_id: int) -> list[Cuota]:
        """Todas las cuotas de un pago ordenadas por numero_cuota."""
        stmt = select(Cuota).where(Cuota.pago_id == pago_id).order_by(Cuota.numero_cuota.asc())
        return list(db.session.scalars(stmt).all())

    @staticmethod
    def listar_cuotas_vencibles(hoy: date) -> list[Cuota]:
        """Cuotas pendientes cuyo vencimiento ya paso, pertenecientes a pagos activos."""
        stmt = (
            select(Cuota)
            .join(Cuota.pago)
            .where(
                Cuota.estado == EstadoCuota.PENDIENTE,
                Cuota.fecha_vencimiento < hoy,
                Pago.anulado.is_(False),
            )
            .order_by(Cuota.fecha_vencimiento.asc(), Cuota.id.asc())
        )
        return list(db.session.scalars(stmt).all())

    # ================================================================== Escenario 04
    @staticmethod
    def listar_estudios_pendientes_autorizacion(dni: str | None = None) -> list[Estudio]:
        """Bandeja del administrativo: estudios esperando la decision de la obra social."""
        stmt = (
            select(Estudio)
            .join(Estudio.paciente)
            .options(
                contains_eager(Estudio.paciente).joinedload(Paciente.usuario),
                joinedload(Estudio.obra_social),
                joinedload(Estudio.presupuesto),
                selectinload(Estudio.autorizaciones),
            )
            .where(Estudio.estado == EstadoEstudio.PENDIENTE_AUTORIZACION)
            .order_by(Estudio.es_pompe_urgente.desc(), Estudio.created_at.asc(), Estudio.id.asc())
        )
        if dni:
            stmt = stmt.where(Paciente.dni.contains(dni))
        return list(db.session.scalars(stmt).unique().all())

    @staticmethod
    def obtener_autorizacion_pendiente(estudio_id: int) -> Autorizacion | None:
        """Ultima autorizacion PENDIENTE del estudio, bloqueada para que dos admins no la resuelvan a la vez."""
        stmt = (
            select(Autorizacion)
            .where(
                Autorizacion.estudio_id == estudio_id,
                Autorizacion.resultado == ResultadoAutorizacion.PENDIENTE,
            )
            .order_by(Autorizacion.id.desc())
            .with_for_update()
        )
        return db.session.scalars(stmt).first()

    # ================================================================== Escenario 05
    @staticmethod
    def crear_demanda(*, estudio_id: int, pdf_path: str) -> Demanda:
        demanda = Demanda(estudio_id=estudio_id, pdf_path=pdf_path)
        db.session.add(demanda)
        db.session.flush()
        return demanda

    @staticmethod
    def obtener_demanda(demanda_id: int) -> Demanda | None:
        return db.session.get(Demanda, demanda_id)



    @staticmethod
    def guardar_cambios() -> None:
        db.session.commit()

    @staticmethod
    def deshacer_cambios() -> None:
        db.session.rollback()

    # ================================================================== Escenario 39
    @staticmethod
    def _filtrar_cuotas(stmt, filtros: dict):
        """Joins y WHERE comunes al listado y al resumen, así los dos cuentan el mismo conjunto."""
        stmt = (
            stmt.join(Cuota.pago)
            .join(Pago.presupuesto)
            .join(Presupuesto.estudio)
            .join(Estudio.paciente)
        )
        if filtros.get("estado") is not None:
            stmt = stmt.where(Cuota.estado == filtros["estado"])
        if filtros.get("paciente_id") is not None:
            stmt = stmt.where(Estudio.paciente_id == filtros["paciente_id"])
        if filtros.get("estudio_id") is not None:
            stmt = stmt.where(Estudio.id == filtros["estudio_id"])
        if filtros.get("dni"):
            stmt = stmt.where(Paciente.dni == filtros["dni"])
        if filtros.get("fecha_desde"):
            stmt = stmt.where(Cuota.fecha_vencimiento >= filtros["fecha_desde"])
        if filtros.get("fecha_hasta"):
            stmt = stmt.where(Cuota.fecha_vencimiento <= filtros["fecha_hasta"])
        return stmt

    @staticmethod
    def listar_cuotas_administracion(filtros: dict) -> tuple[list[Cuota], int]:
        """Página de cuotas (con paciente y usuario precargados) y el total sin paginar."""
        base = EconomiaRepo._filtrar_cuotas(select(Cuota), filtros)
        total = db.session.scalar(select(func.count()).select_from(base.subquery())) or 0
        stmt = (
            base.options(
                contains_eager(Cuota.pago)
                .contains_eager(Pago.presupuesto)
                .contains_eager(Presupuesto.estudio)
                .contains_eager(Estudio.paciente)
                .joinedload(Paciente.usuario)
            )
            .order_by(Cuota.fecha_vencimiento.asc(), Cuota.id.asc())
            .limit(filtros["limite"])
            .offset((filtros["pagina"] - 1) * filtros["limite"])
        )
        return list(db.session.scalars(stmt).all()), total

    @staticmethod
    def resumen_cuotas_administracion(filtros: dict) -> dict[EstadoCuota, tuple[Decimal, int]]:
        """Suma de montos y cantidad de cuotas por estado, sobre todo el conjunto filtrado (sin paginar)."""
        stmt = (
            EconomiaRepo._filtrar_cuotas(
                select(Cuota.estado, func.coalesce(func.sum(Cuota.monto_usd), 0), func.count(Cuota.id)),
                filtros,
            )
            # Un plan anulado ya no se cobra: sus cuotas impagas no son deuda. Lo pagado sí entró.
            .where(or_(Pago.anulado.is_(False), Cuota.estado == EstadoCuota.PAGADA))
            .group_by(Cuota.estado)
        )
        return {estado: (Decimal(monto), cantidad) for estado, monto, cantidad in db.session.execute(stmt).all()}

    @staticmethod
    def existe_paciente(paciente_id: int) -> bool:
        return db.session.get(Paciente, paciente_id) is not None
