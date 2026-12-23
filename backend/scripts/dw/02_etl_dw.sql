-- ============================================================================
-- ETL SQL Idempotente: public.* (OLTP TTPS-E) -> dw.* (Data Warehouse Power BI)
--
-- Reglas clave verificadas contra DW_Exoma.SemanticModel (*.tmdl):
--   - dim_estado_turno:     "Asistió" / "Ausente" / "Cancelado" / "Programado"
--   - dim_estado_muestra:   "Recibida" / "Descartada" / "En traslado" / "Pendiente"
--   - dim_motivo_descarte:  "Sin descarte" / "ADN insuficiente" / "Desnaturalizada" / "Baja calidad"
--   - dim_tipo_analisis:    "Inicial" / "Reanálisis"
--   - dim_resultado:        "Positivo" / "Negativo" / "VUS" / "Sin resultado"
--   - dim_fecha.nombre_mes: "Enero" .. "Diciembre" (ordenado por mes 1..12)
--   - fact_gestion_economica.estado_pago: MAYÚSCULAS ("PAGADO", "PARCIAL", etc.)
--   - Turnos con activo=FALSE y asistio=FALSE se clasifican como "Ausente"
--     (asistio tiene prioridad sobre activo).
-- ============================================================================

-- ============================================================================
-- 1. CARGA DE DIMENSIONES ESTÁTICAS / DE CATÁLOGO
-- ============================================================================

INSERT INTO dw.dim_estado_estudio (id_estado_estudio, estado, grupo_estado)
VALUES
    (1,  'Creado',                            'Administrativo'),
    (2,  'Pendiente de autorización',         'Administrativo'),
    (3,  'Autorizado',                        'Administrativo'),
    (4,  'Rechazado',                         'Administrativo'),
    (5,  'Turno sacado',                      'Extracción'),
    (6,  'Lista para retirar',                'Logística'),
    (7,  'En camino al laboratorio central',  'Logística'),
    (8,  'En laboratorio central',            'Logística'),
    (9,  'En espera de retiro',               'Logística'),
    (10, 'En viaje a Corea',                  'Logística'),
    (11, 'En análisis por bioinformática',    'Bioinformática'),
    (12, 'En análisis de un bioinformático',  'Bioinformática'),
    (13, 'Resultado cargado',                 'Finalizado'),
    (14, 'Remuestreo requerido',              'Remuestreo')
ON CONFLICT (id_estado_estudio) DO UPDATE
SET estado       = EXCLUDED.estado,
    grupo_estado = EXCLUDED.grupo_estado;

INSERT INTO dw.dim_estado_turno (id_estado_turno, estado)
VALUES
    (1, 'Programado'),
    (2, 'Asistió'),
    (3, 'Ausente'),
    (4, 'Cancelado')
ON CONFLICT (id_estado_turno) DO UPDATE
SET estado = EXCLUDED.estado;

INSERT INTO dw.dim_estado_muestra (id_estado_muestra, estado)
VALUES
    (1, 'Pendiente'),
    (2, 'En traslado'),
    (3, 'Recibida'),
    (4, 'Descartada')
ON CONFLICT (id_estado_muestra) DO UPDATE
SET estado = EXCLUDED.estado;

INSERT INTO dw.dim_motivo_descarte (id_motivo_descarte, motivo)
VALUES
    (1, 'Sin descarte'),
    (2, 'ADN insuficiente'),
    (3, 'Desnaturalizada'),
    (4, 'Baja calidad')
ON CONFLICT (id_motivo_descarte) DO UPDATE
SET motivo = EXCLUDED.motivo;

INSERT INTO dw.dim_resultado (id_resultado, diagnostico)
VALUES
    (1, 'Positivo'),
    (2, 'Negativo'),
    (3, 'VUS'),
    (4, 'Sin resultado')
ON CONFLICT (id_resultado) DO UPDATE
SET diagnostico = EXCLUDED.diagnostico;

INSERT INTO dw.dim_tipo_analisis (id_tipo_analisis, tipo)
VALUES
    (1, 'Inicial'),
    (2, 'Reanálisis')
