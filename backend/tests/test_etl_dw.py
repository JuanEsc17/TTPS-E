"""Tests unitarios y de contrato del DDL y ETL del Data Warehouse (`dw.*`) para Power BI."""
from __future__ import annotations

import re
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import etl_dw

# Contrato exacto del esquema estrella (12 dimensiones + 6 hechos = 18 tablas,
# sin dim_paciente ni dim_bioinformatico)
CONTRATO_TMDL: dict[str, set[str]] = {
    "dim_centro_extraccion": {"id_centro", "id_centro_origen", "nombre", "direccion", "provincia"},
    "dim_cupon": {"id_cupon", "codigo", "descuento_porcentaje", "vigente_hasta"},
    "dim_estado_estudio": {"id_estado_estudio", "estado", "grupo_estado"},
    "dim_estado_muestra": {"id_estado_muestra", "estado"},
    "dim_estado_turno": {"id_estado_turno", "estado"},
    "dim_fecha": {"id_fecha", "fecha", "dia", "nombre_dia", "mes", "nombre_mes", "trimestre", "anio"},
    "dim_medico": {"id_medico", "id_medico_origen", "nombre_completo", "matricula"},
    "dim_motivo_descarte": {"id_motivo_descarte", "motivo"},
    "dim_obra_social": {"id_obra_social", "id_obra_social_origen", "nombre", "porcentaje_cobertura"},
    "dim_patologia": {"id_patologia", "id_patologia_origen", "nombre"},
    "dim_resultado": {"id_resultado", "diagnostico"},
    "dim_tipo_analisis": {"id_tipo_analisis", "tipo"},
    "fact_estudio": {
        "id_estudio_origen",
        "id_fecha_creacion",
        "id_medico",
        "id_patologia",
        "id_estado_estudio",
        "id_obra_social",
        "edad_paciente",
        "rango_edad",
        "es_pompe_urgente",
        "quiere_hallazgos_secundarios",
    },
    "fact_turno": {
        "id_turno_origen",
        "id_estudio_origen",
        "id_fecha_turno",
        "id_centro",
        "id_estado_turno",
    },
    "fact_muestra": {
        "id_muestra_origen",
        "id_estudio_origen",
        "id_turno_origen",
        "nro_muestra_estudio",
        "id_fecha_toma",
        "id_fecha_llegada",
        "id_centro",
        "id_estado_muestra",
        "id_motivo_descarte",
        "horas_traslado",
    },
    "fact_analisis": {
        "id_analisis_origen",
        "id_estudio_origen",
        "id_fecha_analisis",
        "id_tipo_analisis",
        "id_medico",
        "id_resultado",
        "id_patologia",
    },
    "fact_cupon": {
        "id_cupon_origen",
        "id_cupon",
        "id_fecha_emision",
        "id_fecha_uso",
        "usado",
    },
    "fact_gestion_economica": {
        "id_pago_origen",
        "id_presupuesto_origen",
        "id_fecha_pago",
        "id_obra_social",
        "id_cupon",
        "tipo_pago",
        "medio_pago",
        "estado_pago",
        "cantidad_cuotas",
        "monto_usd",
        "descuento_cupon_usd",
        "cobertura_obra_social_usd",
        "anulado",
    },
}


def _extraer_tablas_y_columnas_ddl(sql_ddl: str) -> dict[str, set[str]]:
    tablas: dict[str, set[str]] = {}
    patron = re.compile(
        r"CREATE TABLE IF NOT EXISTS dw\.([a-z_]+)\s*\((.*?)\);",
        re.DOTALL | re.IGNORECASE,
    )
    for match in patron.finditer(sql_ddl):
        tabla = match.group(1)
        cuerpo = match.group(2)
        cols: set[str] = set()
        for linea in cuerpo.splitlines():
            limpia = linea.split("--", 1)[0].strip()
            if not limpia or limpia.upper().startswith(("PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CONSTRAINT")):
                continue
            col = limpia.split()[0].strip('"')
            cols.add(col)
        tablas[tabla] = cols
    return tablas


def test_ddl_coincide_exactamente_con_las_18_tablas_y_columnas_sin_paciente_ni_bioinformatico() -> None:
    sql_ddl = etl_dw.ARCHIVO_DDL.read_text(encoding="utf-8")
    tablas_ddl = _extraer_tablas_y_columnas_ddl(sql_ddl)

    assert "dim_paciente" not in tablas_ddl
    assert "dim_bioinformatico" not in tablas_ddl
    assert len(CONTRATO_TMDL) == 18
    assert set(tablas_ddl.keys()) == set(CONTRATO_TMDL.keys())
    assert set(etl_dw.TABLAS_DW) == set(CONTRATO_TMDL.keys())
    for tabla, columnas_esperadas in CONTRATO_TMDL.items():
        assert tablas_ddl[tabla] == columnas_esperadas, (
            f"Desajuste de columnas en dw.{tabla}: "
            f"faltan={columnas_esperadas - tablas_ddl[tabla]}, "
            f"sobran={tablas_ddl[tabla] - columnas_esperadas}"
        )


