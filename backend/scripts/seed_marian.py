"""Seed unico e idempotente para los escenarios de Gestion Medica y Pacientes (E1, E2, E18, E19, E21, E35, E36, E40, E41).

No borra datos existentes de otros modulos.
Uso (desde backend/):
    poetry run python -m scripts.seed_marian
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Analisis,
    AnalisisGen,
    ConclusionDiagnostica,
    DispositivoConocido,
    Especialidad,
    EstadoEstudio,
    Estudio,
    EstudioGen,
    Gen,
    Medico,
    ObraSocial,
    OrigenGen,
    Paciente,
    PacienteMedicoAutorizado,
    PacienteSintoma,
    Patologia,
    PatologiaGen,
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

ESPECIALIDADES = (
    "Genética Médica",
    "Hematología",
    "Neurología",
    "Cardiología",
    "Pediatría",
    "Nefrología",
    "Clínica Médica",
)

PATOLOGIAS_CLINICAS = (
    {
        "nombre": "Enfermedad de Fabry",
        "descripcion": "Patología lisosomal ligada al cromosoma X por déficit de alfa-galactosidasa A.",
        "gen": ("GLA", "Galactosidase Alpha"),
        "sintomas": [
            ("225566008", "Acroparestesia", True),
            ("4556007", "Hipohidrosis", False),
        ],
    },
    {
        "nombre": "Enfermedad de Pompe",
        "descripcion": "Glucogenosis tipo II por déficit de alfa-glucosidasa ácida (GAA).",
        "gen": ("GAA", "Alpha Glucosidase"),
        "sintomas": [
            ("26544005", "Debilidad muscular proximal", True),
        ],
    },
    {
        "nombre": "Enfermedad de Gaucher",
        "descripcion": "Trastorno lisosomal por déficit de glucocerebrosidasa (GBA1).",
        "gen": ("GBA1", "Glucosylceramidase Beta 1"),
        "sintomas": [
            ("80515008", "Hepatoesplenomegalia", True),
        ],
    },
    {
        "nombre": "Mucopolisacaridosis Tipo I",
        "descripcion": "Trastorno lisosomal por déficit de alfa-L-iduronidasa (IDUA).",
        "gen": ("IDUA", "Alpha-L-Iduronidase"),
        "sintomas": [
            ("413921009", "Opacidad corneal", True),
        ],
    },
    {
        "nombre": "ASMD",
        "descripcion": "Déficit de esfingomielinasa ácida (SMPD1).",
        "gen": ("SMPD1", "Sphingomyelin Phosphodiesterase 1"),
        "sintomas": [
            ("16294009", "Esplenomegalia", True),
        ],
    },
)

OBRAS_SOCIALES = (
    ("OSDE", "115404", Decimal("80.00")),
    ("Swiss Medical", "115107", Decimal("75.00")),
    ("Galeno", "115206", Decimal("70.00")),
    ("IOMA", "400109", Decimal("60.00")),
)


def _ahora_utc_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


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
            DispositivoConocido(usuario_id=usuario_id, identificador=h, ultimo_acceso=ahora)
        )


def _asegurar_usuario(
    *,
    email: str,
    rol: Rol,
    nombre: str,
    apellido: str,
    telefono: str,
    hashes: set[str],
) -> Usuario:
    email_norm = email.strip().lower()
    usuario = db.session.scalar(select(Usuario).where(Usuario.email == email_norm))
    if usuario is None:
        usuario = Usuario(
            email=email_norm,
            password_hash=hashear_password(PASSWORD_PRUEBA),
            rol=rol,
            nombre=nombre,
            apellido=apellido,
            telefono=telefono,
            debe_cambiar_password=False,
        )
        db.session.add(usuario)
        db.session.flush()
    else:
        usuario.password_hash = hashear_password(PASSWORD_PRUEBA)
        usuario.debe_cambiar_password = False
    _asegurar_dispositivos(usuario.id, hashes)
    return usuario


def _asegurar_medico(
    usuario: Usuario,
    matricula: str,
    especialidades: list[Especialidad],
) -> Medico:
    medico = db.session.scalar(select(Medico).where(Medico.usuario_id == usuario.id))
    if medico is None:
        ocupada = db.session.scalar(select(Medico).where(Medico.matricula == matricula))
        mat_final = matricula if ocupada is None else f"MN-{20000 + usuario.id}"
        medico = Medico(usuario_id=usuario.id, matricula=mat_final)
        db.session.add(medico)
        db.session.flush()
    for esp in especialidades:
        if esp not in medico.especialidades:
            medico.especialidades.append(esp)
    return medico


def _asegurar_paciente(
    *,
    usuario: Usuario,
    medico: Medico,
    dni: str,
    fecha_nacimiento: date,
    patologia: Patologia,
    historia_clinica: str,
    sintomas: list[Sintoma],
) -> Paciente:
    paciente = db.session.scalar(select(Paciente).where(Paciente.usuario_id == usuario.id))
    if paciente is None:
        paciente = db.session.scalar(select(Paciente).where(Paciente.dni == dni))
    if paciente is None:
        paciente = Paciente(
            usuario_id=usuario.id,
            medico_id=medico.id,
            dni=dni,
            fecha_nacimiento=fecha_nacimiento,
            diagnostico_presuntivo_id=patologia.id,
            historia_clinica=historia_clinica,
            tipo_sospecha="clinica",
        )
        db.session.add(paciente)
        db.session.flush()
    existentes = {s.id for s in paciente.sintomas}
    for s in sintomas:
        if s.id not in existentes:
            db.session.add(PacienteSintoma(paciente_id=paciente.id, sintoma_id=s.id))
    return paciente


def cargar_seed_gestion_medica() -> dict:
    """Carga completa e idempotente para todos los escenarios de Persona 1."""
    app = create_app()
    with app.app_context():
        create_tables()

        hashes = {sha256_hex(d) for d in DISPOSITIVOS_POR_DEFECTO}
        hashes.update(db.session.scalars(select(DispositivoConocido.identificador).distinct()).all())

        # 1. Especialidades
        esp_map: dict[str, Especialidad] = {}
        for nombre_esp in ESPECIALIDADES:
            esp = db.session.scalar(select(Especialidad).where(Especialidad.nombre == nombre_esp))
            if esp is None:
                esp = Especialidad(nombre=nombre_esp)
                db.session.add(esp)
                db.session.flush()
            esp_map[nombre_esp] = esp

        # 2. Obras sociales
        for nombre_os, rnos, pct in OBRAS_SOCIALES:
            if db.session.scalar(select(ObraSocial).where(ObraSocial.nombre == nombre_os)) is None:
                rnos_ok = db.session.scalar(select(ObraSocial.id).where(ObraSocial.rnos == rnos)) is None
                db.session.add(
                    ObraSocial(
                        nombre=nombre_os,
                        rnos=rnos if rnos_ok else None,
                        porcentaje_cobertura=pct,
                    )
                )

        # 3. Patologias, sintomas SNOMED y genes base
        pat_map: dict[str, Patologia] = {}
        sint_map: dict[str, Sintoma] = {}
        gen_map: dict[str, Gen] = {}
        for item in PATOLOGIAS_CLINICAS:
            pat = db.session.scalar(select(Patologia).where(Patologia.nombre == item["nombre"]))
            if pat is None:
                pat = Patologia(nombre=item["nombre"], descripcion=item["descripcion"])
                db.session.add(pat)
                db.session.flush()
            pat_map[item["nombre"]] = pat

            simbolo, nombre_gen = item["gen"]
            gen = db.session.scalar(select(Gen).where(Gen.simbolo == simbolo))
            if gen is None:
                gen = Gen(simbolo=simbolo, nombre=nombre_gen, es_hallazgo_secundario=False)
                db.session.add(gen)
                db.session.flush()
            gen_map[simbolo] = gen

            if db.session.scalar(
                select(PatologiaGen).where(
                    PatologiaGen.patologia_id == pat.id,
                    PatologiaGen.gen_id == gen.id,
                )
            ) is None:
                db.session.add(PatologiaGen(patologia_id=pat.id, gen_id=gen.id))

            for snomed_id, desc, es_cardinal in item["sintomas"]:
                sint = db.session.scalar(select(Sintoma).where(Sintoma.snomed_id == snomed_id))
                if sint is None:
                    sint = Sintoma(snomed_id=snomed_id, descripcion=desc)
                    db.session.add(sint)
                    db.session.flush()
                sint_map[snomed_id] = sint

                if db.session.scalar(
                    select(PatologiaSintoma).where(
                        PatologiaSintoma.patologia_id == pat.id,
                        PatologiaSintoma.sintoma_id == sint.id,
                    )
                ) is None:
                    if es_cardinal:
                        card_ext = db.session.scalar(
                            select(PatologiaSintoma).where(
                                PatologiaSintoma.patologia_id == pat.id,
                                PatologiaSintoma.es_cardinal.is_(True),
                            )
                        )
                        if card_ext is not None:
                            continue
                    db.session.add(
                        PatologiaSintoma(
                            patologia_id=pat.id,
                            sintoma_id=sint.id,
                            es_cardinal=es_cardinal,
                        )
                    )

        # 4. Gerente medico, medico habilitado y 2 medicos extra (para E36, E1/E2 y E40)
        u_gerente = _asegurar_usuario(
            email="gerente@lab.com",
            rol=Rol.GERENTE_MEDICO,
            nombre="Gerente",
            apellido="Medico",
            telefono="2215100004",
            hashes=hashes,
        )
        _asegurar_medico(u_gerente, "MN-20002", [esp_map["Genética Médica"]])

        u_med = _asegurar_usuario(
            email="medico@lab.com",
            rol=Rol.MEDICO,
            nombre="Medico",
            apellido="Lab",
            telefono="2215100003",
            hashes=hashes,
        )
        m_principal = _asegurar_medico(
            u_med, "MN-20001", [esp_map["Genética Médica"], esp_map["Clínica Médica"]]
        )

        u_hem = _asegurar_usuario(
            email="hematologa@lab.com",
            rol=Rol.MEDICO,
            nombre="Lucía",
            apellido="Benítez",
            telefono="2215400101",
            hashes=hashes,
        )
        m_hem = _asegurar_medico(
            u_hem, "MP-40101", [esp_map["Hematología"], esp_map["Genética Médica"]]
        )

        u_neu = _asegurar_usuario(
            email="neurologo@lab.com",
            rol=Rol.MEDICO,
            nombre="Martín",
            apellido="Herrera",
            telefono="2215400102",
            hashes=hashes,
        )
        _asegurar_medico(u_neu, "MP-40102", [esp_map["Neurología"]])

        # 5. Paciente para E40 (autorizar/revocar medicos)
        u_pac40 = _asegurar_usuario(
            email="paciente@lab.com",
            rol=Rol.PACIENTE,
            nombre="Mateo",
            apellido="Sosa",
            telefono="2215100007",
            hashes=hashes,
        )
        p_40 = _asegurar_paciente(
            usuario=u_pac40,
            medico=m_principal,
            dni="40111222",
            fecha_nacimiento=date(1995, 5, 15),
            patologia=pat_map["Enfermedad de Fabry"],
            historia_clinica="Paciente en seguimiento por acroparestesias e hipohidrosis.",
            sintomas=[sint_map["225566008"], sint_map["4556007"]],
        )
        aut_activa = db.session.scalar(
            select(PacienteMedicoAutorizado).where(
                PacienteMedicoAutorizado.paciente_id == p_40.id,
                PacienteMedicoAutorizado.medico_id == m_hem.id,
                PacienteMedicoAutorizado.activa.is_(True),
            )
        )
        if aut_activa is None:
            db.session.add(
                PacienteMedicoAutorizado(
                    paciente_id=p_40.id,
                    medico_id=m_hem.id,
                    otorgada_por_usuario_id=u_pac40.id,
                    activa=True,
                )
            )

        # 6. Paciente + estudio previo para E41 (Camila Mendoza, DNI 36222333)
        u_camila = _asegurar_usuario(
            email="camila.mendoza@test.com",
            rol=Rol.PACIENTE,
            nombre="Camila",
            apellido="Mendoza",
            telefono="2215667788",
            hashes=hashes,
        )
        p_camila = _asegurar_paciente(
            usuario=u_camila,
            medico=m_principal,
            dni="36222333",
            fecha_nacimiento=date(1994, 8, 20),
            patologia=pat_map["Enfermedad de Fabry"],
            historia_clinica=(
                "Paciente de 32 años con acroparestesias distales y estudio previo "
                "positivo para Enfermedad de Fabry (gen GLA)."
            ),
            sintomas=[sint_map["225566008"]],
        )
        est_camila = db.session.scalar(
            select(Estudio).where(Estudio.paciente_id == p_camila.id).order_by(Estudio.id.asc())
        )
        if est_camila is None:
            est_camila = Estudio(
                paciente_id=p_camila.id,
                medico_id=m_principal.id,
                patologia_sospechada_id=pat_map["Enfermedad de Fabry"].id,
                estado=EstadoEstudio.RESULTADO_CARGADO,
                quiere_hallazgos_secundarios=False,
                es_pompe_urgente=False,
            )
            db.session.add(est_camila)
            db.session.flush()

            gen_gla = gen_map["GLA"]
            db.session.add(
                EstudioGen(estudio_id=est_camila.id, gen_id=gen_gla.id, origen=OrigenGen.PATOLOGIA)
            )
            analisis = Analisis(
                estudio_id=est_camila.id,
                tipo=TipoAnalisis.INICIAL,
                bioinformatico_id=None,
                solicitado_por_id=None,
            )
            db.session.add(analisis)
            db.session.flush()
            db.session.add(AnalisisGen(analisis_id=analisis.id, gen_id=gen_gla.id))
            db.session.add(
                Resultado(
                    analisis_id=analisis.id,
                    positivo=True,
                    diagnostico=ConclusionDiagnostica.POSITIVO,
                    pdf_path=f"storage/resultados/estudio_{est_camila.id}_e41.pdf",
                )
            )

        db.session.commit()
        return {
            "password": PASSWORD_PRUEBA,
            "estudio_camila_id": est_camila.id,
        }


if __name__ == "__main__":
    info = cargar_seed_gestion_medica()
    print(f"Seed Gestion Medica listo (clave: {info['password']})")
    print(" - Gerente Medico : gerente@lab.com")
    print(" - Medico habilit.: medico@lab.com")
    print(" - Medicos E40    : hematologa@lab.com | neurologo@lab.com")
    print(" - Paciente E40   : paciente@lab.com (Mateo Sosa, DNI 40111222)")
    print(f" - Familiar E41   : Camila Mendoza (DNI 36222333, Estudio #{info['estudio_camila_id']})")
