"""Script idempotente con casos de prueba manual del Escenario 06 (Pagar un estudio particular).

Uso (desde backend/): poetry run python scripts/seed_pagos.py
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import delete, select
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Aviso,
    Cuota,
    Cupon,
    DispositivoConocido,
    EntidadAuditable,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    Estudio,
    Medico,
    MedioPago,
    Paciente,
    Pago,
    Patologia,
    Presupuesto,
    RegistroModificacion,
    Rol,
    TipoPago,
    Turno,
    Usuario,
)
from src.core.services.economia_service import _armar_plan_cuotas
from src.core.services.seguridad import hashear_password, sha256_hex

PASSWORD_DEFAULT = "Clave1234"
DISPOSITIVOS_POR_DEFECTO = ("pc-lab", "pc-oficina")
EMAIL_PACIENTE = "seed.pago@exoma.test"

CUPONES: list[dict] = [
    {"codigo": "SEEDPAGO20", "descuento": "20.00", "usado": False, "vence_en_dias": 30},
    {"codigo": "SEEDPAGO100", "descuento": "100.00", "usado": False, "vence_en_dias": 30},
    {"codigo": "SEEDPAGOUSADO", "descuento": "20.00", "usado": True, "vence_en_dias": 30},
    {"codigo": "SEEDPAGOVENCIDO", "descuento": "20.00", "usado": False, "vence_en_dias": -1},
]

# Cada caso cubre un camino distinto de la pantalla de pago.
CASOS: list[dict] = [
    {"monto": "500.00", "pago": None, "ausencias": 0,
     "prueba": "Pagar en 1 pago o en 3/6/12 cuotas"},
    {"monto": "590.00", "pago": None, "ausencias": 0,
     "prueba": "Cupon SEEDPAGO20: 590 - 118 = 472, prorrateado"},
    {"monto": "500.00", "pago": None, "ausencias": 0,
     "prueba": "Cupon SEEDPAGO100: queda pagado sin MercadoPago"},
    {"monto": None, "pago": None, "ausencias": 0,
     "prueba": "Sin presupuesto: la pantalla lo avisa"},
    {"monto": "500.00", "pago": "pendiente", "ausencias": 0,
     "prueba": "Checkout abandonado: aviso y el plan nuevo lo reemplaza"},
    {"monto": "600.00", "pago": "parcial", "ausencias": 0,
     "prueba": "Cuota 1 pagada: 'Tu pago esta registrado' + Sacar turno"},
    {"monto": "500.00", "pago": "anulado", "ausencias": 5,
     "prueba": "Perdio el pago por 5 ausencias: pagar de nuevo (al aprobar, ausencias vuelve a 0)"},
]


def _asegurar_usuario(email: str, rol: Rol, nombre: str, apellido: str, telefono: str) -> Usuario:
    usuario = db.session.scalar(select(Usuario).where(Usuario.email == email))
    if usuario is None:
        usuario = Usuario(
            email=email, password_hash=hashear_password(PASSWORD_DEFAULT), rol=rol,
            nombre=nombre, apellido=apellido, telefono=telefono, debe_cambiar_password=False,
        )
        db.session.add(usuario)
        db.session.flush()
    else:
        usuario.password_hash = hashear_password(PASSWORD_DEFAULT)
        usuario.debe_cambiar_password = False
    return usuario


def _asegurar_dispositivos(usuario: Usuario, hashes: set[str], ahora: datetime) -> None:
    """Registra pc-lab / pc-oficina como conocidos para entrar sin codigo por mail."""
    existentes = set(db.session.scalars(
        select(DispositivoConocido.identificador).where(DispositivoConocido.usuario_id == usuario.id)
    ).all())
    for disp_hash in sorted(hashes - existentes):
        db.session.add(DispositivoConocido(usuario_id=usuario.id, identificador=disp_hash, ultimo_acceso=ahora))


def _asegurar_patologia(nombre: str, descripcion: str) -> Patologia:
    pat = db.session.scalar(select(Patologia).where(Patologia.nombre == nombre))
    if pat is None:
        pat = Patologia(nombre=nombre, descripcion=descripcion)
        db.session.add(pat)
        db.session.flush()
    return pat


def _borrar_previos(paciente: Paciente) -> None:
    """Limpieza idempotente: estudios del paciente semilla, sus pagos/cuotas y los cupones semilla."""
    for est in list(db.session.scalars(select(Estudio).where(Estudio.paciente_id == paciente.id)).all()):
        db.session.execute(delete(RegistroModificacion).where(
            RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
            RegistroModificacion.entidad_id == est.id,
        ))
        db.session.execute(delete(Turno).where(Turno.estudio_id == est.id))
        presupuesto = db.session.scalar(select(Presupuesto).where(Presupuesto.estudio_id == est.id))
        if presupuesto is not None:
            pagos_ids = select(Pago.id).where(Pago.presupuesto_id == presupuesto.id)
            db.session.execute(delete(Cuota).where(Cuota.pago_id.in_(pagos_ids)))
            db.session.execute(delete(Pago).where(Pago.presupuesto_id == presupuesto.id))
            db.session.delete(presupuesto)
        db.session.delete(est)
    db.session.flush()
    db.session.execute(delete(Cupon).where(Cupon.codigo.in_([c["codigo"] for c in CUPONES])))
    db.session.flush()


def _crear_pago(presupuesto: Presupuesto, estudio: Estudio, tipo_caso: str) -> None:
    """pendiente: 3 cuotas sin pagar | parcial: 3 cuotas, la 1 pagada | anulado: perdido por ausencias."""
    if tipo_caso == "pendiente":
        estado, cantidad, anulado, pagadas = EstadoPago.PENDIENTE, 3, False, 0
    elif tipo_caso == "parcial":
        estado, cantidad, anulado, pagadas = EstadoPago.PARCIAL, 3, False, 1
    else:
        estado, cantidad, anulado, pagadas = EstadoPago.PAGADO, 1, True, 1

    pago = Pago(
        presupuesto_id=presupuesto.id,
        tipo=TipoPago.PARTICULAR,
        medio_pago=MedioPago.MERCADOPAGO,
        estado=estado,
        cantidad_cuotas=cantidad,
        monto_usd=presupuesto.monto_total_usd,
        descuento_cupon_usd=Decimal("0.00"),
        anulado=anulado,
        mp_external_reference=f"seed:estudio:{estudio.id}:pago:{uuid4().hex}",
    )
    db.session.add(pago)
    db.session.flush()
    for numero, monto, vence in _armar_plan_cuotas(presupuesto.monto_total_usd, cantidad, date.today()):
        pagada = numero <= pagadas
        db.session.add(Cuota(
            pago_id=pago.id, numero_cuota=numero, monto_usd=monto, fecha_vencimiento=vence,
            estado=EstadoCuota.PAGADA if pagada else EstadoCuota.PENDIENTE,
            pagada_en=datetime.now() if pagada else None,
        ))


def cargar_casos_pago() -> list[dict]:
    app = create_app()
    ahora = datetime.now(UTC).replace(tzinfo=None)
    resumen: list[dict] = []

    with app.app_context():
        create_tables()
        hashes = {sha256_hex(d) for d in DISPOSITIVOS_POR_DEFECTO}

        u_admin = _asegurar_usuario(
            "administrativo@lab.com", Rol.ADMINISTRATIVO, "Personal", "Administrativo", "2215100002")
        u_med = _asegurar_usuario(
            "medico.pago.seed@exoma.test", Rol.MEDICO, "Laura", "Mendez", "2215200006")
        medico = db.session.scalar(select(Medico).where(Medico.usuario_id == u_med.id))
        if medico is None:
            medico = Medico(usuario_id=u_med.id, matricula="MN-56006")
            db.session.add(medico)
            db.session.flush()

        patologia = _asegurar_patologia("Enfermedad de Fabry", "Patologia lisosomal de almacenamiento.")
        u_pac = _asegurar_usuario(EMAIL_PACIENTE, Rol.PACIENTE, "Paula", "Gimenez", "2215600010")
        for u in (u_admin, u_med, u_pac):
            _asegurar_dispositivos(u, hashes, ahora)

        paciente = db.session.scalar(select(Paciente).where(Paciente.usuario_id == u_pac.id))
        if paciente is None:
            dni_ocupado = db.session.scalar(select(Paciente.id).where(Paciente.dni == "62200601"))
            paciente = Paciente(
                usuario_id=u_pac.id, medico_id=medico.id,
                dni="62200601" if dni_ocupado is None else f"89{u_pac.id:06d}",
                fecha_nacimiento=date(1992, 6, 8), diagnostico_presuntivo_id=patologia.id,
                historia_clinica="Paciente semilla para pruebas de pagos.", tipo_sospecha="clinica",
            )
            db.session.add(paciente)
            db.session.flush()

        db.session.execute(delete(Aviso).where(Aviso.usuario_id == u_pac.id))
        _borrar_previos(paciente)

        for cup in CUPONES:
            db.session.add(Cupon(
                codigo=cup["codigo"],
                descuento_porcentaje=Decimal(cup["descuento"]),
                gerente_id=medico.id,
                medico_id=medico.id,
                paciente_id=paciente.id,
                usado=cup["usado"],
                usado_en=ahora if cup["usado"] else None,
                vigente_hasta=ahora + timedelta(days=cup["vence_en_dias"]),
            ))

        for caso in CASOS:
            estudio = Estudio(
                paciente_id=paciente.id, medico_id=medico.id, patologia_sospechada_id=patologia.id,
                estado=EstadoEstudio.CREADO, es_pompe_urgente=False, ausencias=caso["ausencias"],
            )
            db.session.add(estudio)
            db.session.flush()
            if caso["monto"] is not None:
                presupuesto = Presupuesto(
                    estudio_id=estudio.id, emitido_por_id=u_admin.id,
                    cantidad_genes=4, monto_total_usd=Decimal(caso["monto"]),
                )
                db.session.add(presupuesto)
                db.session.flush()
                if caso["pago"]:
                    _crear_pago(presupuesto, estudio, caso["pago"])
            resumen.append({"estudio_id": estudio.id, "monto": caso["monto"], "prueba": caso["prueba"]})

        db.session.commit()
    return resumen


if __name__ == "__main__":
    filas = cargar_casos_pago()
    print(f"Paciente: {EMAIL_PACIENTE} / {PASSWORD_DEFAULT}")
    print("En el navegador: localStorage.setItem('exoma_dispositivo_id', 'pc-lab')")
    print("Cupones: SEEDPAGO20 (20%), SEEDPAGO100 (100%), SEEDPAGOUSADO (usado), SEEDPAGOVENCIDO (vencido)")
    for f in filas:
        monto = f"USD {f['monto']}" if f["monto"] else "sin presupuesto"
        print(f" - Estudio #{f['estudio_id']} | {monto} | {f['prueba']}")