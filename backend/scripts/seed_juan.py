"""Seed idempotente para los escenarios de exposicion de Juan.

Cubre en una sola ejecucion (sin borrar datos previos y segura ante re-ejecuciones):
  - E23: Gestionar una patologia (gerente medico, 4 patologias completas + sintomas SNOMED extra para alta de MPS1).
  - E25: Consultar el chatbot sobre patologias (paciente autenticable con catalogo de patologias).
  - E15: Analizar un estudio mediante bioinformatica (estudio en viaje a Corea + bandeja priorizada Pompe urgente).
  - E24: Consultar variantes (estudio tomado por bioinformatico + cache de variantes con las 4 clasificaciones).
  - E16: Informar el resultado de un estudio (estudio tomado listo para cerrar con resultado positivo/negativo/VUS).
  - E37: Descargar el resultado de un estudio (estudio positivo en Resultado cargado con PDF real y avisos).
  - E17: Reanalizar un estudio (estudio negativo con DatosCrudos y analisis inicial listo para pedir nuevos genes).
  - E43: Programar seguimiento anual por VUS (2 estudios VUS: proximo a vencer en 5 dias y vencido hace 2 dias).
  - E40: Autorizar medicos a ver historia clinica (directorio de medicos/especialidades, autorizaciones activas, revocada y 403).

Uso (desde backend/):
    poetry run python scripts/seed_juan.py
"""
from __future__ import annotations

import tempfile
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Analisis,
    AnalisisGen,
    AnalisisVariante,
    Aviso,
    CanalAviso,
    ClasificacionVariante,
    ConclusionDiagnostica,
    Configuracion,
    DatosCrudos,
    DispositivoConocido,
    EntidadAuditable,
    Especialidad,
    EstadoEstudio,
    Estudio,
    EstudioGen,
    Familiar,
    Gen,
    Medico,
    OrigenGen,
    Paciente,
    PacienteMedicoAutorizado,
    PacienteSintoma,
    Patologia,
    PatologiaGen,
    PatologiaSintoma,
    RegistroModificacion,
    Resultado,
    Rol,
    Sintoma,
    TipoAccionAuditoria,
    TipoAnalisis,
    Usuario,
    Variante,
)
from src.core.services import almacenamiento_service
from src.core.services.estudio_service import hoy_argentina
from src.core.services.pdf_resultado import construir_pdf_resultado
from src.core.services.seguridad import hashear_password, sha256_hex

PASSWORD_DEMO = "Clave1234"
DISPOSITIVOS_BASE = ("pc-lab", "pc-oficina")
PREFIJO_MARCADOR = "[seed_juan:"

CONFIGURACION_BASE: tuple[tuple[str, str], ...] = (
    ("cotizacion_usd_ars", "1200.00"),
    ("cdss_estrategia", "mayor_cantidad_sintomas"),
    ("cuotas_maximas", "12"),
)

ESPECIALIDADES_SEED: tuple[str, ...] = (
    "Genética Médica",
    "Hematología",
    "Neurología",
    "Cardiología",
    "Pediatría",
    "Nefrología",
    "Clínica Médica",
)

GENES_SEED: tuple[tuple[str, str, bool], ...] = (
    ("GAA", "Glucosidasa alfa ácida", False),
    ("GLA", "Galactosidasa alfa", False),
    ("GBA1", "Glucosilceramidasa beta 1", False),
    ("SMPD1", "Esfingomielinasa ácida", False),
    ("IDUA", "Alfa-L-iduronidasa", False),
    ("BRCA1", "BRCA1 DNA repair associated", True),
    ("BRCA2", "BRCA2 DNA repair associated", True),
)

VARIANTES_POR_GEN: dict[str, list[tuple[str, str, ClasificacionVariante]]] = {
    "GAA": [
        ("c.-32-13T>G", "RCV000004221", ClasificacionVariante.PATOGENICA),
        ("c.1726G>A", "RCV000004222", ClasificacionVariante.VUS),
        ("c.596A>G", "RCV000004223", ClasificacionVariante.BENIGNA),
        ("c.546G>T", "RCV000004224", ClasificacionVariante.INOCUA),
    ],
    "GLA": [
        ("c.679C>T", "RCV000010201", ClasificacionVariante.PATOGENICA),
        ("c.334C>T", "RCV000010202", ClasificacionVariante.VUS),
        ("c.-10C>T", "RCV000010203", ClasificacionVariante.BENIGNA),
        ("c.937G>T", "RCV000010204", ClasificacionVariante.INOCUA),
    ],
    "GBA1": [
        ("c.1226A>G", "RCV000004501", ClasificacionVariante.PATOGENICA),
        ("c.1448T>C", "RCV000004502", ClasificacionVariante.VUS),
        ("c.1093G>A", "RCV000004503", ClasificacionVariante.BENIGNA),
        ("c.762-18T>A", "RCV000004504", ClasificacionVariante.INOCUA),
    ],
    "SMPD1": [
        ("c.1829_1831delGCC", "RCV000005101", ClasificacionVariante.PATOGENICA),
        ("c.1493G>A", "RCV000005102", ClasificacionVariante.VUS),
        ("c.107T>C", "RCV000005103", ClasificacionVariante.BENIGNA),
        ("c.1522G>A", "RCV000005104", ClasificacionVariante.INOCUA),
    ],
    "IDUA": [
        ("c.1205G>A", "RCV000011901", ClasificacionVariante.PATOGENICA),
        ("c.979G>C", "RCV000011902", ClasificacionVariante.VUS),
        ("c.99T>G", "RCV000011903", ClasificacionVariante.BENIGNA),
    ],
    "BRCA1": [
        ("c.5266dupC", "RCV000017661", ClasificacionVariante.PATOGENICA),
        ("c.4987A>G", "RCV000017662", ClasificacionVariante.VUS),
        ("c.2612C>T", "RCV000017663", ClasificacionVariante.BENIGNA),
    ],
    "BRCA2": [
        ("c.5946delT", "RCV000031101", ClasificacionVariante.PATOGENICA),
        ("c.7397T>C", "RCV000031102", ClasificacionVariante.VUS),
        ("c.865A>C", "RCV000031103", ClasificacionVariante.BENIGNA),
    ],
}

