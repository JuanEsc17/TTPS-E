"""Script de casos de prueba manual del Escenario 06 (Pagar un estudio particular).

Uso (desde backend/): poetry run python scripts/seed_pagos.py
Despues: backend normal (poetry run flask --app main run), con la API de cupones y MercadoPago REALES.

- Los cupones de 20% y 100% se crean y asignan por la API de cupones real (gerente -> medico -> paciente),
  igual que en la UI. Requiere CUPONES_API_KEY en el .env.
- La API admite UN solo cupon por paciente (aunque este usado): por eso el caso 100% es de otro paciente,
  y los dos pacientes se recrean con ids nuevos en cada corrida.
- Los cupones "usado" y "vencido" son solo locales: el sistema los rechaza antes de consultar la API.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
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
from src.core.services import cupon_service
from src.core.services.economia_service import _armar_plan_cuotas
from src.core.services.excepciones import ErrorDominio
from src.core.services.seguridad import hashear_password, sha256_hex

PASSWORD_DEFAULT = "Clave1234"
DISPOSITIVOS_POR_DEFECTO = ("pc-lab", "pc-oficina")
EMAIL_PACIENTE = "seed.pago@exoma.test"
EMAIL_GERENTE = "gerente@lab.com"      # el de seed_roles: gerente registrado en la API del grupo
MATRICULA_GERENTE = "MN-20002"

# clave -> (email, nombre, apellido, telefono, dni)
PACIENTES = {
    "principal": (EMAIL_PACIENTE, "Paula", "Gimenez", "2215600010", "62200601"),
    "cupon100": ("seed.pago100@exoma.test", "Marcos", "Luna", "2215600011", "62200602"),
}

# (paciente, descuento): se crean y asignan en la API de cupones real
CUPONES_API = [("principal", 20), ("cupon100", 100)]

# Solo locales, para los casos de rechazo (el sistema los frena sin llamar a la API)
CUPONES_LOCALES: list[dict] = [
    {"codigo": "SEEDPAGOUSADO", "descuento": "20.00", "usado": True, "vence_en_dias": 30},
    {"codigo": "SEEDPAGOVENCIDO", "descuento": "20.00", "usado": False, "vence_en_dias": -1},
]

# Cada caso cubre un camino distinto de la pantalla de pago.
CASOS: list[dict] = [
    {"paciente": "principal", "monto": "500.00", "pago": None, "ausencias": 0,
     "prueba": "Pagar en 1 pago o en 3/6/12 cuotas"},
    {"paciente": "principal", "monto": "590.00", "pago": None, "ausencias": 0,
     "prueba": "Cupon 20%: 590 - 118 = 472, prorrateado"},
    {"paciente": "cupon100", "monto": "500.00", "pago": None, "ausencias": 0,
     "prueba": "Cupon 100%: queda pagado sin MercadoPago"},
    {"paciente": "principal", "monto": None, "pago": None, "ausencias": 0,
     "prueba": "Sin presupuesto: la pantalla lo avisa"},
    {"paciente": "principal", "monto": "500.00", "pago": "pendiente", "ausencias": 0,
     "prueba": "Checkout abandonado: aviso y el plan nuevo lo reemplaza"},
    {"paciente": "principal", "monto": "600.00", "pago": "parcial", "ausencias": 0,
     "prueba": "Cuota 1 pagada: 'Tu pago esta registrado' + Sacar turno"},
    {"paciente": "principal", "monto": "500.00", "pago": "anulado", "ausencias": 5,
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


def _asegurar_medico(usuario: Usuario, matricula: str) -> Medico:
    medico = db.session.scalar(select(Medico).where(Medico.usuario_id == usuario.id))
    if medico is None:
        ocupada = db.session.scalar(select(Medico.id).where(Medico.matricula == matricula))
        medico = Medico(usuario_id=usuario.id, matricula=matricula if ocupada is None else f"MN-{56000 + usuario.id}")
        db.session.add(medico)
        db.session.flush()
    return medico


def _borrar_previos(usuario: Usuario) -> None:
    """Borra el perfil Paciente anterior (no el Usuario): estudios, pagos, cuotas, cupones y avisos."""
    paciente = db.session.scalar(select(Paciente).where(Paciente.usuario_id == usuario.id))
    if paciente is not None:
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
        db.session.execute(delete(Cupon).where(Cupon.paciente_id == paciente.id))
        # Borrado en SQL (sin cargar relaciones del ORM): la BD resuelve las FK con ondelete
        db.session.execute(delete(Paciente).where(Paciente.id == paciente.id))
        db.session.expunge(paciente)
    db.session.execute(delete(Aviso).where(Aviso.usuario_id == usuario.id))
    db.session.execute(delete(Cupon).where(Cupon.codigo.in_([c["codigo"] for c in CUPONES_LOCALES])))
    db.session.flush()


def _crear_paciente(usuario: Usuario, dni: str, medico: Medico, patologia_id: int) -> Paciente:
    dni_ocupado = db.session.scalar(select(Paciente.id).where(Paciente.dni == dni))
    paciente = Paciente(
        usuario_id=usuario.id, medico_id=medico.id,
        dni=dni if dni_ocupado is None else f"89{usuario.id:06d}",
        fecha_nacimiento=date(1992, 6, 8), diagnostico_presuntivo_id=patologia_id,
        historia_clinica="Paciente semilla para pruebas de pagos.", tipo_sospecha="clinica",
    )
    db.session.add(paciente)
    db.session.flush()
    return paciente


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


def _cargar_cupones_api(u_gerente: Usuario, u_medico: Usuario, medico: Medico,
                        pacientes_ids: dict[str, int]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Recorrido real del Esc. 29/30: el gerente crea el cupon, lo pasa al medico y el medico al paciente."""
    cupones: dict[str, dict[str, Any]] = {}
    errores: list[str] = []
    for clave, descuento in CUPONES_API:
        try:
            cupon = cupon_service.crear_cupones(
                gerente_usuario_id=u_gerente.id, descuento_porcentaje=descuento, cantidad=1)[0]
            cupon_service.asignar_cupon_a_medico(
                gerente_usuario_id=u_gerente.id, cupon_id=cupon["id"], medico_id=medico.id)
            cupones[clave] = cupon_service.asignar_cupon_a_paciente(
                medico_usuario_id=u_medico.id, cupon_id=cupon["id"], paciente_id=pacientes_ids[clave])
        except ErrorDominio as exc:
            db.session.rollback()
            errores.append(f"Cupon {descuento}% -> {exc.codigo}: {exc.mensaje}")
    return cupones, errores


