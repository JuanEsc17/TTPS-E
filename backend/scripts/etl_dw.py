"""ETL idempotente cross-DB: OLTP (`DATABASE_URL`) -> DW Power BI (`DW_DATABASE_URL`).

Organizado en 6 CHUNKS (listos para explicar tabla por tabla en documentación):
  - CHUNK 1: Configuración y catálogos conformados de negocio.
  - CHUNK 2: Funciones puras de transformación (Transform).
  - CHUNK 3: Primitivas genéricas de carga idempotente (Load).
  - CHUNK 4: Dimensiones (4.1 estáticas, 4.2 dim_fecha, 4.3 dimensiones OLTP).
  - CHUNK 5: Tablas de hechos, una función por tabla (5.1 a 5.6).
  - CHUNK 6: Pipeline, transacción ACID y CLI.

Uso (desde backend/):
    poetry run python scripts/etl_dw.py --destino-url postgresql://user:pass@localhost:5432/Exoma
    poetry run python scripts/etl_dw.py --destino-url ... --dry-run
    poetry run python scripts/etl_dw.py --destino-url ... --solo-ddl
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

# ============================================================================
# CHUNK 1: Configuración y catálogos conformados de negocio
# Define la ruta del DDL, las 20 tablas del DW y los textos exactos que esperan
# las medidas DAX y filtros visuales de Power BI.
# ============================================================================

ARCHIVO_DDL = Path(__file__).resolve().parents[2] / "dashboard" / "dw" / "01_ddl_dw.sql"

TABLAS_DW = (
    "dim_fecha", "dim_bioinformatico", "dim_centro_extraccion", "dim_cupon",
    "dim_estado_estudio", "dim_estado_muestra", "dim_estado_turno", "dim_medico",
    "dim_motivo_descarte", "dim_obra_social", "dim_paciente", "dim_patologia",
    "dim_resultado", "dim_tipo_analisis", "fact_estudio", "fact_turno",
    "fact_muestra", "fact_analisis", "fact_cupon", "fact_gestion_economica",
)

CATALOGO_ESTADO_ESTUDIO = (
    (1, "Creado", "Administrativo"), (2, "Pendiente de autorización", "Administrativo"),
    (3, "Autorizado", "Administrativo"), (4, "Rechazado", "Administrativo"),
    (5, "Turno sacado", "Extracción"), (6, "Lista para retirar", "Logística"),
    (7, "En camino al laboratorio central", "Logística"), (8, "En laboratorio central", "Logística"),
    (9, "En espera de retiro", "Logística"), (10, "En viaje a Corea", "Logística"),
    (11, "En análisis por bioinformática", "Bioinformática"),
    (12, "En análisis de un bioinformático", "Bioinformática"),
    (13, "Resultado cargado", "Finalizado"), (14, "Remuestreo requerido", "Remuestreo"),
)

MAPA_ESTADO_ESTUDIO_ID = {
    "CREADO": 1, "PENDIENTE_AUTORIZACION": 2, "AUTORIZADO": 3, "RECHAZADO": 4,
    "TURNO_SACADO": 5, "LISTA_PARA_RETIRAR": 6, "EN_CAMINO_LAB_CENTRAL": 7,
    "EN_LAB_CENTRAL": 8, "EN_ESPERA_RETIRO": 9, "EN_VIAJE_COREA": 10,
    "EN_ANALISIS_BIOINFORMATICA": 11, "EN_ANALISIS_BIOINFORMATICO": 12,
    "RESULTADO_CARGADO": 13, "REMUESTREO_REQUERIDO": 14,
}
MAPA_MOTIVO = {"ADN_INSUFICIENTE": 2, "DESNATURALIZADA": 3, "BAJA_CALIDAD": 4}
MAPA_RESULTADO = {"POSITIVO": 1, "NEGATIVO": 2, "VUS": 3}
NOMBRES_DIA = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
NOMBRES_MES = (
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
)


# ============================================================================
# CHUNK 2: Funciones puras de transformación (Transform)
# Traducen enums, fechas y métricas del OLTP al formato del DW; desacopladas
# de la BD para poder probar cada regla con tests unitarios.
# ============================================================================


def fecha_a_id(valor: date | datetime | None) -> int | None:
    if valor is None:
        return None
    f = valor.date() if isinstance(valor, datetime) else valor
    return f.year * 10000 + f.month * 100 + f.day


def clasificar_estado_estudio(estado_oltp: str) -> int:
    clave = estado_oltp.strip().upper()
    if clave not in MAPA_ESTADO_ESTUDIO_ID:
        raise ValueError(f"Estado de estudio no reconocido en OLTP: {estado_oltp!r}")
    return MAPA_ESTADO_ESTUDIO_ID[clave]


def clasificar_estado_turno(activo: bool, asistio: bool | None) -> int:
    """Prioriza `asistio` sobre `activo` porque una ausencia libera el slot (activo=False)."""
    if asistio is True:
        return 2  # Asistió
    if asistio is False:
        return 3  # Ausente
    return 4 if not activo else 1  # Cancelado / Programado


def clasificar_estado_muestra(
    tomada_en: datetime | None, llegada_lab_central: datetime | None, motivo_descarte: str | None
) -> int:
    if motivo_descarte is not None:
        return 4  # Descartada
    if llegada_lab_central is not None:
        return 3  # Recibida
    return 2 if tomada_en is not None else 1  # En traslado / Pendiente


def clasificar_motivo_descarte(motivo: str | None) -> int:
    return MAPA_MOTIVO.get((motivo or "").strip().upper(), 1)


def clasificar_resultado(diagnostico: str | None) -> int:
    return MAPA_RESULTADO.get((diagnostico or "").strip().upper(), 4)


def clasificar_tipo_analisis(tipo: str) -> int:
    clave = tipo.strip().upper()
    if clave in {"INICIAL", "REANALISIS"}:
        return 1 if clave == "INICIAL" else 2
    raise ValueError(f"Tipo de analisis no reconocido en OLTP: {tipo!r}")


def calcular_edad_y_rango(fecha_nacimiento: date, fecha_ref: date) -> tuple[int, str]:
    if fecha_ref < fecha_nacimiento:
        return 0, "< 4 meses"
    meses = (fecha_ref.year - fecha_nacimiento.year) * 12 + (fecha_ref.month - fecha_nacimiento.month)
    meses -= 1 if fecha_ref.day < fecha_nacimiento.day else 0
    edad = max(0, meses // 12)
    if meses < 4:
        return 0, "< 4 meses"
    for limite, etiqueta in ((17, "0-17"), (35, "18-35"), (55, "36-55"), (70, "56-70")):
        if edad <= limite:
            return edad, etiqueta
    return edad, "71+"


def calcular_horas_traslado(tomada_en: datetime | None, llegada: datetime | None) -> float | None:
    if tomada_en is None or llegada is None or llegada < tomada_en:
        return None
    return round((llegada - tomada_en).total_seconds() / 3600.0, 2)


def generar_filas_dim_fecha(fecha_min: date, fecha_max: date) -> list[dict[str, Any]]:
    filas, actual = [], fecha_min
    while actual <= fecha_max:
        filas.append({
            "id_fecha": fecha_a_id(actual), "fecha": actual, "dia": actual.day,
            "nombre_dia": NOMBRES_DIA[actual.isoweekday() - 1], "mes": actual.month,
            "nombre_mes": NOMBRES_MES[actual.month - 1],
            "trimestre": (actual.month - 1) // 3 + 1, "anio": actual.year,
        })
        actual += timedelta(days=1)
    return filas


# ============================================================================
# CHUNK 3: Primitivas genéricas de carga idempotente (Load)
# `_upsert` evita repetir INSERT/ON CONFLICT por tabla; `_sincronizar_hecho`
# además depura filas eliminadas en origen. `ejecutar_ddl` crea `dw.*`.
# ============================================================================


def _upsert(conn: Connection, tabla: str, pk: str, filas: list[dict[str, Any]]) -> None:
    if not filas:
        return
    cols = list(filas[0].keys())
    col_sql, val_sql = ", ".join(cols), ", ".join(f":{c}" for c in cols)
    upd_sql = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != pk)
    accion = f"DO UPDATE SET {upd_sql}" if upd_sql else "DO NOTHING"
    conn.execute(text(f"INSERT INTO dw.{tabla} ({col_sql}) VALUES ({val_sql}) ON CONFLICT ({pk}) {accion}"), filas)


def _sincronizar_hecho(conn: Connection, tabla: str, pk: str, filas: list[dict[str, Any]]) -> None:
    _upsert(conn, tabla, pk, filas)
    ids = [f[pk] for f in filas]
    if not ids:
        conn.execute(text(f"DELETE FROM dw.{tabla}"))
    else:
        conn.execute(text(f"DELETE FROM dw.{tabla} WHERE NOT ({pk} = ANY(:ids))"), {"ids": ids})


def ejecutar_ddl(conn: Connection, ruta: Path = ARCHIVO_DDL) -> None:
    """Aplica `01_ddl_dw.sql` ignorando comentarios `--`."""
    lineas = [ln for ln in ruta.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("--")]
    for stmt in "\n".join(lineas).split(";"):
        if stmt := stmt.strip():
            conn.execute(text(stmt))


# ============================================================================
# CHUNK 4: Carga de dimensiones
# ============================================================================


# --- CHUNK 4.1: Dimensiones estáticas de catálogo + sentinela 0 ---
def cargar_dims_estaticas(conn_dest: Connection) -> None:
    _upsert(conn_dest, "dim_estado_estudio", "id_estado_estudio",
            [{"id_estado_estudio": i, "estado": e, "grupo_estado": g} for i, e, g in CATALOGO_ESTADO_ESTUDIO])
    _upsert(conn_dest, "dim_estado_turno", "id_estado_turno",
            [{"id_estado_turno": i, "estado": e} for i, e in enumerate(("Programado", "Asistió", "Ausente", "Cancelado"), 1)])
    _upsert(conn_dest, "dim_estado_muestra", "id_estado_muestra",
            [{"id_estado_muestra": i, "estado": e} for i, e in enumerate(("Pendiente", "En traslado", "Recibida", "Descartada"), 1)])
    _upsert(conn_dest, "dim_motivo_descarte", "id_motivo_descarte",
            [{"id_motivo_descarte": i, "motivo": m} for i, m in enumerate(("Sin descarte", "ADN insuficiente", "Desnaturalizada", "Baja calidad"), 1)])
    _upsert(conn_dest, "dim_resultado", "id_resultado",
            [{"id_resultado": i, "diagnostico": d} for i, d in enumerate(("Positivo", "Negativo", "VUS", "Sin resultado"), 1)])
    _upsert(conn_dest, "dim_tipo_analisis", "id_tipo_analisis",
            [{"id_tipo_analisis": 1, "tipo": "Inicial"}, {"id_tipo_analisis": 2, "tipo": "Reanálisis"}])
    _upsert(conn_dest, "dim_obra_social", "id_obra_social",
            [{"id_obra_social": 0, "id_obra_social_origen": None, "nombre": "Particular (sin obra social)", "porcentaje_cobertura": 0}])


# --- CHUNK 4.2: dim_fecha (calendario dinámico completo) ---
def cargar_dim_fecha(conn_orig: Connection, conn_dest: Connection) -> None:
    rango = conn_orig.execute(text("""
        SELECT LEAST(DATE '2024-01-01', COALESCE(MIN(f), DATE '2024-01-01')) AS f_min,
               GREATEST(DATE '2028-12-31', (COALESCE(MAX(f), DATE '2028-12-31') + INTERVAL '1 year')::DATE) AS f_max
        FROM (
            SELECT created_at::DATE AS f FROM public.estudios UNION ALL SELECT inicio::DATE FROM public.turnos
            UNION ALL SELECT tomada_en::DATE FROM public.muestras WHERE tomada_en IS NOT NULL
            UNION ALL SELECT llegada_lab_central::DATE FROM public.muestras WHERE llegada_lab_central IS NOT NULL
            UNION ALL SELECT created_at::DATE FROM public.muestras UNION ALL SELECT created_at::DATE FROM public.analisis
            UNION ALL SELECT generado_en::DATE FROM public.resultados UNION ALL SELECT fecha::DATE FROM public.pagos
            UNION ALL SELECT created_at::DATE FROM public.cupones
            UNION ALL SELECT usado_en::DATE FROM public.cupones WHERE usado_en IS NOT NULL
        ) t
    """)).mappings().one()
    _upsert(conn_dest, "dim_fecha", "id_fecha", generar_filas_dim_fecha(rango["f_min"], rango["f_max"]))


# --- CHUNK 4.3: Dimensiones OLTP (dim_paciente anonimizada sin PII) ---
def cargar_dims_oltp(conn_orig: Connection, conn_dest: Connection) -> None:
    consultas_dim = (
        ("dim_bioinformatico", "id_bioinformatico",
         ("SELECT u.id AS id_bioinformatico, u.id AS id_usuario_origen, TRIM(u.nombre || ' ' || u.apellido) AS nombre_completo "
          "FROM public.usuarios u WHERE u.rol::TEXT = 'BIOINFORMATICO' OR EXISTS (SELECT 1 FROM public.analisis a WHERE a.bioinformatico_id = u.id)")),
        ("dim_centro_extraccion", "id_centro",
         "SELECT id AS id_centro, id AS id_centro_origen, nombre, direccion, provincia FROM public.centros_extraccion"),
        ("dim_cupon", "id_cupon",
         "SELECT id AS id_cupon, codigo, descuento_porcentaje, vigente_hasta FROM public.cupones"),
        ("dim_medico", "id_medico",
         ("SELECT m.id AS id_medico, m.id AS id_medico_origen, TRIM(u.nombre || ' ' || u.apellido) AS nombre_completo, m.matricula "
          "FROM public.medicos m JOIN public.usuarios u ON u.id = m.usuario_id")),
        ("dim_obra_social", "id_obra_social",
         "SELECT id AS id_obra_social, id AS id_obra_social_origen, nombre, porcentaje_cobertura FROM public.obras_sociales"),
        ("dim_paciente", "id_paciente", "SELECT id AS id_paciente, id AS id_paciente_origen FROM public.pacientes"),
        ("dim_patologia", "id_patologia", "SELECT id AS id_patologia, id AS id_patologia_origen, nombre FROM public.patologias"),
    )
    for tabla, pk, sql in consultas_dim:
        _upsert(conn_dest, tabla, pk, [dict(r) for r in conn_orig.execute(text(sql)).mappings().all()])


# ============================================================================
# CHUNK 5: Carga de tablas de hechos (una función por tabla)
# ============================================================================


# --- CHUNK 5.1: fact_estudio (edad, rango '< 4 meses' para Pompe urgente) ---
def cargar_fact_estudio(conn_orig: Connection, conn_dest: Connection) -> None:
    estudios = conn_orig.execute(text("""
        SELECT e.id, e.created_at, e.medico_id, e.patologia_sospechada_id, e.estado::TEXT AS estado,
               e.paciente_id, e.obra_social_id, e.es_pompe_urgente, e.quiere_hallazgos_secundarios, p.fecha_nacimiento
        FROM public.estudios e JOIN public.pacientes p ON p.id = e.paciente_id
    """)).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_estudio", "id_estudio_origen", [
        {
            "id_estudio_origen": r["id"], "id_fecha_creacion": fecha_a_id(r["created_at"]),
            "id_medico": r["medico_id"], "id_patologia": r["patologia_sospechada_id"],
            "id_estado_estudio": clasificar_estado_estudio(r["estado"]), "id_paciente": r["paciente_id"],
            "id_obra_social": r["obra_social_id"] if r["obra_social_id"] is not None else 0,
            "edad_paciente": calcular_edad_y_rango(r["fecha_nacimiento"], r["created_at"].date())[0],
            "rango_edad": calcular_edad_y_rango(r["fecha_nacimiento"], r["created_at"].date())[1],
            "es_pompe_urgente": r["es_pompe_urgente"], "quiere_hallazgos_secundarios": r["quiere_hallazgos_secundarios"],
        } for r in estudios
    ])


# --- CHUNK 5.2: fact_turno (prioriza asistio sobre activo) ---
def cargar_fact_turno(conn_orig: Connection, conn_dest: Connection) -> None:
    turnos = conn_orig.execute(text(
        "SELECT id, estudio_id, inicio, centro_id, paciente_id, activo, asistio FROM public.turnos"
    )).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_turno", "id_turno_origen", [
        {
            "id_turno_origen": r["id"], "id_estudio_origen": r["estudio_id"], "id_fecha_turno": fecha_a_id(r["inicio"]),
            "id_centro": r["centro_id"], "id_paciente": r["paciente_id"],
            "id_estado_turno": clasificar_estado_turno(r["activo"], r["asistio"]),
        } for r in turnos
    ])


# --- CHUNK 5.3: fact_muestra (numera remuestreos + horas_traslado) ---
def cargar_fact_muestra(conn_orig: Connection, conn_dest: Connection) -> None:
    muestras = conn_orig.execute(text("""
        SELECT m.id, m.estudio_id, m.turno_id, m.tomada_en, m.llegada_lab_central, m.motivo_descarte::TEXT AS motivo,
               t.centro_id, ROW_NUMBER() OVER (PARTITION BY m.estudio_id ORDER BY COALESCE(m.tomada_en, m.created_at), m.id)::INT AS nro
        FROM public.muestras m LEFT JOIN public.turnos t ON t.id = m.turno_id
    """)).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_muestra", "id_muestra_origen", [
        {
            "id_muestra_origen": r["id"], "id_estudio_origen": r["estudio_id"], "id_turno_origen": r["turno_id"],
            "nro_muestra_estudio": r["nro"], "id_fecha_toma": fecha_a_id(r["tomada_en"]),
            "id_fecha_llegada": fecha_a_id(r["llegada_lab_central"]), "id_centro": r["centro_id"],
            "id_estado_muestra": clasificar_estado_muestra(r["tomada_en"], r["llegada_lab_central"], r["motivo"]),
            "id_motivo_descarte": clasificar_motivo_descarte(r["motivo"]),
            "horas_traslado": calcular_horas_traslado(r["tomada_en"], r["llegada_lab_central"]),
        } for r in muestras
    ])


# --- CHUNK 5.4: fact_analisis (solicitado_por_id o médico del estudio) ---
def cargar_fact_analisis(conn_orig: Connection, conn_dest: Connection) -> None:
    analisis = conn_orig.execute(text("""
        SELECT a.id, a.estudio_id, a.created_at, a.tipo::TEXT AS tipo, a.bioinformatico_id, a.solicitado_por_id,
               e.medico_id AS est_medico_id, e.patologia_sospechada_id, r.diagnostico::TEXT AS diag, r.generado_en
        FROM public.analisis a JOIN public.estudios e ON e.id = a.estudio_id LEFT JOIN public.resultados r ON r.analisis_id = a.id
    """)).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_analisis", "id_analisis_origen", [
        {
            "id_analisis_origen": r["id"], "id_estudio_origen": r["estudio_id"],
            "id_fecha_analisis": fecha_a_id(r["generado_en"] or r["created_at"]),
            "id_tipo_analisis": clasificar_tipo_analisis(r["tipo"]), "id_bioinformatico": r["bioinformatico_id"],
            "id_medico": r["solicitado_por_id"] or r["est_medico_id"],
            "id_resultado": clasificar_resultado(r["diag"]), "id_patologia": r["patologia_sospechada_id"],
        } for r in analisis
    ])


# --- CHUNK 5.5: fact_cupon (emisión y uso) ---
def cargar_fact_cupon(conn_orig: Connection, conn_dest: Connection) -> None:
    cupones = conn_orig.execute(text(
        "SELECT id, created_at, usado_en, usado FROM public.cupones"
    )).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_cupon", "id_cupon_origen", [
        {
            "id_cupon_origen": r["id"], "id_cupon": r["id"], "id_fecha_emision": fecha_a_id(r["created_at"]),
            "id_fecha_uso": fecha_a_id(r["usado_en"]), "usado": r["usado"],
        } for r in cupones
    ])


# --- CHUNK 5.6: fact_gestion_economica (estado_pago en MAYÚSCULAS para DAX) ---
def cargar_fact_gestion_economica(conn_orig: Connection, conn_dest: Connection) -> None:
    pagos = conn_orig.execute(text("""
        SELECT pg.id, pg.presupuesto_id, pg.fecha, e.obra_social_id, pg.cupon_id, pg.tipo::TEXT AS tipo_pago,
               pg.medio_pago::TEXT AS medio_pago, pg.estado::TEXT AS estado_pago, pg.cantidad_cuotas,
               pg.monto_usd, pg.descuento_cupon_usd, pg.cobertura_obra_social_usd, pg.anulado
        FROM public.pagos pg JOIN public.presupuestos pr ON pr.id = pg.presupuesto_id JOIN public.estudios e ON e.id = pr.estudio_id
    """)).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_gestion_economica", "id_pago_origen", [
        {
            "id_pago_origen": r["id"], "id_presupuesto_origen": r["presupuesto_id"], "id_fecha_pago": fecha_a_id(r["fecha"]),
            "id_obra_social": r["obra_social_id"] if r["obra_social_id"] is not None else 0, "id_cupon": r["cupon_id"],
            "tipo_pago": r["tipo_pago"], "medio_pago": r["medio_pago"], "estado_pago": r["estado_pago"],
            "cantidad_cuotas": r["cantidad_cuotas"], "monto_usd": r["monto_usd"],
            "descuento_cupon_usd": r["descuento_cupon_usd"], "cobertura_obra_social_usd": r["cobertura_obra_social_usd"],
            "anulado": r["anulado"],
        } for r in pagos
    ])


# ============================================================================
# CHUNK 6: Pipeline, orquestador transaccional ACID y CLI
# Ejecuta las dimensiones y luego los hechos en orden estricto dentro de una
# sola transacción en destino (`ROLLBACK` ante error o `--dry-run`) + `ANALYZE`.
# ============================================================================


def ejecutar_etl_cross_db(conn_orig: Connection, conn_dest: Connection) -> None:
    cargar_dims_estaticas(conn_dest)
    cargar_dim_fecha(conn_orig, conn_dest)
    cargar_dims_oltp(conn_orig, conn_dest)
    cargar_fact_estudio(conn_orig, conn_dest)
    cargar_fact_turno(conn_orig, conn_dest)
    cargar_fact_muestra(conn_orig, conn_dest)
    cargar_fact_analisis(conn_orig, conn_dest)
    cargar_fact_cupon(conn_orig, conn_dest)
    cargar_fact_gestion_economica(conn_orig, conn_dest)


def imprimir_resumen(conn_dest: Connection) -> dict[str, int]:
    conteos = {t: int(conn_dest.execute(text(f"SELECT COUNT(*) FROM dw.{t}")).scalar_one()) for t in TABLAS_DW}
    print("\n=== CONTEOS EN ESQUEMA dw ===")
    for tabla, cnt in conteos.items():
        print(f"  dw.{tabla:25s}: {cnt}")
    return conteos


def ejecutar_etl(
    origen_url: str, destino_url: str, *, solo_ddl: bool = False, dry_run: bool = False
) -> dict[str, int]:
    eng_orig = create_engine(normalizar_database_url(origen_url), pool_pre_ping=True)
    eng_dest = create_engine(normalizar_database_url(destino_url), pool_pre_ping=True)
    try:
        with eng_dest.connect() as conn_dest:
            tx = conn_dest.begin()
            try:
                ejecutar_ddl(conn_dest)
                if not solo_ddl:
                    with eng_orig.connect() as conn_orig:
                        ejecutar_etl_cross_db(conn_orig, conn_dest)
                conteos = imprimir_resumen(conn_dest)
                if dry_run:
                    tx.rollback()
                    print("\n[DRY-RUN] ROLLBACK ejecutado.")
                else:
                    tx.commit()
                    print("\n[OK] COMMIT ejecutado.")
            except Exception:
                tx.rollback()
                raise
        if not dry_run and not solo_ddl:
            with eng_dest.connect().execution_options(isolation_level="AUTOCOMMIT") as conn_a:
                for tabla in TABLAS_DW:
                    conn_a.execute(text(f"ANALYZE dw.{tabla}"))
        return conteos
    finally:
        eng_orig.dispose()
        eng_dest.dispose()


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    p = argparse.ArgumentParser(description="ETL cross-DB idempotente: OLTP -> Data Warehouse `dw`.")
    p.add_argument("--origen-url", default=os.environ.get("DATABASE_URL", ""))
    p.add_argument("--destino-url", default=os.environ.get("DW_DATABASE_URL", ""))
    p.add_argument("--solo-ddl", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    if not args.origen_url or not args.destino_url:
        raise SystemExit("Error: defina DATABASE_URL y DW_DATABASE_URL (o use --origen-url / --destino-url).")
    ejecutar_etl(args.origen_url, args.destino_url, solo_ddl=args.solo_ddl, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
