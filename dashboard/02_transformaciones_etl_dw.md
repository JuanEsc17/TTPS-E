# Documentación de Transformaciones de Datos — ETL del Data Warehouse (`dw`)

Este documento detalla cada transformación de datos realizada por el proceso ETL desde la base operacional (`public`) hacia el esquema analítico del Data Warehouse (`dw`) para Power BI, organizada **tabla por tabla** con su código fuente exacto y una breve explicación.

- **Script ETL:** [etl_dw.py](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py)
- **DDL destino:** [01_ddl_dw.sql](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/dashboard/01_ddl_dw.sql)
- **Alcance del modelo:** 18 tablas (12 dimensiones + 6 tablas de hechos). No incluye `dim_paciente` ni `dim_bioinformatico` por anonimización y alcance analítico.

---

## Mapa resumen por tabla

| Tabla destino (`dw`) | Tipo | Origen (`public`) | Transformación principal |
| :--- | :--- | :--- | :--- |
| `dim_fecha` | Dimensión | Rango sobre 10 columnas de fecha | Calendario diario dinámico (`YYYYMMDD`, día, mes, trimestre, año) |
| `dim_centro_extraccion` | Dimensión | `centros_extraccion` | Proyección y renombre 1:1 (`id` → `id_centro`, `id_centro_origen`) |
| `dim_cupon` | Dimensión | `cupones` | Proyección y renombre 1:1 (`id` → `id_cupon`) |
| `dim_medico` | Dimensión | `medicos` + `usuarios` | `JOIN` y concatenación `nombre + ' ' + apellido` con `TRIM` |
| `dim_obra_social` | Dimensión | Catálogo + `obras_sociales` | Fila sentinela `0` (`Particular`) + carga 1:1 desde origen |
| `dim_patologia` | Dimensión | `patologias` | Proyección y renombre 1:1 (`id` → `id_patologia`, `id_patologia_origen`) |
| `dim_estado_estudio` | Dimensión | Catálogo estático | 14 estados oficiales LEL agrupados en 6 etapas analíticas |
| `dim_estado_turno` | Dimensión | Catálogo estático | 4 estados fijos del turno (`1..4`) |
| `dim_estado_muestra` | Dimensión | Catálogo estático | 4 estados logísticos derivados (`1..4`) |
| `dim_motivo_descarte` | Dimensión | Catálogo estático | 4 motivos (`1 = Sin descarte` reemplaza `NULL`) |
| `dim_resultado` | Dimensión | Catálogo estático | 4 diagnósticos (`4 = Sin resultado` reemplaza `NULL`) |
| `dim_tipo_analisis` | Dimensión | Catálogo estático | 2 tipos (`1 = Inicial`, `2 = Reanálisis`) |
| `fact_estudio` | Hecho | `estudios` + `pacientes` | Edad y rango etario (`< 4 meses`), mapeo de estado, sentinela `0` en obra social |
| `fact_turno` | Hecho | `turnos` | Prioriza `asistio` sobre `activo` para distinguir *Ausente* de *Cancelado* |
| `fact_muestra` | Hecho | `muestras` + `turnos` | `ROW_NUMBER` cronológico, estado logístico derivado, `horas_traslado` y motivo |
| `fact_analisis` | Hecho | `analisis` + `estudios` + `resultados` | Fecha efectiva, médico responsable, mapeo de tipo y diagnóstico |
| `fact_cupon` | Hecho | `cupones` | Conversión de fechas de emisión y uso a clave `YYYYMMDD` |
| `fact_gestion_economica` | Hecho | `pagos` + `presupuestos` + `estudios` | Sentinela `0` en obra social, cast de enums a `TEXT` en MAYÚSCULAS |

---

## 1. Función auxiliar compartida

### `fecha_a_id` — Clave sustituta entera de fecha (`YYYYMMDD`)

