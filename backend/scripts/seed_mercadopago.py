"""Script idempotente con casos de prueba reales para MercadoPago (Escenarios 06 y 38).

No modifica la contrasena ni borra otros estudios del paciente.

Uso (desde backend/):
  poetry run python scripts/seed_mercadopago.py [email_paciente]
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import delete, select
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Configuracion,
    Cuota,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    Estudio,
    MedioPago,
    Paciente,
    Pago,
    Patologia,
    Presupuesto,
    Rol,
    TipoPago,
    Usuario,
)

EMAIL_DEFAULT = "juanescudero074@gmail.com"
PREFIJO_REF = "seed-mp:"
COTIZACION_DEFAULT = "1200.00"


def _limpiar_casos_previos(paciente_id: int) -> None:
    """Elimina solo los estudios con pagos marcados por este script (seed-mp:)."""
    pagos_seed = db.session.scalars(
        select(Pago)
        .join(Pago.presupuesto)
        .join(Presupuesto.estudio)
        .where(
            Estudio.paciente_id == paciente_id,
            Pago.mp_external_reference.like(f"{PREFIJO_REF}%"),
        )
    ).all()
    for pago in pagos_seed:
        presupuesto = pago.presupuesto
        estudio = presupuesto.estudio
        db.session.execute(delete(Cuota).where(Cuota.pago_id == pago.id))
        db.session.delete(pago)
        db.session.delete(presupuesto)
        db.session.delete(estudio)
    db.session.flush()


def _asegurar_cotizacion() -> str:
    cfg = db.session.get(Configuracion, "cotizacion_usd_ars")
    if cfg is None:
        cfg = Configuracion(clave="cotizacion_usd_ars", valor=COTIZACION_DEFAULT)
        db.session.add(cfg)
        db.session.flush()
    return cfg.valor


def _buscar_estudio_sin_pago(paciente_id: int) -> Estudio | None:
    estudios = db.session.scalars(
        select(Estudio)
        .join(Estudio.presupuesto)
        .where(
            Estudio.paciente_id == paciente_id,
            Estudio.estado == EstadoEstudio.CREADO,
        )
        .order_by(Estudio.id.asc())
    ).all()
    for est in estudios:
        activos = [p for p in est.presupuesto.pagos if not p.anulado]
        if not activos:
            return est
    return None


def _crear_estudio_con_plan(
    *,
    paciente: Paciente,
    admin_id: int,
    patologia_id: int,
    monto_total: Decimal,
    cuotas_spec: list[tuple[int, Decimal, date, EstadoCuota, str | None]],
    etiqueta: str,
) -> tuple[Estudio, list[Cuota]]:
    estudio = Estudio(
        paciente_id=paciente.id,
        medico_id=paciente.medico_id,
        patologia_sospechada_id=patologia_id,
        estado=EstadoEstudio.CREADO,
    )
    db.session.add(estudio)
    db.session.flush()

    presupuesto = Presupuesto(
        estudio_id=estudio.id,
        emitido_por_id=admin_id,
        cantidad_genes=5,
        monto_total_usd=monto_total,
    )
    db.session.add(presupuesto)
    db.session.flush()

    pago = Pago(
        presupuesto_id=presupuesto.id,
        tipo=TipoPago.PARTICULAR,
        medio_pago=MedioPago.MERCADOPAGO,
        estado=EstadoPago.PARCIAL,
        cantidad_cuotas=len(cuotas_spec),
        monto_usd=monto_total,
        descuento_cupon_usd=Decimal("0.00"),
        anulado=False,
        mp_external_reference=f"{PREFIJO_REF}{etiqueta}:{uuid4().hex[:12]}",
    )
    db.session.add(pago)
    db.session.flush()

    cuotas: list[Cuota] = []
    ahora = datetime.now()
    for numero, monto, vence, estado, detalle in cuotas_spec:
        c = Cuota(
            pago_id=pago.id,
            numero_cuota=numero,
            monto_usd=monto,
            fecha_vencimiento=vence,
            estado=estado,
            mp_payment_id=f"seed-pay-{pago.id}-{numero}" if estado == EstadoCuota.PAGADA else None,
            mp_status_detail=detalle,
            pagada_en=ahora if estado == EstadoCuota.PAGADA else None,
        )
        db.session.add(c)
        cuotas.append(c)
    db.session.flush()
    return estudio, cuotas


def cargar_ejemplos_mercadopago(email: str = EMAIL_DEFAULT) -> dict:
    app = create_app()
    hoy = date.today()

    with app.app_context():
        create_tables()
        email_norm = email.strip().lower()
        usuario = db.session.scalar(select(Usuario).where(Usuario.email == email_norm))
        if usuario is None:
            sys.exit(f"No existe ningun usuario con el mail '{email_norm}'.")

        paciente = db.session.scalar(select(Paciente).where(Paciente.usuario_id == usuario.id))
        if paciente is None:
            sys.exit(f"El usuario '{email_norm}' no tiene perfil de Paciente asociado.")

        admin = db.session.scalar(select(Usuario).where(Usuario.rol == Rol.ADMINISTRATIVO))
        if admin is None:
            admin = usuario

        patologia_id = paciente.diagnostico_presuntivo_id
        if patologia_id is None:
            pat = db.session.scalar(select(Patologia).order_by(Patologia.id.asc()))
            if pat is None:
                pat = Patologia(nombre="Enfermedad de Fabry", descripcion="Patologia lisosomal.")
                db.session.add(pat)
                db.session.flush()
            patologia_id = pat.id

        cotizacion = _asegurar_cotizacion()
        _limpiar_casos_previos(paciente.id)

        # Caso 1: Estudio en Creado con presupuesto listo para iniciar pago (1 pago o cuotas)
        est_nuevo = _buscar_estudio_sin_pago(paciente.id)
        if est_nuevo is None:
            est_nuevo = Estudio(
                paciente_id=paciente.id,
                medico_id=paciente.medico_id,
                patologia_sospechada_id=patologia_id,
                estado=EstadoEstudio.CREADO,
            )
            db.session.add(est_nuevo)
            db.session.flush()
            db.session.add(
                Presupuesto(
                    estudio_id=est_nuevo.id,
                    emitido_por_id=admin.id,
                    cantidad_genes=5,
                    monto_total_usd=Decimal("500.00"),
                )
            )
            db.session.flush()

        # Caso 2: Plan 3 cuotas (cuota #1 pagada, #2 y #3 pendientes)
        est_parcial, cuotas_parcial = _crear_estudio_con_plan(
            paciente=paciente,
            admin_id=admin.id,
            patologia_id=patologia_id,
            monto_total=Decimal("300.00"),
            etiqueta="parcial",
            cuotas_spec=[
                (1, Decimal("100.00"), hoy - timedelta(days=30), EstadoCuota.PAGADA, "accredited"),
                (2, Decimal("100.00"), hoy + timedelta(days=15), EstadoCuota.PENDIENTE, None),
                (3, Decimal("100.00"), hoy + timedelta(days=45), EstadoCuota.PENDIENTE, None),
            ],
        )

        # Caso 3: Plan 3 cuotas (cuota #1 pagada, #2 vencida, #3 rechazada para reintentar)
        est_venc_rech, cuotas_venc_rech = _crear_estudio_con_plan(
            paciente=paciente,
            admin_id=admin.id,
            patologia_id=patologia_id,
            monto_total=Decimal("300.00"),
            etiqueta="vencida-rechazada",
            cuotas_spec=[
                (1, Decimal("100.00"), hoy - timedelta(days=40), EstadoCuota.PAGADA, "accredited"),
                (2, Decimal("100.00"), hoy - timedelta(days=10), EstadoCuota.VENCIDA, None),
                (
                    3,
                    Decimal("100.00"),
                    hoy + timedelta(days=20),
                    EstadoCuota.RECHAZADA,
                    "cc_rejected_other_reason",
                ),
            ],
        )

        # Caso 4: Plan 2 cuotas (cuota #2 pendiente con vencimiento ayer -> probar CLI vencimientos)
        est_job, cuotas_job = _crear_estudio_con_plan(
            paciente=paciente,
            admin_id=admin.id,
            patologia_id=patologia_id,
            monto_total=Decimal("200.00"),
            etiqueta="job-vencimiento",
            cuotas_spec=[
                (1, Decimal("100.00"), hoy - timedelta(days=31), EstadoCuota.PAGADA, "accredited"),
                (2, Decimal("100.00"), hoy - timedelta(days=1), EstadoCuota.PENDIENTE, None),
            ],
        )

        db.session.commit()

        return {
            "email": usuario.email,
            "cotizacion_usd_ars": cotizacion,
            "casos": [
                {
                    "estudio_id": est_nuevo.id,
                    "descripcion": "Nuevo pago particular (USD 500.00, sin pago: elegir 1 pago o 3/6/12 cuotas)",
                    "cuotas": [],
                },
                {
                    "estudio_id": est_parcial.id,
                    "descripcion": "Plan 3 cuotas PARCIAL (USD 300.00: #1 pagada, #2 y #3 pendientes)",
                    "cuotas": [(c.id, c.numero_cuota, c.estado.value) for c in cuotas_parcial],
                },
                {
                    "estudio_id": est_venc_rech.id,
                    "descripcion": "Plan 3 cuotas PARCIAL (USD 300.00: #1 pagada, #2 vencida, #3 rechazada)",
                    "cuotas": [(c.id, c.numero_cuota, c.estado.value) for c in cuotas_venc_rech],
                },
                {
                    "estudio_id": est_job.id,
                    "descripcion": "Plan 2 cuotas PARCIAL (USD 200.00: #2 pendiente vencida ayer, para probar CLI)",
                    "cuotas": [(c.id, c.numero_cuota, c.estado.value) for c in cuotas_job],
                },
            ],
        }


if __name__ == "__main__":
    email_arg = sys.argv[1] if len(sys.argv) > 1 else EMAIL_DEFAULT
    res = cargar_ejemplos_mercadopago(email_arg)
    print(f"Ejemplos de MercadoPago cargados para {res['email']} (cotizacion_usd_ars={res['cotizacion_usd_ars']}):")
    for caso in res["casos"]:
        print(f" - Estudio #{caso['estudio_id']} (/paciente/estudios/{caso['estudio_id']}/pago): {caso['descripcion']}")
        for cid, num, est in caso["cuotas"]:
            print(f"     · Cuota #{num} (cuota_id={cid}) -> {est}")
