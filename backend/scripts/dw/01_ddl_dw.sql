-- ============================================================================
-- DDL del Data Warehouse (esquema `dw`) para el Dashboard Power BI `DW_Exoma`
-- Sistema de Seguimiento de Estudios de Exoma Clínico (TTPS-E)
-- Motor destino: PostgreSQL
--
-- Contrato validado 1:1 contra DW_Exoma.SemanticModel/definition/tables/*.tmdl
-- y relationships.tmdl (14 dimensiones + 6 tablas de hechos = 20 tablas).
-- Script idempotente (IF NOT EXISTS).
-- ============================================================================

CREATE SCHEMA IF NOT EXISTS dw;

-- ============================================================================
-- 1. DIMENSIONES CONFORMADAS Y ESTÁTICAS (14 tablas)
-- ============================================================================

CREATE TABLE IF NOT EXISTS dw.dim_fecha (
    id_fecha   INTEGER     PRIMARY KEY, -- Formato YYYYMMDD (ej. 20260415)
    fecha      DATE        NOT NULL UNIQUE,
    dia        SMALLINT    NOT NULL CHECK (dia BETWEEN 1 AND 31),
    nombre_dia VARCHAR(20) NOT NULL,
    mes        SMALLINT    NOT NULL CHECK (mes BETWEEN 1 AND 12),
    nombre_mes VARCHAR(20) NOT NULL,
    trimestre  SMALLINT    NOT NULL CHECK (trimestre BETWEEN 1 AND 4),
    anio       SMALLINT    NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_bioinformatico (
    id_bioinformatico INTEGER      PRIMARY KEY,
    id_usuario_origen INTEGER      NOT NULL UNIQUE,
    nombre_completo   VARCHAR(210) NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_centro_extraccion (
    id_centro        INTEGER      PRIMARY KEY,
    id_centro_origen INTEGER      NOT NULL UNIQUE,
    nombre           VARCHAR(150) NOT NULL,
    direccion        VARCHAR(255) NOT NULL,
    provincia        VARCHAR(80)  NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_cupon (
    id_cupon             INTEGER       PRIMARY KEY,
    codigo               VARCHAR(80)   NOT NULL UNIQUE,
    descuento_porcentaje NUMERIC(5, 2) NOT NULL CHECK (descuento_porcentaje BETWEEN 0 AND 100),
    vigente_hasta        TIMESTAMP     NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_estado_estudio (
    id_estado_estudio INTEGER     PRIMARY KEY,
    estado            VARCHAR(80) NOT NULL UNIQUE,
    grupo_estado      VARCHAR(50) NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_estado_muestra (
    id_estado_muestra INTEGER     PRIMARY KEY,
    estado            VARCHAR(50) NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dw.dim_estado_turno (
    id_estado_turno INTEGER     PRIMARY KEY,
    estado          VARCHAR(50) NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dw.dim_medico (
    id_medico        INTEGER      PRIMARY KEY,
    id_medico_origen INTEGER      NOT NULL UNIQUE,
    nombre_completo  VARCHAR(210) NOT NULL,
    matricula        VARCHAR(50)  NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_motivo_descarte (
    id_motivo_descarte INTEGER     PRIMARY KEY,
    motivo             VARCHAR(80) NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dw.dim_obra_social (
    id_obra_social        INTEGER       PRIMARY KEY,
    id_obra_social_origen INTEGER       NULL UNIQUE, -- NULL reservado para fila 0 ('Sin obra social')
    nombre                VARCHAR(150)  NOT NULL,
    porcentaje_cobertura  NUMERIC(5, 2) NOT NULL CHECK (porcentaje_cobertura BETWEEN 0 AND 100)
);

CREATE TABLE IF NOT EXISTS dw.dim_paciente (
    id_paciente        INTEGER PRIMARY KEY,
    id_paciente_origen INTEGER NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dw.dim_patologia (
    id_patologia        INTEGER      PRIMARY KEY,
    id_patologia_origen INTEGER      NOT NULL UNIQUE,
    nombre              VARCHAR(120) NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.dim_resultado (
    id_resultado INTEGER     PRIMARY KEY,
    diagnostico  VARCHAR(50) NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dw.dim_tipo_analisis (
    id_tipo_analisis INTEGER     PRIMARY KEY,
    tipo             VARCHAR(50) NOT NULL UNIQUE
);

-- ============================================================================
-- 2. TABLAS DE HECHOS (6 tablas)
-- ============================================================================

CREATE TABLE IF NOT EXISTS dw.fact_estudio (
    id_estudio_origen            INTEGER     PRIMARY KEY,
    id_fecha_creacion            INTEGER     NOT NULL REFERENCES dw.dim_fecha(id_fecha),
    id_medico                    INTEGER     NOT NULL REFERENCES dw.dim_medico(id_medico),
    id_patologia                 INTEGER     NOT NULL REFERENCES dw.dim_patologia(id_patologia),
    id_estado_estudio            INTEGER     NOT NULL REFERENCES dw.dim_estado_estudio(id_estado_estudio),
    id_paciente                  INTEGER     NOT NULL REFERENCES dw.dim_paciente(id_paciente),
    id_obra_social               INTEGER     NOT NULL REFERENCES dw.dim_obra_social(id_obra_social),
    edad_paciente                INTEGER     NOT NULL CHECK (edad_paciente >= 0),
    rango_edad                   VARCHAR(30) NOT NULL,
    es_pompe_urgente             BOOLEAN     NOT NULL,
    quiere_hallazgos_secundarios BOOLEAN     NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.fact_turno (
    id_turno_origen   INTEGER PRIMARY KEY,
    id_estudio_origen INTEGER NOT NULL,
    id_fecha_turno    INTEGER NOT NULL REFERENCES dw.dim_fecha(id_fecha),
    id_centro         INTEGER NOT NULL REFERENCES dw.dim_centro_extraccion(id_centro),
    id_paciente       INTEGER NOT NULL REFERENCES dw.dim_paciente(id_paciente),
    id_estado_turno   INTEGER NOT NULL REFERENCES dw.dim_estado_turno(id_estado_turno)
);

CREATE TABLE IF NOT EXISTS dw.fact_muestra (
    id_muestra_origen   INTEGER          PRIMARY KEY,
    id_estudio_origen   INTEGER          NOT NULL,
    id_turno_origen     INTEGER          NULL,
    nro_muestra_estudio INTEGER          NOT NULL CHECK (nro_muestra_estudio >= 1),
    id_fecha_toma       INTEGER          NULL REFERENCES dw.dim_fecha(id_fecha),
    id_fecha_llegada    INTEGER          NULL REFERENCES dw.dim_fecha(id_fecha),
    id_centro           INTEGER          NULL REFERENCES dw.dim_centro_extraccion(id_centro),
    id_estado_muestra   INTEGER          NOT NULL REFERENCES dw.dim_estado_muestra(id_estado_muestra),
    id_motivo_descarte  INTEGER          NOT NULL REFERENCES dw.dim_motivo_descarte(id_motivo_descarte),
    horas_traslado      DOUBLE PRECISION NULL CHECK (horas_traslado IS NULL OR horas_traslado >= 0)
);

CREATE TABLE IF NOT EXISTS dw.fact_analisis (
    id_analisis_origen INTEGER PRIMARY KEY,
    id_estudio_origen  INTEGER NOT NULL,
    id_fecha_analisis  INTEGER NOT NULL REFERENCES dw.dim_fecha(id_fecha),
    id_tipo_analisis   INTEGER NOT NULL REFERENCES dw.dim_tipo_analisis(id_tipo_analisis),
    id_bioinformatico  INTEGER NULL     REFERENCES dw.dim_bioinformatico(id_bioinformatico),
    id_medico          INTEGER NOT NULL REFERENCES dw.dim_medico(id_medico),
    id_resultado       INTEGER NOT NULL REFERENCES dw.dim_resultado(id_resultado),
    id_patologia       INTEGER NOT NULL REFERENCES dw.dim_patologia(id_patologia)
);

CREATE TABLE IF NOT EXISTS dw.fact_cupon (
    id_cupon_origen  INTEGER PRIMARY KEY,
    id_cupon         INTEGER NOT NULL REFERENCES dw.dim_cupon(id_cupon),
    id_fecha_emision INTEGER NOT NULL REFERENCES dw.dim_fecha(id_fecha),
    id_fecha_uso     INTEGER NULL     REFERENCES dw.dim_fecha(id_fecha),
    usado            BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.fact_gestion_economica (
    id_pago_origen            INTEGER        PRIMARY KEY,
    id_presupuesto_origen     INTEGER        NOT NULL,
    id_fecha_pago             INTEGER        NOT NULL REFERENCES dw.dim_fecha(id_fecha),
    id_obra_social            INTEGER        NOT NULL REFERENCES dw.dim_obra_social(id_obra_social),
    id_cupon                  INTEGER        NULL     REFERENCES dw.dim_cupon(id_cupon),
    tipo_pago                 VARCHAR(30)    NOT NULL,
    medio_pago                VARCHAR(30)    NOT NULL,
    estado_pago               VARCHAR(30)    NOT NULL,
    cantidad_cuotas           INTEGER        NOT NULL CHECK (cantidad_cuotas >= 1),
    monto_usd                 NUMERIC(10, 2) NOT NULL,
    descuento_cupon_usd       NUMERIC(10, 2) NOT NULL,
    cobertura_obra_social_usd NUMERIC(10, 2) NOT NULL,
    anulado                   BOOLEAN        NOT NULL
);

-- ============================================================================
-- 3. ÍNDICES SOBRE CLAVES FORÁNEAS Y FILTROS ANALÍTICOS
-- ============================================================================

-- dim_fecha / dim_centro_extraccion
CREATE INDEX IF NOT EXISTS idx_dw_dim_fecha_anio_mes
    ON dw.dim_fecha (anio, mes);
CREATE INDEX IF NOT EXISTS idx_dw_dim_centro_provincia
    ON dw.dim_centro_extraccion (provincia);

-- fact_estudio
CREATE INDEX IF NOT EXISTS idx_dw_fact_estudio_fecha_creacion ON dw.fact_estudio (id_fecha_creacion);
CREATE INDEX IF NOT EXISTS idx_dw_fact_estudio_medico         ON dw.fact_estudio (id_medico);
CREATE INDEX IF NOT EXISTS idx_dw_fact_estudio_patologia      ON dw.fact_estudio (id_patologia);
CREATE INDEX IF NOT EXISTS idx_dw_fact_estudio_estado         ON dw.fact_estudio (id_estado_estudio);
CREATE INDEX IF NOT EXISTS idx_dw_fact_estudio_paciente       ON dw.fact_estudio (id_paciente);
CREATE INDEX IF NOT EXISTS idx_dw_fact_estudio_obra_social    ON dw.fact_estudio (id_obra_social);

-- fact_turno
CREATE INDEX IF NOT EXISTS idx_dw_fact_turno_fecha    ON dw.fact_turno (id_fecha_turno);
CREATE INDEX IF NOT EXISTS idx_dw_fact_turno_centro   ON dw.fact_turno (id_centro);
CREATE INDEX IF NOT EXISTS idx_dw_fact_turno_paciente ON dw.fact_turno (id_paciente);
CREATE INDEX IF NOT EXISTS idx_dw_fact_turno_estado   ON dw.fact_turno (id_estado_turno);
CREATE INDEX IF NOT EXISTS idx_dw_fact_turno_estudio  ON dw.fact_turno (id_estudio_origen);

-- fact_muestra
CREATE INDEX IF NOT EXISTS idx_dw_fact_muestra_fecha_toma    ON dw.fact_muestra (id_fecha_toma);
CREATE INDEX IF NOT EXISTS idx_dw_fact_muestra_fecha_llegada ON dw.fact_muestra (id_fecha_llegada);
CREATE INDEX IF NOT EXISTS idx_dw_fact_muestra_centro        ON dw.fact_muestra (id_centro);
CREATE INDEX IF NOT EXISTS idx_dw_fact_muestra_estado        ON dw.fact_muestra (id_estado_muestra);
CREATE INDEX IF NOT EXISTS idx_dw_fact_muestra_motivo        ON dw.fact_muestra (id_motivo_descarte);
CREATE INDEX IF NOT EXISTS idx_dw_fact_muestra_estudio       ON dw.fact_muestra (id_estudio_origen);

-- fact_analisis
CREATE INDEX IF NOT EXISTS idx_dw_fact_analisis_fecha          ON dw.fact_analisis (id_fecha_analisis);
CREATE INDEX IF NOT EXISTS idx_dw_fact_analisis_tipo           ON dw.fact_analisis (id_tipo_analisis);
CREATE INDEX IF NOT EXISTS idx_dw_fact_analisis_bioinformatico ON dw.fact_analisis (id_bioinformatico);
CREATE INDEX IF NOT EXISTS idx_dw_fact_analisis_medico         ON dw.fact_analisis (id_medico);
CREATE INDEX IF NOT EXISTS idx_dw_fact_analisis_resultado      ON dw.fact_analisis (id_resultado);
CREATE INDEX IF NOT EXISTS idx_dw_fact_analisis_patologia      ON dw.fact_analisis (id_patologia);
CREATE INDEX IF NOT EXISTS idx_dw_fact_analisis_estudio        ON dw.fact_analisis (id_estudio_origen);

-- fact_cupon
CREATE INDEX IF NOT EXISTS idx_dw_fact_cupon_cupon         ON dw.fact_cupon (id_cupon);
CREATE INDEX IF NOT EXISTS idx_dw_fact_cupon_fecha_emision ON dw.fact_cupon (id_fecha_emision);
CREATE INDEX IF NOT EXISTS idx_dw_fact_cupon_fecha_uso     ON dw.fact_cupon (id_fecha_uso);

-- fact_gestion_economica
CREATE INDEX IF NOT EXISTS idx_dw_fact_econ_fecha_pago   ON dw.fact_gestion_economica (id_fecha_pago);
CREATE INDEX IF NOT EXISTS idx_dw_fact_econ_obra_social  ON dw.fact_gestion_economica (id_obra_social);
CREATE INDEX IF NOT EXISTS idx_dw_fact_econ_cupon        ON dw.fact_gestion_economica (id_cupon);
CREATE INDEX IF NOT EXISTS idx_dw_fact_econ_presupuesto  ON dw.fact_gestion_economica (id_presupuesto_origen);
CREATE INDEX IF NOT EXISTS idx_dw_fact_econ_estado_pago  ON dw.fact_gestion_economica (estado_pago);