# 4 patologias completas (1 cardinal + >=2 secundarios). Se deja MPS1 sin crear para probar alta en E23.
PATOLOGIAS_SEED: list[dict[str, Any]] = [
    {
        "nombre": "Enfermedad de Fabry",
        "descripcion": "Patología lisosomal ligada al cromosoma X por déficit de alfa-galactosidasa A (GLA).",
        "gen": "GLA",
        "sintomas": [
            ("225566008", "Acroparestesia", True),
            ("4556007", "Hipohidrosis", False),
            ("420134006", "Angioqueratoma cutáneo", False),
            ("55822004", "Hipertrofia ventricular izquierda", False),
        ],
    },
    {
        "nombre": "Enfermedad de Pompe",
        "descripcion": "Glucogenosis tipo II por déficit de glucosidasa alfa ácida (GAA).",
        "gen": "GAA",
        "sintomas": [
            ("26544005", "Debilidad muscular proximal", True),
            ("267036007", "Disnea progresiva", False),
            ("8186001", "Cardiomegalia", False),
        ],
    },
    {
        "nombre": "Enfermedad de Gaucher",
        "descripcion": "Patología lisosomal por déficit de glucocerebrosidasa (GBA1).",
        "gen": "GBA1",
        "sintomas": [
            ("80515008", "Hepatoesplenomegalia", True),
            ("271737000", "Anemia y trombocitopenia", False),
            ("12584003", "Dolor óseo recurrente", False),
        ],
    },
    {
        "nombre": "ASMD (Deficiencia de esfingomielinasa ácida)",
        "descripcion": "Enfermedad de Niemann-Pick tipo A/B por déficit de esfingomielinasa ácida (SMPD1).",
        "gen": "SMPD1",
        "sintomas": [
            ("16294009", "Esplenomegalia marcada", True),
            ("233703007", "Enfermedad pulmonar intersticial", False),
            ("370992007", "Dislipidemia aterogénica", False),
        ],
    },
]

# Sintomas SNOMED sueltos para facilitar el alta en vivo de Mucopolisacaridosis 1 (E23)
SINTOMAS_CATALOGO_EXTRA: tuple[tuple[str, str], ...] = (
    ("413921009", "Opacidad corneal"),
    ("254100001", "Disostosis múltiple"),
    ("60700002", "Hipoacusia neurosensorial"),
)

USUARIOS_STAFF: tuple[dict[str, Any], ...] = (
    {
        "email": "gerente@lab.com",
        "rol": Rol.GERENTE_MEDICO,
        "nombre": "Gerente",
        "apellido": "Médico",
        "telefono": "2215100004",
        "matricula": "MN-20002",
        "especialidades": ("Genética Médica",),
    },
    {
        "email": "administrativo@lab.com",
        "rol": Rol.ADMINISTRATIVO,
        "nombre": "Personal",
        "apellido": "Administrativo",
        "telefono": "2215100002",
    },
    {
        "email": "bioinformatico@lab.com",
        "rol": Rol.BIOINFORMATICO,
        "nombre": "Equipo",
        "apellido": "Bioinformático",
        "telefono": "2215100005",
    },
    {
        "email": "bioinformatico2@lab.com",
        "rol": Rol.BIOINFORMATICO,
        "nombre": "Carla",
        "apellido": "Vega",
        "telefono": "2215100015",
    },
    {
        "email": "medico@lab.com",
        "rol": Rol.MEDICO,
        "nombre": "Médico",
        "apellido": "Lab",
        "telefono": "2215100003",
        "matricula": "MN-20001",
        "especialidades": ("Genética Médica", "Clínica Médica"),
    },
    {
        "email": "hematologa@lab.com",
        "rol": Rol.MEDICO,
        "nombre": "Lucía",
        "apellido": "Benítez",
        "telefono": "2215400101",
        "matricula": "MP-40101",
        "especialidades": ("Hematología", "Genética Médica"),
    },
    {
        "email": "neurologo@lab.com",
        "rol": Rol.MEDICO,
        "nombre": "Martín",
        "apellido": "Castro",
        "telefono": "2215400102",
        "matricula": "MP-40102",
        "especialidades": ("Neurología",),
    },
    {
        "email": "cardiologa@lab.com",
        "rol": Rol.MEDICO,
        "nombre": "Valentina",
        "apellido": "Romero",
        "telefono": "2215400103",
        "matricula": "MP-40103",
        "especialidades": ("Cardiología", "Clínica Médica"),
    },
    {
        "email": "pediatra@lab.com",
        "rol": Rol.MEDICO,
        "nombre": "Santiago",
        "apellido": "Herrera",
        "telefono": "2215400104",
        "matricula": "MP-40104",
        "especialidades": ("Pediatría", "Nefrología"),
    },
)


def _ahora_utc_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _restar_un_anio(fecha: date) -> date:
    try:
        return fecha.replace(year=fecha.year - 1)
    except ValueError:
        return date(fecha.year - 1, 2, 28)


def _asegurar_indices_postgres() -> None:
    """Crea sin bloqueo (CONCURRENTLY) los indices parciales/FK clave de estos escenarios en PostgreSQL."""
    if db.engine.dialect.name != "postgresql":
        return
    sentencias = (
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_estudios_reevaluacion_vus "
            "ON estudios (fecha_reevaluacion_vus) WHERE fecha_reevaluacion_vus IS NOT NULL"
        ),
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_pma_medico_activo "
            "ON pacientes_medicos_autorizados (medico_id, paciente_id) WHERE activa"
        ),
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_pacientes_medicos_autorizados_otorgada_por_usuario_id "
            "ON pacientes_medicos_autorizados (otorgada_por_usuario_id)"
        ),
    )
    with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for sql in sentencias:
            conn.execute(text(sql))


def _guardar_pdf_resultado(
    estudio: Estudio,
    analisis: Analisis,
    resultado: Resultado,
    variantes: list[Variante],
) -> None:
    pdf = construir_pdf_resultado(
        estudio=estudio,
        analisis=analisis,
        variantes=variantes,
        diagnostico=resultado.diagnostico,
        fecha_proximo_estudio=resultado.fecha_proximo_estudio,
        generado_en=resultado.generado_en,
    )
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        pdf.output(str(tmp_path))
        almacenamiento_service.guardar_bytes(
            resultado.pdf_path,
            tmp_path.read_bytes(),
            content_type="application/pdf",
        )
    finally:
        tmp_path.unlink(missing_ok=True)


def _asegurar_configuracion() -> None:
    existentes = set(db.session.scalars(select(Configuracion.clave)).all())
    for clave, valor in CONFIGURACION_BASE:
        if clave not in existentes:
            db.session.add(Configuracion(clave=clave, valor=valor))


def _asegurar_especialidades() -> dict[str, Especialidad]:
    mapa = {e.nombre: e for e in db.session.scalars(select(Especialidad)).all()}
    for nombre in ESPECIALIDADES_SEED:
        if nombre not in mapa:
            esp = Especialidad(nombre=nombre)
            db.session.add(esp)
            mapa[nombre] = esp
    db.session.flush()
    return mapa


