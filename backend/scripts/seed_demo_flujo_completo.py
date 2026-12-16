"""Script para reconstruir la BD desde cero con solo los datos minimos de la demo.

Deja la base de datos PostgreSQL completamente limpia (0 estudios, 0 turnos, 0 muestras,
0 sample sets) y carga unicamente:
  - Configuracion base del sistema.
  - Catalogos clinicos (patologias, sintomas SNOMED, genes y variantes).
  - Catalogo de obras sociales y 5 centros de extraccion en Buenos Aires.
  - 1 usuario por cada rol (@lab.com, clave Clave1234), conservando los dispositivos
    verificados previos para iniciar sesion sin bloqueo 2FA.
  - 2 pacientes limpios (0 estudios, 0 muestras):
    1) Lactante de 60 dias con sospecha de Enfermedad de Pompe (Pompe urgente < 4 meses).
    2) Paciente adulta con sospecha de Enfermedad de Fabry (flujo estandar, sin Pompe urgente).

Uso (desde backend/):
    poetry run python scripts/seed_demo_flujo_completo.py
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import inspect, select
from src import create_app
from src.core.database import db, reset_db
from src.core.models import (
    CentroExtraccion,
    ClasificacionVariante,
    Configuracion,
    DispositivoConocido,
    Especialidad,
    Gen,
    Medico,
    ObraSocial,
    Paciente,
    PacienteMedicoAutorizado,
    PacienteSintoma,
    Patologia,
    PatologiaGen,
    PatologiaSintoma,
    Rol,
    Sintoma,
    Transportista,
    Usuario,
    Variante,
)
from src.core.services import almacenamiento_service
from src.core.services.seguridad import hashear_password, sha256_hex

PASSWORD_DEMO = "Clave1234"
DISPOSITIVOS_BASE = ("pc-lab", "pc-oficina")
PROVINCIA_DEMO = "Buenos Aires"
ESPECIALIDAD_BASE = "Genética Médica"

USUARIOS_POR_ROL: list[dict] = [
    {
        "email": "admin@lab.com",
        "rol": Rol.ADMIN_GENERAL,
        "nombre": "Admin",
        "apellido": "General",
        "telefono": "2215100001",
    },
    {
        "email": "administrativo@lab.com",
        "rol": Rol.ADMINISTRATIVO,
        "nombre": "Personal",
        "apellido": "Administrativo",
        "telefono": "2215100002",
    },
    {
        "email": "medico@lab.com",
        "rol": Rol.MEDICO,
        "nombre": "Medico",
        "apellido": "Lab",
        "telefono": "2215100003",
        "matricula": "MN-20001",
    },
    {
        "email": "gerente@lab.com",
        "rol": Rol.GERENTE_MEDICO,
        "nombre": "Gerente",
        "apellido": "Medico",
        "telefono": "2215100004",
        "matricula": "MN-20002",
    },
    {
        "email": "bioinformatico@lab.com",
        "rol": Rol.BIOINFORMATICO,
        "nombre": "Equipo",
        "apellido": "Bioinformatico",
        "telefono": "2215100005",
    },
    {
        "email": "transportista@lab.com",
        "rol": Rol.TRANSPORTISTA,
        "nombre": "Transportista",
        "apellido": "Lab",
        "telefono": "2215100006",
        "provincia": PROVINCIA_DEMO,
    },
    {
        "email": "paciente@lab.com",
        "rol": Rol.PACIENTE,
        "nombre": "Bautista",
        "apellido": "Rios",
        "telefono": "2215100007",
    },
    {
        "email": "paciente.fabry@lab.com",
        "rol": Rol.PACIENTE,
        "nombre": "Camila",
        "apellido": "Delgado",
        "telefono": "2215100008",
    },
]

assert {u["rol"] for u in USUARIOS_POR_ROL} == set(Rol)

OBRAS_SOCIALES_DEMO: list[tuple[str, str, Decimal]] = [
    ("OSDE", "115404", Decimal("80.00")),
    ("Swiss Medical", "800501", Decimal("70.00")),
    ("IOMA", "900102", Decimal("100.00")),
    ("Galeno", "119201", Decimal("75.00")),
]

CENTROS_DEMO: list[dict] = [
    {
        "nombre": "Laboratorio BioGen - La Plata Centro",
        "direccion": "Calle 7 Nro 850, La Plata",
        "provincia": PROVINCIA_DEMO,
        "latitud": -34.9205,
        "longitud": -57.9536,
    },
    {
        "nombre": "Centro Extraccion Plaza Italia",
        "direccion": "Diag. 74 Nro 1520, La Plata",
        "provincia": PROVINCIA_DEMO,
        "latitud": -34.9102,
        "longitud": -57.9554,
    },
    {
        "nombre": "Centro Medico City Bell",
        "direccion": "Cantilo Nro 420, City Bell",
        "provincia": PROVINCIA_DEMO,
        "latitud": -34.8682,
        "longitud": -58.0468,
    },
    {
        "nombre": "Laboratorio Sur - Berisso",
        "direccion": "Av. Montevideo 1180, Berisso",
        "provincia": PROVINCIA_DEMO,
        "latitud": -34.8728,
        "longitud": -57.8842,
    },
    {
        "nombre": "Centro Diagnostico Ensenada",
        "direccion": "La Merced 240, Ensenada",
        "provincia": PROVINCIA_DEMO,
        "latitud": -34.8644,
        "longitud": -57.9114,
    },
]

GENES_DEMO: list[tuple[str, str, bool]] = [
    ("GAA", "Glucosidasa alfa acida", False),
    ("GLA", "Galactosidasa alfa", False),
    ("GBA1", "Glucosilceramidasa beta 1", False),
    ("SMPD1", "Esfingomielinasa acida", False),
    ("IDUA", "Alfa-L-iduronidasa", False),
    ("CFTR", "Regulador de conductancia transmembrana", False),
    ("TP53", "Proteina tumoral p53", False),
    ("BRCA1", "BRCA1 DNA repair associated", True),
    ("BRCA2", "BRCA2 DNA repair associated", True),
]

PATOLOGIAS_DEMO: list[dict] = [
    {
        "nombre": "Enfermedad de Pompe",
        "descripcion": "Glucogenosis tipo II por deficit de glucosidasa alfa acida (GAA).",
        "gen": "GAA",
        "sintomas": [
            ("26544005", "Debilidad muscular proximal", True),
            ("267036007", "Disnea progresiva", False),
        ],
    },
    {
        "nombre": "Enfermedad de Fabry",
        "descripcion": "Patologia lisosomal ligada al cromosoma X por deficit de alfa-galactosidasa A.",
        "gen": "GLA",
        "sintomas": [
            ("225566008", "Acroparestesia", True),
            ("4556007", "Hipohidrosis", False),
            ("420134006", "Angioqueratoma cutaneo", False),
        ],
    },
    {
        "nombre": "Enfermedad de Gaucher",
        "descripcion": "Patologia lisosomal por deficit de glucocerebrosidasa (GBA1).",
        "gen": "GBA1",
        "sintomas": [
            ("80515008", "Hepatoesplenomegalia", True),
            ("271737000", "Anemia y trombocitopenia", False),
        ],
    },
    {
        "nombre": "ASMD (Deficiencia de esfingomielinasa ácida)",
        "descripcion": "Enfermedad de Niemann-Pick tipo A/B por deficit de SMPD1.",
        "gen": "SMPD1",
        "sintomas": [
            ("16294009", "Esplenomegalia marcada", True),
            ("8098009", "Enfermedad pulmonar intersticial", False),
        ],
    },
]

VARIANTES_POR_GEN: dict[str, list[tuple[str, str, ClasificacionVariante]]] = {
    "GAA": [
        ("c.-32-13T>G", "RCV000004221", ClasificacionVariante.PATOGENICA),
        ("c.1726G>A", "RCV000004222", ClasificacionVariante.VUS),
        ("c.596A>G", "RCV000004223", ClasificacionVariante.BENIGNA),
    ],
    "GLA": [
        ("c.679C>T", "RCV000010201", ClasificacionVariante.PATOGENICA),
        ("c.334C>T", "RCV000010202", ClasificacionVariante.VUS),
        ("c.-10C>T", "RCV000010203", ClasificacionVariante.BENIGNA),
    ],
    "GBA1": [
        ("c.1226A>G", "RCV000004501", ClasificacionVariante.PATOGENICA),
        ("c.1448T>C", "RCV000004502", ClasificacionVariante.VUS),
        ("c.1093G>A", "RCV000004503", ClasificacionVariante.BENIGNA),
    ],
    "SMPD1": [
        ("c.1829_1831delGCC", "RCV000005101", ClasificacionVariante.PATOGENICA),
        ("c.1493G>A", "RCV000005102", ClasificacionVariante.VUS),
        ("c.107T>C", "RCV000005103", ClasificacionVariante.BENIGNA),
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


def _ahora_utc_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _recolectar_dispositivos_previos() -> set[str]:
    """Preserva hashes de dispositivos ya verificados antes de reiniciar las tablas."""
    hashes = {sha256_hex(d) for d in DISPOSITIVOS_BASE}
    insp = inspect(db.engine)
    if "dispositivos_conocidos" in insp.get_table_names():
        hashes.update(
            db.session.scalars(select(DispositivoConocido.identificador).distinct()).all()
        )
    return hashes


def _limpiar_storage_local() -> int:
    """Elimina archivos generados en ejecuciones previas dentro de app/storage."""
    base_dir = almacenamiento_service._obtener_directorio_base_local()
    eliminados = 0
    for subcarpeta in ("datos_crudos", "resultados", "turnos", "sample_sets", "demandas"):
        carpeta: Path = base_dir / subcarpeta
        if not carpeta.is_dir():
            continue
        for archivo in carpeta.iterdir():
            if archivo.is_file():
                archivo.unlink(missing_ok=True)
                eliminados += 1
    return eliminados


def reconstruir_bd_demo_limpia() -> dict:
    """Reinicia la BD desde cero y carga solo los datos minimos para la demo en vivo."""
    app = create_app()
    ahora = _ahora_utc_naive()
    pwd_hash = hashear_password(PASSWORD_DEMO)

    with app.app_context():
        hashes_dispositivos = _recolectar_dispositivos_previos()
        db.session.close()

        reset_db()
        archivos_limpiados = _limpiar_storage_local()

        # 1. Configuracion base
        for clave, valor in (
            ("cotizacion_usd_ars", "1200.00"),
            ("cdss_estrategia", "mayor_cantidad_sintomas"),
            ("cuotas_maximas", "12"),
        ):
            db.session.add(Configuracion(clave=clave, valor=valor))

        # 2. Especialidad, obras sociales y centros de extraccion (Buenos Aires)
        especialidad = Especialidad(nombre=ESPECIALIDAD_BASE)
        db.session.add(especialidad)

        for nombre, rnos, cobertura in OBRAS_SOCIALES_DEMO:
            db.session.add(
                ObraSocial(nombre=nombre, rnos=rnos, porcentaje_cobertura=cobertura)
            )

        for centro_data in CENTROS_DEMO:
            db.session.add(CentroExtraccion(**centro_data))

        # 3. Genes, variantes, patologias y sintomas SNOMED
        genes_por_simbolo: dict[str, Gen] = {}
        for simbolo, nombre_gen, es_hs in GENES_DEMO:
            gen = Gen(simbolo=simbolo, nombre=nombre_gen, es_hallazgo_secundario=es_hs)
            db.session.add(gen)
            genes_por_simbolo[simbolo] = gen
        db.session.flush()

        for simbolo, lista_vars in VARIANTES_POR_GEN.items():
            gen = genes_por_simbolo[simbolo]
            for notacion, clinvar_id, clasificacion in lista_vars:
                db.session.add(
                    Variante(
                        gen_id=gen.id,
                        notacion=notacion,
                        clinvar_id=clinvar_id,
                        clasificacion=clasificacion,
                    )
                )

        patologias_por_nombre: dict[str, Patologia] = {}
        sintomas_por_patologia: dict[str, list[Sintoma]] = {}
        for p_info in PATOLOGIAS_DEMO:
            pat = Patologia(nombre=p_info["nombre"], descripcion=p_info["descripcion"])
            db.session.add(pat)
            db.session.flush()
            patologias_por_nombre[p_info["nombre"]] = pat

            db.session.add(
                PatologiaGen(patologia_id=pat.id, gen_id=genes_por_simbolo[p_info["gen"]].id)
            )

            sintomas_lista: list[Sintoma] = []
            for snomed_id, desc, es_cardinal in p_info["sintomas"]:
                sint = Sintoma(snomed_id=snomed_id, descripcion=desc)
                db.session.add(sint)
                db.session.flush()
                sintomas_lista.append(sint)
                db.session.add(
                    PatologiaSintoma(
                        patologia_id=pat.id,
                        sintoma_id=sint.id,
                        es_cardinal=es_cardinal,
                    )
                )
            sintomas_por_patologia[p_info["nombre"]] = sintomas_lista

        # 4. Usuarios (1 por rol) + dispositivos conocidos preservados
        usuarios_por_email: dict[str, Usuario] = {}
        medicos_por_email: dict[str, Medico] = {}

        for u_data in USUARIOS_POR_ROL:
            usuario = Usuario(
                email=u_data["email"],
                password_hash=pwd_hash,
                rol=u_data["rol"],
                nombre=u_data["nombre"],
                apellido=u_data["apellido"],
                telefono=u_data["telefono"],
                debe_cambiar_password=False,
            )
            db.session.add(usuario)
            db.session.flush()
            usuarios_por_email[usuario.email] = usuario

            for disp_hash in sorted(hashes_dispositivos):
                db.session.add(
                    DispositivoConocido(
                        usuario_id=usuario.id,
                        identificador=disp_hash,
                        ultimo_acceso=ahora,
                    )
                )

            if u_data["rol"] in (Rol.MEDICO, Rol.GERENTE_MEDICO):
                medico = Medico(usuario_id=usuario.id, matricula=u_data["matricula"])
                medico.especialidades.append(especialidad)
                db.session.add(medico)
                db.session.flush()
                medicos_por_email[usuario.email] = medico
            elif u_data["rol"] == Rol.TRANSPORTISTA:
                db.session.add(Transportista(usuario_id=usuario.id, provincia=u_data["provincia"]))

        # 5. Dos pacientes limpios (0 estudios, 0 muestras): Pompe urgente y estandar (Fabry)
        pat_pompe = patologias_por_nombre["Enfermedad de Pompe"]
        pat_fabry = patologias_por_nombre["Enfermedad de Fabry"]
        medico_principal = medicos_por_email["medico@lab.com"]

        especificaciones_pacientes = [
            {
                "usuario": usuarios_por_email["paciente@lab.com"],
                "dni": "59900101",
                "fecha_nacimiento": date.today() - timedelta(days=60),
                "patologia": pat_pompe,
                "historia_clinica": (
                    "Lactante de 2 meses derivado por hipotonia generalizada, "
                    "debilidad muscular proximal y cardiomegalia en estudio."
                ),
                "responsable_nombre": "Mariana Rios",
                "responsable_dni": "34900101",
                "sintomas": sintomas_por_patologia["Enfermedad de Pompe"],
                "etiqueta": "Pompe urgente (< 4 meses)",
            },
            {
                "usuario": usuarios_por_email["paciente.fabry@lab.com"],
                "dni": "37900100",
                "fecha_nacimiento": date(1994, 6, 18),
                "patologia": pat_fabry,
                "historia_clinica": (
                    "Paciente adulta con acroparestesias distales desde la adolescencia, "
                    "hipohidrosis y antecedente familiar de nefropatia."
                ),
                "responsable_nombre": None,
                "responsable_dni": None,
                "sintomas": sintomas_por_patologia["Enfermedad de Fabry"][:2],
                "etiqueta": "Estandar (sin Pompe urgente)",
            },
        ]

        pacientes_resumen: list[dict] = []
        for spec in especificaciones_pacientes:
            u_pac = spec["usuario"]
            pat = spec["patologia"]
            paciente = Paciente(
                usuario_id=u_pac.id,
                medico_id=medico_principal.id,
                dni=spec["dni"],
                fecha_nacimiento=spec["fecha_nacimiento"],
                diagnostico_presuntivo_id=pat.id,
                historia_clinica=spec["historia_clinica"],
                tipo_sospecha="clinica",
                responsable_nombre=spec["responsable_nombre"],
                responsable_dni=spec["responsable_dni"],
            )
            db.session.add(paciente)
            db.session.flush()

            for sint in spec["sintomas"]:
                db.session.add(PacienteSintoma(paciente_id=paciente.id, sintoma_id=sint.id))

            db.session.add(
                PacienteMedicoAutorizado(
                    paciente_id=paciente.id,
                    medico_id=medico_principal.id,
                    otorgada_por_usuario_id=medico_principal.usuario_id,
                    activa=True,
                )
            )
            pacientes_resumen.append(
                {
                    "id": paciente.id,
                    "nombre": f"{u_pac.nombre} {u_pac.apellido}",
                    "dni": paciente.dni,
                    "email": u_pac.email,
                    "fecha_nacimiento": paciente.fecha_nacimiento.isoformat(),
                    "patologia": pat.nombre,
                    "etiqueta": spec["etiqueta"],
                }
            )

        db.session.commit()

        return {
            "password": PASSWORD_DEMO,
            "dispositivos_preservados": len(hashes_dispositivos),
            "archivos_storage_limpiados": archivos_limpiados,
            "pacientes": pacientes_resumen,
            "usuarios": [
                {"email": u.email, "rol": u.rol.value}
                for u in usuarios_por_email.values()
            ],
        }


def main() -> None:
    res = reconstruir_bd_demo_limpia()
    print("=================================================================")
    print("BD RECONSTRUIDA DESDE CERO - DEMO MINIMA (Clave:", res["password"], ")")
    print("=================================================================")
    print(f"Dispositivos 2FA preservados: {res['dispositivos_preservados']}")
    print(f"Archivos previos limpiados en storage: {res['archivos_storage_limpiados']}")
    print("Usuarios:")
    for u in res["usuarios"]:
        print(f" - {u['email']:24s} | {u['rol']}")
    print("-----------------------------------------------------------------")
    print("Pacientes listos (0 estudios, 0 muestras):")
    for pac in res["pacientes"]:
        print(
            f" - {pac['nombre']} | DNI {pac['dni']} | {pac['email']} | "
            f"Nac: {pac['fecha_nacimiento']} | {pac['patologia']} [{pac['etiqueta']}]"
        )
    print("=================================================================")


if __name__ == "__main__":
    main()
