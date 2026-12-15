# WORKFLOW: Escenario 3 – Emitir un presupuesto
**Versión**: 1.4
**Fecha**: 2026-12-14
**Autor**: Workflow Architect
**Estado**: Approved
**Implementa**: `.ai/3-Escenarios.md#Escenario-3`

---

## Símbolos LEL utilizados

| Categoría LEL | Símbolos utilizados |
|---|---|
| **Sujetos** | `Administrativo`, `Paciente` |
| **Objetos** | `Estudio`, `Gen`, `Presupuesto`, `Cuota`, `API de MercadoPago`, `Aviso` |
| **Verbos** | `Pagar presupuesto` *(habilitado a continuación)* |
| **Estados** | `Creado` |

---

## Overview

- **Objetivo**: Determinar el costo en dólares del `Estudio` de exoma clínico solicitado (incluye la extracción) y registrar el `Presupuesto` correspondiente. Con el `Presupuesto` emitido, el `Paciente` puede pagarlo de forma particular, en un solo pago o en `Cuotas` mediante `MercadoPago` (Escenario 6), o elegir su `Obra social` para que lo autorice (Escenario 4, Subflujo A).
- **Contexto**: El `Médico` dio de alta un `Estudio` de exoma clínico (en estado `Creado`) y el `Administrativo` del laboratorio central debe emitir su `Presupuesto`. Según el LEL y `app/src/core/models/reglas.py`, el precio fijo es de **500 USD hasta 5 genes** (`PRECIO_BASE_USD = 500`, `GENES_INCLUIDOS = 5`) y **30 USD por cada gen adicional** (`PRECIO_GEN_ADICIONAL_USD = 30`).
- **Recursos**: `Estudio` (`estudio_id`), cantidad total de `Genes` asociados en `estudios_genes`, función de dominio `calcular_precio(cantidad_genes)`, `Presupuesto`.
- **Episodios**:
  1. El `Administrativo` consulta el `Estudio` pendiente de presupuestar y la cantidad total de `Genes` asociados a él.
  2. El sistema calcula el precio base de hasta cinco `Genes` (`500 USD`).
  3. El sistema agrega el costo correspondiente a los `Genes` adicionales (`30 USD` por cada `Gen` por encima de 5).
  4. El sistema registra el `Presupuesto` asociado al `Estudio`, que **permanece en `Creado`**, y notifica al `Paciente` mediante `Aviso` y correo electrónico.
- **Fuera de alcance**: la `Obra social` no se decide en este escenario. La elige el `Paciente`, que es el único que conoce su cobertura (`.ai/2-Glosario_LEL.md`, `Estado: Creado`: *"El estudio pasa a Pendiente de autorización si el paciente elige obra social"*). Ver Escenario 4, Subflujo A.

---

## Actors

| Actor | Rol en este workflow |
|---|---|
| `Administrativo` | Sujeto LEL del laboratorio central que emite el `Presupuesto` del `Estudio`. |
| `Paciente` | Sujeto LEL que recibe la notificación del `Presupuesto` emitido para pagarlo o elegir su `Obra social`. |
| `router` (`presupuestos_router`) | Capa HTTP Flask (`POST /api/v1/estudios/{estudio_id}/presupuesto`). Verifica sesión activa y rol `Rol.ADMINISTRATIVO`. |
| `service` (`economia_service`) | Capa de negocio que cuenta los `Genes` del `Estudio`, invoca `calcular_precio(cantidad_genes)` y persiste el `Presupuesto`. |
| `repo` (`economia_repo`) | Capa de acceso a datos SQLAlchemy sobre `estudios`, `estudios_genes`, `presupuestos` y `avisos`. |
| `clients` (`EmailClient`) | `EmailClient` (`app/src/clients/email_client.py`) hacia la API de mail para notificar al `Paciente`. Se inyecta vía `app.config["EMAIL_CLIENT"]`. |
| `PostgreSQL` | Base de datos relacional con restricción `UNIQUE(estudio_id)` en la tabla `presupuestos`. |

---

## Prerequisites