def _asegurar_genes_y_variantes() -> tuple[dict[str, Gen], dict[tuple[str, str], Variante]]:
    genes = {g.simbolo: g for g in db.session.scalars(select(Gen)).all()}
    for simbolo, nombre, es_hs in GENES_SEED:
        if simbolo not in genes:
            gen = Gen(simbolo=simbolo, nombre=nombre, es_hallazgo_secundario=es_hs)
            db.session.add(gen)
            genes[simbolo] = gen
    db.session.flush()

    simbolo_por_gen_id = {g.id: s for s, g in genes.items()}
    variantes_existentes: dict[tuple[str, str], Variante] = {}
    for var in db.session.scalars(select(Variante)).all():
        sim = simbolo_por_gen_id.get(var.gen_id)
        if sim:
            variantes_existentes[(sim, var.notacion)] = var

    for simbolo, lista in VARIANTES_POR_GEN.items():
        gen = genes[simbolo]
        for notacion, clinvar_id, clasificacion in lista:
            clave = (simbolo, notacion)
            if clave not in variantes_existentes:
                var = Variante(
                    gen_id=gen.id,
                    notacion=notacion,
                    clinvar_id=clinvar_id,
                    clasificacion=clasificacion,
                )
                db.session.add(var)
                variantes_existentes[clave] = var
    db.session.flush()
    return genes, variantes_existentes


def _asegurar_patologias_y_sintomas(
    genes: dict[str, Gen],
) -> tuple[dict[str, Patologia], dict[str, Sintoma]]:
    sintomas = {s.snomed_id: s for s in db.session.scalars(select(Sintoma)).all()}
    for p_info in PATOLOGIAS_SEED:
        for snomed_id, desc, _ in p_info["sintomas"]:
            if snomed_id not in sintomas:
                s = Sintoma(snomed_id=snomed_id, descripcion=desc)
                db.session.add(s)
                sintomas[snomed_id] = s
    for snomed_id, desc in SINTOMAS_CATALOGO_EXTRA:
        if snomed_id not in sintomas:
            s = Sintoma(snomed_id=snomed_id, descripcion=desc)
            db.session.add(s)
            sintomas[snomed_id] = s
    db.session.flush()

    patologias = {p.nombre: p for p in db.session.scalars(select(Patologia)).all()}
    pat_genes_existentes = {
        (pg.patologia_id, pg.gen_id) for pg in db.session.scalars(select(PatologiaGen)).all()
    }
    pat_sintomas_existentes = {
        (ps.patologia_id, ps.sintoma_id): ps.es_cardinal
        for ps in db.session.scalars(select(PatologiaSintoma)).all()
    }
    pat_con_cardinal = {
        pid for (pid, _sid), es_card in pat_sintomas_existentes.items() if es_card
    }

    for p_info in PATOLOGIAS_SEED:
        nombre = p_info["nombre"]
        pat = patologias.get(nombre)
        if pat is None:
            pat = Patologia(nombre=nombre, descripcion=p_info["descripcion"])
            db.session.add(pat)
            db.session.flush()
            patologias[nombre] = pat

        gen = genes[p_info["gen"]]
        if (pat.id, gen.id) not in pat_genes_existentes:
            db.session.add(PatologiaGen(patologia_id=pat.id, gen_id=gen.id))
            pat_genes_existentes.add((pat.id, gen.id))

        for snomed_id, _desc, es_cardinal in p_info["sintomas"]:
            sint = sintomas[snomed_id]
            if (pat.id, sint.id) in pat_sintomas_existentes:
                continue
            # Respeta uq_un_cardinal_por_patologia si ya existia otro cardinal previo
            cardinal_efectivo = es_cardinal and pat.id not in pat_con_cardinal
            db.session.add(
                PatologiaSintoma(
                    patologia_id=pat.id,
                    sintoma_id=sint.id,
                    es_cardinal=cardinal_efectivo,
                )
            )
            pat_sintomas_existentes[(pat.id, sint.id)] = cardinal_efectivo
            if cardinal_efectivo:
                pat_con_cardinal.add(pat.id)

    db.session.flush()
    return patologias, sintomas


def _asegurar_usuarios_y_medicos(
    esp_map: dict[str, Especialidad],
    pwd_hash: str,
    hashes_dispositivos: set[str],
    ahora: datetime,
) -> tuple[dict[str, Usuario], dict[str, Medico]]:
    usuarios_db = {u.email: u for u in db.session.scalars(select(Usuario)).all()}
    dispositivos_por_uid: dict[int, set[str]] = {}
    for uid, ident in db.session.execute(
        select(DispositivoConocido.usuario_id, DispositivoConocido.identificador)
    ).all():
        dispositivos_por_uid.setdefault(uid, set()).add(ident)

    medicos_por_uid = {m.usuario_id: m for m in db.session.scalars(select(Medico)).all()}
    matriculas_ocupadas = {m.matricula for m in medicos_por_uid.values()}

    usuarios_out: dict[str, Usuario] = {}
    medicos_out: dict[str, Medico] = {}

    for item in USUARIOS_STAFF:
        email = item["email"].strip().lower()
        usuario = usuarios_db.get(email)
        if usuario is None:
            usuario = Usuario(
                email=email,
                password_hash=pwd_hash,
                rol=item["rol"],
                nombre=item["nombre"],
                apellido=item["apellido"],
                telefono=item["telefono"],
                debe_cambiar_password=False,
            )
            db.session.add(usuario)
            db.session.flush()
            usuarios_db[email] = usuario
        else:
            usuario.password_hash = pwd_hash
            usuario.rol = item["rol"]
            usuario.debe_cambiar_password = False

        existentes_u = dispositivos_por_uid.setdefault(usuario.id, set())
        for dhash in sorted(hashes_dispositivos - existentes_u):
            db.session.add(
                DispositivoConocido(
                    usuario_id=usuario.id,
                    identificador=dhash,
                    ultimo_acceso=ahora,
                )
            )
            existentes_u.add(dhash)

        usuarios_out[email] = usuario

        if item["rol"] in (Rol.MEDICO, Rol.GERENTE_MEDICO):
            medico = medicos_por_uid.get(usuario.id)
            if medico is None:
                mat = item["matricula"]
                if mat in matriculas_ocupadas:
                    mat = f"MP-{50000 + usuario.id}"
                medico = Medico(usuario_id=usuario.id, matricula=mat)
                db.session.add(medico)
                db.session.flush()
                medicos_por_uid[usuario.id] = medico
                matriculas_ocupadas.add(mat)

            for nombre_esp in item.get("especialidades", ("Genética Médica",)):
                esp = esp_map[nombre_esp]
                if esp not in medico.especialidades:
                    medico.especialidades.append(esp)
            medicos_out[email] = medico

    # Asegura especialidad en cualquier medico previo sin especialidades (directorio E40)
    esp_base = esp_map["Genética Médica"]
    for med in medicos_por_uid.values():
        if not med.especialidades:
            med.especialidades.append(esp_base)

    db.session.flush()
    return usuarios_out, medicos_out