**Fuente:** [etl_dw.py#L79-L83](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L79-L83)

```python
def fecha_a_id(valor: date | datetime | None) -> int | None:
    if valor is None:
        return None
    f = valor.date() if isinstance(valor, datetime) else valor
    return f.year * 10000 + f.month * 100 + f.day
```

**Mini explicación:** Convierte cualquier `date` o `datetime` en un entero con formato `YYYYMMDD` (por ejemplo, `2026-04-15` → `20260415`) para enlazar de forma rápida con `dw.dim_fecha(id_fecha)`. Si el dato de origen es nulo (por ejemplo, `usado_en` o `llegada_lab_central`), devuelve `None`.

---

## 2. Dimensiones (12 tablas)

### 2.1 Dimensiones dinámicas y operacionales (6 tablas)

#### `dw.dim_fecha`

**Origen:** 10 columnas temporales de `public.estudios`, `turnos`, `muestras`, `analisis`, `resultados`, `pagos` y `cupones`  
**Fuente:** [etl_dw.py#L65-L69](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L65-L69), [etl_dw.py#L147-L157](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L147-L157) y [etl_dw.py#L218-L232](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L218-L232)

```python
NOMBRES_DIA = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
NOMBRES_MES = (
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
)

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
```

**Mini explicación:** Calcula dinámicamente el rango mínimo y máximo de fechas en toda la base operacional (garantizando como piso `2024-01-01` y techo `2028-12-31` o `máximo + 1 año`), y luego expande día por día generando atributos en español (`nombre_dia`, `nombre_mes`, `trimestre`, `anio`) y su clave entera `id_fecha`.

---

#### `dw.dim_centro_extraccion`

**Origen:** `public.centros_extraccion`  
**Fuente:** [etl_dw.py#L238-L239](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L238-L239)

```python
("dim_centro_extraccion", "id_centro",
 "SELECT id AS id_centro, id AS id_centro_origen, nombre, direccion, provincia FROM public.centros_extraccion"),
```

**Mini explicación:** Proyección y renombre directo sin alterar valores. Duplica `id` en `id_centro` (PK en el DW) e `id_centro_origen` (clave natural única para trazabilidad con el sistema transaccional).

---

#### `dw.dim_cupon`

**Origen:** `public.cupones`  
**Fuente:** [etl_dw.py#L240-L241](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L240-L241)

```python
("dim_cupon", "id_cupon",
 "SELECT id AS id_cupon, codigo, descuento_porcentaje, vigente_hasta FROM public.cupones"),
```

**Mini explicación:** Copia los atributos descriptivos del cupón (`codigo`, `descuento_porcentaje`, `vigente_hasta`) renombrando `id` a `id_cupon`. El DDL valida que `descuento_porcentaje` esté entre `0` y `100`.

---

#### `dw.dim_medico`

**Origen:** `public.medicos` + `public.usuarios`  
**Fuente:** [etl_dw.py#L242-L244](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L242-L244)

```python
("dim_medico", "id_medico",
 ("SELECT m.id AS id_medico, m.id AS id_medico_origen, TRIM(u.nombre || ' ' || u.apellido) AS nombre_completo, m.matricula "
  "FROM public.medicos m JOIN public.usuarios u ON u.id = m.usuario_id")),
```

**Mini explicación:** Realiza un `JOIN` entre `medicos` y `usuarios` para desnormalizar el nombre y apellido en una sola columna `nombre_completo` (limpiando espacios sobrantes con `TRIM`), conserva la `matricula` y mapea `m.id` a `id_medico` e `id_medico_origen`.

---

#### `dw.dim_obra_social`

**Origen:** Fila sentinela estática + `public.obras_sociales`  
**Fuente:** [etl_dw.py#L213-L214](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L213-L214) y [etl_dw.py#L245-L246](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L245-L246)

```python
# Paso 1 (cargar_dims_estaticas): fila sentinela 0
_upsert(conn_dest, "dim_obra_social", "id_obra_social",
        [{"id_obra_social": 0, "id_obra_social_origen": None, "nombre": "Particular (sin obra social)", "porcentaje_cobertura": 0}])

# Paso 2 (cargar_dims_oltp): registros reales desde OLTP
("dim_obra_social", "id_obra_social",
 "SELECT id AS id_obra_social, id AS id_obra_social_origen, nombre, porcentaje_cobertura FROM public.obras_sociales"),
```

**Mini explicación:** Combina dos fuentes: primero inserta la fila sentinela `id_obra_social = 0` (`id_obra_social_origen = NULL`, nombre `"Particular (sin obra social)"`, cobertura `0`) para evitar nulos en las claves foráneas de los hechos; luego sincroniza las obras sociales reales desde `public.obras_sociales`.

---

#### `dw.dim_patologia`

**Origen:** `public.patologias`  
**Fuente:** [etl_dw.py#L247](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L247)

```python
("dim_patologia", "id_patologia", "SELECT id AS id_patologia, id AS id_patologia_origen, nombre FROM public.patologias"),
```

**Mini explicación:** Proyección y renombre directo desde `public.patologias`, duplicando `id` como `id_patologia` e `id_patologia_origen` junto con el `nombre`.

---

### 2.2 Dimensiones de catálogo estático (6 tablas)

Estas dimensiones se cargan en `cargar_dims_estaticas()` ([etl_dw.py#L200-L214](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L200-L214)) y contienen los textos conformados en español que consume Power BI.

#### `dw.dim_estado_estudio`

**Fuente:** [etl_dw.py#L45-L54](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L45-L54) y [etl_dw.py#L201-L202](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L201-L202)

```python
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

_upsert(conn_dest, "dim_estado_estudio", "id_estado_estudio",
        [{"id_estado_estudio": i, "estado": e, "grupo_estado": g} for i, e, g in CATALOGO_ESTADO_ESTUDIO])
```

**Mini explicación:** Define los 14 estados oficiales del glosario LEL en formato legible y agrega la jerarquía `grupo_estado` que los agrupa en 6 etapas analíticas (*Administrativo, Extracción, Logística, Bioinformática, Finalizado y Remuestreo*).

---

#### `dw.dim_estado_turno`

**Fuente:** [etl_dw.py#L203-L204](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L203-L204)

```python
_upsert(conn_dest, "dim_estado_turno", "id_estado_turno",
        [{"id_estado_turno": i, "estado": e} for i, e in enumerate(("Programado", "Asistió", "Ausente", "Cancelado"), 1)])
```

**Mini explicación:** Carga el dominio fijo de 4 estados posibles de un turno (`1 = Programado`, `2 = Asistió`, `3 = Ausente`, `4 = Cancelado`), que luego se derivan en `fact_turno` a partir de `activo` y `asistio`.

---

#### `dw.dim_estado_muestra`

**Fuente:** [etl_dw.py#L205-L206](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L205-L206)

```python
_upsert(conn_dest, "dim_estado_muestra", "id_estado_muestra",
        [{"id_estado_muestra": i, "estado": e} for i, e in enumerate(("Pendiente", "En traslado", "Recibida", "Descartada"), 1)])
```

**Mini explicación:** Materializa los 4 estados logísticos de una muestra (`1 = Pendiente`, `2 = En traslado`, `3 = Recibida`, `4 = Descartada`), que no existen como columna explícita en el OLTP sino que se calculan al transformar `fact_muestra`.

---

#### `dw.dim_motivo_descarte`

**Fuente:** [etl_dw.py#L207-L208](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L207-L208)

```python
_upsert(conn_dest, "dim_motivo_descarte", "id_motivo_descarte",
        [{"id_motivo_descarte": i, "motivo": m} for i, m in enumerate(("Sin descarte", "ADN insuficiente", "Desnaturalizada", "Baja calidad"), 1)])
```

**Mini explicación:** Carga los 3 motivos reales de rechazo de calidad más la categoría `1 = "Sin descarte"` para representar explícitamente las muestras no descartadas en lugar de dejar valores `NULL`.

---

#### `dw.dim_resultado`

**Fuente:** [etl_dw.py#L209-L210](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L209-L210)

```python
_upsert(conn_dest, "dim_resultado", "id_resultado",
        [{"id_resultado": i, "diagnostico": d} for i, d in enumerate(("Positivo", "Negativo", "VUS", "Sin resultado"), 1)])
```

**Mini explicación:** Carga las 3 conclusiones diagnósticas posibles más `4 = "Sin resultado"`, permitiendo contabilizar en Power BI los análisis todavía pendientes de informe sin perder integridad referencial.

---

#### `dw.dim_tipo_analisis`

**Fuente:** [etl_dw.py#L211-L212](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L211-L212)

```python
_upsert(conn_dest, "dim_tipo_analisis", "id_tipo_analisis",
        [{"id_tipo_analisis": 1, "tipo": "Inicial"}, {"id_tipo_analisis": 2, "tipo": "Reanálisis"}])
```

**Mini explicación:** Catálogo fijo que clasifica cada análisis bioinformático como `1 = Inicial` o `2 = Reanálisis`.

---

## 3. Tablas de hechos (6 tablas)

### `dw.fact_estudio`

**Grano:** 1 estudio clínico (`id_estudio_origen`)  
**Origen:** `public.estudios` + `public.pacientes`  
**Fuente:** [etl_dw.py#L56-L62](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L56-L62), [etl_dw.py#L86-L90](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L86-L90), [etl_dw.py#L127-L138](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L127-L138) y [etl_dw.py#L259-L275](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L259-L275)

```python
MAPA_ESTADO_ESTUDIO_ID = {
    "CREADO": 1, "PENDIENTE_AUTORIZACION": 2, "AUTORIZADO": 3, "RECHAZADO": 4,
    "TURNO_SACADO": 5, "LISTA_PARA_RETIRAR": 6, "EN_CAMINO_LAB_CENTRAL": 7,
    "EN_LAB_CENTRAL": 8, "EN_ESPERA_RETIRO": 9, "EN_VIAJE_COREA": 10,
    "EN_ANALISIS_BIOINFORMATICA": 11, "EN_ANALISIS_BIOINFORMATICO": 12,
    "RESULTADO_CARGADO": 13, "REMUESTREO_REQUERIDO": 14,
}

def clasificar_estado_estudio(estado_oltp: str) -> int:
    clave = estado_oltp.strip().upper()
    if clave not in MAPA_ESTADO_ESTUDIO_ID:
        raise ValueError(f"Estado de estudio no reconocido en OLTP: {estado_oltp!r}")
    return MAPA_ESTADO_ESTUDIO_ID[clave]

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

def cargar_fact_estudio(conn_orig: Connection, conn_dest: Connection) -> None:
    estudios = conn_orig.execute(text("""
        SELECT e.id, e.created_at, e.medico_id, e.patologia_sospechada_id, e.estado::TEXT AS estado,
               e.obra_social_id, e.es_pompe_urgente, e.quiere_hallazgos_secundarios, p.fecha_nacimiento
        FROM public.estudios e JOIN public.pacientes p ON p.id = e.paciente_id
    """)).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_estudio", "id_estudio_origen", [
        {
            "id_estudio_origen": r["id"], "id_fecha_creacion": fecha_a_id(r["created_at"]),
            "id_medico": r["medico_id"], "id_patologia": r["patologia_sospechada_id"],
            "id_estado_estudio": clasificar_estado_estudio(r["estado"]),
            "id_obra_social": r["obra_social_id"] if r["obra_social_id"] is not None else 0,
            "edad_paciente": calcular_edad_y_rango(r["fecha_nacimiento"], r["created_at"].date())[0],
            "rango_edad": calcular_edad_y_rango(r["fecha_nacimiento"], r["created_at"].date())[1],
            "es_pompe_urgente": r["es_pompe_urgente"], "quiere_hallazgos_secundarios": r["quiere_hallazgos_secundarios"],
        } for r in estudios
    ])
```

**Mini explicación:**
- **Anonimización y edad al momento del estudio:** hace `JOIN` con `pacientes` solo para leer `fecha_nacimiento`, calcula la edad cumplida y la clasifica en rangos (`< 4 meses`, `0-17`, `18-35`, `36-55`, `56-70`, `71+`), sin guardar datos identificatorios del paciente. El corte `< 4 meses` permite analizar casos de **Pompe urgente**.
- **Estado del estudio:** normaliza el enum con `.strip().upper()` y lo traduce a `id_estado_estudio` (`1..14`); si aparece un valor inesperado, falla explícitamente con `ValueError`.
- **Obra social nula:** reemplaza `NULL` por la clave sentinela `0` (`Particular (sin obra social)`).
- **Fecha:** transforma `created_at` a `id_fecha_creacion` (`YYYYMMDD`).

---

### `dw.fact_turno`

**Grano:** 1 turno de extracción (`id_turno_origen`)  
**Origen:** `public.turnos`  
**Fuente:** [etl_dw.py#L93-L99](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L93-L99) y [etl_dw.py#L279-L289](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L279-L289)

```python
def clasificar_estado_turno(activo: bool, asistio: bool | None) -> int:
    """Prioriza `asistio` sobre `activo` porque una ausencia libera el slot (activo=False)."""
    if asistio is True:
        return 2  # Asistió
    if asistio is False:
        return 3  # Ausente
    return 4 if not activo else 1  # Cancelado / Programado

def cargar_fact_turno(conn_orig: Connection, conn_dest: Connection) -> None:
    turnos = conn_orig.execute(text(
        "SELECT id, estudio_id, inicio, centro_id, activo, asistio FROM public.turnos"
    )).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_turno", "id_turno_origen", [
        {
            "id_turno_origen": r["id"], "id_estudio_origen": r["estudio_id"], "id_fecha_turno": fecha_a_id(r["inicio"]),
            "id_centro": r["centro_id"],
            "id_estado_turno": clasificar_estado_turno(r["activo"], r["asistio"]),
        } for r in turnos
    ])
```

**Mini explicación:**
- **Regla de precedencia en el estado:** en el OLTP, cuando un paciente falta, el turno libera el horario y queda con `activo = False`. Por eso se evalúa `asistio` primero: `True` → *Asistió* (`2`), `False` → *Ausente* (`3`); recién si `asistio` es `None` se mira `activo` para distinguir *Cancelado* (`4`) de *Programado* (`1`).
- **Fecha:** transforma `inicio` a `id_fecha_turno` (`YYYYMMDD`).

---

### `dw.fact_muestra`

**Grano:** 1 muestra o remuestreo (`id_muestra_origen`)  
**Origen:** `public.muestras` + `LEFT JOIN public.turnos`  
**Fuente:** [etl_dw.py#L63](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L63), [etl_dw.py#L102-L113](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L102-L113), [etl_dw.py#L141-L144](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L141-L144) y [etl_dw.py#L293-L308](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L293-L308)

```python
MAPA_MOTIVO = {"ADN_INSUFICIENTE": 2, "DESNATURALIZADA": 3, "BAJA_CALIDAD": 4}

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

def calcular_horas_traslado(tomada_en: datetime | None, llegada: datetime | None) -> float | None:
    if tomada_en is None or llegada is None or llegada < tomada_en:
        return None
    return round((llegada - tomada_en).total_seconds() / 3600.0, 2)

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
```

**Mini explicación:**
- **Numeración de remuestreos (SQL):** usa `ROW_NUMBER() OVER (PARTITION BY m.estudio_id ORDER BY COALESCE(m.tomada_en, m.created_at), m.id)` para numerar cronológicamente cada toma de un mismo estudio (`nro >= 2` identifica un remuestreo).
- **Estado logístico derivado:** prioriza `motivo_descarte` (*Descartada*, `4`), luego `llegada_lab_central` (*Recibida*, `3`), luego `tomada_en` (*En traslado*, `2`), y por defecto *Pendiente* (`1`).
- **Motivo de descarte:** traduce el enum a `2..4` y convierte `NULL` (o cualquier valor no mapeado) en `1` (*Sin descarte*).
- **Horas de traslado:** calcula la diferencia `(llegada - tomada_en)` en horas con 2 decimales; devuelve `None` si falta alguna marca temporal o si la llegada fuera anterior a la toma (respetando el `CHECK >= 0` del DDL).
- **Centro de extracción:** se obtiene vía `LEFT JOIN` con `turnos`, permitiendo muestras sin turno asociado (`id_centro = NULL`).

---

### `dw.fact_analisis`

**Grano:** 1 análisis bioinformático (`id_analisis_origen`)  
**Origen:** `public.analisis` + `public.estudios` + `LEFT JOIN public.resultados`  
**Fuente:** [etl_dw.py#L64](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L64), [etl_dw.py#L116-L124](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L116-L124) y [etl_dw.py#L312-L326](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L312-L326)

```python
MAPA_RESULTADO = {"POSITIVO": 1, "NEGATIVO": 2, "VUS": 3}

def clasificar_resultado(diagnostico: str | None) -> int:
    return MAPA_RESULTADO.get((diagnostico or "").strip().upper(), 4)

def clasificar_tipo_analisis(tipo: str) -> int:
    clave = tipo.strip().upper()
    if clave in {"INICIAL", "REANALISIS"}:
        return 1 if clave == "INICIAL" else 2
    raise ValueError(f"Tipo de analisis no reconocido en OLTP: {tipo!r}")

def cargar_fact_analisis(conn_orig: Connection, conn_dest: Connection) -> None:
    analisis = conn_orig.execute(text("""
        SELECT a.id, a.estudio_id, a.created_at, a.tipo::TEXT AS tipo, a.solicitado_por_id,
               e.medico_id AS est_medico_id, e.patologia_sospechada_id, r.diagnostico::TEXT AS diag, r.generado_en
        FROM public.analisis a JOIN public.estudios e ON e.id = a.estudio_id LEFT JOIN public.resultados r ON r.analisis_id = a.id
    """)).mappings().all()
    _sincronizar_hecho(conn_dest, "fact_analisis", "id_analisis_origen", [
        {
            "id_analisis_origen": r["id"], "id_estudio_origen": r["estudio_id"],
            "id_fecha_analisis": fecha_a_id(r["generado_en"] or r["created_at"]),
            "id_tipo_analisis": clasificar_tipo_analisis(r["tipo"]),
            "id_medico": r["solicitado_por_id"] or r["est_medico_id"],
            "id_resultado": clasificar_resultado(r["diag"]), "id_patologia": r["patologia_sospechada_id"],
        } for r in analisis
    ])
```

**Mini explicación:**
- **Fecha efectiva:** usa `generado_en` (fecha del resultado) si existe; si el análisis aún no tiene informe, cae en `a.created_at`.
- **Médico responsable:** usa `solicitado_por_id` (útil en reanálisis pedidos por otro profesional) o, si es nulo, toma `e.medico_id` (médico tratante del estudio).
- **Tipo de análisis:** valida y mapea estrictamente `"INICIAL"` → `1` y `"REANALISIS"` → `2`.
- **Resultado:** mapea `"POSITIVO"`/`"NEGATIVO"`/`"VUS"` a `1..3` y asigna `4` (*Sin resultado*) cuando el `LEFT JOIN` con `resultados` devuelve `NULL`.
- **Privacidad/alcance:** no incluye referencia al bioinformático que realizó el análisis.

---

### `dw.fact_cupon`

**Grano:** 1 cupón emitido (`id_cupon_origen`)  
**Origen:** `public.cupones`  
**Fuente:** [etl_dw.py#L330-L339](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L330-L339)

```python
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
```

**Mini explicación:** Separa los eventos temporales del cupón de sus atributos descriptivos (`dim_cupon`): transforma `created_at` a `id_fecha_emision` y `usado_en` a `id_fecha_uso` (que queda en `None` mientras el cupón no sea utilizado), conservando el booleano `usado`.

---

### `dw.fact_gestion_economica`

**Grano:** 1 pago registrado (`id_pago_origen`)  
**Origen:** `public.pagos` + `public.presupuestos` + `public.estudios`  
**Fuente:** [etl_dw.py#L343-L360](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L343-L360)

```python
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
```

**Mini explicación:**
- **Enriquecimiento vía `JOIN`:** atraviesa `pagos → presupuestos → estudios` para traer `obra_social_id` al grano del pago y conservar `presupuesto_id` como referencia.
- **Obra social nula:** reemplaza `NULL` por la fila sentinela `0` (`Particular (sin obra social)`).
- **Enums como `TEXT`:** castea `tipo`, `medio_pago` y `estado` a texto en MAYÚSCULAS (por compatibilidad directa con las medidas DAX de Power BI).
- **Métricas económicas:** preserva `monto_usd`, `descuento_cupon_usd`, `cobertura_obra_social_usd`, `cantidad_cuotas` y la bandera `anulado`, convirtiendo `fecha` a `id_fecha_pago` (`YYYYMMDD`).

---

## 4. Primitivas de carga idempotente (post-transformación)

**Fuente:** [etl_dw.py#L167-L183](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L167-L183) y [etl_dw.py#L369-L378](file:///c:/Users/juane/Desktop/Facultad/TTPS-E/TTPS-E/backend/scripts/etl_dw.py#L369-L378)

```python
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
```

**Mini explicación:** Todas las dimensiones usan `_upsert` (`INSERT ... ON CONFLICT DO UPDATE`), evitando duplicados al reejecutar el ETL. Las 6 tablas de hechos usan `_sincronizar_hecho`, que además elimina filas borradas en la base operacional. Todo el pipeline corre dentro de una única transacción ACID (con `ROLLBACK` ante error o `--dry-run`) en orden estricto: dimensiones estáticas → `dim_fecha` → dimensiones OLTP → tablas de hechos.