- El usuario autenticado tiene sesión activa y `Usuario.rol == Rol.ADMINISTRATIVO`.
- Existe el `Estudio` (`estudios.id == estudio_id`) en estado `EstadoEstudio.CREADO`.
- El `Estudio` tiene al menos 1 `Gen` asociado en la tabla `estudios_genes`.
- No existe aún ningún registro en `presupuestos` para ese `estudio_id` (`presupuestos.estudio_id` es `UNIQUE`).

---

## Trigger

El `Administrativo` selecciona un `Estudio` en estado `Creado` sin presupuesto en su bandeja de trámites y acciona `"Emitir presupuesto"`:
- **Endpoint HTTP**: `POST /api/v1/estudios/{estudio_id}/presupuesto` (autenticado con rol `administrativo`, sin body).

---

## Workflow Tree

### STEP 0: Consulta de la bandeja de `Estudios` pendientes de presupuesto
**Actor**: `router` (`presupuestos_router`) -> `service` (`economia_service`) -> `repo` (`economia_repo`)
**Action**:
1. Verifica sesión activa y `Usuario.rol == Rol.ADMINISTRATIVO`.
2. Lista los `Estudios` con `estado == EstadoEstudio.CREADO` y sin fila en `presupuestos`, ordenados por `es_pompe_urgente DESC, created_at ASC` (los `Pompe urgente` primero, luego los más antiguos).
3. Para cada `Estudio` devuelve paciente, DNI, médico, patología, `cantidad_genes` y el desglose estimado con `calcular_precio(cantidad_genes)`.
4. Filtro opcional `dni` (solo dígitos, coincidencia parcial).
**Endpoint HTTP**: `GET /api/v1/presupuestos/pendientes?dni=<dni>`
**Output on SUCCESS**: `200 OK` con la lista -> el `Administrativo` selecciona un `Estudio` -> `GO TO STEP 1`
**Output on FAILURE**:
  - `FAILURE(forbidden)`: rol distinto de `Administrativo` -> `403` (`code: "FORBIDDEN_ROLE"`).
  - `FAILURE(validation_error)`: `dni` con caracteres no numéricos -> `422` (`code: "DNI_INVALIDO"`).

---

### STEP 1: Validación de rol del `Administrativo` y estado del `Estudio`
**Actor**: `router` (`presupuestos_router`) -> `service` (`economia_service`) -> `repo` (`economia_repo`)
**Action**:
1. Verifica que el usuario autenticado tenga `Usuario.rol == Rol.ADMINISTRATIVO`.
2. Obtiene el `Estudio` por `estudio_id` (con bloqueo de fila `SELECT ... FOR UPDATE` para prevenir emisión concurrente por dos administrativos).
3. Verifica que `estudio.estado == EstadoEstudio.CREADO` y que `estudio.presupuesto is None`.
4. Cuenta la cantidad de filas en `estudios_genes` para `estudio_id` (`cantidad_genes`). Verifica que `cantidad_genes >= 1`.
**Timeout**: `2s`
**Input**: `estudio_id`, `usuario_actual` (`Administrativo`). El endpoint no lee body: si llega uno (por ejemplo con `obra_social_id`), se ignora.
**Output on SUCCESS**: `Estudio` bloqueado en transacción y `cantidad_genes >= 1` -> `GO TO STEP 2`
**Output on FAILURE**:
  - `FAILURE(forbidden)`: El usuario autenticado no tiene `Rol.ADMINISTRATIVO` -> `return 403 Forbidden` (`code: "FORBIDDEN_ROLE"`).
  - `FAILURE(not_found)`: `estudio_id` no existe -> `return 404 Not Found` (`code: "ESTUDIO_NO_ENCONTRADO"`).
  - `FAILURE(conflict)`: El `Estudio` ya tiene un `Presupuesto` emitido (`estudio.presupuesto is not None`) -> `return 409 Conflict` (`{"ok": false, "error": "El estudio ya posee un presupuesto emitido", "code": "PRESUPUESTO_YA_EMITIDO", "retryable": false}`).
  - `FAILURE(invalid_state)`: `estudio.estado != EstadoEstudio.CREADO` -> `return 409 Conflict` (`code: "ESTADO_ESTUDIO_INVALIDO"`).
  - `FAILURE(validation_error)`: `cantidad_genes == 0` -> `return 422 Unprocessable Entity` (`code: "ESTUDIO_SIN_GENES"`).

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: Spinner `"Calculando presupuesto..."`.
  - **Operator sees**: Transacción iniciada sobre `estudios`.
  - **Database**: Lectura con `FOR UPDATE` sobre `estudios` y conteo en `estudios_genes`.
  - **Logs**: `[economia_service] STEP 1 iniciado estudio_id=<id> administrativo_id=<uid> cantidad_genes=<n>`