ON CONFLICT (id_tipo_analisis) DO UPDATE
SET tipo = EXCLUDED.tipo;

-- Fila sentinela 0 en dim_obra_social para estudios/pagos particulares (sin obra social)
INSERT INTO dw.dim_obra_social (id_obra_social, id_obra_social_origen, nombre, porcentaje_cobertura)
VALUES (0, NULL, 'Particular (sin obra social)', 0.00)
ON CONFLICT (id_obra_social) DO UPDATE
SET nombre               = EXCLUDED.nombre,
    porcentaje_cobertura = EXCLUDED.porcentaje_cobertura;

-- ============================================================================
-- 2. CARGA DE dim_fecha (rango dinámico completo que cubre todos los hechos)
-- ============================================================================

WITH rango_oltp AS (
    SELECT
        LEAST(DATE '2024-01-01', COALESCE(MIN(f), DATE '2024-01-01'))                   AS fecha_min,
        GREATEST(DATE '2028-12-31', COALESCE(MAX(f), DATE '2028-12-31') + INTERVAL '1 year')::DATE AS fecha_max
    FROM (
        SELECT created_at::DATE          AS f FROM public.estudios
        UNION ALL SELECT inicio::DATE         FROM public.turnos
        UNION ALL SELECT tomada_en::DATE      FROM public.muestras   WHERE tomada_en IS NOT NULL
        UNION ALL SELECT llegada_lab_central::DATE FROM public.muestras WHERE llegada_lab_central IS NOT NULL
        UNION ALL SELECT created_at::DATE     FROM public.muestras
        UNION ALL SELECT created_at::DATE     FROM public.analisis
        UNION ALL SELECT generado_en::DATE    FROM public.resultados
        UNION ALL SELECT fecha::DATE          FROM public.pagos
        UNION ALL SELECT created_at::DATE     FROM public.cupones
        UNION ALL SELECT usado_en::DATE       FROM public.cupones    WHERE usado_en IS NOT NULL
    ) fechas_todas
),
serie AS (
    SELECT gs::DATE AS fecha
    FROM rango_oltp r,
         LATERAL generate_series(r.fecha_min, r.fecha_max, INTERVAL '1 day') AS gs
)
INSERT INTO dw.dim_fecha (id_fecha, fecha, dia, nombre_dia, mes, nombre_mes, trimestre, anio)
SELECT
    TO_CHAR(fecha, 'YYYYMMDD')::INTEGER                   AS id_fecha,
    fecha                                                 AS fecha,
    EXTRACT(DAY FROM fecha)::SMALLINT                     AS dia,
    CASE EXTRACT(ISODOW FROM fecha)::INT
        WHEN 1 THEN 'Lunes'
        WHEN 2 THEN 'Martes'
        WHEN 3 THEN 'Miércoles'
        WHEN 4 THEN 'Jueves'
        WHEN 5 THEN 'Viernes'
        WHEN 6 THEN 'Sábado'
        WHEN 7 THEN 'Domingo'
    END                                                   AS nombre_dia,
    EXTRACT(MONTH FROM fecha)::SMALLINT                   AS mes,
    CASE EXTRACT(MONTH FROM fecha)::INT
        WHEN 1  THEN 'Enero'
        WHEN 2  THEN 'Febrero'
        WHEN 3  THEN 'Marzo'
        WHEN 4  THEN 'Abril'
        WHEN 5  THEN 'Mayo'
        WHEN 6  THEN 'Junio'
        WHEN 7  THEN 'Julio'
        WHEN 8  THEN 'Agosto'
        WHEN 9  THEN 'Septiembre'
        WHEN 10 THEN 'Octubre'
        WHEN 11 THEN 'Noviembre'
        WHEN 12 THEN 'Diciembre'
    END                                                   AS nombre_mes,
    EXTRACT(QUARTER FROM fecha)::SMALLINT                 AS trimestre,
    EXTRACT(YEAR FROM fecha)::SMALLINT                    AS anio
