"""Script idempotente para dejar un paciente con estudio listo para probar E41 en vivo."""
from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import select
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Analisis,
    AnalisisGen,
    ConclusionDiagnostica,
    DispositivoConocido,
    EstadoEstudio,
    Estudio,
    EstudioGen,
    Gen,
    Medico,
    OrigenGen,
    Paciente,
    PacienteSintoma,
    Patologia,
    PatologiaSintoma,
    Resultado,
    Rol,
    Sintoma,
    TipoAnalisis,
    Usuario,
)
from src.core.services.seguridad import hashear_password, sha256_hex

PASSWORD_PRUEBA = "Clave1234"
DISPOSITIVOS_POR_DEFECTO = ("pc-lab", "pc-oficina")

PACIENTE_DEMO_41 = {
    "email": "camila.mendoza@test.com",
    "nombre": "Camila",
    "apellido": "Mendoza",
    "telefono": "2215667788",
    "dni": "36222333",
    "fecha_nacimiento": date(1994, 8, 20),
    "historia_clinica": (
        "Paciente de 32 años con antecedente de acroparestesias distales y estudio "
        "de exoma previo positivo para Enfermedad de Fabry (gen GLA)."
    ),
    "tipo_sospecha": "clinica",
}


def _ahora_utc_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _asegurar_medico_referencia() -> Medico:
    medico = db.session.scalar(
        select(Medico)
        .join(Usuario, Usuario.id == Medico.usuario_id)
        .where(Usuario.email == "medico@lab.com")
    )
    if medico is None:
        medico = db.session.scalar(select(Medico).order_by(Medico.id.asc()))
    if medico is not None:
        return medico

    usuario = Usuario(
        email="medico@lab.com",
        password_hash=hashear_password(PASSWORD_PRUEBA),
        rol=Rol.MEDICO,
        nombre="Medico",
        apellido="Lab",
        telefono="2215100003",
        debe_cambiar_password=False,
    )
    db.session.add(usuario)
    db.session.flush()
    medico = Medico(usuario_id=usuario.id, matricula="MN-20001")
    db.session.add(medico)
    db.session.flush()
    return medico


def _asegurar_clinica_fabry() -> tuple[Patologia, Sintoma, Gen]:
    pat = db.session.scalar(
        select(Patologia).where(Patologia.nombre == "Enfermedad de Fabry")
    )
    if pat is None:
        pat = Patologia(
            nombre="Enfermedad de Fabry",
            descripcion="Patología lisosomal ligada al cromosoma X por déficit de alfa-galactosidasa A.",
        )
        db.session.add(pat)
        db.session.flush()

    sintoma = db.session.scalar(select(Sintoma).where(Sintoma.snomed_id == "225566008"))
    if sintoma is None:
        sintoma = Sintoma(snomed_id="225566008", descripcion="Acroparestesia")
        db.session.add(sintoma)
        db.session.flush()

    ps = db.session.scalar(
        select(PatologiaSintoma).where(
            PatologiaSintoma.patologia_id == pat.id,
            PatologiaSintoma.sintoma_id == sintoma.id,
        )
    )
    if ps is None:
        db.session.add(PatologiaSintoma(patologia_id=pat.id, sintoma_id=sintoma.id, es_cardinal=True))

    gen = db.session.scalar(select(Gen).where(Gen.simbolo == "GLA"))
    if gen is None:
        gen = Gen(simbolo="GLA", nombre="Galactosidase Alpha", es_hallazgo_secundario=False)
        db.session.add(gen)
        db.session.flush()

    return pat, sintoma, gen


def _asegurar_dispositivos(usuario_id: int, hashes: set[str]) -> None:
    existentes = set(
        db.session.scalars(
            select(DispositivoConocido.identificador).where(
                DispositivoConocido.usuario_id == usuario_id
            )
        ).all()
    )
    ahora = _ahora_utc_naive()
    for h in sorted(hashes - existentes):
        db.session.add(
            DispositivoConocido(
                usuario_id=usuario_id,
                identificador=h,
                ultimo_acceso=ahora,
            )
        )