---

### STEP 2: Cálculo del monto con `calcular_precio`
**Actor**: `service` (`economia_service`) -> `reglas.calcular_precio`
**Action**:
1. Invoca `calcular_precio(cantidad_genes)` de `app/src/core/models/reglas.py`:
   - `extra = max(0, cantidad_genes - 5)`
   - `monto_total_usd = Decimal("500") + Decimal("30") * extra`
**Input**: `cantidad_genes`.
**Output on SUCCESS**: `monto_total_usd`, `genes_adicionales`, `costo_adicional_usd` -> `GO TO STEP 3`
**Output on FAILURE**: no aplica (cálculo aritmético puro, sin servicios externos).

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: Desglose calculado (`500 USD` base + `30 USD x extra`).
  - **Logs**: `[economia_service] STEP 2 monto_total_usd=<monto> cantidad_genes=<n>`

---

### STEP 3: Persistencia del `Presupuesto` y notificación al `Paciente`
**Actor**: `service` (`economia_service`) -> `repo` (`economia_repo`) + `clients` (`EmailClient`) -> `PostgreSQL`
**Action**:
1. Inserta una fila en la tabla `presupuestos`:
   - `estudio_id = estudio.id`
   - `emitido_por_id = usuario_actual.id` (`Administrativo`)
   - `cantidad_genes = cantidad_genes`
   - `monto_total_usd = monto_total_usd`
2. El `Estudio` **permanece en `EstadoEstudio.CREADO`** aunque tenga `obra_social_id` cargada: no se crea `Autorizacion` ni se consulta la `API de obras sociales`. Si el `Paciente` usa `Obra social`, la confirma en el Escenario 4, Subflujo A, que es donde el `Estudio` pasa a `Pendiente de autorización`.
3. Inserta un `Aviso` en `avisos` para el `Paciente` (`usuario_id = estudio.paciente.usuario_id`, `canal = CanalAviso.APP`) informando que el `Presupuesto` de `monto_total_usd` USD ya está disponible.
4. Envía el correo al `Paciente` con `EmailClient.enviar_aviso(asunto, mensaje, destinatarios=[paciente.usuario.email], referencia="PRESUPUESTO-<id>", idempotency_key="presupuesto-<id>")`. El correo le indica las dos opciones: pagar (en un pago o en cuotas con `MercadoPago`) o elegir su `Obra social`. El envío es **obligatorio**: si falla, no se emite el presupuesto.
5. Ejecuta `session.commit()`.
**Timeout**: `4s`
**Input**: `estudio`, `emitido_por_id`, `cantidad_genes`, `monto_total_usd`
**Output on SUCCESS**: `Presupuesto` persistido -> `WORKFLOW COMPLETE`
**Output on FAILURE**:
  - `FAILURE(conflict)`: `IntegrityError` en `presupuestos.estudio_id` -> `session.rollback()` -> `return 409 Conflict` (`code: "PRESUPUESTO_YA_EMITIDO"`).
  - `FAILURE(db_error)` / `FAILURE(timeout)`: Error de base de datos -> `GO TO ABORT_CLEANUP`.
  - `FAILURE(email_error)`: `EmailClient` lanza `ClienteServicioError` (API de mail caída o timeout) -> `GO TO ABORT_CLEANUP` -> `return 502 Bad Gateway` (`code: "ERROR_ENVIO_EMAIL"`, `retryable: true`).

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: Confirmación `"Presupuesto #<id> emitido por USD <monto>"` y que el `Paciente` ya puede pagarlo o elegir su `Obra social`.
  - **Actor (`Paciente`) sees**: `Aviso` en su panel y detalle del `Presupuesto`, con las opciones `"Pagar presupuesto"` (Escenario 6) y elegir `Obra social` (Escenario 4, Subflujo A).
  - **Database**: Fila creada en `presupuestos`; fila en `avisos`; `estudios.estado` sin cambios (`Creado`).
  - **Logs**: `[economia_repo] STEP 3 presupuesto_id=<pid> estudio_id=<eid> monto_usd=<monto> estado_estudio=Creado`