FROM serie
ON CONFLICT (id_fecha) DO UPDATE
SET fecha      = EXCLUDED.fecha,
    dia        = EXCLUDED.dia,
    nombre_dia = EXCLUDED.nombre_dia,
    mes        = EXCLUDED.mes,
    nombre_mes = EXCLUDED.nombre_mes,
    trimestre  = EXCLUDED.trimestre,
    anio       = EXCLUDED.anio;

-- ============================================================================
-- 3. CARGA DE DIMENSIONES DESDE OLTP (public.* -> dw.dim_*)
-- ============================================================================

INSERT INTO dw.dim_bioinformatico (id_bioinformatico, id_usuario_origen, nombre_completo)
SELECT
    u.id                                          AS id_bioinformatico,
    u.id                                          AS id_usuario_origen,
    TRIM(u.nombre || ' ' || u.apellido)           AS nombre_completo
FROM public.usuarios u
WHERE u.rol::TEXT = 'BIOINFORMATICO'
   OR EXISTS (
       SELECT 1 FROM public.analisis a WHERE a.bioinformatico_id = u.id
   )
ON CONFLICT (id_bioinformatico) DO UPDATE
SET id_usuario_origen = EXCLUDED.id_usuario_origen,
    nombre_completo   = EXCLUDED.nombre_completo;

INSERT INTO dw.dim_centro_extraccion (id_centro, id_centro_origen, nombre, direccion, provincia)
SELECT
    c.id        AS id_centro,
    c.id        AS id_centro_origen,
    c.nombre,
    c.direccion,
    c.provincia
FROM public.centros_extraccion c
ON CONFLICT (id_centro) DO UPDATE
SET id_centro_origen = EXCLUDED.id_centro_origen,
    nombre           = EXCLUDED.nombre,
    direccion        = EXCLUDED.direccion,
    provincia        = EXCLUDED.provincia;

INSERT INTO dw.dim_cupon (id_cupon, codigo, descuento_porcentaje, vigente_hasta)
SELECT
    c.id                    AS id_cupon,
    c.codigo,
    c.descuento_porcentaje,
    c.vigente_hasta
FROM public.cupones c
ON CONFLICT (id_cupon) DO UPDATE
SET codigo               = EXCLUDED.codigo,
    descuento_porcentaje = EXCLUDED.descuento_porcentaje,
    vigente_hasta        = EXCLUDED.vigente_hasta;

INSERT INTO dw.dim_medico (id_medico, id_medico_origen, nombre_completo, matricula)
SELECT
    m.id                                AS id_medico,
    m.id                                AS id_medico_origen,
    TRIM(u.nombre || ' ' || u.apellido) AS nombre_completo,
    m.matricula
FROM public.medicos m
JOIN public.usuarios u ON u.id = m.usuario_id
ON CONFLICT (id_medico) DO UPDATE
SET id_medico_origen = EXCLUDED.id_medico_origen,
    nombre_completo  = EXCLUDED.nombre_completo,
    matricula        = EXCLUDED.matricula;

INSERT INTO dw.dim_obra_social (id_obra_social, id_obra_social_origen, nombre, porcentaje_cobertura)
SELECT
    os.id                   AS id_obra_social,
    os.id                   AS id_obra_social_origen,
    os.nombre,
    os.porcentaje_cobertura
FROM public.obras_sociales os
ON CONFLICT (id_obra_social) DO UPDATE
SET id_obra_social_origen = EXCLUDED.id_obra_social_origen,
    nombre                = EXCLUDED.nombre,
    porcentaje_cobertura  = EXCLUDED.porcentaje_cobertura;

INSERT INTO dw.dim_paciente (id_paciente, id_paciente_origen)
SELECT
    p.id AS id_paciente,
    p.id AS id_paciente_origen
FROM public.pacientes p
ON CONFLICT (id_paciente) DO UPDATE
SET id_paciente_origen = EXCLUDED.id_paciente_origen;