def _asegurar_pacientes_y_autorizaciones(
    *,
    usuarios_map: dict[str, Usuario],
    medicos_map: dict[str, Medico],
    patologias: dict[str, Patologia],
    sintomas: dict[str, Sintoma],
    pwd_hash: str,
    hashes_dispositivos: set[str],
    ahora: datetime,
) -> dict[str, Paciente]:
    usuarios_db = {u.email: u for u in db.session.scalars(select(Usuario)).all()}
    pacientes_por_uid = {p.usuario_id: p for p in db.session.scalars(select(Paciente)).all()}
    dnis_ocupados = {p.dni for p in pacientes_por_uid.values()}
    dispositivos_por_uid: dict[int, set[str]] = {}
    for uid, ident in db.session.execute(
        select(DispositivoConocido.usuario_id, DispositivoConocido.identificador)
    ).all():
        dispositivos_por_uid.setdefault(uid, set()).add(ident)

    especificaciones = (
        {
            "email": "paciente@lab.com",
            "nombre": "Paciente",
            "apellido": "Lab",
            "telefono": "2215100007",
            "dni": "40111222",
            "fecha_nacimiento": date(1995, 5, 15),
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Fabry",
            "historia_clinica": (
                "Paciente adulto de 31 años con acroparestesias en manos y pies desde la adolescencia, "
                "hipohidrosis marcada e intolerancia al ejercicio. Antecedente materno de nefropatía."
            ),
            "tipo_sospecha": "clinica",
            "sintomas": ("225566008", "4556007"),
            "familiares": (
                {"parentesco": "madre", "nombre": "Laura Lab", "diagnostico_previo": "Sospecha Fabry"},
                {"parentesco": "hermano", "nombre": "Nicolás Lab", "diagnostico_previo": None},
            ),
            "responsable_nombre": None,
            "responsable_dni": None,
        },
        {
            "email": "paciente.sofia@lab.com",
            "nombre": "Sofía",
            "apellido": "Morales",
            "telefono": "2215400201",
            "dni": "40440001",
            "fecha_nacimiento": date(1992, 9, 8),
            "medico_email": "hematologa@lab.com",
            "patologia": "Enfermedad de Pompe",
            "historia_clinica": (
                "Paciente femenina de 34 años con debilidad muscular proximal progresiva de cintura "
                "pelviana y elevación persistente de CPK sérica (680 U/L)."
            ),
            "tipo_sospecha": "familiar",
            "sintomas": ("26544005", "267036007"),
            "familiares": (
                {"parentesco": "padre", "nombre": "Héctor Morales", "diagnostico_previo": "Miopatía proximal"},
            ),
            "responsable_nombre": None,
            "responsable_dni": None,
        },
        {
            "email": "paciente.lucas@lab.com",
            "nombre": "Lucas",
            "apellido": "Fernández",
            "telefono": "2215400202",
            "dni": "48440002",
            "fecha_nacimiento": date(2016, 3, 22),
            "medico_email": "pediatra@lab.com",
            "patologia": "Enfermedad de Gaucher",
            "historia_clinica": (
                "Paciente pediátrico de 10 años con hepatoesplenomegalia moderada, trombocitopenia "
                "leve y dolor óseo recurrente en fémur izquierdo. Sin autorización a terceros."
            ),
            "tipo_sospecha": "clinica",
            "sintomas": ("80515008", "271737000"),
            "familiares": (),
            "responsable_nombre": "Gustavo Fernández",
            "responsable_dni": "28440002",
        },
        {
            "email": "paciente.bautista@lab.com",
            "nombre": "Bautista",
            "apellido": "Ríos",
            "telefono": "2215400203",
            "dni": "59900901",
            "fecha_nacimiento": hoy_argentina() - timedelta(days=60),
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Pompe",
            "historia_clinica": (
                "Lactante de 2 meses derivado por hipotonía generalizada, debilidad muscular "
                "proximal y cardiomegalia. Caso prioritario Pompe urgente (< 4 meses)."
            ),
            "tipo_sospecha": "clinica",
            "sintomas": ("26544005", "8186001"),
            "familiares": (),
            "responsable_nombre": "Mariana Ríos",
            "responsable_dni": "34900901",
        },
    )

    pacientes_out: dict[str, Paciente] = {}
    for spec in especificaciones:
        email = spec["email"]
        u_pac = usuarios_db.get(email)
        if u_pac is None:
            u_pac = Usuario(
                email=email,
                password_hash=pwd_hash,
                rol=Rol.PACIENTE,
                nombre=spec["nombre"],
                apellido=spec["apellido"],
                telefono=spec["telefono"],
                debe_cambiar_password=False,
            )
            db.session.add(u_pac)
            db.session.flush()
            usuarios_db[email] = u_pac
        else:
            u_pac.password_hash = pwd_hash
            u_pac.debe_cambiar_password = False

        existentes_u = dispositivos_por_uid.setdefault(u_pac.id, set())
        for dhash in sorted(hashes_dispositivos - existentes_u):
            db.session.add(
                DispositivoConocido(
                    usuario_id=u_pac.id,
                    identificador=dhash,
                    ultimo_acceso=ahora,
                )
            )
            existentes_u.add(dhash)
        usuarios_map[email] = u_pac

        pac = pacientes_por_uid.get(u_pac.id)
        if pac is None:
            dni = spec["dni"]
            if dni in dnis_ocupados:
                dni = str(59_000_000 + u_pac.id)
            pac = Paciente(
                usuario_id=u_pac.id,
                medico_id=medicos_map[spec["medico_email"]].id,
                dni=dni,
                fecha_nacimiento=spec["fecha_nacimiento"],
                diagnostico_presuntivo_id=patologias[spec["patologia"]].id,
                historia_clinica=spec["historia_clinica"],
                tipo_sospecha=spec["tipo_sospecha"],
                responsable_nombre=spec["responsable_nombre"],
                responsable_dni=spec["responsable_dni"],
            )
            db.session.add(pac)
            db.session.flush()
            pacientes_por_uid[u_pac.id] = pac
            dnis_ocupados.add(dni)

        sint_actuales = {s.id for s in pac.sintomas}
        for snomed_id in spec["sintomas"]:
            sint = sintomas[snomed_id]
            if sint.id not in sint_actuales:
                db.session.add(PacienteSintoma(paciente_id=pac.id, sintoma_id=sint.id))
                sint_actuales.add(sint.id)

        if not pac.familiares and spec["familiares"]:
            for fam in spec["familiares"]:
                db.session.add(
                    Familiar(
                        paciente_id=pac.id,
                        parentesco=fam["parentesco"],
                        nombre=fam["nombre"],
                        diagnostico_previo=fam["diagnostico_previo"],
                    )
                )
        pacientes_out[email] = pac

    db.session.flush()

    # Backfill idempotente: todo paciente previo sin autorizaciones recibe la de su medico de alta
    pacs_con_aut = set(
        db.session.scalars(select(PacienteMedicoAutorizado.paciente_id).distinct()).all()
    )
    medicos_por_id = {m.id: m for m in db.session.scalars(select(Medico)).all()}
    for pac in pacientes_por_uid.values():
        if pac.id not in pacs_con_aut and pac.medico_id is not None:
            med = medicos_por_id.get(pac.medico_id)
            db.session.add(
                PacienteMedicoAutorizado(
                    paciente_id=pac.id,
                    medico_id=pac.medico_id,
                    otorgada_por_usuario_id=med.usuario_id if med else pac.usuario_id,
                    activa=True,
                    otorgada_en=ahora - timedelta(days=10),
                )
            )
            pacs_con_aut.add(pac.id)
    db.session.flush()

    # Escenario 40: autorizaciones adicionales activas + 1 revocada historica
    _asegurar_autorizacion_activa(
        paciente=pacientes_out["paciente@lab.com"],
        medico=medicos_map["hematologa@lab.com"],
        otorgada_por_uid=usuarios_map["paciente@lab.com"].id,
        otorgada_en=ahora - timedelta(days=2),
        motivo="Interconsulta hematológica inicial [seed_juan:e40_aut_hematologa]",
        crear_aviso=True,
    )
    _asegurar_autorizacion_revocada_historica(
        paciente=pacientes_out["paciente@lab.com"],
        medico=medicos_map["neurologo@lab.com"],
        otorgada_por_uid=usuarios_map["paciente@lab.com"].id,
        otorgada_en=ahora - timedelta(days=5),
        revocada_en=ahora - timedelta(days=1),
    )
    _asegurar_autorizacion_activa(
        paciente=pacientes_out["paciente.sofia@lab.com"],
        medico=medicos_map["medico@lab.com"],
        otorgada_por_uid=usuarios_map["paciente.sofia@lab.com"].id,
        otorgada_en=ahora - timedelta(hours=12),
        motivo="Interconsulta con médico tratante [seed_juan:e40_aut_sofia_medico]",
        crear_aviso=True,
    )
    _asegurar_autorizacion_activa(
        paciente=pacientes_out["paciente.lucas@lab.com"],
        medico=medicos_map["gerente@lab.com"],
        otorgada_por_uid=usuarios_map["paciente.lucas@lab.com"].id,
        otorgada_en=ahora - timedelta(hours=6),
        motivo="Supervisión por gerencia médica [seed_juan:e40_aut_lucas_gerente]",
        crear_aviso=True,
    )

    return pacientes_out