---

### ABORT_CLEANUP: Reversión de emisión de presupuesto
**Triggered by**: Fallo de base de datos o fallo en el envío del correo (`FAILURE(email_error)`) en `STEP 3`.
**Actions**:
  1. Ejecutar `session.rollback()`, que revierte la inserción en `presupuestos` y `avisos`.
  2. Retornar `500 Internal Server Error` / `503 Service Unavailable` (fallo de base de datos) o `502 Bad Gateway` (fallo de mail), siempre con `retryable: true`.
**What customer (`Administrativo`) sees**: Mensaje de error al emitir el presupuesto; el estudio continúa en la bandeja de pendientes para reintentar.
**What operator sees**: Log de error transaccional; `Estudio` permanece en `EstadoEstudio.CREADO` sin `Presupuesto`.

---

## State Transitions

```
[Estudio.estado = CREADO, sin Presupuesto]
   |-- (STEP 1-3 tienen éxito)
   |       --> Presupuesto creado (monto_total_usd = 500 + 30 * max(0, cantidad_genes - 5))
   |       --> Estudio.estado permanece en EstadoEstudio.CREADO ("Creado")
   |       --> El Paciente paga (Escenario 6) o elige Obra social (Escenario 4, Subflujo A)
   |
   +-- (Cualquier fallo en STEP 1-3)
           --> [Estudio.estado = CREADO, sin Presupuesto]
```

---

## Handoff Contracts

### 0. Frontend Administrativo -> Backend (bandeja)
**Endpoint**: `GET /api/v1/presupuestos/pendientes?dni=301`
**Success response** (`200 OK`):
```json
{
  "ok": true,
  "data": [
    {
      "estudio_id": 101,
      "estado_estudio": "Creado",
      "es_pompe_urgente": false,
      "creado_en": "2026-11-20T10:15:00",
      "paciente_nombre": "Juan Pérez",
      "paciente_dni": "30111333",
      "medico_nombre": "Laura Mendez",
      "patologia_nombre": "Enfermedad de Pompe",
      "cantidad_genes": 7,
      "precio_base_usd": "500.00",
      "genes_adicionales": 2,
      "costo_adicional_usd": "60.00",
      "monto_estimado_usd": "560.00"
    }
  ]
}
```
*(Si `cantidad_genes == 0`, `monto_estimado_usd` es `null` y el front deshabilita la emisión.)*

---
### 1. Frontend Administrativo -> Backend (`router` -> `service`)
**Endpoint**: `POST /api/v1/estudios/{estudio_id}/presupuesto`
**Payload**: sin body (si se envía uno, se ignora).
**Success response** (`201 Created`):
```json
{
  "ok": true,
  "data": {
    "presupuesto_id": 33,
    "estudio_id": 101,
    "emitido_por_id": 12,
    "cantidad_genes": 7,
    "precio_base_usd": "500.00",
    "genes_adicionales": 2,
    "costo_adicional_usd": "60.00",
    "monto_total_usd": "560.00",
    "estado_estudio": "Creado"
  }
}
```
**Failure response** (`403` / `404` / `409` / `422`):
```json
{
  "ok": false,
  "error": "El estudio ya posee un presupuesto emitido",
  "code": "PRESUPUESTO_YA_EMITIDO",
  "retryable": false
}
```
**Timeout**: `8s`
**ON FAILURE**: Rollback transaccional mediante `ABORT_CLEANUP`.

---

### 2. Backend (`EmailClient`) -> API de mail
**Método**: `EmailClient.enviar_aviso(asunto, mensaje, destinatarios, referencia, idempotency_key)`
**Payload**: asunto `"Presupuesto disponible · Estudio #<id>"`, mensaje con `monto_total_usd` y las opciones de pago u `Obra social`, destinatario = email del `Paciente`.
**ON FAILURE** (`ClienteServicioError`): `ABORT_CLEANUP` -> `502` (`code: "ERROR_ENVIO_EMAIL"`, `retryable: true`).

