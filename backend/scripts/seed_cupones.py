"""Script de prueba manual de cupones (Escenarios 29 y 30) contra la API de cupones REAL.

Uso (desde backend/): poetry run python scripts/seed_cupones.py

- Crea 4 cupones nuevos en la API (via cupon_service, igual que la UI) y asigna 3 a medicos.
- Recrea los pacientes semilla con ids nuevos: la API admite un solo cupon por paciente
  (aunque este usado), asi que con los ids viejos no se podria volver a probar.
- Requiere CUPONES_API_KEY en el .env. Si la API falla, quedan cargados igual usuarios y pacientes.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from seed_pagos import (
    DISPOSITIVOS_POR_DEFECTO,
    PASSWORD_DEFAULT,
    _asegurar_dispositivos,
    _asegurar_patologia,
    _asegurar_usuario,
)
from sqlalchemy import delete, select
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Aviso,
    Cuota,
    Cupon,
    EntidadAuditable,
    EstadoEstudio,
    Estudio,
    Medico,
    Paciente,
    Pago,
    Presupuesto,
    RegistroModificacion,
    Rol,
    Turno,
    Usuario,
)
from src.core.services import cupon_service
from src.core.services.excepciones import ErrorDominio
from src.core.services.seguridad import sha256_hex

EMAIL_GERENTE = "gerente@lab.com"          # el de seed_roles: es el gerente registrado en la API del grupo
MATRICULA_GERENTE = "MN-20002"
EMAIL_MEDICO = "medico.cupon.seed@exoma.test"
MATRICULA_MEDICO = "MN-57001"
DESCUENTO = 15
CANTIDAD = 4
MONTO_PRESUPUESTO = Decimal("500.00")
DESCUENTO_PAGO = 100   # 100%: se paga sin MercadoPago y se canjea al instante en la API

# (email, nombre, apellido, telefono, dni, de quien es el alta, extra)
#   extra = "estudio": estudio del medico semilla (vinculo por estudio, TC-12)
#   extra = "pago": estudio del medico semilla CON presupuesto + cupon ya asignado (recorrido completo)
PACIENTES = [
    ("pac.cupon.alta@exoma.test", "Lucia", "Ferreyra", "2215700001", "63000001", "medico", None),
    ("pac.cupon.estudio@exoma.test", "Tomas", "Acosta", "2215700002", "63000002", "gerente", "estudio"),
    ("pac.cupon.gerente@exoma.test", "Julieta", "Sosa", "2215700003", "63000003", "gerente", None),
    ("pac.cupon.pago@exoma.test", "Valentina", "Paz", "2215700004", "63000004", "medico", "pago"),
]


def _asegurar_medico(usuario: Usuario, matricula: str) -> Medico:
    medico = db.session.scalar(select(Medico).where(Medico.usuario_id == usuario.id))
    if medico is None:
        ocupada = db.session.scalar(select(Medico.id).where(Medico.matricula == matricula))
        medico = Medico(usuario_id=usuario.id, matricula=matricula if ocupada is None else f"MN-{57000 + usuario.id}")
        db.session.add(medico)
        db.session.flush()
    return medico


def _borrar_paciente_semilla(usuario: Usuario) -> None:
    """Borra el perfil Paciente (no el Usuario) con lo que se le haya cargado probando en la UI."""
    paciente = db.session.scalar(select(Paciente).where(Paciente.usuario_id == usuario.id))
    if paciente is None:
        return
    for est in list(db.session.scalars(select(Estudio).where(Estudio.paciente_id == paciente.id))):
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
    db.session.execute(delete(Aviso).where(Aviso.usuario_id == usuario.id))
    # Borrado en SQL (sin cargar relaciones del ORM): la BD resuelve las FK con ondelete
    db.session.execute(delete(Paciente).where(Paciente.id == paciente.id))
    db.session.expunge(paciente)
    db.session.flush()


def _crear_paciente(usuario: Usuario, dni: str, medico_alta: Medico, patologia_id: int) -> Paciente:
    dni_ocupado = db.session.scalar(select(Paciente.id).where(Paciente.dni == dni))
    paciente = Paciente(
        usuario_id=usuario.id, medico_id=medico_alta.id,
        dni=dni if dni_ocupado is None else f"88{usuario.id:06d}",
        fecha_nacimiento=date(1990, 3, 15), diagnostico_presuntivo_id=patologia_id,
        historia_clinica="Paciente semilla para pruebas de cupones.", tipo_sospecha="clinica",
    )
    db.session.add(paciente)
    db.session.flush()
    return paciente


def _cargar_cupones(u_gerente: Usuario, gerente: Medico, medico: Medico) -> tuple[list[dict[str, Any]], list[str]]:
    """Crea los cupones en la API y asigna: 1 disponible, 2 al medico semilla, 1 al propio gerente."""
    errores: list[str] = []
    try:
        creados = cupon_service.crear_cupones(
            gerente_usuario_id=u_gerente.id, descuento_porcentaje=DESCUENTO, cantidad=CANTIDAD)
    except ErrorDominio as exc:
        db.session.rollback()
        return [], [f"Crear cupones -> {exc.codigo}: {exc.mensaje}"]

    destinos = [None, medico.id, medico.id, gerente.id]
    cupones = []
    for cupon, medico_id in zip(creados, destinos, strict=False):
        if medico_id is not None:
            try:
                cupon = cupon_service.asignar_cupon_a_medico(
                    gerente_usuario_id=u_gerente.id, cupon_id=cupon["id"], medico_id=medico_id)
            except ErrorDominio as exc:
                db.session.rollback()
                errores.append(f"Asignar {cupon['codigo']} -> {exc.codigo}: {exc.mensaje}")
        cupones.append(cupon)
    return cupones, errores


def _cargar_recorrido_pago(u_gerente: Usuario, u_medico: Usuario, medico: Medico,
                           paciente_id: int) -> tuple[dict[str, Any] | None, list[str]]:
    """Recorrido completo por la API real: gerente crea el cupon -> medico -> paciente con presupuesto."""
    try:
        cupon = cupon_service.crear_cupones(
            gerente_usuario_id=u_gerente.id, descuento_porcentaje=DESCUENTO_PAGO, cantidad=1)[0]
        cupon_service.asignar_cupon_a_medico(
            gerente_usuario_id=u_gerente.id, cupon_id=cupon["id"], medico_id=medico.id)
        cupon = cupon_service.asignar_cupon_a_paciente(
            medico_usuario_id=u_medico.id, cupon_id=cupon["id"], paciente_id=paciente_id)
    except ErrorDominio as exc:
        db.session.rollback()
        return None, [f"Recorrido de pago -> {exc.codigo}: {exc.mensaje}"]
    return cupon, []


def cargar_casos_cupones() -> dict[str, Any]:
    app = create_app()
    ahora = datetime.now(UTC).replace(tzinfo=None)

    with app.app_context():
        create_tables()
        hashes = {sha256_hex(d) for d in DISPOSITIVOS_POR_DEFECTO}

        u_gerente = _asegurar_usuario(EMAIL_GERENTE, Rol.GERENTE_MEDICO, "Gerente", "Medico", "2215100004")
        gerente = _asegurar_medico(u_gerente, MATRICULA_GERENTE)
        u_medico = _asegurar_usuario(EMAIL_MEDICO, Rol.MEDICO, "Monica", "Rios", "2215200007")
        medico = _asegurar_medico(u_medico, MATRICULA_MEDICO)
        u_admin = _asegurar_usuario(
            "administrativo@lab.com", Rol.ADMINISTRATIVO, "Personal", "Administrativo", "2215100002")
        patologia = _asegurar_patologia("Enfermedad de Fabry", "Patologia lisosomal de almacenamiento.")

        pacientes = []
        paciente_pago_id = estudio_pago_id = None
        for email, nombre, apellido, telefono, dni, alta, extra in PACIENTES:
            usuario = _asegurar_usuario(email, Rol.PACIENTE, nombre, apellido, telefono)
            _borrar_paciente_semilla(usuario)
            paciente = _crear_paciente(usuario, dni, medico if alta == "medico" else gerente, patologia.id)
            if extra in ("estudio", "pago"):
                estudio = Estudio(paciente_id=paciente.id, medico_id=medico.id,
                                  patologia_sospechada_id=patologia.id, estado=EstadoEstudio.CREADO)
                db.session.add(estudio)
                db.session.flush()
                if extra == "pago":   # presupuesto emitido (Esc. 03) para poder pagar (Esc. 06)
                    db.session.add(Presupuesto(estudio_id=estudio.id, emitido_por_id=u_admin.id,
                                               cantidad_genes=4, monto_total_usd=MONTO_PRESUPUESTO))
                    paciente_pago_id, estudio_pago_id = paciente.id, estudio.id
            pacientes.append((email, paciente.id, alta, extra))
            _asegurar_dispositivos(usuario, hashes, ahora)

        for u in (u_gerente, u_medico, u_admin):
            _asegurar_dispositivos(u, hashes, ahora)
        db.session.commit()   # usuarios y pacientes quedan aunque falle la API

        cupones, errores = _cargar_cupones(u_gerente, gerente, medico)
        cupon_pago, errores_pago = _cargar_recorrido_pago(u_gerente, u_medico, medico, paciente_pago_id)
        return {"pacientes": pacientes, "cupones": cupones, "errores": errores + errores_pago,
                "medico_id": medico.id, "gerente_id": gerente.id,
                "cupon_pago": cupon_pago, "estudio_pago_id": estudio_pago_id}


if __name__ == "__main__":
    r = cargar_casos_cupones()
    print(f"Password de todos: {PASSWORD_DEFAULT}")
    print("En el navegador: localStorage.setItem('exoma_dispositivo_id', 'pc-lab')\n")
    print(f"Gerente: {EMAIL_GERENTE}  (medico_id={r['gerente_id']})")
    print(f"Medico:  {EMAIL_MEDICO}  (medico_id={r['medico_id']})")
    descripcion_extra = {
        None: "",
        "estudio": " + estudio del medico semilla",
        "pago": f" + estudio #{r['estudio_pago_id']} con presupuesto USD {MONTO_PRESUPUESTO}",
    }
    for email, pid, alta, extra in r["pacientes"]:
        quien = "medico semilla" if alta == "medico" else "gerente"
        print(f"Paciente {email}  (paciente_id={pid}, alta del {quien}{descripcion_extra[extra]})")
    print("\nCupones creados en la API:")
    for c in r["cupones"]:
        print(f" - {c['codigo']}  {c['descuento_porcentaje']}%  estado={c['estado']}  medico_id={c['medico_id']}")
    for e in r["errores"]:
        print(f"[ERROR] {e}")
    print("\nPara probar:")
    print(" 1. Gerente -> Cartera de cupones: asignar el 'disponible' a un medico; asignar el suyo a pac.cupon.gerente.")
    print(" 2. Medico semilla -> Cupones: asignar a pac.cupon.alta y a pac.cupon.estudio.")
    print(" 3. Paciente -> Mis cupones: ver el codigo; usarlo al pagar.")
    if r["cupon_pago"]:
        c = r["cupon_pago"]
        print("\nRecorrido completo (cupon ya asignado gerente -> medico -> paciente en la API real):")
        print(f" 1. Entrar como pac.cupon.pago@exoma.test -> Mis cupones: aparece {c['codigo']} ({DESCUENTO_PAGO}%).")
        print(f" 2. Ir a /paciente/estudios/{r['estudio_pago_id']}/pago, elegir el cupon y Continuar.")
        print("    Con 100% no pasa por MercadoPago: queda pagado y se canjea en la API de cupones.")
        print(" 3. Volver a Mis cupones: ya no aparece (cupones.usado = True).")