def cargar_seed_escenario_41() -> dict:
    """Crea o reutiliza el paciente familiar con estudio para demostrar E41."""
    app = create_app()
    with app.app_context():
        create_tables()

        hashes = {sha256_hex(d) for d in DISPOSITIVOS_POR_DEFECTO}
        hashes.update(db.session.scalars(select(DispositivoConocido.identificador).distinct()).all())

        medico = _asegurar_medico_referencia()
        patologia, sintoma, gen = _asegurar_clinica_fabry()

        usuario = db.session.scalar(
            select(Usuario).where(Usuario.email == PACIENTE_DEMO_41["email"])
        )
        if usuario is None:
            usuario = Usuario(
                email=PACIENTE_DEMO_41["email"],
                password_hash=hashear_password(PASSWORD_PRUEBA),
                rol=Rol.PACIENTE,
                nombre=PACIENTE_DEMO_41["nombre"],
                apellido=PACIENTE_DEMO_41["apellido"],
                telefono=PACIENTE_DEMO_41["telefono"],
                debe_cambiar_password=False,
            )
            db.session.add(usuario)
            db.session.flush()
        _asegurar_dispositivos(usuario.id, hashes)

        paciente = db.session.scalar(
            select(Paciente).where(Paciente.dni == PACIENTE_DEMO_41["dni"])
        )
        if paciente is None:
            paciente = db.session.scalar(
                select(Paciente).where(Paciente.usuario_id == usuario.id)
            )
        if paciente is None:
            paciente = Paciente(
                usuario_id=usuario.id,
                medico_id=medico.id,
                dni=PACIENTE_DEMO_41["dni"],
                fecha_nacimiento=PACIENTE_DEMO_41["fecha_nacimiento"],
                diagnostico_presuntivo_id=patologia.id,
                historia_clinica=PACIENTE_DEMO_41["historia_clinica"],
                tipo_sospecha=PACIENTE_DEMO_41["tipo_sospecha"],
            )
            db.session.add(paciente)
            db.session.flush()

        tiene_sintoma = db.session.scalar(
            select(PacienteSintoma).where(
                PacienteSintoma.paciente_id == paciente.id,
                PacienteSintoma.sintoma_id == sintoma.id,
            )
        )
        if tiene_sintoma is None:
            db.session.add(PacienteSintoma(paciente_id=paciente.id, sintoma_id=sintoma.id))

        estudio = db.session.scalar(
            select(Estudio)
            .where(Estudio.paciente_id == paciente.id)
            .order_by(Estudio.id.asc())
        )
        if estudio is None:
            estudio = Estudio(
                paciente_id=paciente.id,
                medico_id=medico.id,
                patologia_sospechada_id=patologia.id,
                estado=EstadoEstudio.RESULTADO_CARGADO,
                quiere_hallazgos_secundarios=False,
                es_pompe_urgente=False,
            )
            db.session.add(estudio)
            db.session.flush()

            db.session.add(
                EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=OrigenGen.PATOLOGIA)
            )

            analisis = Analisis(
                estudio_id=estudio.id,
                tipo=TipoAnalisis.INICIAL,
                bioinformatico_id=None,
                solicitado_por_id=None,
            )
            db.session.add(analisis)
            db.session.flush()

            db.session.add(AnalisisGen(analisis_id=analisis.id, gen_id=gen.id))
            db.session.add(
                Resultado(
                    analisis_id=analisis.id,
                    positivo=True,
                    diagnostico=ConclusionDiagnostica.POSITIVO,
                    pdf_path=f"storage/resultados/estudio_{estudio.id}_e41.pdf",
                )
            )

        db.session.commit()
        return {
            "paciente_id": paciente.id,
            "nombre": f"{usuario.nombre} {usuario.apellido}",
            "dni": paciente.dni,
            "email": usuario.email,
            "estudio_id": estudio.id,
        }


if __name__ == "__main__":
    res = cargar_seed_escenario_41()
    print(
        f"Seed E41 listo: {res['nombre']} | DNI {res['dni']} | "
        f"Estudio #{res['estudio_id']} (Resultado cargado)"
    )
