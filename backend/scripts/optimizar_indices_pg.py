"""Optimizacion reversible de indices para llaves foraneas en PostgreSQL (ttps_e).

Mide EXPLAIN (ANALYZE, BUFFERS) antes y despues sobre consultas clave del flujo
y crea de forma concurrente (sin bloqueo de tablas) los indices faltantes sobre FKs.

Uso (desde backend/):
    poetry run python scripts/optimizar_indices_pg.py
    poetry run python scripts/optimizar_indices_pg.py --revertir
"""
from __future__ import annotations

import argparse

from sqlalchemy import text
from src import create_app
from src.core.database import db

INDICES_FK: list[tuple[str, str, str]] = [
    ("idx_patologias_sintomas_sintoma_id", "patologias_sintomas", "sintoma_id"),
    ("idx_patologias_genes_gen_id", "patologias_genes", "gen_id"),
    ("idx_codigos_verificacion_usuario_id", "codigos_verificacion", "usuario_id"),
    ("idx_medicos_especialidades_especialidad_id", "medicos_especialidades", "especialidad_id"),
    ("idx_pacientes_diagnostico_presuntivo_id", "pacientes", "diagnostico_presuntivo_id"),
    ("idx_pacientes_sintomas_sintoma_id", "pacientes_sintomas", "sintoma_id"),
    ("idx_familiares_paciente_vinculado_id", "familiares", "paciente_vinculado_id"),
    ("idx_cupones_gerente_id", "cupones", "gerente_id"),
    ("idx_cupones_medico_id", "cupones", "medico_id"),
    ("idx_cupones_paciente_id", "cupones", "paciente_id"),
    ("idx_estudios_obra_social_id", "estudios", "obra_social_id"),
    ("idx_estudios_patologia_sospechada_id", "estudios", "patologia_sospechada_id"),
    ("idx_ordenes_del_dia_paradas_centro_id", "ordenes_del_dia_paradas", "centro_id"),
    ("idx_datos_crudos_cargado_por_id", "datos_crudos", "cargado_por_id"),
    ("idx_analisis_bioinformatico_id", "analisis", "bioinformatico_id"),
    ("idx_analisis_solicitado_por_id", "analisis", "solicitado_por_id"),
    ("idx_familiares_sintomas_sintoma_id", "familiares_sintomas", "sintoma_id"),
    ("idx_presupuestos_emitido_por_id", "presupuestos", "emitido_por_id"),
    ("idx_estudios_genes_gen_id", "estudios_genes", "gen_id"),
    ("idx_analisis_genes_gen_id", "analisis_genes", "gen_id"),
    ("idx_analisis_variantes_variante_id", "analisis_variantes", "variante_id"),
    ("idx_pagos_cupon_id", "pagos", "cupon_id"),
    ("idx_autorizaciones_demanda_id", "autorizaciones", "demanda_id"),
    ("idx_autorizaciones_registrada_por_id", "autorizaciones", "registrada_por_id"),
    ("idx_muestras_turno_id", "muestras", "turno_id"),
]

SQL_FKS_SIN_INDICE = """
SELECT c.conrelid::regclass::text AS tabla, a.attname AS columna
FROM pg_constraint c
JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
WHERE c.contype = 'f'
  AND NOT EXISTS (
      SELECT 1 FROM pg_index i
      WHERE i.indrelid = c.conrelid
        AND i.indkey[0] = a.attnum
  )
ORDER BY 1, 2
"""