---

## Cleanup Inventory

| Resource | Created at step | Destroyed by | Destroy method |
|---|---|---|---|
| Registro en `presupuestos` | STEP 3 | `ABORT_CLEANUP` | `session.rollback()` |
| Registro en `avisos` | STEP 3 | `ABORT_CLEANUP` | `session.rollback()` |

---

## Reality Checker Findings

| # | Finding | Severity | Spec section affected | Resolution |
|---|---|---|---|---|
| RC-1 | En `app/src/core/models/reglas.py`, la función `calcular_precio(cantidad_genes: int) -> Decimal` ya está implementada con `PRECIO_BASE_USD = Decimal("500")`, `GENES_INCLUIDOS = 5` y `PRECIO_GEN_ADICIONAL_USD = Decimal("30")`. | Low | STEP 2 | Se invoca directamente `calcular_precio` en `economia_service`. |
| RC-2 | En `app/src/core/models/economia.py`, `Presupuesto` tiene `estudio_id` con `unique=True`, `emitido_por_id` (`ForeignKey("usuarios.id")`), `cantidad_genes` y `monto_total_usd` (`Numeric(10, 2)`). | Low | STEP 3 | Coincidencia exacta de columnas y tipos. |
| RC-3 | El front nunca enviaba `obra_social_id` (ni al emitir el presupuesto ni en el alta del estudio), así que la rama de `Obra social` de este escenario no se usaba: el único camino real era el Escenario 4, Subflujo A. | Medium | STEP 2, STEP 3, Handoff 0 y 1 | v1.4: se quita la `Obra social` de este escenario. |

---

## Test Cases

| Test | Trigger | Expected behavior |
|---|---|---|
| **TC-01: Happy path estudio con hasta 5 genes** | `POST /api/v1/estudios/{id}/presupuesto` por un `Administrativo` en un estudio con 4 genes. | Retorna `201 Created`; `Presupuesto.cantidad_genes == 4`, `Presupuesto.monto_total_usd == Decimal("500.00")`; `Estudio.estado == EstadoEstudio.CREADO`; no se crea `Autorizacion`. |
| **TC-02: Happy path estudio con exactamente 5 genes** | `POST /api/v1/estudios/{id}/presupuesto` en un estudio con 5 genes. | Retorna `201 Created`; `Presupuesto.monto_total_usd == Decimal("500.00")`. |
| **TC-03: Happy path estudio con más de 5 genes (ej. 8 genes)** | `POST /api/v1/estudios/{id}/presupuesto` en un estudio con 8 genes (5 base + 3 adicionales). | Retorna `201 Created`; `Presupuesto.cantidad_genes == 8`, `Presupuesto.monto_total_usd == Decimal("590.00")` (`500 + 3 * 30`). |
| **TC-04: Estudio con obra social cargada queda en Creado** | `POST /api/v1/estudios/{id}/presupuesto` en un estudio con `obra_social_id != None` y 6 genes. | Retorna `201 Created`; `Presupuesto.monto_total_usd == Decimal("530.00")`; `Estudio.estado == EstadoEstudio.CREADO`; sin filas en `autorizaciones` ni en `registro_modificaciones`; no se llama a la `API de obras sociales`. |
| **TC-05: Intento de emitir presupuesto duplicado para el mismo estudio** | Segunda llamada a `POST /api/v1/estudios/{id}/presupuesto` sobre un estudio que ya tiene presupuesto. | Retorna `409 Conflict` (`code: "PRESUPUESTO_YA_EMITIDO"`); no altera el presupuesto existente. |
| **TC-06: Usuario sin rol Administrativo** | `POST /api/v1/estudios/{id}/presupuesto` invocado por un `Médico` o `Paciente`. | Retorna `403 Forbidden` (`code: "FORBIDDEN_ROLE"`). |
| **TC-07: `obra_social_id` en el body se ignora** | `POST` con body `{"obra_social_id": <id>}` en un estudio particular. | Retorna `201 Created`; `Estudio.estado == EstadoEstudio.CREADO`; `Estudio.obra_social_id is None`; sin filas en `autorizaciones`. |
| **TC-08: Fallo en el envío del mail** | `POST` mientras `EmailClient.enviar_aviso` lanza `ClienteServicioError`. | Retorna `502` (`code: "ERROR_ENVIO_EMAIL"`, `retryable: true`); no se persiste `Presupuesto` ni `Aviso`. |
| **TC-09: Fallo de base de datos** | `POST` con error en `session.commit()`. | Retorna `500`/`503` con `retryable: true`; rollback completo. |
| **TC-10: Bandeja de pendientes** | `GET /api/v1/presupuestos/pendientes` por un `Administrativo`. | `200`; incluye solo `Estudios` en `Creado` sin `Presupuesto`, con `cantidad_genes` y `monto_estimado_usd` correctos y sin el campo `obra_social`. |
| **TC-11: Estudio presupuestado sale de la bandeja** | Emitir el presupuesto de un `Estudio` y volver a listar. | El `Estudio` ya no aparece. |
| **TC-12: Filtro por DNI y permisos de la bandeja** | `GET` con `dni` válido, inexistente, no numérico y con rol `Médico`. | Filtra correctamente; `[]` si no hay coincidencias; `422 DNI_INVALIDO`; `403 FORBIDDEN_ROLE`. |