def _asegurar_autorizacion_activa(
    *,
    paciente: Paciente,
    medico: Medico,
    otorgada_por_uid: int,
    otorgada_en: datetime,
    motivo: str,
    crear_aviso: bool,
) -> None:
    activa = db.session.scalar(
        select(PacienteMedicoAutorizado.id).where(
            PacienteMedicoAutorizado.paciente_id == paciente.id,
            PacienteMedicoAutorizado.medico_id == medico.id,
            PacienteMedicoAutorizado.activa.is_(True),
        )
    )
    if activa is not None:
        return

    previas = list(
        db.session.scalars(
            select(PacienteMedicoAutorizado.medico_id).where(
                PacienteMedicoAutorizado.paciente_id == paciente.id,
                PacienteMedicoAutorizado.activa.is_(True),
            )
        ).all()
    )
    db.session.add(
        PacienteMedicoAutorizado(
            paciente_id=paciente.id,
            medico_id=medico.id,
            otorgada_por_usuario_id=otorgada_por_uid,
            activa=True,
            otorgada_en=otorgada_en,
            revocada_en=None,
        )
    )
    db.session.add(
        RegistroModificacion(
            entidad_tipo=EntidadAuditable.PACIENTE,
            entidad_id=paciente.id,
            accion=TipoAccionAuditoria.MODIFICACION,
            usuario_id=otorgada_por_uid,
            origen="usuario",
            cambios={
                "medicos_autorizados_ids": {
                    "anterior": sorted(previas),
                    "nuevo": sorted(set(previas) | {medico.id}),
                }
            },
            motivo=motivo,
            fecha=otorgada_en,
        )
    )
    if crear_aviso:
        nombre_pac = f"{paciente.usuario.nombre} {paciente.usuario.apellido}".strip()
        db.session.add(
            Aviso(
                usuario_id=medico.usuario_id,
                mensaje=(
                    f"El paciente {nombre_pac} le otorgó autorización para consultar "
                    "su historia clínica."
                ),
                leido=False,
                canal=CanalAviso.APP,
                enviado=True,
                enviado_en=otorgada_en,
            )
        )
    db.session.flush()


def _asegurar_autorizacion_revocada_historica(
    *,
    paciente: Paciente,
    medico: Medico,
    otorgada_por_uid: int,
    otorgada_en: datetime,
    revocada_en: datetime,
) -> None:
    existe = db.session.scalar(
        select(PacienteMedicoAutorizado.id).where(
            PacienteMedicoAutorizado.paciente_id == paciente.id,
            PacienteMedicoAutorizado.medico_id == medico.id,
        )
    )
    if existe is not None:
        return

    db.session.add(
        PacienteMedicoAutorizado(
            paciente_id=paciente.id,
            medico_id=medico.id,
            otorgada_por_usuario_id=otorgada_por_uid,
            activa=False,
            otorgada_en=otorgada_en,
            revocada_en=revocada_en,
        )
    )
    db.session.add(
        RegistroModificacion(
            entidad_tipo=EntidadAuditable.PACIENTE,
            entidad_id=paciente.id,
            accion=TipoAccionAuditoria.MODIFICACION,
            usuario_id=otorgada_por_uid,
            origen="usuario",
            cambios={
                "medicos_autorizados_ids": {
                    "anterior": [paciente.medico_id, medico.id],
                    "nuevo": [paciente.medico_id],
                }
            },
            motivo="Fin de interconsulta neurológica [seed_juan:e40_rev_neurologo]",
            fecha=revocada_en,
        )
    )
    db.session.flush()