CONSULTAS_EXPLAIN: list[tuple[str, str]] = [
    (
        "Logistica: centros con muestras listas para retirar",
        """
        EXPLAIN (ANALYZE, BUFFERS)
        SELECT DISTINCT ce.id, ce.nombre
        FROM centros_extraccion ce
        JOIN turnos t ON t.centro_id = ce.id
        JOIN muestras m ON m.turno_id = t.id
        JOIN estudios e ON e.id = m.estudio_id
        WHERE ce.provincia = 'Buenos Aires'
          AND e.estado = 'LISTA_PARA_RETIRAR'
          AND m.motivo_descarte IS NULL
          AND m.llegada_lab_central IS NULL
        ORDER BY ce.id ASC
        """,
    ),
    (
        "Bandeja muestras: turnos pendientes de toma sin muestra",
        """
        EXPLAIN (ANALYZE, BUFFERS)
        SELECT t.id, t.inicio, e.id AS estudio_id, p.dni
        FROM turnos t
        JOIN estudios e ON e.id = t.estudio_id
        JOIN pacientes p ON p.id = t.paciente_id
        WHERE t.activo IS TRUE
          AND t.asistio IS NULL
          AND e.estado = 'TURNO_SACADO'
          AND NOT EXISTS (
              SELECT 1 FROM muestras m WHERE m.turno_id = t.id
          )
        ORDER BY t.inicio ASC, t.id ASC
        """,
    ),
    (
        "Paciente: consulta de estudios con resultado y variantes",
        """
        EXPLAIN (ANALYZE, BUFFERS)
        SELECT e.id, e.estado, r.diagnostico, r.pdf_path, v.notacion
        FROM estudios e
        JOIN pacientes p ON p.id = e.paciente_id
        LEFT JOIN analisis a ON a.estudio_id = e.id
        LEFT JOIN resultados r ON r.analisis_id = a.id
        LEFT JOIN analisis_variantes av ON av.analisis_id = a.id
        LEFT JOIN variantes v ON v.id = av.variante_id
        WHERE p.dni = '37900100'
        ORDER BY e.id DESC
        """,
    ),
]


def _contar_fks_sin_indice(conn) -> list[tuple[str, str]]:
    return [(r[0], r[1]) for r in conn.execute(text(SQL_FKS_SIN_INDICE)).fetchall()]


def _ejecutar_explains(conn, etiqueta: str) -> None:
    print(f"\n--- EXPLAIN (ANALYZE, BUFFERS) [{etiqueta}] ---")
    for titulo, sql in CONSULTAS_EXPLAIN:
        print(f"\n[{titulo}]")
        for fila in conn.execute(text(sql)).fetchall():
            print(" ", fila[0])


def optimizar_indices(revertir: bool = False) -> None:
    app = create_app()
    with app.app_context():
        if db.engine.dialect.name != "postgresql":
            print(f"Dialecto '{db.engine.dialect.name}' no es PostgreSQL; omitiendo indices concurrentes.")
            return

        with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            sin_indice_antes = _contar_fks_sin_indice(conn)
            print(f"FKs sin indice ANTES: {len(sin_indice_antes)}")

            if revertir:
                for nombre_idx, _tabla, _col in INDICES_FK:
                    conn.execute(text(f"DROP INDEX CONCURRENTLY IF EXISTS {nombre_idx}"))
                print(f"Revertidos {len(INDICES_FK)} indices de FK.")
                sin_indice_despues = _contar_fks_sin_indice(conn)
                print(f"FKs sin indice DESPUES DE REVERTIR: {len(sin_indice_despues)}")
                return

            _ejecutar_explains(conn, "ANTES")

            for nombre_idx, tabla, col in INDICES_FK:
                conn.execute(
                    text(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {nombre_idx} "
                        f"ON {tabla} ({col})"
                    )
                )

            tablas = sorted({tabla for _, tabla, _ in INDICES_FK})
            for tabla in tablas:
                conn.execute(text(f"ANALYZE {tabla}"))

            sin_indice_despues = _contar_fks_sin_indice(conn)
            print(f"\nFKs sin indice DESPUES: {len(sin_indice_despues)}")
            if sin_indice_despues:
                for t, c in sin_indice_despues:
                    print(f"  PENDIENTE: {t}.{c}")

            _ejecutar_explains(conn, "DESPUES")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Crea o revierte indices concurrentes sobre llaves foraneas en PostgreSQL."
    )
    parser.add_argument(
        "--revertir",
        action="store_true",
        help="Elimina con DROP INDEX CONCURRENTLY los indices creados por este script.",
    )
    args = parser.parse_args()
    optimizar_indices(revertir=args.revertir)


if __name__ == "__main__":
    main()