INSERT INTO dw.dim_patologia (id_patologia, id_patologia_origen, nombre)
SELECT
    pt.id AS id_patologia,
    pt.id AS id_patologia_origen,
    pt.nombre
FROM public.patologias pt
ON CONFLICT (id_patologia) DO UPDATE
SET id_patologia_origen = EXCLUDED.id_patologia_origen,
    nombre              = EXCLUDED.nombre;

-- ============================================================================
-- 4. CARGA DE TABLAS DE HECHOS (6 tablas, upsert + depuración de bajas)
-- ============================================================================

-- 4.1 dw.fact_estudio
INSERT INTO dw.fact_estudio (
    id_estudio_origen,
    id_fecha_creacion,
    id_medico,
    id_patologia,
    id_estado_estudio,
    id_paciente,
    id_obra_social,
    edad_paciente,
    rango_edad,
    es_pompe_urgente,
    quiere_hallazgos_secundarios
)
SELECT
    e.id                                                                 AS id_estudio_origen,
    TO_CHAR(e.created_at::DATE, 'YYYYMMDD')::INTEGER                     AS id_fecha_creacion,
    e.medico_id                                                          AS id_medico,
    e.patologia_sospechada_id                                            AS id_patologia,
    CASE e.estado::TEXT
        WHEN 'CREADO'                     THEN 1
        WHEN 'PENDIENTE_AUTORIZACION'     THEN 2
        WHEN 'AUTORIZADO'                 THEN 3
        WHEN 'RECHAZADO'                  THEN 4
        WHEN 'TURNO_SACADO'               THEN 5
        WHEN 'LISTA_PARA_RETIRAR'         THEN 6
        WHEN 'EN_CAMINO_LAB_CENTRAL'      THEN 7
        WHEN 'EN_LAB_CENTRAL'             THEN 8
        WHEN 'EN_ESPERA_RETIRO'           THEN 9
        WHEN 'EN_VIAJE_COREA'             THEN 10
        WHEN 'EN_ANALISIS_BIOINFORMATICA' THEN 11
        WHEN 'EN_ANALISIS_BIOINFORMATICO' THEN 12
        WHEN 'RESULTADO_CARGADO'          THEN 13
        WHEN 'REMUESTREO_REQUERIDO'       THEN 14
    END                                                                  AS id_estado_estudio,
    e.paciente_id                                                        AS id_paciente,
    COALESCE(e.obra_social_id, 0)                                        AS id_obra_social,
    GREATEST(0, EXTRACT(YEAR FROM AGE(e.created_at::DATE, p.fecha_nacimiento))::INTEGER)
                                                                         AS edad_paciente,
    CASE
        WHEN AGE(e.created_at::DATE, p.fecha_nacimiento) < INTERVAL '4 months' THEN '< 4 meses'
        WHEN EXTRACT(YEAR FROM AGE(e.created_at::DATE, p.fecha_nacimiento)) < 18 THEN '0-17'
        WHEN EXTRACT(YEAR FROM AGE(e.created_at::DATE, p.fecha_nacimiento)) <= 35 THEN '18-35'
        WHEN EXTRACT(YEAR FROM AGE(e.created_at::DATE, p.fecha_nacimiento)) <= 55 THEN '36-55'
        WHEN EXTRACT(YEAR FROM AGE(e.created_at::DATE, p.fecha_nacimiento)) <= 70 THEN '56-70'
        ELSE '71+'
    END                                                                  AS rango_edad,
    e.es_pompe_urgente,
    e.quiere_hallazgos_secundarios
FROM public.estudios e
JOIN public.pacientes p ON p.id = e.paciente_id
ON CONFLICT (id_estudio_origen) DO UPDATE
SET id_fecha_creacion            = EXCLUDED.id_fecha_creacion,
    id_medico                    = EXCLUDED.id_medico,
    id_patologia                 = EXCLUDED.id_patologia,
    id_estado_estudio            = EXCLUDED.id_estado_estudio,
    id_paciente                  = EXCLUDED.id_paciente,
    id_obra_social               = EXCLUDED.id_obra_social,
    edad_paciente                = EXCLUDED.edad_paciente,
    rango_edad                   = EXCLUDED.rango_edad,
    es_pompe_urgente             = EXCLUDED.es_pompe_urgente,
    quiere_hallazgos_secundarios = EXCLUDED.quiere_hallazgos_secundarios;