def test_etl_py_cubre_las_18_tablas_y_excluye_paciente_y_bioinformatico() -> None:
    codigo = Path(etl_dw.__file__).read_text(encoding="utf-8")
    assert '"dim_paciente"' not in codigo
    assert '"dim_bioinformatico"' not in codigo
    for tabla in CONTRATO_TMDL:
        assert f'"{tabla}"' in codigo, f"Falta carga de dw.{tabla} en etl_dw.py"

    # Literales exactos requeridos por medidas DAX y filtros visuales de DW_Exoma
    for literal in (
        '"Asistió"',
        '"Ausente"',
        '"Recibida"',
        '"Descartada"',
        '"ADN insuficiente"',
        '"Desnaturalizada"',
        '"Inicial"',
        '"Reanálisis"',
        '"Enero"',
        '"Diciembre"',
    ):
        assert literal in codigo, f"Falta literal requerido por Power BI: {literal}"


def test_clasificar_estado_turno_prioriza_asistio_sobre_activo() -> None:
    # Caso critico del OLTP TTPS-E: ausencia marca activo=False y asistio=False
    assert etl_dw.clasificar_estado_turno(activo=False, asistio=False) == 3  # Ausente
    assert etl_dw.clasificar_estado_turno(activo=True, asistio=True) == 2    # Asistió
    assert etl_dw.clasificar_estado_turno(activo=False, asistio=True) == 2   # Asistió
    assert etl_dw.clasificar_estado_turno(activo=False, asistio=None) == 4   # Cancelado
    assert etl_dw.clasificar_estado_turno(activo=True, asistio=None) == 1    # Programado


def test_clasificar_estado_muestra_y_motivo_descarte() -> None:
    t1 = datetime(2026, 4, 1, 10, 0)
    t2 = datetime(2026, 4, 1, 14, 30)
    assert etl_dw.clasificar_estado_muestra(None, None, None) == 1
    assert etl_dw.clasificar_estado_muestra(t1, None, None) == 2
    assert etl_dw.clasificar_estado_muestra(t1, t2, None) == 3
    assert etl_dw.clasificar_estado_muestra(t1, t2, "DESNATURALIZADA") == 4

    assert etl_dw.clasificar_motivo_descarte(None) == 1
    assert etl_dw.clasificar_motivo_descarte("ADN_INSUFICIENTE") == 2
    assert etl_dw.clasificar_motivo_descarte("DESNATURALIZADA") == 3
    assert etl_dw.clasificar_motivo_descarte("BAJA_CALIDAD") == 4


def test_clasificar_estados_estudio_cubre_los_14_estados_lel() -> None:
    from src.core.models.enums import EstadoEstudio

    assert len(EstadoEstudio) == 14
    ids = {etl_dw.clasificar_estado_estudio(e.name) for e in EstadoEstudio}
    assert ids == set(range(1, 15))
    with pytest.raises(ValueError):
        etl_dw.clasificar_estado_estudio("ESTADO_INEXISTENTE")


def test_clasificar_analisis_y_resultado() -> None:
    assert etl_dw.clasificar_tipo_analisis("INICIAL") == 1
    assert etl_dw.clasificar_tipo_analisis("REANALISIS") == 2
    assert etl_dw.clasificar_resultado("POSITIVO") == 1
    assert etl_dw.clasificar_resultado("NEGATIVO") == 2
    assert etl_dw.clasificar_resultado("VUS") == 3
    assert etl_dw.clasificar_resultado(None) == 4


def test_calcular_edad_y_rango_y_horas_traslado() -> None:
    assert etl_dw.calcular_edad_y_rango(date(2026, 2, 1), date(2026, 4, 15)) == (0, "< 4 meses")
    assert etl_dw.calcular_edad_y_rango(date(2015, 1, 1), date(2026, 4, 15)) == (11, "0-17")
    assert etl_dw.calcular_edad_y_rango(date(1995, 5, 1), date(2026, 4, 15)) == (30, "18-35")
    assert etl_dw.calcular_edad_y_rango(date(1975, 1, 1), date(2026, 4, 15)) == (51, "36-55")
    assert etl_dw.calcular_edad_y_rango(date(1950, 1, 1), date(2026, 4, 15)) == (76, "71+")

    assert etl_dw.calcular_horas_traslado(
        datetime(2026, 4, 1, 9, 0), datetime(2026, 4, 1, 13, 45)
    ) == 4.75
    assert etl_dw.calcular_horas_traslado(datetime(2026, 4, 1, 9, 0), None) is None
    assert etl_dw.calcular_horas_traslado(
        datetime(2026, 4, 2, 9, 0), datetime(2026, 4, 1, 9, 0)
    ) is None


def test_generar_filas_dim_fecha() -> None:
    filas = etl_dw.generar_filas_dim_fecha(date(2026, 1, 1), date(2026, 1, 3))
    assert len(filas) == 3
    assert filas[0] == {
        "id_fecha": 20260101,
        "fecha": date(2026, 1, 1),
        "dia": 1,
        "nombre_dia": "Jueves",
        "mes": 1,
        "nombre_mes": "Enero",
        "trimestre": 1,
        "anio": 2026,
    }