---

## Assumptions

| # | Assumption | Where verified | Risk if wrong |
|---|---|---|---|
| A1 | Todos los `Genes` en `estudios_genes` (sean `PATOLOGIA`, `MANUAL` o `HALLAZGO_SECUNDARIO`) se contabilizan en `Presupuesto.cantidad_genes` para la fórmula `500 USD hasta 5 genes + 30 USD por gen adicional`. | `.ai/2-Glosario_LEL.md` (`Objeto: Estudio`) y `app/src/core/models/economia.py` (`Presupuesto.cantidad_genes`). | Bajo. |
| A2 | La `Obra social` la elige siempre el `Paciente`, después de emitido el `Presupuesto` (Escenario 4, Subflujo A), porque es el único que conoce su cobertura. Este escenario no la informa ni la consulta. Acordado por el grupo el 2026-12-14. | `.ai/2-Glosario_LEL.md` (`Estado: Creado` -> `El estudio pasa a Pendiente de autorización si el paciente elige obra social`). | Bajo. |

## Open Questions

- ¿Puede el `Paciente` cambiar de modalidad `Obra social` a `Particular` si su `Obra social` demora en responder mientras está en `Pendiente de autorización`?

## Spec vs Reality Audit Log

| Date | Finding | Action taken |
|---|---|---|
| 2026-10-28 | Especificación inicial creada y verificada contra `app/src/core/models/economia.py` y `reglas.py`. | Marcada como `Approved`. |
| 2026-11-17 | Actualizada por nuevos requerimientos: habilitación de pago en cuotas con `MercadoPago` (Esc. 06/38) y auditoría en `registro_modificaciones` al transicionar estado del `Estudio`. | Actualizada a v1.1. |
| 2026-11-23 | Clientes y endpoints alineados con `ObraSocialClient` y `EmailClient` reales; envío de mail obligatorio (aborta con 502 si falla, igual que el Escenario 10). | Actualizada a v1.2. |
| 2026-11-23 | El episodio 1 ("el Administrativo consulta el Estudio pendiente de presupuestar") y la "bandeja de trámites" del Trigger no tenían endpoint; sin él el front no puede obtener el `estudio_id`. | Se agrega STEP 0 `GET /api/v1/presupuestos/pendientes`, Handoff 0 y TC-10..12. Versión 1.3. |
| 2026-12-14 | La rama de `Obra social` (pasar a `Pendiente de autorización`, crear la `Autorizacion` y consultar la `API de obras sociales`) no se usaba desde el front. El grupo acordó que la `Obra social` la elige el `Paciente`, que es el único que la conoce (Escenario 4, Subflujo A). | Se quita la `Obra social` de STEP 0 a 3, del Handoff 0 y 1 y del `ObraSocialClient`; TC-04 y TC-07 reemplazados; A2 actualizado. Versión 1.4. |