def _cargar_estudios_sembrados_previos() -> dict[str, Estudio]:
    """Busca en una sola consulta los estudios ya creados por seed_juan usando el marcador en motivo."""
    filas = db.session.execute(
        select(RegistroModificacion.entidad_id, RegistroModificacion.motivo).where(
            RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
            RegistroModificacion.motivo.like(f"%{PREFIJO_MARCADOR}%"),
        )
    ).all()

    clave_a_id: dict[str, int] = {}
    for entidad_id, motivo in filas:
        if not motivo or PREFIJO_MARCADOR not in motivo:
            continue
        inicio = motivo.index(PREFIJO_MARCADOR) + len(PREFIJO_MARCADOR)
        fin = motivo.find("]", inicio)
        if fin != -1:
            clave_a_id[motivo[inicio:fin]] = entidad_id

    if not clave_a_id:
        return {}

    estudios = {
        e.id: e
        for e in db.session.scalars(
            select(Estudio).where(Estudio.id.in_(set(clave_a_id.values())))
        ).all()
    }
    return {
        clave: estudios[eid]
        for clave, eid in clave_a_id.items()
        if eid in estudios
    }


def _asegurar_estudio_semilla(
    *,
    clave: str,
    spec: dict[str, Any],
    previos: dict[str, Estudio],
    pacientes: dict[str, Paciente],
    medicos: dict[str, Medico],
    usuarios: dict[str, Usuario],
    patologias: dict[str, Patologia],
    genes: dict[str, Gen],
    variantes: dict[tuple[str, str], Variante],
    ahora: datetime,
    hoy: date,
    datos_crudos_pendientes: list[tuple[str, bytes]],
    pdfs_pendientes: list[tuple[Estudio, Analisis, Resultado, list[Variante]]],
) -> tuple[Estudio, bool]:
    existente = previos.get(clave)
    if existente is not None:
        # Si es un estudio VUS sin reanalisis posterior, actualiza su fecha relativa a hoy
        if spec.get("dias_vus") is not None and existente.analisis:
            ultimo = existente.analisis[-1]
            res = ultimo.resultado
            if res is not None and res.diagnostico == ConclusionDiagnostica.VUS:
                nueva_fecha = hoy + timedelta(days=spec["dias_vus"])
                if existente.fecha_reevaluacion_vus != nueva_fecha:
                    nueva_emision = datetime.combine(_restar_un_anio(nueva_fecha), time(14, 30, 0))
                    existente.fecha_reevaluacion_vus = nueva_fecha
                    res.fecha_proximo_estudio = nueva_fecha
                    res.generado_en = nueva_emision
                    vars_objs = [av.variante for av in ultimo.variantes]
                    pdfs_pendientes.append((existente, ultimo, res, vars_objs))
        return existente, False

    paciente = pacientes[spec["paciente_email"]]
    medico = medicos[spec["medico_email"]]
    patologia = patologias[spec["patologia"]]
    u_admin = usuarios["administrativo@lab.com"]
    u_bio = usuarios["bioinformatico@lab.com"]

    dias_vus = spec.get("dias_vus")
    fecha_reev_vus = (hoy + timedelta(days=dias_vus)) if dias_vus is not None else None
    if fecha_reev_vus is not None:
        ts = datetime.combine(_restar_un_anio(fecha_reev_vus), time(14, 30, 0))
    else:
        ts = ahora + timedelta(hours=spec.get("offset_horas", 0))

    estudio = Estudio(
        paciente_id=paciente.id,
        medico_id=medico.id,
        patologia_sospechada_id=patologia.id,
        estado=spec["estado"],
        quiere_hallazgos_secundarios=spec["quiere_hallazgos_secundarios"],
        es_pompe_urgente=spec["es_pompe_urgente"],
        ausencias=0,
        fecha_reevaluacion_vus=fecha_reev_vus,
        created_at=ts,
        updated_at=ts,
    )
    db.session.add(estudio)
    db.session.flush()

    genes_ids: list[int] = []
    for simbolo, origen in spec["genes"]:
        gen = genes[simbolo]
        db.session.add(EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=origen))
        genes_ids.append(gen.id)

    resultado_creado: Resultado | None = None
    if spec["con_datos_crudos"]:
        dc_rel = f"storage/datos_crudos/estudio_{estudio.id}.txt"
        contenido_dc = (
            f">estudio_{estudio.id}_{clave}\n"
            + ("ATCGGCTAGCTAGCTAATCGATCGATCGATCG\n" * 4)
        ).encode("utf-8")
        datos_crudos_pendientes.append((dc_rel, contenido_dc))
        db.session.add(
            DatosCrudos(
                estudio_id=estudio.id,
                cargado_por_id=u_admin.id,
                archivo_path=dc_rel,
                cargado_en=ts,
            )
        )

        bio_id = u_bio.id if spec["asignado_a_bio"] else None
        analisis = Analisis(
            estudio_id=estudio.id,
            tipo=TipoAnalisis.INICIAL,
            bioinformatico_id=bio_id,
            created_at=ts,
        )
        db.session.add(analisis)
        db.session.flush()

        for gid in genes_ids:
            db.session.add(AnalisisGen(analisis_id=analisis.id, gen_id=gid))

        if spec["diagnostico"] is not None:
            vars_objs = [variantes[(sim, notac)] for sim, notac in spec["variantes"]]
            for var in vars_objs:
                db.session.add(AnalisisVariante(analisis_id=analisis.id, variante_id=var.id))

            pdf_rel = f"storage/resultados/resultado_analisis_{analisis.id}.pdf"
            diagnostico: ConclusionDiagnostica = spec["diagnostico"]
            resultado_creado = Resultado(
                analisis_id=analisis.id,
                positivo=(diagnostico == ConclusionDiagnostica.POSITIVO),
                diagnostico=diagnostico,
                fecha_proximo_estudio=fecha_reev_vus,
                pdf_path=pdf_rel,
                generado_en=ts,
            )
            db.session.add(resultado_creado)
            db.session.flush()
            pdfs_pendientes.append((estudio, analisis, resultado_creado, vars_objs))

            if spec.get("crear_avisos_resultado"):
                msg_res = (
                    f"El resultado de su estudio #{estudio.id} ({patologia.nombre}) "
                    "ya se encuentra disponible para consultar y descargar."
                )
                for dest_uid in (paciente.usuario_id, medico.usuario_id):
                    for canal in (CanalAviso.APP, CanalAviso.MAIL):
                        db.session.add(
                            Aviso(
                                usuario_id=dest_uid,
                                mensaje=msg_res,
                                leido=False,
                                canal=canal,
                                enviado=True,
                                enviado_en=ts,
                            )
                        )

    cambios_auditoria: dict[str, Any] = {
        "estado": {"anterior": None, "nuevo": estudio.estado.value},
    }
    if resultado_creado is not None:
        cambios_auditoria["resultado_id"] = {"anterior": None, "nuevo": resultado_creado.id}
        cambios_auditoria["diagnostico"] = {"anterior": None, "nuevo": resultado_creado.diagnostico.value}
    if fecha_reev_vus is not None:
        cambios_auditoria["fecha_reevaluacion_vus"] = {
            "anterior": None,
            "nuevo": fecha_reev_vus.isoformat(),
        }

    actor_auditoria_id = u_bio.id if spec["asignado_a_bio"] else medico.usuario_id
    db.session.add(
        RegistroModificacion(
            entidad_tipo=EntidadAuditable.ESTUDIO,
            entidad_id=estudio.id,
            accion=TipoAccionAuditoria.CREACION,
            usuario_id=actor_auditoria_id,
            origen="usuario",
            cambios=cambios_auditoria,
            motivo=f"{spec['descripcion']} {PREFIJO_MARCADOR}{clave}]",
            fecha=ts,
        )
    )
    return estudio, True


