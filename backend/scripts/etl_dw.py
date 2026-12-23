"""Orquestador ETL idempotente para el Data Warehouse `dw` del dashboard Power BI `DW_Exoma`.

Soporta dos modos de ejecucion sin dependencias adicionales:
  1. Misma base de datos PostgreSQL (`public.*` -> `dw.*`): ejecuta el DDL y ETL SQL
     nativo en una unica transaccion ACID (`scripts/dw/01_ddl_dw.sql` + `02_etl_dw.sql`).
  2. Dos bases PostgreSQL separadas (por ej. OLTP TTPS-E -> base local `Exoma` usada por
     Power BI): extrae desde `--origen-url`, transforma con las mismas reglas 1:1 y carga
     en transaccion unica en `--destino-url`.

Uso (desde backend/):
    poetry run python scripts/etl_dw.py
    poetry run python scripts/etl_dw.py --dry-run
    poetry run python scripts/etl_dw.py --destino-url postgresql://postgres:pass@localhost:5432/Exoma
    poetry run python scripts/etl_dw.py --solo-ddl
    poetry run python scripts/etl_dw.py --explicar
"""
from __future__ import annotations

import argparse
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from src.core.database import normalizar_database_url

DIR_SQL = Path(__file__).resolve().parent / "dw"
ARCHIVO_DDL = DIR_SQL / "01_ddl_dw.sql"
ARCHIVO_ETL = DIR_SQL / "02_etl_dw.sql"

TABLAS_DW: tuple[str, ...] = (
    "dim_fecha",
    "dim_bioinformatico",
    "dim_centro_extraccion",
    "dim_cupon",
    "dim_estado_estudio",
    "dim_estado_muestra",
    "dim_estado_turno",
    "dim_medico",
    "dim_motivo_descarte",
    "dim_obra_social",
    "dim_paciente",
    "dim_patologia",
    "dim_resultado",
    "dim_tipo_analisis",
    "fact_estudio",
    "fact_turno",
    "fact_muestra",
    "fact_analisis",
    "fact_cupon",
    "fact_gestion_economica",
)

CATALOGO_ESTADO_ESTUDIO: tuple[tuple[int, str, str], ...] = (
    (1, "Creado", "Administrativo"),
    (2, "Pendiente de autorización", "Administrativo"),
    (3, "Autorizado", "Administrativo"),
    (4, "Rechazado", "Administrativo"),
    (5, "Turno sacado", "Extracción"),
    (6, "Lista para retirar", "Logística"),
    (7, "En camino al laboratorio central", "Logística"),
    (8, "En laboratorio central", "Logística"),
    (9, "En espera de retiro", "Logística"),
    (10, "En viaje a Corea", "Logística"),
    (11, "En análisis por bioinformática", "Bioinformática"),
    (12, "En análisis de un bioinformático", "Bioinformática"),
    (13, "Resultado cargado", "Finalizado"),
    (14, "Remuestreo requerido", "Remuestreo"),
)

MAPA_ESTADO_ESTUDIO_ID: dict[str, int] = {
    "CREADO": 1,
    "PENDIENTE_AUTORIZACION": 2,
    "AUTORIZADO": 3,
    "RECHAZADO": 4,
    "TURNO_SACADO": 5,
    "LISTA_PARA_RETIRAR": 6,
    "EN_CAMINO_LAB_CENTRAL": 7,
    "EN_LAB_CENTRAL": 8,
    "EN_ESPERA_RETIRO": 9,
    "EN_VIAJE_COREA": 10,
    "EN_ANALISIS_BIOINFORMATICA": 11,
    "EN_ANALISIS_BIOINFORMATICO": 12,
    "RESULTADO_CARGADO": 13,
    "REMUESTREO_REQUERIDO": 14,
}

CATALOGO_ESTADO_TURNO: tuple[tuple[int, str], ...] = (
    (1, "Programado"),
    (2, "Asistió"),
    (3, "Ausente"),
    (4, "Cancelado"),
)

CATALOGO_ESTADO_MUESTRA: tuple[tuple[int, str], ...] = (
    (1, "Pendiente"),
    (2, "En traslado"),
    (3, "Recibida"),
    (4, "Descartada"),
)

CATALOGO_MOTIVO_DESCARTE: tuple[tuple[int, str], ...] = (
    (1, "Sin descarte"),
    (2, "ADN insuficiente"),
    (3, "Desnaturalizada"),
    (4, "Baja calidad"),
)

CATALOGO_RESULTADO: tuple[tuple[int, str], ...] = (
    (1, "Positivo"),
    (2, "Negativo"),
    (3, "VUS"),
    (4, "Sin resultado"),
)

CATALOGO_TIPO_ANALISIS: tuple[tuple[int, str], ...] = (
    (1, "Inicial"),
    (2, "Reanálisis"),
)

NOMBRES_DIA: dict[int, str] = {
    1: "Lunes",
    2: "Martes",
    3: "Miércoles",
    4: "Jueves",
    5: "Viernes",
    6: "Sábado",
    7: "Domingo",
}

NOMBRES_MES: dict[int, str] = {
    1: "Enero",
    2: "Febrero",
    3: "Marzo",
    4: "Abril",
    5: "Mayo",
    6: "Junio",
    7: "Julio",
    8: "Agosto",
    9: "Septiembre",
    10: "Octubre",
    11: "Noviembre",
    12: "Diciembre",
}


# ============================================================================
# FUNCIONES PURAS DE TRANSFORMACIÓN (1:1 con 02_etl_dw.sql)
# ============================================================================