DELETE FROM dw.fact_estudio f
WHERE NOT EXISTS (SELECT 1 FROM public.estudios e WHERE e.id = f.id_estudio_origen);

-- 4.2 dw.fact_turno
-- IMPORTANTE: asistio IS TRUE / IS FALSE se evalúa ANTES que activo IS FALSE,
-- porque en TTPS-E una ausencia libera el slot dejando activo=FALSE y asistio=FALSE.
INSERT INTO dw.fact_turno (
    id_turno_origen,
    id_estudio_origen,
    id_fecha_turno,
    id_centro,
    id_paciente,
    id_estado_turno
)
SELECT
    t.id                                            AS id_turno_origen,
    t.estudio_id                                    AS id_estudio_origen,
    TO_CHAR(t.inicio::DATE, 'YYYYMMDD')::INTEGER    AS id_fecha_turno,
    t.centro_id                                     AS id_centro,
    t.paciente_id                                   AS id_paciente,
    CASE
        WHEN t.asistio IS TRUE  THEN 2 -- Asistió
        WHEN t.asistio IS FALSE THEN 3 -- Ausente
        WHEN t.activo IS FALSE  THEN 4 -- Cancelado
        ELSE 1                         -- Programado
    END                                             AS id_estado_turno
FROM public.turnos t
ON CONFLICT (id_turno_origen) DO UPDATE
SET id_estudio_origen = EXCLUDED.id_estudio_origen,
    id_fecha_turno    = EXCLUDED.id_fecha_turno,
    id_centro         = EXCLUDED.id_centro,
    id_paciente       = EXCLUDED.id_paciente,
    id_estado_turno   = EXCLUDED.id_estado_turno;

DELETE FROM dw.fact_turno f
WHERE NOT EXISTS (SELECT 1 FROM public.turnos t WHERE t.id = f.id_turno_origen);

-- 4.3 dw.fact_muestra
WITH muestras_numeradas AS (
    SELECT
        m.*,
        t.centro_id,
        ROW_NUMBER() OVER (
            PARTITION BY m.estudio_id
            ORDER BY COALESCE(m.tomada_en, m.created_at), m.id
        )::INTEGER AS nro_muestra_estudio
    FROM public.muestras m
    LEFT JOIN public.turnos t ON t.id = m.turno_id
)
INSERT INTO dw.fact_muestra (
    id_muestra_origen,
    id_estudio_origen,
    id_turno_origen,
    nro_muestra_estudio,
    id_fecha_toma,
    id_fecha_llegada,
    id_centro,
    id_estado_muestra,
    id_motivo_descarte,
    horas_traslado
)
SELECT
    m.id                                                                   AS id_muestra_origen,
    m.estudio_id                                                           AS id_estudio_origen,
    m.turno_id                                                             AS id_turno_origen,
    m.nro_muestra_estudio                                                  AS nro_muestra_estudio,
    CASE
        WHEN m.tomada_en IS NOT NULL
        THEN TO_CHAR(m.tomada_en::DATE, 'YYYYMMDD')::INTEGER
    END                                                                    AS id_fecha_toma,
    CASE
        WHEN m.llegada_lab_central IS NOT NULL
        THEN TO_CHAR(m.llegada_lab_central::DATE, 'YYYYMMDD')::INTEGER
    END                                                                    AS id_fecha_llegada,
    m.centro_id                                                            AS id_centro,
    CASE
        WHEN m.motivo_descarte IS NOT NULL     THEN 4 -- Descartada
        WHEN m.llegada_lab_central IS NOT NULL THEN 3 -- Recibida
        WHEN m.tomada_en IS NOT NULL           THEN 2 -- En traslado
        ELSE 1                                        -- Pendiente
    END                                                                    AS id_estado_muestra,
    CASE COALESCE(m.motivo_descarte::TEXT, '')
        WHEN 'ADN_INSUFICIENTE' THEN 2 -- ADN insuficiente
        WHEN 'DESNATURALIZADA'  THEN 3 -- Desnaturalizada
        WHEN 'BAJA_CALIDAD'     THEN 4 -- Baja calidad
        ELSE 1                         -- Sin descarte
    END                                                                    AS id_motivo_descarte,
    CASE
        WHEN m.tomada_en IS NOT NULL
         AND m.llegada_lab_central IS NOT NULL
         AND m.llegada_lab_central >= m.tomada_en
        THEN ROUND((EXTRACT(EPOCH FROM (m.llegada_lab_central - m.tomada_en)) / 3600.0)::NUMERIC, 2)::DOUBLE PRECISION
    END                                                                    AS horas_traslado