ESTUDIOS_SEED: tuple[tuple[str, dict[str, Any]], ...] = (
    (
        "e15_corea_pompe",
        {
            "escenarios": "E15 (Paso 1 - Carga ACTG)",
            "descripcion": "Estudio Pompe urgente en viaje a Corea listo para cargar datos crudos ACTG",
            "paciente_email": "paciente.bautista@lab.com",
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Pompe",
            "estado": EstadoEstudio.EN_VIAJE_COREA,
            "es_pompe_urgente": True,
            "quiere_hallazgos_secundarios": True,
            "genes": (("GAA", OrigenGen.PATOLOGIA), ("BRCA1", OrigenGen.HALLAZGO_SECUNDARIO)),
            "con_datos_crudos": False,
            "asignado_a_bio": False,
            "diagnostico": None,
            "variantes": (),
            "offset_horas": -4,
        },
    ),
    (
        "e15_bandeja_pompe",
        {
            "escenarios": "E15 (Paso 2 - Prioridad Pompe urgente)",
            "descripcion": "Estudio Pompe urgente en bandeja de bioinformática (debe aparecer primero)",
            "paciente_email": "paciente.bautista@lab.com",
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Pompe",
            "estado": EstadoEstudio.EN_ANALISIS_BIOINFORMATICA,
            "es_pompe_urgente": True,
            "quiere_hallazgos_secundarios": True,
            "genes": (("GAA", OrigenGen.PATOLOGIA), ("BRCA2", OrigenGen.HALLAZGO_SECUNDARIO)),
            "con_datos_crudos": True,
            "asignado_a_bio": False,
            "diagnostico": None,
            "variantes": (),
            "offset_horas": 0,
        },
    ),
    (
        "e15_bandeja_fabry",
        {
            "escenarios": "E15 (Paso 2 - Bandeja normal mas antiguo)",
            "descripcion": "Estudio Fabry normal en bandeja de bioinformática (más antiguo que Pompe urgente)",
            "paciente_email": "paciente@lab.com",
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Fabry",
            "estado": EstadoEstudio.EN_ANALISIS_BIOINFORMATICA,
            "es_pompe_urgente": False,
            "quiere_hallazgos_secundarios": True,
            "genes": (("GLA", OrigenGen.PATOLOGIA), ("BRCA1", OrigenGen.HALLAZGO_SECUNDARIO)),
            "con_datos_crudos": True,
            "asignado_a_bio": False,
            "diagnostico": None,
            "variantes": (),
            "offset_horas": -3,
        },
    ),
    (
        "e24_e16_en_analisis",
        {
            "escenarios": "E24 + E16 (Consultar variantes e informar resultado)",
            "descripcion": "Estudio tomado por bioinformatico@lab.com listo para consultar variantes y cargar resultado",
            "paciente_email": "paciente@lab.com",
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Gaucher",
            "estado": EstadoEstudio.EN_ANALISIS_BIOINFORMATICO,
            "es_pompe_urgente": False,
            "quiere_hallazgos_secundarios": False,
            "genes": (("GBA1", OrigenGen.PATOLOGIA), ("SMPD1", OrigenGen.MANUAL)),
            "con_datos_crudos": True,
            "asignado_a_bio": True,
            "diagnostico": None,
            "variantes": (),
            "offset_horas": -2,
        },
    ),
    (
        "e37_resultado_positivo",
        {
            "escenarios": "E37 (Descargar resultado PDF - Positivo)",
            "descripcion": "Estudio Fabry positivo con PDF generado y avisos listos para descargar",
            "paciente_email": "paciente@lab.com",
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Fabry",
            "estado": EstadoEstudio.RESULTADO_CARGADO,
            "es_pompe_urgente": False,
            "quiere_hallazgos_secundarios": False,
            "genes": (("GLA", OrigenGen.PATOLOGIA),),
            "con_datos_crudos": True,
            "asignado_a_bio": True,
            "diagnostico": ConclusionDiagnostica.POSITIVO,
            "variantes": (("GLA", "c.679C>T"), ("GLA", "c.-10C>T")),
            "crear_avisos_resultado": True,
            "offset_horas": -24,
        },
    ),
    (
        "e17_listo_reanalisis",
        {
            "escenarios": "E17 (Reanalizar estudio - Negativo inicial)",
            "descripcion": "Estudio Gaucher negativo con DatosCrudos listo para solicitar reanálisis con nuevos genes",
            "paciente_email": "paciente@lab.com",
            "medico_email": "medico@lab.com",
            "patologia": "Enfermedad de Gaucher",
            "estado": EstadoEstudio.RESULTADO_CARGADO,
            "es_pompe_urgente": False,
            "quiere_hallazgos_secundarios": False,
            "genes": (("GBA1", OrigenGen.PATOLOGIA),),
            "con_datos_crudos": True,
            "asignado_a_bio": True,
            "diagnostico": ConclusionDiagnostica.NEGATIVO,
            "variantes": (("GBA1", "c.1093G>A"),),
            "crear_avisos_resultado": False,
            "offset_horas": -48,
        },
    ),
    (
        "e43_vus_proximo",
        {
            "escenarios": "E43 (Seguimiento VUS - Proximo en 5 dias)",
            "descripcion": "Estudio ASMD con diagnóstico VUS próximo a cumplir 1 año (en 5 días)",
            "paciente_email": "paciente@lab.com",
            "medico_email": "medico@lab.com",
            "patologia": "ASMD (Deficiencia de esfingomielinasa ácida)",
            "estado": EstadoEstudio.RESULTADO_CARGADO,
            "es_pompe_urgente": False,
            "quiere_hallazgos_secundarios": False,
            "genes": (("SMPD1", OrigenGen.PATOLOGIA),),
            "con_datos_crudos": True,
            "asignado_a_bio": True,
            "diagnostico": ConclusionDiagnostica.VUS,
            "variantes": (("SMPD1", "c.1493G>A"),),
            "crear_avisos_resultado": False,
            "dias_vus": 5,
        },
    ),
    (
        "e43_vus_vencido",
        {
            "escenarios": "E43 + E40 (Seguimiento VUS vencido visible por autorizacion)",
            "descripcion": "Estudio Pompe con diagnóstico VUS vencido hace 2 días (paciente Sofía, visible por medico@lab.com)",
            "paciente_email": "paciente.sofia@lab.com",
            "medico_email": "hematologa@lab.com",
            "patologia": "Enfermedad de Pompe",
            "estado": EstadoEstudio.RESULTADO_CARGADO,
            "es_pompe_urgente": False,
            "quiere_hallazgos_secundarios": False,
            "genes": (("GAA", OrigenGen.PATOLOGIA),),
            "con_datos_crudos": True,
            "asignado_a_bio": True,
            "diagnostico": ConclusionDiagnostica.VUS,
            "variantes": (("GAA", "c.1726G>A"),),
            "crear_avisos_resultado": False,
            "dias_vus": -2,
        },
    ),
)