def fecha_a_id(valor: date | datetime | None) -> int | None:
    """Convierte date/datetime a surrogate key YYYYMMDD."""
    if valor is None:
        return None
    f = valor.date() if isinstance(valor, datetime) else valor
    return f.year * 10000 + f.month * 100 + f.day


def clasificar_estado_estudio(estado_oltp: str) -> int:
    """Mapea el enum `estadoestudio` de PostgreSQL a `dw.dim_estado_estudio.id_estado_estudio`."""
    clave = estado_oltp.strip().upper()
    if clave not in MAPA_ESTADO_ESTUDIO_ID:
        raise ValueError(f"Estado de estudio no reconocido en OLTP: {estado_oltp!r}")
    return MAPA_ESTADO_ESTUDIO_ID[clave]


def clasificar_estado_turno(activo: bool, asistio: bool | None) -> int:
    """Mapea (activo, asistio) -> id_estado_turno. Prioriza `asistio` sobre `activo`."""
    if asistio is True:
        return 2  # Asistió
    if asistio is False:
        return 3  # Ausente
    if not activo:
        return 4  # Cancelado
    return 1  # Programado


def clasificar_estado_muestra(
    tomada_en: datetime | None,
    llegada_lab_central: datetime | None,
    motivo_descarte: str | None,
) -> int:
    """Mapea campos de `public.muestras` -> id_estado_muestra."""
    if motivo_descarte is not None:
        return 4  # Descartada
    if llegada_lab_central is not None:
        return 3  # Recibida
    if tomada_en is not None:
        return 2  # En traslado
    return 1  # Pendiente


def clasificar_motivo_descarte(motivo_descarte: str | None) -> int:
    """Mapea enum `motivodescarte` -> id_motivo_descarte."""
    mapa = {
        "ADN_INSUFICIENTE": 2,
        "DESNATURALIZADA": 3,
        "BAJA_CALIDAD": 4,
    }
    if not motivo_descarte:
        return 1  # Sin descarte
    return mapa.get(motivo_descarte.strip().upper(), 1)


def clasificar_resultado(diagnostico: str | None) -> int:
    """Mapea enum `conclusiondiagnostica` -> id_resultado."""
    mapa = {
        "POSITIVO": 1,
        "NEGATIVO": 2,
        "VUS": 3,
    }
    if not diagnostico:
        return 4  # Sin resultado
    return mapa.get(diagnostico.strip().upper(), 4)


def clasificar_tipo_analisis(tipo: str) -> int:
    """Mapea enum `tipoanalisis` -> id_tipo_analisis."""
    clave = tipo.strip().upper()
    if clave == "INICIAL":
        return 1
    if clave == "REANALISIS":
        return 2
    raise ValueError(f"Tipo de analisis no reconocido en OLTP: {tipo!r}")