FROM muestras_numeradas m
ON CONFLICT (id_muestra_origen) DO UPDATE
SET id_estudio_origen   = EXCLUDED.id_estudio_origen,
    id_turno_origen     = EXCLUDED.id_turno_origen,
    nro_muestra_estudio = EXCLUDED.nro_muestra_estudio,
    id_fecha_toma       = EXCLUDED.id_fecha_toma,
    id_fecha_llegada    = EXCLUDED.id_fecha_llegada,
    id_centro           = EXCLUDED.id_centro,
    id_estado_muestra   = EXCLUDED.id_estado_muestra,
    id_motivo_descarte  = EXCLUDED.id_motivo_descarte,
    horas_traslado      = EXCLUDED.horas_traslado;

DELETE FROM dw.fact_muestra f
WHERE NOT EXISTS (SELECT 1 FROM public.muestras m WHERE m.id = f.id_muestra_origen);

-- 4.4 dw.fact_analisis
INSERT INTO dw.fact_analisis (
    id_analisis_origen,
    id_estudio_origen,
    id_fecha_analisis,
    id_tipo_analisis,
    id_bioinformatico,
    id_medico,
    id_resultado,
    id_patologia
)
SELECT
    a.id                                                                AS id_analisis_origen,
    a.estudio_id                                                        AS id_estudio_origen,
    TO_CHAR(COALESCE(r.generado_en, a.created_at)::DATE, 'YYYYMMDD')::INTEGER
                                                                        AS id_fecha_analisis,
    CASE a.tipo::TEXT
        WHEN 'INICIAL'    THEN 1 -- Inicial
        WHEN 'REANALISIS' THEN 2 -- Reanálisis
    END                                                                 AS id_tipo_analisis,
    a.bioinformatico_id                                                 AS id_bioinformatico,
    COALESCE(a.solicitado_por_id, e.medico_id)                          AS id_medico,
    CASE COALESCE(r.diagnostico::TEXT, '')
        WHEN 'POSITIVO' THEN 1 -- Positivo
        WHEN 'NEGATIVO' THEN 2 -- Negativo
        WHEN 'VUS'      THEN 3 -- VUS
        ELSE 4                 -- Sin resultado
    END                                                                 AS id_resultado,
    e.patologia_sospechada_id                                           AS id_patologia
FROM public.analisis a
JOIN public.estudios e ON e.id = a.estudio_id
LEFT JOIN public.resultados r ON r.analisis_id = a.id
ON CONFLICT (id_analisis_origen) DO UPDATE
SET id_estudio_origen = EXCLUDED.id_estudio_origen,
    id_fecha_analisis = EXCLUDED.id_fecha_analisis,
    id_tipo_analisis  = EXCLUDED.id_tipo_analisis,
    id_bioinformatico = EXCLUDED.id_bioinformatico,
    id_medico         = EXCLUDED.id_medico,
    id_resultado      = EXCLUDED.id_resultado,
    id_patologia      = EXCLUDED.id_patologia;

DELETE FROM dw.fact_analisis f
WHERE NOT EXISTS (SELECT 1 FROM public.analisis a WHERE a.id = f.id_analisis_origen);