def sembrar_escenarios_juan() -> dict[str, Any]:
    """Ejecuta el seed idempotente dentro del app_context activo de Flask."""
    create_tables()
    _asegurar_indices_postgres()

    ahora = _ahora_utc_naive()
    hoy = hoy_argentina()
    pwd_hash = hashear_password(PASSWORD_DEMO)

    # Preserva dispositivos verificados existentes para permitir login sin bloqueo 2FA
    hashes_dispositivos = {sha256_hex(d) for d in DISPOSITIVOS_BASE}
    hashes_dispositivos.update(
        db.session.scalars(select(DispositivoConocido.identificador).distinct()).all()
    )

    datos_crudos_pendientes: list[tuple[str, bytes]] = []
    pdfs_pendientes: list[tuple[Estudio, Analisis, Resultado, list[Variante]]] = []
    estudios_resumen: list[dict[str, Any]] = []

    try:
        _asegurar_configuracion()
        esp_map = _asegurar_especialidades()
        genes, variantes = _asegurar_genes_y_variantes()
        patologias, sintomas = _asegurar_patologias_y_sintomas(genes)
        usuarios_map, medicos_map = _asegurar_usuarios_y_medicos(
            esp_map, pwd_hash, hashes_dispositivos, ahora
        )
        pacientes_map = _asegurar_pacientes_y_autorizaciones(
            usuarios_map=usuarios_map,
            medicos_map=medicos_map,
            patologias=patologias,
            sintomas=sintomas,
            pwd_hash=pwd_hash,
            hashes_dispositivos=hashes_dispositivos,
            ahora=ahora,
        )

        estudios_previos = _cargar_estudios_sembrados_previos()
        for clave, spec in ESTUDIOS_SEED:
            estudio, creado = _asegurar_estudio_semilla(
                clave=clave,
                spec=spec,
                previos=estudios_previos,
                pacientes=pacientes_map,
                medicos=medicos_map,
                usuarios=usuarios_map,
                patologias=patologias,
                genes=genes,
                variantes=variantes,
                ahora=ahora,
                hoy=hoy,
                datos_crudos_pendientes=datos_crudos_pendientes,
                pdfs_pendientes=pdfs_pendientes,
            )
            estudios_resumen.append(
                {
                    "clave": clave,
                    "estudio_id": estudio.id,
                    "creado": creado,
                    "estado": estudio.estado.value,
                    "patologia": spec["patologia"],
                    "paciente_email": spec["paciente_email"],
                    "escenarios": spec["escenarios"],
                    "fecha_reevaluacion_vus": (
                        estudio.fecha_reevaluacion_vus.isoformat()
                        if estudio.fecha_reevaluacion_vus
                        else None
                    ),
                }
            )

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    # Escribe archivos de datos crudos y PDFs fuera de la transaccion SQL
    for dc_rel, contenido_dc in datos_crudos_pendientes:
        almacenamiento_service.guardar_bytes(
            dc_rel,
            contenido_dc,
            content_type="text/plain; charset=utf-8",
        )
    for estudio, analisis, resultado, vars_objs in pdfs_pendientes:
        _guardar_pdf_resultado(estudio, analisis, resultado, vars_objs)

    return {
        "password": PASSWORD_DEMO,
        "patologias": sorted(patologias.keys()),
        "usuarios": [
            {"email": email, "rol": u.rol.value}
            for email, u in sorted(usuarios_map.items())
        ],
        "estudios": estudios_resumen,
        "pdfs_generados": len(pdfs_pendientes),
    }


def main() -> None:
    app = create_app()
    with app.app_context():
        res = sembrar_escenarios_juan()

    print("=" * 72)
    print(f"SEED JUAN CARGADA DE FORMA IDEMPOTENTE (clave comun: {res['password']})")
    print("=" * 72)
    print("Patologias base (E23/E25):", ", ".join(res["patologias"]))
    print("  * Mucopolisacaridosis 1 queda libre para probar alta en vivo (E23)")
    print("-" * 72)
    print("Usuarios listos (sin 2FA ni cambio de clave inicial):")
    for u in res["usuarios"]:
        print(f" - {u['email']:28s} | {u['rol']}")
    print("-" * 72)
    print("Estudios sembrados:")
    for est in res["estudios"]:
        marca = "NUEVO" if est["creado"] else "EXISTENTE"
        vus_txt = f" | VUS={est['fecha_reevaluacion_vus']}" if est["fecha_reevaluacion_vus"] else ""
        print(
            f" - #{est['estudio_id']:<3d} [{marca:9s}] {est['estado']:33s} | "
            f"{est['paciente_email']:26s} | {est['escenarios']}{vus_txt}"
        )
    print(f"PDFs generados/actualizados en storage: {res['pdfs_generados']}")
    print("=" * 72)


if __name__ == "__main__":
    main()