def cargar_casos_pago() -> dict[str, Any]:
    app = create_app()
    ahora = datetime.now(UTC).replace(tzinfo=None)

    with app.app_context():
        create_tables()
        hashes = {sha256_hex(d) for d in DISPOSITIVOS_POR_DEFECTO}

        u_admin = _asegurar_usuario(
            "administrativo@lab.com", Rol.ADMINISTRATIVO, "Personal", "Administrativo", "2215100002")
        u_med = _asegurar_usuario(
            "medico.pago.seed@exoma.test", Rol.MEDICO, "Laura", "Mendez", "2215200006")
        medico = _asegurar_medico(u_med, "MN-56006")
        u_gerente = _asegurar_usuario(EMAIL_GERENTE, Rol.GERENTE_MEDICO, "Gerente", "Medico", "2215100004")
        _asegurar_medico(u_gerente, MATRICULA_GERENTE)
        patologia = _asegurar_patologia("Enfermedad de Fabry", "Patologia lisosomal de almacenamiento.")
        for u in (u_admin, u_med, u_gerente):
            _asegurar_dispositivos(u, hashes, ahora)

        # Pacientes recreados con ids nuevos (la API no admite un 2do cupon para el mismo paciente)
        pacientes: dict[str, Paciente] = {}
        for clave, (email, nombre, apellido, telefono, dni) in PACIENTES.items():
            usuario = _asegurar_usuario(email, Rol.PACIENTE, nombre, apellido, telefono)
            _borrar_previos(usuario)
            pacientes[clave] = _crear_paciente(usuario, dni, medico, patologia.id)
            _asegurar_dispositivos(usuario, hashes, ahora)

        resumen: list[dict] = []
        for caso in CASOS:
            paciente = pacientes[caso["paciente"]]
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
            resumen.append({"estudio_id": estudio.id, "monto": caso["monto"], "prueba": caso["prueba"],
                            "email": PACIENTES[caso["paciente"]][0]})

        pacientes_ids = {clave: p.id for clave, p in pacientes.items()}
        db.session.commit()   # usuarios, pacientes y estudios quedan aunque falle la API

        # Primero los de la API: si ya hubiera un cupon local, el sistema no dejaria asignarle otro
        cupones_api, errores = _cargar_cupones_api(u_gerente, u_med, medico, pacientes_ids)

        for cup in CUPONES_LOCALES:
            db.session.add(Cupon(
                codigo=cup["codigo"],
                descuento_porcentaje=Decimal(cup["descuento"]),
                gerente_id=medico.id,
                medico_id=medico.id,
                paciente_id=pacientes_ids["principal"],
                usado=cup["usado"],
                usado_en=ahora if cup["usado"] else None,
                vigente_hasta=ahora + timedelta(days=cup["vence_en_dias"]),
            ))
        db.session.commit()

    return {"casos": resumen, "cupones_api": cupones_api, "errores": errores}


if __name__ == "__main__":
    r = cargar_casos_pago()
    print(f"Password de todos: {PASSWORD_DEFAULT}")
    print("En el navegador: localStorage.setItem('exoma_dispositivo_id', 'pc-lab')")
    print("Backend normal (API de cupones y MercadoPago reales): poetry run flask --app main run\n")
    print("Cupones (API real):")
    for clave, descuento in CUPONES_API:
        cupon = r["cupones_api"].get(clave)
        codigo = cupon["codigo"] if cupon else "(no se pudo crear, ver errores)"
        print(f" - {codigo}  {descuento}%  -> {PACIENTES[clave][0]}")
    print("Cupones (solo locales, para rechazos): SEEDPAGOUSADO (usado), SEEDPAGOVENCIDO (vencido) "
          f"-> {EMAIL_PACIENTE}\n")
    for f in r["casos"]:
        monto = f"USD {f['monto']}" if f["monto"] else "sin presupuesto"
        print(f" - Estudio #{f['estudio_id']} | {f['email']} | {monto} | {f['prueba']}")
    for e in r["errores"]:
        print(f"[ERROR] {e}")