def calcular_edad_y_rango(fecha_nacimiento: date, fecha_referencia: date) -> tuple[int, str]:
    """Calcula edad en anios cumplidos y rango etario (incluyendo '< 4 meses' para Pompe)."""
    if fecha_referencia < fecha_nacimiento:
        return 0, "< 4 meses"

    meses = (
        (fecha_referencia.year - fecha_nacimiento.year) * 12
        + (fecha_referencia.month - fecha_nacimiento.month)
        - (1 if fecha_referencia.day < fecha_nacimiento.day else 0)
    )
    edad = max(0, meses // 12)
    if meses < 4:
        return 0, "< 4 meses"
    if edad < 18:
        return edad, "0-17"
    if edad <= 35:
        return edad, "18-35"
    if edad <= 55:
        return edad, "36-55"
    if edad <= 70:
        return edad, "56-70"
    return edad, "71+"


def calcular_horas_traslado(
    tomada_en: datetime | None,
    llegada_lab_central: datetime | None,
) -> float | None:
    """Calcula horas transcurridas entre toma y llegada al laboratorio central."""
    if tomada_en is None or llegada_lab_central is None:
        return None
    if llegada_lab_central < tomada_en:
        return None
    return round((llegada_lab_central - tomada_en).total_seconds() / 3600.0, 2)


def generar_filas_dim_fecha(fecha_min: date, fecha_max: date) -> list[dict[str, Any]]:
    """Genera el calendario diario para `dw.dim_fecha` entre fecha_min y fecha_max inclusive."""
    filas: list[dict[str, Any]] = []
    actual = fecha_min
    while actual <= fecha_max:
        filas.append({
            "id_fecha": fecha_a_id(actual),
            "fecha": actual,
            "dia": actual.day,
            "nombre_dia": NOMBRES_DIA[actual.isoweekday()],
            "mes": actual.month,
            "nombre_mes": NOMBRES_MES[actual.month],
            "trimestre": (actual.month - 1) // 3 + 1,
            "anio": actual.year,
        })
        actual += timedelta(days=1)
    return filas


# ============================================================================
# EJECUCIÓN SQL (MISMA BD) Y CROSS-DB (ORIGEN -> DESTINO)
# ============================================================================


def _dividir_sentencias_sql(contenido_sql: str) -> list[str]:
    """Divide un script SQL respetando strings simples; omite comentarios vacios."""
    sentencias: list[str] = []
    actual: list[str] = []
    en_comilla = False
    i = 0
    n = len(contenido_sql)
    while i < n:
        ch = contenido_sql[i]
        if not en_comilla and ch == "-" and i + 1 < n and contenido_sql[i + 1] == "-":
            while i < n and contenido_sql[i] != "\n":
                i += 1
            continue
        if ch == "'":
            en_comilla = not en_comilla
            actual.append(ch)
        elif ch == ";" and not en_comilla:
            stmt = "".join(actual).strip()
            if stmt:
                sentencias.append(stmt)
            actual = []
        else:
            actual.append(ch)
        i += 1
    restante = "".join(actual).strip()
    if restante:
        sentencias.append(restante)
    return sentencias


def ejecutar_archivo_sql(conn: Connection, ruta: Path) -> None:
    """Ejecuta todas las sentencias de un archivo .sql dentro de la conexion/transaccion dada."""
    sql_texto = ruta.read_text(encoding="utf-8")
    for sentencia in _dividir_sentencias_sql(sql_texto):
        conn.execute(text(sentencia))


def _depurar_hechos_eliminados(
    conn_dest: Connection,
    tabla: str,
    columna_pk: str,
    ids_vigentes: list[int],
) -> None:
    if not ids_vigentes:
        conn_dest.execute(text(f"DELETE FROM dw.{tabla}"))
        return
    conn_dest.execute(
        text(f"DELETE FROM dw.{tabla} WHERE NOT ({columna_pk} = ANY(:ids))"),
        {"ids": ids_vigentes},
    )


def ejecutar_etl_cross_db(conn_orig: Connection, conn_dest: Connection) -> None:
    """Extrae desde `public.*` en conn_orig, transforma y carga en `dw.*` en conn_dest."""
    # 1. Dimensiones estaticas
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_estado_estudio (id_estado_estudio, estado, grupo_estado)
            VALUES (:id, :estado, :grupo)
            ON CONFLICT (id_estado_estudio) DO UPDATE
            SET estado = EXCLUDED.estado, grupo_estado = EXCLUDED.grupo_estado
        """),
        [{"id": i, "estado": e, "grupo": g} for i, e, g in CATALOGO_ESTADO_ESTUDIO],
    )
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_estado_turno (id_estado_turno, estado)
            VALUES (:id, :estado)
            ON CONFLICT (id_estado_turno) DO UPDATE SET estado = EXCLUDED.estado
        """),
        [{"id": i, "estado": e} for i, e in CATALOGO_ESTADO_TURNO],
    )
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_estado_muestra (id_estado_muestra, estado)
            VALUES (:id, :estado)
            ON CONFLICT (id_estado_muestra) DO UPDATE SET estado = EXCLUDED.estado
        """),
        [{"id": i, "estado": e} for i, e in CATALOGO_ESTADO_MUESTRA],
    )
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_motivo_descarte (id_motivo_descarte, motivo)
            VALUES (:id, :motivo)
            ON CONFLICT (id_motivo_descarte) DO UPDATE SET motivo = EXCLUDED.motivo
        """),
        [{"id": i, "motivo": m} for i, m in CATALOGO_MOTIVO_DESCARTE],
    )
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_resultado (id_resultado, diagnostico)
            VALUES (:id, :diag)
            ON CONFLICT (id_resultado) DO UPDATE SET diagnostico = EXCLUDED.diagnostico
        """),
        [{"id": i, "diag": d} for i, d in CATALOGO_RESULTADO],
    )
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_tipo_analisis (id_tipo_analisis, tipo)
            VALUES (:id, :tipo)
            ON CONFLICT (id_tipo_analisis) DO UPDATE SET tipo = EXCLUDED.tipo
        """),
        [{"id": i, "tipo": t} for i, t in CATALOGO_TIPO_ANALISIS],
    )
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_obra_social (id_obra_social, id_obra_social_origen, nombre, porcentaje_cobertura)
            VALUES (0, NULL, 'Particular (sin obra social)', 0.00)
            ON CONFLICT (id_obra_social) DO UPDATE
            SET nombre = EXCLUDED.nombre, porcentaje_cobertura = EXCLUDED.porcentaje_cobertura
        """)
    )

    # 2. dim_fecha dinamica
    rango = conn_orig.execute(text("""
        SELECT
            LEAST(DATE '2024-01-01', COALESCE(MIN(f), DATE '2024-01-01')) AS fecha_min,
            GREATEST(DATE '2028-12-31', (COALESCE(MAX(f), DATE '2028-12-31') + INTERVAL '1 year')::DATE) AS fecha_max
        FROM (
            SELECT created_at::DATE AS f FROM public.estudios
            UNION ALL SELECT inicio::DATE FROM public.turnos
            UNION ALL SELECT tomada_en::DATE FROM public.muestras WHERE tomada_en IS NOT NULL
            UNION ALL SELECT llegada_lab_central::DATE FROM public.muestras WHERE llegada_lab_central IS NOT NULL
            UNION ALL SELECT created_at::DATE FROM public.muestras
            UNION ALL SELECT created_at::DATE FROM public.analisis
            UNION ALL SELECT generado_en::DATE FROM public.resultados
            UNION ALL SELECT fecha::DATE FROM public.pagos
            UNION ALL SELECT created_at::DATE FROM public.cupones
            UNION ALL SELECT usado_en::DATE FROM public.cupones WHERE usado_en IS NOT NULL
        ) t
    """)).mappings().one()
    filas_fecha = generar_filas_dim_fecha(rango["fecha_min"], rango["fecha_max"])
    conn_dest.execute(
        text("""
            INSERT INTO dw.dim_fecha (id_fecha, fecha, dia, nombre_dia, mes, nombre_mes, trimestre, anio)
            VALUES (:id_fecha, :fecha, :dia, :nombre_dia, :mes, :nombre_mes, :trimestre, :anio)
            ON CONFLICT (id_fecha) DO UPDATE
            SET fecha = EXCLUDED.fecha, dia = EXCLUDED.dia, nombre_dia = EXCLUDED.nombre_dia,
                mes = EXCLUDED.mes, nombre_mes = EXCLUDED.nombre_mes,
                trimestre = EXCLUDED.trimestre, anio = EXCLUDED.anio
        """),
        filas_fecha,
    )

    # 3. Dimensiones desde OLTP
    bio_rows = conn_orig.execute(text("""
        SELECT u.id AS id_bioinformatico, u.id AS id_usuario_origen,
               TRIM(u.nombre || ' ' || u.apellido) AS nombre_completo
        FROM public.usuarios u
        WHERE u.rol::TEXT = 'BIOINFORMATICO'
           OR EXISTS (SELECT 1 FROM public.analisis a WHERE a.bioinformatico_id = u.id)
    """)).mappings().all()
    if bio_rows:
        conn_dest.execute(
            text("""
                INSERT INTO dw.dim_bioinformatico (id_bioinformatico, id_usuario_origen, nombre_completo)
                VALUES (:id_bioinformatico, :id_usuario_origen, :nombre_completo)
                ON CONFLICT (id_bioinformatico) DO UPDATE
                SET id_usuario_origen = EXCLUDED.id_usuario_origen,
                    nombre_completo = EXCLUDED.nombre_completo
            """),
            [dict(r) for r in bio_rows],
        )

    centros = conn_orig.execute(text("""
        SELECT id AS id_centro, id AS id_centro_origen, nombre, direccion, provincia
        FROM public.centros_extraccion
    """)).mappings().all()
    if centros:
        conn_dest.execute(
            text("""
                INSERT INTO dw.dim_centro_extraccion (id_centro, id_centro_origen, nombre, direccion, provincia)
                VALUES (:id_centro, :id_centro_origen, :nombre, :direccion, :provincia)
                ON CONFLICT (id_centro) DO UPDATE
                SET id_centro_origen = EXCLUDED.id_centro_origen, nombre = EXCLUDED.nombre,
                    direccion = EXCLUDED.direccion, provincia = EXCLUDED.provincia
            """),
            [dict(r) for r in centros],
        )

    cupones = conn_orig.execute(text("""
        SELECT id AS id_cupon, codigo, descuento_porcentaje, vigente_hasta,
               created_at, usado_en, usado
        FROM public.cupones
    """)).mappings().all()
    if cupones:
        conn_dest.execute(
            text("""
                INSERT INTO dw.dim_cupon (id_cupon, codigo, descuento_porcentaje, vigente_hasta)
                VALUES (:id_cupon, :codigo, :descuento_porcentaje, :vigente_hasta)
                ON CONFLICT (id_cupon) DO UPDATE
                SET codigo = EXCLUDED.codigo,
                    descuento_porcentaje = EXCLUDED.descuento_porcentaje,
                    vigente_hasta = EXCLUDED.vigente_hasta
            """),
            [
                {
                    "id_cupon": r["id_cupon"],
                    "codigo": r["codigo"],
                    "descuento_porcentaje": r["descuento_porcentaje"],
                    "vigente_hasta": r["vigente_hasta"],
                }
                for r in cupones
            ],
        )

    medicos = conn_orig.execute(text("""
        SELECT m.id AS id_medico, m.id AS id_medico_origen,
               TRIM(u.nombre || ' ' || u.apellido) AS nombre_completo, m.matricula
        FROM public.medicos m
        JOIN public.usuarios u ON u.id = m.usuario_id
    """)).mappings().all()
    if medicos:
        conn_dest.execute(
            text("""
                INSERT INTO dw.dim_medico (id_medico, id_medico_origen, nombre_completo, matricula)
                VALUES (:id_medico, :id_medico_origen, :nombre_completo, :matricula)
                ON CONFLICT (id_medico) DO UPDATE
                SET id_medico_origen = EXCLUDED.id_medico_origen,
                    nombre_completo = EXCLUDED.nombre_completo,
                    matricula = EXCLUDED.matricula
            """),
            [dict(r) for r in medicos],
        )

    obras = conn_orig.execute(text("""
        SELECT id AS id_obra_social, id AS id_obra_social_origen, nombre, porcentaje_cobertura
        FROM public.obras_sociales
    """)).mappings().all()
    if obras:
        conn_dest.execute(
            text("""
                INSERT INTO dw.dim_obra_social (id_obra_social, id_obra_social_origen, nombre, porcentaje_cobertura)
                VALUES (:id_obra_social, :id_obra_social_origen, :nombre, :porcentaje_cobertura)
                ON CONFLICT (id_obra_social) DO UPDATE
                SET id_obra_social_origen = EXCLUDED.id_obra_social_origen,
                    nombre = EXCLUDED.nombre,
                    porcentaje_cobertura = EXCLUDED.porcentaje_cobertura
            """),
            [dict(r) for r in obras],
        )

    pacientes = conn_orig.execute(text(
        "SELECT id AS id_paciente, id AS id_paciente_origen FROM public.pacientes"
    )).mappings().all()
    if pacientes:
        conn_dest.execute(
            text("""
                INSERT INTO dw.dim_paciente (id_paciente, id_paciente_origen)
                VALUES (:id_paciente, :id_paciente_origen)
                ON CONFLICT (id_paciente) DO UPDATE SET id_paciente_origen = EXCLUDED.id_paciente_origen
            """),
            [dict(r) for r in pacientes],
        )

    patologias = conn_orig.execute(text(
        "SELECT id AS id_patologia, id AS id_patologia_origen, nombre FROM public.patologias"
    )).mappings().all()
    if patologias:
        conn_dest.execute(
            text("""
                INSERT INTO dw.dim_patologia (id_patologia, id_patologia_origen, nombre)
                VALUES (:id_patologia, :id_patologia_origen, :nombre)
                ON CONFLICT (id_patologia) DO UPDATE
                SET id_patologia_origen = EXCLUDED.id_patologia_origen, nombre = EXCLUDED.nombre
            """),
            [dict(r) for r in patologias],
        )

    # 4. Tablas de hechos
    estudios_raw = conn_orig.execute(text("""
        SELECT e.id, e.created_at, e.medico_id, e.patologia_sospechada_id,
               e.estado::TEXT AS estado, e.paciente_id, e.obra_social_id,
               e.es_pompe_urgente, e.quiere_hallazgos_secundarios, p.fecha_nacimiento
        FROM public.estudios e
        JOIN public.pacientes p ON p.id = e.paciente_id
    """)).mappings().all()
    estudios_dw = []
    for r in estudios_raw:
        edad, rango_edad = calcular_edad_y_rango(r["fecha_nacimiento"], r["created_at"].date())
        estudios_dw.append({
            "id_estudio_origen": r["id"],
            "id_fecha_creacion": fecha_a_id(r["created_at"]),
            "id_medico": r["medico_id"],
            "id_patologia": r["patologia_sospechada_id"],
            "id_estado_estudio": clasificar_estado_estudio(r["estado"]),
            "id_paciente": r["paciente_id"],
            "id_obra_social": r["obra_social_id"] if r["obra_social_id"] is not None else 0,
            "edad_paciente": edad,
            "rango_edad": rango_edad,
            "es_pompe_urgente": r["es_pompe_urgente"],
            "quiere_hallazgos_secundarios": r["quiere_hallazgos_secundarios"],
        })
    if estudios_dw:
        conn_dest.execute(
            text("""
                INSERT INTO dw.fact_estudio (
                    id_estudio_origen, id_fecha_creacion, id_medico, id_patologia,
                    id_estado_estudio, id_paciente, id_obra_social,
                    edad_paciente, rango_edad, es_pompe_urgente, quiere_hallazgos_secundarios
                ) VALUES (
                    :id_estudio_origen, :id_fecha_creacion, :id_medico, :id_patologia,
                    :id_estado_estudio, :id_paciente, :id_obra_social,
                    :edad_paciente, :rango_edad, :es_pompe_urgente, :quiere_hallazgos_secundarios
                )
                ON CONFLICT (id_estudio_origen) DO UPDATE SET
                    id_fecha_creacion = EXCLUDED.id_fecha_creacion,
                    id_medico = EXCLUDED.id_medico,
                    id_patologia = EXCLUDED.id_patologia,
                    id_estado_estudio = EXCLUDED.id_estado_estudio,
                    id_paciente = EXCLUDED.id_paciente,
                    id_obra_social = EXCLUDED.id_obra_social,
                    edad_paciente = EXCLUDED.edad_paciente,
                    rango_edad = EXCLUDED.rango_edad,
                    es_pompe_urgente = EXCLUDED.es_pompe_urgente,
                    quiere_hallazgos_secundarios = EXCLUDED.quiere_hallazgos_secundarios
            """),
            estudios_dw,
        )
    _depurar_hechos_eliminados(
        conn_dest, "fact_estudio", "id_estudio_origen", [r["id_estudio_origen"] for r in estudios_dw]
    )

    turnos_raw = conn_orig.execute(text(
        "SELECT id, estudio_id, inicio, centro_id, paciente_id, activo, asistio FROM public.turnos"
    )).mappings().all()
    turnos_dw = [
        {
            "id_turno_origen": r["id"],
            "id_estudio_origen": r["estudio_id"],
            "id_fecha_turno": fecha_a_id(r["inicio"]),
            "id_centro": r["centro_id"],
            "id_paciente": r["paciente_id"],
            "id_estado_turno": clasificar_estado_turno(r["activo"], r["asistio"]),
        }
        for r in turnos_raw
    ]
    if turnos_dw:
        conn_dest.execute(
            text("""
                INSERT INTO dw.fact_turno (
                    id_turno_origen, id_estudio_origen, id_fecha_turno,
                    id_centro, id_paciente, id_estado_turno
                ) VALUES (
                    :id_turno_origen, :id_estudio_origen, :id_fecha_turno,
                    :id_centro, :id_paciente, :id_estado_turno
                )
                ON CONFLICT (id_turno_origen) DO UPDATE SET
                    id_estudio_origen = EXCLUDED.id_estudio_origen,
                    id_fecha_turno = EXCLUDED.id_fecha_turno,
                    id_centro = EXCLUDED.id_centro,
                    id_paciente = EXCLUDED.id_paciente,
                    id_estado_turno = EXCLUDED.id_estado_turno
            """),
            turnos_dw,
        )
    _depurar_hechos_eliminados(
        conn_dest, "fact_turno", "id_turno_origen", [r["id_turno_origen"] for r in turnos_dw]
    )

    muestras_raw = conn_orig.execute(text("""
        SELECT m.id, m.estudio_id, m.turno_id, m.tomada_en, m.llegada_lab_central,
               m.motivo_descarte::TEXT AS motivo_descarte, t.centro_id,
               ROW_NUMBER() OVER (
                   PARTITION BY m.estudio_id
                   ORDER BY COALESCE(m.tomada_en, m.created_at), m.id
               )::INTEGER AS nro_muestra_estudio
        FROM public.muestras m
        LEFT JOIN public.turnos t ON t.id = m.turno_id
    """)).mappings().all()
    muestras_dw = [
        {
            "id_muestra_origen": r["id"],
            "id_estudio_origen": r["estudio_id"],
            "id_turno_origen": r["turno_id"],
            "nro_muestra_estudio": r["nro_muestra_estudio"],
            "id_fecha_toma": fecha_a_id(r["tomada_en"]),
            "id_fecha_llegada": fecha_a_id(r["llegada_lab_central"]),
            "id_centro": r["centro_id"],
            "id_estado_muestra": clasificar_estado_muestra(
                r["tomada_en"], r["llegada_lab_central"], r["motivo_descarte"]
            ),
            "id_motivo_descarte": clasificar_motivo_descarte(r["motivo_descarte"]),
            "horas_traslado": calcular_horas_traslado(r["tomada_en"], r["llegada_lab_central"]),
        }
        for r in muestras_raw
    ]
    if muestras_dw:
        conn_dest.execute(
            text("""
                INSERT INTO dw.fact_muestra (
                    id_muestra_origen, id_estudio_origen, id_turno_origen, nro_muestra_estudio,
                    id_fecha_toma, id_fecha_llegada, id_centro,
                    id_estado_muestra, id_motivo_descarte, horas_traslado
                ) VALUES (
                    :id_muestra_origen, :id_estudio_origen, :id_turno_origen, :nro_muestra_estudio,
                    :id_fecha_toma, :id_fecha_llegada, :id_centro,
                    :id_estado_muestra, :id_motivo_descarte, :horas_traslado
                )
                ON CONFLICT (id_muestra_origen) DO UPDATE SET
                    id_estudio_origen = EXCLUDED.id_estudio_origen,
                    id_turno_origen = EXCLUDED.id_turno_origen,
                    nro_muestra_estudio = EXCLUDED.nro_muestra_estudio,
                    id_fecha_toma = EXCLUDED.id_fecha_toma,
                    id_fecha_llegada = EXCLUDED.id_fecha_llegada,
                    id_centro = EXCLUDED.id_centro,
                    id_estado_muestra = EXCLUDED.id_estado_muestra,
                    id_motivo_descarte = EXCLUDED.id_motivo_descarte,
                    horas_traslado = EXCLUDED.horas_traslado
            """),
            muestras_dw,
        )
    _depurar_hechos_eliminados(
        conn_dest, "fact_muestra", "id_muestra_origen", [r["id_muestra_origen"] for r in muestras_dw]
    )

    analisis_raw = conn_orig.execute(text("""
        SELECT a.id, a.estudio_id, a.created_at, a.tipo::TEXT AS tipo,
               a.bioinformatico_id, a.solicitado_por_id,
               e.medico_id AS estudio_medico_id, e.patologia_sospechada_id,
               r.diagnostico::TEXT AS diagnostico, r.generado_en
        FROM public.analisis a
        JOIN public.estudios e ON e.id = a.estudio_id
        LEFT JOIN public.resultados r ON r.analisis_id = a.id
    """)).mappings().all()
    analisis_dw = [
        {
            "id_analisis_origen": r["id"],
            "id_estudio_origen": r["estudio_id"],
            "id_fecha_analisis": fecha_a_id(r["generado_en"] or r["created_at"]),
            "id_tipo_analisis": clasificar_tipo_analisis(r["tipo"]),
            "id_bioinformatico": r["bioinformatico_id"],
            "id_medico": r["solicitado_por_id"] or r["estudio_medico_id"],
            "id_resultado": clasificar_resultado(r["diagnostico"]),
            "id_patologia": r["patologia_sospechada_id"],
        }
        for r in analisis_raw
    ]
    if analisis_dw:
        conn_dest.execute(
            text("""
                INSERT INTO dw.fact_analisis (
                    id_analisis_origen, id_estudio_origen, id_fecha_analisis,
                    id_tipo_analisis, id_bioinformatico, id_medico, id_resultado, id_patologia
                ) VALUES (
                    :id_analisis_origen, :id_estudio_origen, :id_fecha_analisis,
                    :id_tipo_analisis, :id_bioinformatico, :id_medico, :id_resultado, :id_patologia
                )
                ON CONFLICT (id_analisis_origen) DO UPDATE SET
                    id_estudio_origen = EXCLUDED.id_estudio_origen,
                    id_fecha_analisis = EXCLUDED.id_fecha_analisis,
                    id_tipo_analisis = EXCLUDED.id_tipo_analisis,
                    id_bioinformatico = EXCLUDED.id_bioinformatico,
                    id_medico = EXCLUDED.id_medico,
                    id_resultado = EXCLUDED.id_resultado,
                    id_patologia = EXCLUDED.id_patologia
            """),
            analisis_dw,
        )
    _depurar_hechos_eliminados(
        conn_dest,
        "fact_analisis",
        "id_analisis_origen",
        [r["id_analisis_origen"] for r in analisis_dw],
    )

    cupones_dw = [
        {
            "id_cupon_origen": r["id_cupon"],
            "id_cupon": r["id_cupon"],
            "id_fecha_emision": fecha_a_id(r["created_at"]),
            "id_fecha_uso": fecha_a_id(r["usado_en"]),
            "usado": r["usado"],
        }
        for r in cupones
    ]
    if cupones_dw:
        conn_dest.execute(
            text("""
                INSERT INTO dw.fact_cupon (
                    id_cupon_origen, id_cupon, id_fecha_emision, id_fecha_uso, usado
                ) VALUES (
                    :id_cupon_origen, :id_cupon, :id_fecha_emision, :id_fecha_uso, :usado
                )
                ON CONFLICT (id_cupon_origen) DO UPDATE SET
                    id_cupon = EXCLUDED.id_cupon,
                    id_fecha_emision = EXCLUDED.id_fecha_emision,
                    id_fecha_uso = EXCLUDED.id_fecha_uso,
                    usado = EXCLUDED.usado
            """),
            cupones_dw,
        )
    _depurar_hechos_eliminados(
        conn_dest, "fact_cupon", "id_cupon_origen", [r["id_cupon_origen"] for r in cupones_dw]
    )

    pagos_raw = conn_orig.execute(text("""
        SELECT pg.id, pg.presupuesto_id, pg.fecha, e.obra_social_id, pg.cupon_id,
               pg.tipo::TEXT AS tipo_pago, pg.medio_pago::TEXT AS medio_pago,
               pg.estado::TEXT AS estado_pago, pg.cantidad_cuotas,
               pg.monto_usd, pg.descuento_cupon_usd, pg.cobertura_obra_social_usd, pg.anulado
        FROM public.pagos pg
        JOIN public.presupuestos pr ON pr.id = pg.presupuesto_id
        JOIN public.estudios e ON e.id = pr.estudio_id
    """)).mappings().all()
    pagos_dw = [
        {
            "id_pago_origen": r["id"],
            "id_presupuesto_origen": r["presupuesto_id"],
            "id_fecha_pago": fecha_a_id(r["fecha"]),
            "id_obra_social": r["obra_social_id"] if r["obra_social_id"] is not None else 0,
            "id_cupon": r["cupon_id"],
            "tipo_pago": r["tipo_pago"],
            "medio_pago": r["medio_pago"],
            "estado_pago": r["estado_pago"],
            "cantidad_cuotas": r["cantidad_cuotas"],
            "monto_usd": r["monto_usd"],
            "descuento_cupon_usd": r["descuento_cupon_usd"],
            "cobertura_obra_social_usd": r["cobertura_obra_social_usd"],
            "anulado": r["anulado"],
        }
        for r in pagos_raw
    ]
    if pagos_dw:
        conn_dest.execute(
            text("""
                INSERT INTO dw.fact_gestion_economica (
                    id_pago_origen, id_presupuesto_origen, id_fecha_pago, id_obra_social, id_cupon,
                    tipo_pago, medio_pago, estado_pago, cantidad_cuotas,
                    monto_usd, descuento_cupon_usd, cobertura_obra_social_usd, anulado
                ) VALUES (
                    :id_pago_origen, :id_presupuesto_origen, :id_fecha_pago, :id_obra_social, :id_cupon,
                    :tipo_pago, :medio_pago, :estado_pago, :cantidad_cuotas,
                    :monto_usd, :descuento_cupon_usd, :cobertura_obra_social_usd, :anulado
                )
                ON CONFLICT (id_pago_origen) DO UPDATE SET
                    id_presupuesto_origen = EXCLUDED.id_presupuesto_origen,
                    id_fecha_pago = EXCLUDED.id_fecha_pago,
                    id_obra_social = EXCLUDED.id_obra_social,
                    id_cupon = EXCLUDED.id_cupon,
                    tipo_pago = EXCLUDED.tipo_pago,
                    medio_pago = EXCLUDED.medio_pago,
                    estado_pago = EXCLUDED.estado_pago,
                    cantidad_cuotas = EXCLUDED.cantidad_cuotas,
                    monto_usd = EXCLUDED.monto_usd,
                    descuento_cupon_usd = EXCLUDED.descuento_cupon_usd,
                    cobertura_obra_social_usd = EXCLUDED.cobertura_obra_social_usd,
                    anulado = EXCLUDED.anulado
            """),
            pagos_dw,
        )
    _depurar_hechos_eliminados(
        conn_dest,
        "fact_gestion_economica",
        "id_pago_origen",
        [r["id_pago_origen"] for r in pagos_dw],
    )


def imprimir_resumen_verificacion(conn_dest: Connection) -> dict[str, int]:
    """Imprime conteos de las 20 tablas dw.* y metricas equivalentes a las medidas DAX."""
    conteos: dict[str, int] = {}
    print("\n=== CONTEOS EN ESQUEMA dw ===")
    for tabla in TABLAS_DW:
        cnt = conn_dest.execute(text(f"SELECT COUNT(*) FROM dw.{tabla}")).scalar_one()
        conteos[tabla] = int(cnt)
        print(f"  dw.{tabla:25s}: {cnt}")

    print("\n=== VERIFICACIÓN DE MÉTRICAS EQUIVALENTES A DAX ===")
    metricas = [
        ("Cantidad de Estudios", "SELECT COUNT(*) FROM dw.fact_estudio"),
        (
            "Estudios Pompe Urgentes",
            "SELECT COUNT(*) FROM dw.fact_estudio WHERE es_pompe_urgente IS TRUE",
        ),
        (
            "Turnos Asistidos",
            "SELECT COUNT(*) FROM dw.fact_turno t JOIN dw.dim_estado_turno d USING (id_estado_turno) WHERE d.estado = 'Asistió'",
        ),
        (
            "Turnos Ausentes",
            "SELECT COUNT(*) FROM dw.fact_turno t JOIN dw.dim_estado_turno d USING (id_estado_turno) WHERE d.estado = 'Ausente'",
        ),
        (
            "Muestras Recibidas",
            "SELECT COUNT(*) FROM dw.fact_muestra m JOIN dw.dim_estado_muestra d USING (id_estado_muestra) WHERE d.estado = 'Recibida'",
        ),
        (
            "Muestras Descartadas",
            "SELECT COUNT(*) FROM dw.fact_muestra m JOIN dw.dim_estado_muestra d USING (id_estado_muestra) WHERE d.estado = 'Descartada'",
        ),
        (
            "Análisis Iniciales",
            "SELECT COUNT(*) FROM dw.fact_analisis a JOIN dw.dim_tipo_analisis d USING (id_tipo_analisis) WHERE d.tipo = 'Inicial'",
        ),
        (
            "Reanálisis",
            "SELECT COUNT(*) FROM dw.fact_analisis a JOIN dw.dim_tipo_analisis d USING (id_tipo_analisis) WHERE d.tipo = 'Reanálisis'",
        ),
        (
            "Monto de Pagos Pagados (USD)",
            "SELECT COALESCE(SUM(monto_usd), 0) FROM dw.fact_gestion_economica WHERE estado_pago = 'PAGADO'",
        ),
        (
            "Cobertura Registrada (USD)",
            "SELECT COALESCE(SUM(cobertura_obra_social_usd), 0) FROM dw.fact_gestion_economica",
        ),
        (
            "Descuentos Registrados (USD)",
            "SELECT COALESCE(SUM(descuento_cupon_usd), 0) FROM dw.fact_gestion_economica",
        ),
    ]
    for nombre, sql in metricas:
        val = conn_dest.execute(text(sql)).scalar_one()
        print(f"  {nombre:32s}: {val}")
    return conteos


def imprimir_explains_dw(conn_dest: Connection) -> None:
    """Ejecuta EXPLAIN (ANALYZE, BUFFERS) sobre consultas tipicas del dashboard."""
    consultas = [
        (
            "Estudios por estado y patologia (anio 2026)",
            """
            EXPLAIN (ANALYZE, BUFFERS)
            SELECT de.estado, dp.nombre, COUNT(*)
            FROM dw.fact_estudio fe
            JOIN dw.dim_fecha df ON df.id_fecha = fe.id_fecha_creacion
            JOIN dw.dim_estado_estudio de ON de.id_estado_estudio = fe.id_estado_estudio
            JOIN dw.dim_patologia dp ON dp.id_patologia = fe.id_patologia
            WHERE df.anio = 2026
            GROUP BY 1, 2
            """,
        ),
        (
            "Gestion economica: pagos pagados por obra social",
            """
            EXPLAIN (ANALYZE, BUFFERS)
            SELECT dos.nombre, SUM(fge.monto_usd), SUM(fge.cobertura_obra_social_usd)
            FROM dw.fact_gestion_economica fge
            JOIN dw.dim_obra_social dos ON dos.id_obra_social = fge.id_obra_social
            WHERE fge.estado_pago = 'PAGADO'
            GROUP BY 1
            """,
        ),
    ]
    print("\n=== EXPLAIN (ANALYZE, BUFFERS) SOBRE DW ===")
    for titulo, sql in consultas:
        print(f"\n[{titulo}]")
        for fila in conn_dest.execute(text(sql)).fetchall():
            print(" ", fila[0])


def ejecutar_etl(
    origen_url: str,
    destino_url: str | None = None,
    *,
    solo_ddl: bool = False,
    dry_run: bool = False,
    explicar: bool = False,
) -> dict[str, int]:
    """Ejecuta DDL + ETL completo (en misma BD o cross-DB) dentro de una transaccion ACID."""
    origen_norm = normalizar_database_url(origen_url)
    destino_norm = normalizar_database_url(destino_url or origen_url)
    misma_bd = origen_norm == destino_norm

    engine_dest = create_engine(destino_norm, pool_pre_ping=True)
    engine_orig = engine_dest if misma_bd else create_engine(origen_norm, pool_pre_ping=True)

    try:
        with engine_dest.connect() as conn_dest:
            tx = conn_dest.begin()
            try:
                ejecutar_archivo_sql(conn_dest, ARCHIVO_DDL)
                if not solo_ddl:
                    if misma_bd:
                        ejecutar_archivo_sql(conn_dest, ARCHIVO_ETL)
                    else:
                        with engine_orig.connect() as conn_orig:
                            ejecutar_etl_cross_db(conn_orig, conn_dest)

                conteos = imprimir_resumen_verificacion(conn_dest)
                if explicar and not solo_ddl:
                    imprimir_explains_dw(conn_dest)

                if dry_run:
                    tx.rollback()
                    print("\n[DRY-RUN] Transaccion revertida (ROLLBACK). La base no fue modificada.")
                else:
                    tx.commit()
                    print("\n[OK] Transaccion confirmada (COMMIT).")
            except Exception:
                tx.rollback()
                raise

        if not dry_run and not solo_ddl:
            with engine_dest.connect().execution_options(isolation_level="AUTOCOMMIT") as conn_a:
                for tabla in TABLAS_DW:
                    conn_a.execute(text(f"ANALYZE dw.{tabla}"))
        return conteos
    finally:
        engine_dest.dispose()
        if not misma_bd:
            engine_orig.dispose()


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    parser = argparse.ArgumentParser(
        description="Ejecuta el DDL y ETL idempotente del Data Warehouse `dw` para Power BI."
    )
    parser.add_argument(
        "--origen-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="URI PostgreSQL de la base OLTP (`public.*`). Default: DATABASE_URL de backend/.env",
    )
    parser.add_argument(
        "--destino-url",
        default=os.environ.get("DW_DATABASE_URL", ""),
        help="URI PostgreSQL destino (`dw.*`). Si se omite, carga en el esquema `dw` de la misma base.",
    )
    parser.add_argument(
        "--solo-ddl",
        action="store_true",
        help="Solo crea/verifica el esquema y tablas dw.* sin cargar datos.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Ejecuta DDL+ETL completo dentro de una transaccion y hace ROLLBACK al final.",
    )
    parser.add_argument(
        "--explicar",
        action="store_true",
        help="Ejecuta EXPLAIN (ANALYZE, BUFFERS) sobre consultas tipicas del dashboard.",
    )
    args = parser.parse_args()
    if not args.origen_url:
        raise SystemExit("Error: debe definir DATABASE_URL en backend/.env o pasar --origen-url.")

    ejecutar_etl(
        args.origen_url,
        args.destino_url or None,
        solo_ddl=args.solo_ddl,
        dry_run=args.dry_run,
        explicar=args.explicar,
    )


if __name__ == "__main__":
    main()
