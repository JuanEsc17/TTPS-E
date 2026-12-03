"""Script de prueba manual de cupones (Escenarios 29 y 30) contra la API de cupones REAL.

Uso (desde backend/): poetry run python scripts/seed_cupones.py

- Crea 4 cupones nuevos en la API (via cupon_service, igual que la UI) y asigna 3 a medicos.
- Recrea los pacientes semilla con ids nuevos: la API admite un solo cupon por paciente
  (aunque este usado), asi que con los ids viejos no se podria volver a probar.
- Requiere CUPONES_API_KEY en el .env. Si la API falla, quedan cargados igual usuarios y pacientes.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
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

# (email, nombre, apellido, telefono, dni, de quien es el alta, tiene estudio del medico semilla)
PACIENTES = [
    ("pac.cupon.alta@exoma.test", "Lucia", "Ferreyra", "2215700001", "63000001", "medico", False),
    ("pac.cupon.estudio@exoma.test", "Tomas", "Acosta", "2215700002", "63000002", "gerente", True),
    ("pac.cupon.gerente@exoma.test", "Julieta", "Sosa", "2215700003", "63000003", "gerente", False),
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
    db.session.delete(paciente)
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
        patologia = _asegurar_patologia("Enfermedad de Fabry", "Patologia lisosomal de almacenamiento.")

        pacientes = []
        for email, nombre, apellido, telefono, dni, alta, con_estudio in PACIENTES:
            usuario = _asegurar_usuario(email, Rol.PACIENTE, nombre, apellido, telefono)
            _borrar_paciente_semilla(usuario)
            paciente = _crear_paciente(usuario, dni, medico if alta == "medico" else gerente, patologia.id)
            if con_estudio:   # vinculo con el medico semilla por estudio (TC-12)
                db.session.add(Estudio(paciente_id=paciente.id, medico_id=medico.id,
                                       patologia_sospechada_id=patologia.id, estado=EstadoEstudio.CREADO))
            pacientes.append((email, paciente.id, alta, con_estudio))
            _asegurar_dispositivos(usuario, hashes, ahora)

        for u in (u_gerente, u_medico):
            _asegurar_dispositivos(u, hashes, ahora)
        db.session.commit()   # usuarios y pacientes quedan aunque falle la API

        cupones, errores = _cargar_cupones(u_gerente, gerente, medico)
        return {"pacientes": pacientes, "cupones": cupones, "errores": errores,
                "medico_id": medico.id, "gerente_id": gerente.id}


if __name__ == "__main__":
    r = cargar_casos_cupones()
    print(f"Password de todos: {PASSWORD_DEFAULT}")
    print("En el navegador: localStorage.setItem('exoma_dispositivo_id', 'pc-lab')\n")
    print(f"Gerente: {EMAIL_GERENTE}  (medico_id={r['gerente_id']})")
    print(f"Medico:  {EMAIL_MEDICO}  (medico_id={r['medico_id']})")
    for email, pid, alta, con_estudio in r["pacientes"]:
        vinculo = "alta del medico semilla" if alta == "medico" else (
            "alta del gerente + estudio del medico semilla" if con_estudio else "alta del gerente")
        print(f"Paciente {email}  (paciente_id={pid}, {vinculo})")
    print("\nCupones creados en la API:")
    for c in r["cupones"]:
        print(f" - {c['codigo']}  {c['descuento_porcentaje']}%  estado={c['estado']}  medico_id={c['medico_id']}")
    for e in r["errores"]:
        print(f"[ERROR] {e}")
    print("\nPara probar:")
    print(" 1. Gerente -> Cartera de cupones: asignar el 'disponible' a un medico; asignar el suyo a pac.cupon.gerente.")
    print(" 2. Medico semilla -> Cupones: asignar a pac.cupon.alta y a pac.cupon.estudio.")
    print(" 3. Paciente -> Mis cupones: ver el codigo; usarlo al pagar.")
