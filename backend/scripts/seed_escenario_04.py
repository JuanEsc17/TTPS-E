"""Script idempotente para probar el Escenario 4 (Autorizar un estudio por obra social).

Uso (desde backend/): poetry run python scripts/seed_escenario_04.py

Deja un estudio por cada camino de la spec:
  1-4. Pendiente de autorizacion (bandeja del Administrativo; el 3 es Pompe urgente).
  5.   Creado con presupuesto y sin obra social (el Paciente elige obra social, Subflujo A).
  6.   Ya Autorizado con su Pago de obra social (re-POST -> 409 ESTADO_ESTUDIO_INVALIDO).
Cupones solo locales para la rama de error del cupon (422 CUPON_NO_VIGENTE): el sistema los
rechaza antes de consultar la API de cupones. El camino feliz con cupon requiere la API real
(ver seed_cupones.py / seed_pagos.py).
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import delete, select
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Autorizacion,
    Aviso,
    Cuota,
    Cupon,
    Demanda,
    DispositivoConocido,
    EntidadAuditable,
    EstadoEstudio,
    EstadoPago,
    Estudio,
    EstudioGen,
    Gen,
    Medico,
    MedioPago,
    Muestra,
    ObraSocial,
    OrigenGen,
    Paciente,
    Pago,
    Patologia,
    Presupuesto,
    RegistroModificacion,
    ResultadoAutorizacion,
    Rol,
    TipoPago,
    Turno,
    Usuario,
)
from src.core.services.seguridad import hashear_password, sha256_hex

PASSWORD_DEFAULT = "Clave1234"
DISPOSITIVOS_POR_DEFECTO = ("pc-lab", "pc-oficina")
CENTAVO = Decimal("0.01")

GENES = [
    ("GAA", "Alfa-glucosidasa acida"),
    ("GLA", "Alfa-galactosidasa A"),
    ("GBA", "Glucocerebrosidasa"),
    ("IDUA", "Alfa-L-iduronidasa"),
    ("CFTR", "Regulador de conductancia transmembrana"),
    ("BRCA1", "Supresor tumoral BRCA1"),
    ("BRCA2", "Supresor tumoral BRCA2"),
]

# (nombre, rnos, porcentaje_cobertura)
OBRAS_SOCIALES = [
    ("OSDE", "115404", Decimal("80.00")),
    ("Swiss Medical", "800501", Decimal("70.00")),
    ("IOMA", "900102", Decimal("100.00")),
]

PATOLOGIAS = {
    "Enfermedad de Fabry": "Patologia lisosomal de almacenamiento.",
    "Enfermedad de Pompe": "Glucogenosis tipo II por deficit de GAA.",
    "Enfermedad de Gaucher": "Patologia lisosomal por deficit de glucocerebrosidasa.",
}

CASOS: list[dict] = [
    {
        "email": "seed.os1@exoma.test", "nombre": "Martin", "apellido": "Gomez", "dni": "62200401",
        "fecha_nacimiento": date(1988, 3, 14), "patologia": "Enfermedad de Fabry",
        "estado": EstadoEstudio.PENDIENTE_AUTORIZACION, "obra_social": "OSDE", "genes": 7,
        "es_pompe_urgente": False, "solicitud": None,
        "prueba": "TC-01: autorizar -> Autorizado + Pago obra social",
    },
    {
        "email": "seed.os2@exoma.test", "nombre": "Carolina", "apellido": "Vera", "dni": "62200402",
        "fecha_nacimiento": date(1993, 8, 2), "patologia": "Enfermedad de Gaucher",
        "estado": EstadoEstudio.PENDIENTE_AUTORIZACION, "obra_social": "Swiss Medical", "genes": 5,
        "es_pompe_urgente": False, "solicitud": None,
        "prueba": "TC-02: rechazar -> Rechazado, sin pago",
    },
    {
        "email": "seed.os3@exoma.test", "nombre": "Bautista", "apellido": "Ruiz", "dni": "62200403",
        "fecha_nacimiento": date.today() - timedelta(days=75), "patologia": "Enfermedad de Pompe",
        "estado": EstadoEstudio.PENDIENTE_AUTORIZACION, "obra_social": "IOMA", "genes": 5,
        "es_pompe_urgente": True, "solicitud": None,
        "prueba": "Pompe urgente: debe aparecer primero en la bandeja (IOMA 100%)",
    },
    {
        "email": "seed.os4@exoma.test", "nombre": "Florencia", "apellido": "Ibarra", "dni": "62200404",
        "fecha_nacimiento": date(1981, 12, 9), "patologia": "Enfermedad de Fabry",
        "estado": EstadoEstudio.PENDIENTE_AUTORIZACION, "obra_social": "OSDE", "genes": 5,
        "es_pompe_urgente": False, "solicitud": None,
        "prueba": "TC-03 error: autorizar con SEEDOSUSADO o SEEDOSAJENO -> 422 CUPON_NO_VIGENTE",
    },
    {
        "email": "seed.os5@exoma.test", "nombre": "Ramiro", "apellido": "Quiroga", "dni": "62200405",
        "fecha_nacimiento": date(1999, 5, 27), "patologia": "Enfermedad de Gaucher",
        "estado": EstadoEstudio.CREADO, "obra_social": None, "genes": 5,
        "es_pompe_urgente": False, "solicitud": None,
        "prueba": "TC-04: entrar como el paciente y elegir obra social -> Pendiente de autorizacion",
    },
    {
        "email": "seed.os6@exoma.test", "nombre": "Agustina", "apellido": "Molina", "dni": "62200406",
        "fecha_nacimiento": date(1990, 1, 19), "patologia": "Enfermedad de Fabry",
        "estado": EstadoEstudio.AUTORIZADO, "obra_social": "OSDE", "genes": 5,
        "es_pompe_urgente": False, "solicitud": None,
        "prueba": "TC-05: POST /autorizaciones de nuevo -> 409 ESTADO_ESTUDIO_INVALIDO",
    },
]

CUPON_USADO = "SEEDOSUSADO"
CUPON_AJENO = "SEEDOSAJENO"


def _calcular_precio(cantidad_genes: int) -> Decimal:
    """USD 500 hasta 5 genes, +30 por cada gen adicional (misma regla que el Escenario 3)."""
    return Decimal(500 + max(0, cantidad_genes - 5) * 30).quantize(CENTAVO)


def _asegurar_patologia(nombre: str, descripcion: str) -> Patologia:
    pat = db.session.scalar(select(Patologia).where(Patologia.nombre == nombre))
    if pat is None:
        pat = Patologia(nombre=nombre, descripcion=descripcion)
        db.session.add(pat)
        db.session.flush()
    return pat


def _asegurar_genes() -> list[Gen]:
    genes: list[Gen] = []
    for simbolo, nombre in GENES:
        gen = db.session.scalar(select(Gen).where(Gen.simbolo == simbolo))
        if gen is None:
            gen = Gen(simbolo=simbolo, nombre=nombre)
            db.session.add(gen)
            db.session.flush()
        genes.append(gen)
    return genes


def _asegurar_obras_sociales() -> dict[str, ObraSocial]:
    mapa: dict[str, ObraSocial] = {}
    for nombre, rnos, porcentaje in OBRAS_SOCIALES:
        obra_social = db.session.scalar(select(ObraSocial).where(ObraSocial.nombre == nombre))
        if obra_social is None:
            rnos_ocupado = db.session.scalar(select(ObraSocial.id).where(ObraSocial.rnos == rnos))
            obra_social = ObraSocial(
                nombre=nombre, rnos=rnos if rnos_ocupado is None else None, porcentaje_cobertura=porcentaje
            )
            db.session.add(obra_social)
            db.session.flush()
        mapa[nombre] = obra_social
    return mapa


def _asegurar_usuario(email: str, rol: Rol, nombre: str, apellido: str, telefono: str) -> Usuario:
    usuario = db.session.scalar(select(Usuario).where(Usuario.email == email))
    if usuario is None:
        usuario = Usuario(
            email=email,
            password_hash=hashear_password(PASSWORD_DEFAULT),
            rol=rol,
            nombre=nombre,
            apellido=apellido,
            telefono=telefono,
            debe_cambiar_password=False,
        )
        db.session.add(usuario)
        db.session.flush()
    else:
        usuario.password_hash = hashear_password(PASSWORD_DEFAULT)
        usuario.debe_cambiar_password = False
    return usuario


def _asegurar_dispositivos(usuario: Usuario, hashes: set[str], ahora: datetime) -> None:
    """Registra pc-lab / pc-oficina como conocidos para entrar sin codigo por mail."""
    existentes = set(
        db.session.scalars(
            select(DispositivoConocido.identificador).where(DispositivoConocido.usuario_id == usuario.id)
        ).all()
    )
    for disp_hash in sorted(hashes - existentes):
        db.session.add(DispositivoConocido(usuario_id=usuario.id, identificador=disp_hash, ultimo_acceso=ahora))


def _asegurar_medico(usuario: Usuario, matricula: str) -> Medico:
    medico = db.session.scalar(select(Medico).where(Medico.usuario_id == usuario.id))
    if medico is None:
        ocupada = db.session.scalar(select(Medico.id).where(Medico.matricula == matricula))
        medico = Medico(usuario_id=usuario.id, matricula=matricula if ocupada is None else f"MN-{56000 + usuario.id}")
        db.session.add(medico)
        db.session.flush()
    return medico


def _borrar_cupones_semilla() -> None:
    cupones_ids = list(
        db.session.scalars(select(Cupon.id).where(Cupon.codigo.in_((CUPON_USADO, CUPON_AJENO)))).all()
    )
    if cupones_ids:
        db.session.execute(delete(Pago).where(Pago.cupon_id.in_(cupones_ids)))
        db.session.execute(delete(Cupon).where(Cupon.id.in_(cupones_ids)))
        db.session.flush()


def _borrar_estudios_previos(paciente: Paciente) -> None:
    """Limpieza idempotente: borra los estudios del paciente semilla y todo lo que cuelga de ellos."""
    for est in list(db.session.scalars(select(Estudio).where(Estudio.paciente_id == paciente.id)).all()):
        db.session.execute(
            delete(RegistroModificacion).where(
                RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
                RegistroModificacion.entidad_id == est.id,
            )
        )
        db.session.execute(delete(Muestra).where(Muestra.estudio_id == est.id))
        db.session.execute(delete(Turno).where(Turno.estudio_id == est.id))
        presupuesto = db.session.scalar(select(Presupuesto).where(Presupuesto.estudio_id == est.id))
        if presupuesto is not None:
            pagos_ids = list(db.session.scalars(select(Pago.id).where(Pago.presupuesto_id == presupuesto.id)).all())
            if pagos_ids:
                db.session.execute(delete(Cuota).where(Cuota.pago_id.in_(pagos_ids)))
                db.session.execute(delete(Pago).where(Pago.id.in_(pagos_ids)))
            db.session.delete(presupuesto)
        db.session.execute(delete(Autorizacion).where(Autorizacion.estudio_id == est.id))
        db.session.execute(delete(Demanda).where(Demanda.estudio_id == est.id))
        db.session.execute(delete(EstudioGen).where(EstudioGen.estudio_id == est.id))
        db.session.delete(est)
    db.session.flush()


def cargar_escenario_04() -> dict:
    """Crea o reinicia los estudios semilla del Escenario 4."""
    app = create_app()
    ahora = datetime.now(UTC).replace(tzinfo=None)
    origenes = [OrigenGen.PATOLOGIA, OrigenGen.MANUAL, OrigenGen.HALLAZGO_SECUNDARIO]
    casos_resumen: list[dict] = []

    with app.app_context():
        create_tables()
        hashes = {sha256_hex(d) for d in DISPOSITIVOS_POR_DEFECTO}

        u_admin = _asegurar_usuario(
            "administrativo@lab.com", Rol.ADMINISTRATIVO, "Personal", "Administrativo", "2215100002"
        )
        _asegurar_dispositivos(u_admin, hashes, ahora)

        u_med = _asegurar_usuario("medico.os.seed@exoma.test", Rol.MEDICO, "Diego", "Paredes", "2215200004")
        _asegurar_dispositivos(u_med, hashes, ahora)
        medico = _asegurar_medico(u_med, "MN-56004")

        u_gerente = _asegurar_usuario("gerente@lab.com", Rol.GERENTE_MEDICO, "Gerente", "Medico", "2215100004")
        _asegurar_dispositivos(u_gerente, hashes, ahora)
        gerente = _asegurar_medico(u_gerente, "MN-20002")

        genes = _asegurar_genes()
        obras_sociales = _asegurar_obras_sociales()
        _borrar_cupones_semilla()

        pacientes: dict[str, Paciente] = {}
        for idx, caso in enumerate(CASOS, start=1):
            patologia = _asegurar_patologia(caso["patologia"], PATOLOGIAS[caso["patologia"]])
            u_pac = _asegurar_usuario(
                caso["email"], Rol.PACIENTE, caso["nombre"], caso["apellido"], f"221560040{idx}"
            )
            _asegurar_dispositivos(u_pac, hashes, ahora)

            paciente = db.session.scalar(select(Paciente).where(Paciente.usuario_id == u_pac.id))
            if paciente is None:
                dni_ocupado = db.session.scalar(select(Paciente.id).where(Paciente.dni == caso["dni"]))
                paciente = Paciente(
                    usuario_id=u_pac.id,
                    medico_id=medico.id,
                    dni=caso["dni"] if dni_ocupado is None else f"88{u_pac.id:06d}",
                    fecha_nacimiento=caso["fecha_nacimiento"],
                    diagnostico_presuntivo_id=patologia.id,
                    historia_clinica="Paciente semilla para pruebas de autorizacion por obra social.",
                    tipo_sospecha="clinica",
                )
                db.session.add(paciente)
                db.session.flush()
            pacientes[caso["email"]] = paciente

            db.session.execute(delete(Aviso).where(Aviso.usuario_id == u_pac.id))
            _borrar_estudios_previos(paciente)

            obra_social = obras_sociales[caso["obra_social"]] if caso["obra_social"] else None
            estudio = Estudio(
                paciente_id=paciente.id,
                medico_id=medico.id,
                patologia_sospechada_id=patologia.id,
                estado=caso["estado"],
                obra_social_id=obra_social.id if obra_social else None,
                es_pompe_urgente=caso["es_pompe_urgente"],
                ausencias=0,
                created_at=ahora - timedelta(days=7 - idx),
            )
            db.session.add(estudio)
            db.session.flush()

            for i, gen in enumerate(genes[: caso["genes"]]):
                db.session.add(EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=origenes[i % 3]))

            monto_total = _calcular_precio(caso["genes"])
            presupuesto = Presupuesto(
                estudio_id=estudio.id,
                emitido_por_id=u_admin.id,
                cantidad_genes=caso["genes"],
                monto_total_usd=monto_total,
            )
            db.session.add(presupuesto)
            db.session.flush()

            cobertura = None
            if obra_social is not None:
                cobertura = (monto_total * obra_social.porcentaje_cobertura / Decimal(100)).quantize(
                    CENTAVO, rounding=ROUND_HALF_UP
                )

            if caso["estado"] == EstadoEstudio.PENDIENTE_AUTORIZACION:
                db.session.add(Autorizacion(
                    estudio_id=estudio.id,
                    resultado=ResultadoAutorizacion.PENDIENTE,
                    solicitud_externa_id=caso["solicitud"],
                    fecha=ahora - timedelta(hours=idx),
                ))
            elif caso["estado"] == EstadoEstudio.AUTORIZADO:
                db.session.add(Autorizacion(
                    estudio_id=estudio.id,
                    resultado=ResultadoAutorizacion.AUTORIZADA,
                    registrada_por_id=u_admin.id,
                    solicitud_externa_id=caso["solicitud"],
                    fecha=ahora - timedelta(days=1),
                ))
                db.session.add(Pago(
                    presupuesto_id=presupuesto.id,
                    tipo=TipoPago.OBRA_SOCIAL,
                    medio_pago=MedioPago.OBRA_SOCIAL,
                    estado=EstadoPago.PAGADO,
                    cantidad_cuotas=1,
                    monto_usd=monto_total,
                    descuento_cupon_usd=Decimal("0.00"),
                    cobertura_obra_social_usd=cobertura,
                    anulado=False,
                    fecha=ahora - timedelta(days=1),
                ))

            casos_resumen.append({
                "estudio_id": estudio.id,
                "estado": caso["estado"].value,
                "obra_social": (
                    f"{obra_social.nombre} {obra_social.porcentaje_cobertura}%" if obra_social else "sin obra social"
                ),
                "monto": monto_total,
                "cobertura": cobertura,
                "email": caso["email"],
                "dni": paciente.dni,
                "prueba": caso["prueba"],
            })

        # Cupones solo locales para la rama de error de TC-03 (estudio del caso 4)
        paciente_caso4 = pacientes["seed.os4@exoma.test"]
        paciente_otro = pacientes["seed.os1@exoma.test"]
        db.session.add_all([
            Cupon(
                codigo=CUPON_USADO, descuento_porcentaje=Decimal("20.00"), gerente_id=gerente.id,
                medico_id=medico.id, paciente_id=paciente_caso4.id, usado=True,
                usado_en=ahora - timedelta(days=3), vigente_hasta=ahora + timedelta(days=30),
            ),
            Cupon(
                codigo=CUPON_AJENO, descuento_porcentaje=Decimal("20.00"), gerente_id=gerente.id,
                medico_id=medico.id, paciente_id=paciente_otro.id, usado=False,
                vigente_hasta=ahora + timedelta(days=30),
            ),
        ])

        db.session.commit()

    return {"casos": casos_resumen}


if __name__ == "__main__":
    resultado = cargar_escenario_04()
    print(f"Escenario 4 sembrado (password: {PASSWORD_DEFAULT}).")
    print("Administrativo: administrativo@lab.com")
    print("En el navegador: localStorage.setItem('exoma_dispositivo_id', 'pc-lab')\n")
    for f in resultado["casos"]:
        cobertura = f" (cobertura USD {f['cobertura']})" if f["cobertura"] is not None else ""
        print(
            f" - Estudio #{f['estudio_id']} | {f['estado']} | {f['obra_social']} | USD {f['monto']}{cobertura} | "
            f"{f['email']} (DNI {f['dni']})\n     -> {f['prueba']}"
        )
    print(f"\nCupones locales: {CUPON_USADO} (usado) y {CUPON_AJENO} (de otro paciente) -> usar sobre seed.os4")
    print("TC-06 (403): POST /api/v1/estudios/<id>/autorizaciones logueado como cualquier seed.os*@exoma.test")
    print("Requiere OBRA_SOCIAL_API_KEY en el .env. Para seed.os5: buscar por ejemplo 'osde'.")