-- 4.5 dw.fact_cupon
INSERT INTO dw.fact_cupon (
    id_cupon_origen,
    id_cupon,
    id_fecha_emision,
    id_fecha_uso,
    usado
)
SELECT
    c.id                                                  AS id_cupon_origen,
    c.id                                                  AS id_cupon,
    TO_CHAR(c.created_at::DATE, 'YYYYMMDD')::INTEGER      AS id_fecha_emision,
    CASE
        WHEN c.usado_en IS NOT NULL
        THEN TO_CHAR(c.usado_en::DATE, 'YYYYMMDD')::INTEGER
    END                                                   AS id_fecha_uso,
    c.usado
FROM public.cupones c
ON CONFLICT (id_cupon_origen) DO UPDATE
SET id_cupon         = EXCLUDED.id_cupon,
    id_fecha_emision = EXCLUDED.id_fecha_emision,
    id_fecha_uso     = EXCLUDED.id_fecha_uso,
    usado            = EXCLUDED.usado;

DELETE FROM dw.fact_cupon f
WHERE NOT EXISTS (SELECT 1 FROM public.cupones c WHERE c.id = f.id_cupon_origen);

-- 4.6 dw.fact_gestion_economica
-- IMPORTANTE: estado_pago se conserva en MAYÚSCULAS ('PAGADO', 'PARCIAL', etc.)
-- para coincidir 1:1 con la medida DAX 'Monto de Pagos Pagados' del SemanticModel.
INSERT INTO dw.fact_gestion_economica (
    id_pago_origen,
    id_presupuesto_origen,
    id_fecha_pago,
    id_obra_social,
    id_cupon,
    tipo_pago,
    medio_pago,
    estado_pago,
    cantidad_cuotas,
    monto_usd,
    descuento_cupon_usd,
    cobertura_obra_social_usd,
    anulado
)
SELECT
    pg.id                                                AS id_pago_origen,
    pg.presupuesto_id                                    AS id_presupuesto_origen,
    TO_CHAR(pg.fecha::DATE, 'YYYYMMDD')::INTEGER         AS id_fecha_pago,
    COALESCE(e.obra_social_id, 0)                        AS id_obra_social,
    pg.cupon_id                                          AS id_cupon,
    pg.tipo::TEXT                                        AS tipo_pago,
    pg.medio_pago::TEXT                                  AS medio_pago,
    pg.estado::TEXT                                      AS estado_pago,
    pg.cantidad_cuotas                                   AS cantidad_cuotas,
    pg.monto_usd                                         AS monto_usd,
    pg.descuento_cupon_usd                               AS descuento_cupon_usd,
    pg.cobertura_obra_social_usd                         AS cobertura_obra_social_usd,
    pg.anulado                                           AS anulado
FROM public.pagos pg
JOIN public.presupuestos pr ON pr.id = pg.presupuesto_id
JOIN public.estudios e      ON e.id  = pr.estudio_id
ON CONFLICT (id_pago_origen) DO UPDATE
SET id_presupuesto_origen     = EXCLUDED.id_presupuesto_origen,
    id_fecha_pago             = EXCLUDED.id_fecha_pago,
    id_obra_social            = EXCLUDED.id_obra_social,
    id_cupon                  = EXCLUDED.id_cupon,
    tipo_pago                 = EXCLUDED.tipo_pago,
    medio_pago                = EXCLUDED.medio_pago,
    estado_pago               = EXCLUDED.estado_pago,
    cantidad_cuotas           = EXCLUDED.cantidad_cuotas,
    monto_usd                 = EXCLUDED.monto_usd,
    descuento_cupon_usd       = EXCLUDED.descuento_cupon_usd,
    cobertura_obra_social_usd = EXCLUDED.cobertura_obra_social_usd,
    anulado                   = EXCLUDED.anulado;

DELETE FROM dw.fact_gestion_economica f
WHERE NOT EXISTS (SELECT 1 FROM public.pagos pg WHERE pg.id = f.id_pago_origen);
