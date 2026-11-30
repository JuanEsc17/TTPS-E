# WORKFLOW: Escenario 38 – Pagar una cuota de un estudio con MercadoPago
**Versión**: 1.1
**Fecha**: 2026-11-30
**Autor**: Workflow Architect
**Estado**: Approved
**Implementa**: `.ai/3-Escenarios.md#Escenario-38`
**Frontera con el Escenario 06**: [ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md) — este escenario es **dueño de toda la integración con la `API de MercadoPago`** (cliente, preferencias de cualquier cuota, webhook único, job de vencimiento). El [Escenario 06](./escenario-06-pagar-un-estudio-particular.md) crea el plan de pago y define los efectos de la cuota #1.

---

## Símbolos LEL utilizados

| Categoría LEL | Símbolos utilizados |
|---|---|
| **Sujetos** | `Paciente`, `Administrativo` *(monitorea las cuotas en Escenario 39)* |
| **Objetos** | `Cuota`, `Presupuesto`, `Estudio`, `API de MercadoPago`, `Aviso` |
| **Verbos** | `Pagar cuota`, `Pagar presupuesto` |
| **Estados** | *(No modifica `EstadoEstudio`; actualiza `Cuota.estado` y `Pago.estado`. La habilitación de `Sacar turno` por la cuota #1 la aplica el Escenario 06.)* |

---

## Overview

- **Objetivo**: Concentrar toda la integración con `MercadoPago`: (A) generar el checkout de cualquier `Cuota` —la #1 cuando el Escenario 06 inicia el plan y las subsiguientes (`numero_cuota >= 2`) a pedido del `Paciente`—, (B) acreditar los pagos mediante un **único webhook** para todas las cuotas y (C) detectar diariamente las cuotas que superan su `fecha_vencimiento` marcándolas como `vencida`.
- **Contexto**: En el Escenario 6 el `Paciente` eligió pagar un `Presupuesto` en `N >= 1` cuotas; el Escenario 6 persiste el `Pago` y sus `Cuotas` y usa la operación `generar_checkout_cuota` de este escenario para cobrar la cuota #1. Cuando un pago se aprueba, el webhook de este escenario actualiza `Cuota` y `Pago` y, si la cuota es la #1, invoca `confirmar_primera_cuota` del Escenario 6. Las cuotas mensuales restantes quedan en la tabla `cuotas` para pagarse por este escenario.
- **Recursos**: `Cuota` (`cuotas`), `Pago` (`pagos`), `Estudio` (`estudios`), `API de MercadoPago` (`mercadopago_client`), `Aviso` (`avisos`).
- **Episodios**:
  1. El `Paciente` consulta el detalle de sus `Cuotas` pendientes o vencidas asociadas al `Estudio`.
  2. El `Paciente` selecciona una `Cuota` y solicita generar su preferencia de pago en `MercadoPago` (la cuota #1 la solicita el Escenario 6 al iniciar el plan).
  3. El sistema invoca la `API de MercadoPago` (`POST /checkout/preferences`), guarda `mp_preference_id` en la `Cuota` y retorna el `init_point`.
  4. Al confirmarse el webhook `payment` con `status == "approved"`, el sistema marca la `Cuota` como `pagada` y, si todas las cuotas del `Pago` quedaron pagadas, actualiza `Pago.estado = EstadoPago.PAGADO`. Si la cuota es la #1, aplica además los efectos del Escenario 6.
  5. Un proceso diario verifica `cuotas` con `estado == PENDIENTE` y `fecha_vencimiento < hoy`, pasándolas a `EstadoCuota.VENCIDA` y emitiendo un `Aviso` al `Paciente`.

---

## Actors

| Actor | Rol en este workflow |
|---|---|
| `Paciente` | Consulta sus cuotas y abona cada cuota pendiente o vencida a través de `MercadoPago`. |
| `API de MercadoPago` | Emite la preferencia de pago de la cuota y notifica vía webhook el resultado. |
| `Escenario 06` | Invoca `generar_checkout_cuota` para la cuota #1 y provee `confirmar_primera_cuota` ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)). |
| `Sistema (Job diario de vencimientos)` | Marca como `vencida` toda cuota impaga cuyo vencimiento ya expiró. |
| `router` (`cuotas_router`, `webhooks_router`) | Expone `GET /api/v1/estudios/{estudio_id}/cuotas`, `POST /api/v1/cuotas/{cuota_id}/pagar` y recibe `POST /api/v1/webhooks/mercadopago`. |
| `service` (`economia_service`) | Valida titularidad, bloquea la cuota (`FOR UPDATE`), crea la preferencia MP (`generar_checkout_cuota`), procesa el webhook de forma idempotente y actualiza `Pago.estado`. |
| `clients` (`mercadopago_client`) | Cliente HTTP (`httpx`) hacia la `API de MercadoPago` (contrato en Handoff Contracts). |
| `repo` (`economia_repo`, `usuario_repo`) | Opera sobre `cuotas`, `pagos` y `avisos` en `PostgreSQL`. |

---

## Prerequisites

- El modelo `Pago` extendido, la tabla `cuotas` y los enums `EstadoPago`, `EstadoCuota`, `MedioPago` existen (**los provee la migración del Escenario 06**, ver RC-1).
- Variables de entorno configuradas: `MERCADOPAGO_ACCESS_TOKEN`, `MERCADOPAGO_WEBHOOK_SECRET`.
- Para `POST /api/v1/cuotas/{cuota_id}/pagar`:
  - Usuario autenticado con `Rol.PACIENTE`, titular del `Estudio` asociado a `cuota.pago.presupuesto.estudio`.
  - El `Pago` padre tiene `anulado == False` y `estado == EstadoPago.PARCIAL` (la cuota #1 ya fue pagada).
  - La `Cuota` objetivo tiene `numero_cuota >= 2` y `estado in (EstadoCuota.PENDIENTE, EstadoCuota.VENCIDA, EstadoCuota.RECHAZADA)`.

---

## Trigger

1. **Inicio de pago de cuota `>= 2`**: `POST /api/v1/cuotas/{cuota_id}/pagar` (autenticado como `Paciente` titular).
2. **Checkout de la cuota #1**: llamada interna `economia_service.generar_checkout_cuota(cuota_1)` desde el STEP 3 del Escenario 06.
3. **Webhook de MercadoPago**: `POST /api/v1/webhooks/mercadopago` (con `external_reference = "pago:{pago_id}:cuota:{cuota_id}"`), para **todas** las cuotas.
4. **Job diario de vencimiento**: Cron diario a las `00:30` ART.

---

## Workflow Tree

### STEP 1: Validación de titularidad y estado pagable de la `Cuota` (solo `POST /cuotas/{id}/pagar`)
**Actor**: `router` -> `service` (`economia_service`) -> `repo` (`economia_repo`)
**Action**:
1. Verifica `Rol.PACIENTE` y que `cuota.pago.presupuesto.estudio.paciente.usuario_id == usuario_actual.id`.
2. Bloquea `Cuota` y `Pago` (`SELECT ... FOR UPDATE`).
3. Verifica que `pago.anulado == False` y `pago.estado == EstadoPago.PARCIAL`.
4. Verifica que `cuota.numero_cuota >= 2` y `cuota.estado in (EstadoCuota.PENDIENTE, EstadoCuota.VENCIDA, EstadoCuota.RECHAZADA)`.
**Timeout**: `2s`
**Input**: `cuota_id`, `usuario_actual`.
**Output on SUCCESS**: `Cuota` y `Pago` bloqueados -> `GO TO STEP 2`
**Output on FAILURE**:
  - `FAILURE(forbidden)`: La cuota pertenece a otro paciente -> `return 403 Forbidden` (`FORBIDDEN_NOT_OWNER`).
  - `FAILURE(not_found)`: `cuota_id` inexistente -> `return 404 Not Found` (`CUOTA_NO_ENCONTRADA`).
  - `FAILURE(conflict)`: La cuota ya está `PAGADA` o `ANULADA`, es la cuota #1 o el `Pago` no está `PARCIAL` -> `return 409 Conflict` (`CUOTA_NO_PAGABLE`).

**Observable states during this step**:
  - **Customer (`Paciente`) sees**: Spinner `"Generando enlace de pago en MercadoPago..."`.
  - **Operator (`Administrativo`) sees**: Sin cambios aún en la tabla `cuotas`.
  - **Database**: Lectura `FOR UPDATE` sobre `cuotas` y `pagos`.
  - **Logs**: `[economia_service] STEP 1 cuota_pago_iniciado cuota_id=<cid> pago_id=<pid>`

---

### STEP 2: Creación de preferencia en `API de MercadoPago` (`generar_checkout_cuota`)
**Actor**: `service` (`economia_service.generar_checkout_cuota`) -> `clients` (`mercadopago_client`) -> `repo` (`economia_repo`)
**Invocado por**: el STEP 1 de este escenario (cuotas `>= 2`) o el STEP 3 del Escenario 06 (cuota #1).
**Action**:
1. Invoca `MercadoPagoClient.crear_preferencia` con `monto = cuota.monto_usd` (ver Open Questions sobre moneda), `titulo = "Estudio #<id> - Cuota <numero_cuota>/<cantidad_cuotas>"`, `external_reference = f"pago:{pago.id}:cuota:{cuota.id}"`, `notification_url` del webhook y `back_urls`.
2. Actualiza `cuota.mp_preference_id = pref.id` (si estaba en `RECHAZADA`, vuelve a `PENDIENTE`).
3. **No hace commit**: lo hace quien la invoca (el router de este escenario o el STEP 3 del Escenario 06), para que el llamador pueda revertir sus propias inserciones si `MercadoPago` falla.
**Timeout**: `8s` (2 reintentos con backoff `1s`, `2s` ante `5xx`/timeout; crear una preferencia no cobra, así que reintentar es seguro).
**Input**: `Cuota`, `Pago`, `Estudio`.
**Output on SUCCESS**: `{ cuota_id, mp_preference_id, init_point }` -> el llamador hace `session.commit()`; en `POST /cuotas/{id}/pagar` retorna `200 OK` -> aguarda webhook en `STEP 3`.
**Output on FAILURE**:
  - `FAILURE(external_api_error)` / `FAILURE(timeout)`: Fallo en `MercadoPago` tras reintentos -> error transitorio al llamador -> `ABORT_CLEANUP` (`session.rollback()`) -> `return 502 Bad Gateway` (`MERCADOPAGO_UNAVAILABLE`, `retryable: true`).

**Observable states during this step**:
  - **Customer (`Paciente`) sees**: Redirección al checkout de `MercadoPago`.
  - **Operator (`Administrativo`) sees**: `mp_preference_id` registrado en la cuota.
  - **Database**: `cuotas.mp_preference_id` actualizado (tras el commit del llamador).
  - **Logs**: `[mercadopago_client] STEP 2 preferencia_cuota_creada cuota_id=<cid> pref=<pref>`

---

### STEP 3: Webhook único de `MercadoPago` y actualización de `Cuota` y `Pago`
**Actor**: `API de MercadoPago` -> `webhooks_router` -> `economia_service` -> `mercadopago_client` -> `PostgreSQL` (+ `confirmar_primera_cuota` del Escenario 06)
**Action**:
1. Valida la firma HMAC `x-signature` con `MercadoPagoClient.validar_firma` (`MERCADOPAGO_WEBHOOK_SECRET`). Si el evento no es de tipo `payment`, responde `200 OK` ignorándolo.
2. Consulta el estado verificado con `MercadoPagoClient.obtener_pago` (`GET /v1/payments/{mp_payment_id}`) y parsea `external_reference` (`pago:{pago_id}:cuota:{cuota_id}`). Si la `Cuota` no existe localmente, registra alerta `ORPHAN_MP_PAYMENT_ALERT` y responde `200 OK`.
3. Bloquea `Cuota`, `Pago` y `Estudio` (`SELECT ... FOR UPDATE`).
   - **Idempotencia**: si `cuota.estado == EstadoCuota.PAGADA` con el mismo `mp_payment_id`, retorna `200 OK` sin duplicar efectos.
4. Evalúa `payment.status`:
   - **`approved`**:
     - Marca `cuota.estado = EstadoCuota.PAGADA`, `cuota.mp_payment_id = payment.id`, `cuota.mp_status_detail = payment.status_detail`, `cuota.pagada_en = now()`; guarda `pago.mp_payment_id = payment.id` si es la cuota #1.
     - **Regla única de `Pago.estado`**: si todas las cuotas del `pago_id` quedaron `PAGADA` -> `pago.estado = EstadoPago.PAGADO`; si no -> `EstadoPago.PARCIAL`. *(Para la cuota #1 equivale a `N == 1 -> PAGADO`, `N > 1 -> PARCIAL`.)*
     - Si `cuota.numero_cuota == 1`: invoca `economia_service.confirmar_primera_cuota(pago, cuota)` del **Escenario 06** (canje de cupón, `ausencias = 0` con auditoría, aviso y habilitación de `Sacar turno`). Si `numero_cuota >= 2`: crea `Aviso` (`APP` y `MAIL`) confirmando el pago de la cuota #`numero_cuota`.
   - **`rejected` / `cancelled`**:
     - Marca `cuota.estado = EstadoCuota.RECHAZADA`, `cuota.mp_payment_id = payment.id`, `cuota.mp_status_detail = payment.status_detail`.
     - **Regla única de rechazo**: si `cuota.numero_cuota == 1` -> `pago.estado = EstadoPago.RECHAZADO` (el plan nunca se activó; el `Paciente` reinicia desde el Escenario 06). Si `numero_cuota >= 2` -> `pago.estado` se mantiene `PARCIAL` (el `Paciente` reintenta por `POST /cuotas/{id}/pagar`).
     - Crea `Aviso` al `Paciente` informando el rechazo.
   - **`in_process` / `pending`**: mantiene `PENDIENTE` registrando `mp_payment_id` y `mp_status_detail`.
5. Ejecuta `session.commit()` y responde `200 OK` a `MercadoPago`.
**Timeout**: `8s` (incluye los `5s` de `confirmar_primera_cuota`).
**Input**: Webhook JSON `{ type: "payment", data: { id: "9876543210" } }` + headers `x-signature`, `x-request-id`.
**Output on SUCCESS**: `200 OK` -> `WORKFLOW COMPLETE`
**Output on FAILURE**:
  - `FAILURE(unauthorized)`: Firma inválida -> `return 401 Unauthorized` (`INVALID_MERCADOPAGO_SIGNATURE`) sin modificar la base.
  - `FAILURE(transient_external_error)`: Fallo consultando `MercadoPago` o fallo dentro de `confirmar_primera_cuota` (p. ej. canje de cupón) -> `ABORT_CLEANUP` -> `return 503 Service Unavailable` para que `MercadoPago` reintente con backoff.

**Observable states during this step**:
  - **Customer (`Paciente`) sees**: Cuota marcada como `"Pagada"` y saldo pendiente reducido (si es la #1, además el botón `"Sacar turno de extracción"` habilitado por el Escenario 06); o aviso de rechazo con opción de reintentar.
  - **Operator (`Administrativo`) sees**: Cuota actualizada en el panel administrativo (Escenario 39) con `mp_payment_id` y `pagada_en`.
  - **Database**: `cuotas.estado`, `pagos.estado` actualizados, `avisos` creado (y los efectos del Escenario 06 si es la cuota #1).
  - **Logs**: `[economia_service] STEP 3 webhook_mercadopago payment_id=<id> status=<status> cuota_id=<cid> pago_id=<pid> estado_pago=<estado>`

---

### STEP 4 (Job Programado): Detección de cuotas vencidas
**Actor**: Scheduler diario (`00:30` ART) -> `economia_service.marcar_cuotas_vencidas` -> `repo`
**Action**:
1. Selecciona todas las `Cuota`s con `estado == EstadoCuota.PENDIENTE`, `fecha_vencimiento < date.today()` y `pago.anulado == False`.
2. Actualiza `cuota.estado = EstadoCuota.VENCIDA`.
3. Inserta `Aviso` (`CanalAviso.APP` y `CanalAviso.MAIL`) para el `Paciente` recordando el pago pendiente vía `MercadoPago`, y confirma `session.commit()`.
**Timeout**: `15s`

---

### ABORT_CLEANUP: Reversión transaccional
**Triggered by**: Fallo en `STEP 2`, `STEP 3` o `STEP 4`.
**Actions**:
  1. Ejecutar `session.rollback()` preservando el estado previo de `cuotas` y `pagos` (y de lo que hubiera escrito `confirmar_primera_cuota`).
  2. Registrar error en logs y retornar `502` (al `Paciente` o al Escenario 06) / `503` (a `MercadoPago`) con `retryable: true`.

---

## State Transitions

```
Cuota (cuotas.estado):
  [PENDIENTE] -- (fecha_vencimiento < hoy sin pago) ----------> [VENCIDA]
  [PENDIENTE | VENCIDA | RECHAZADA] -- (Webhook MP approved) -> [PAGADA]
  [PENDIENTE | VENCIDA | RECHAZADA] -- (Webhook MP rejected) -> [RECHAZADA]
  [PENDIENTE | VENCIDA | RECHAZADA] -- (5ta ausencia Esc. 33) -> [ANULADA]

Pago (pagos.estado):
  [PENDIENTE] -- (cuota 1 approved & N=1) ---------------------> [PAGADO]   (+ Esc. 06 confirmar_primera_cuota)
  [PENDIENTE] -- (cuota 1 approved & N>1) ---------------------> [PARCIAL]  (+ Esc. 06 confirmar_primera_cuota)
  [PENDIENTE] -- (cuota 1 rejected) ---------------------------> [RECHAZADO]
  [PARCIAL]   -- (cuota >= 2 rejected) ------------------------> [PARCIAL]
  [PARCIAL]   -- (última cuota pasa a PAGADA) -----------------> [PAGADO]
```

---

## Handoff Contracts

### 1. `Paciente (UI)` -> `Backend (POST /api/v1/cuotas/{cuota_id}/pagar)`
**Success response** (`200 OK`):
```json
{
  "ok": true,
  "data": {
    "cuota_id": 202,
    "pago_id": 104,
    "numero_cuota": 2,
    "monto_usd": "149.33",
    "mp_preference_id": "987654-pref-cuota2",
    "init_point": "https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id=987654-pref-cuota2"
  }
}
```
**Failure response** (`403` / `404` / `409` / `502`): `{"ok": false, "error": "...", "code": "CUOTA_NO_PAGABLE", "retryable": false}`
**Timeout**: `10s`

### 2. `MercadoPago` -> `Backend (POST /api/v1/webhooks/mercadopago)`
**Headers**: `x-signature`, `x-request-id`
**Payload**:
```json
{
  "type": "payment",
  "action": "payment.created",
  "data": { "id": "9876543210" }
}
```
**Success response** (`200 OK`): `{"ok": true}`
**Failure response** (`401` / `503`): `{"ok": false, "code": "INVALID_MERCADOPAGO_SIGNATURE"}`
**Timeout**: `8s`

### 3. `economia_service` -> `MercadoPagoClient` (`clients/mercadopago_client.py`)
Contrato acordado en el [ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md) (endpoints externos en `.ai/APIs/API_MercadoPago.md`):

| Método | Endpoint externo | Retorna | Errores |
|---|---|---|---|
| `crear_preferencia(*, titulo, monto, external_reference, notification_url, back_urls)` | `POST /checkout/preferences` | `{ "id": str, "init_point": str }` | Timeout / `5xx` -> error transitorio |
| `obtener_pago(payment_id)` | `GET /v1/payments/{payment_id}` | `{ "id": str, "status": str, "status_detail": str, "external_reference": str }` | Timeout / `5xx` -> error transitorio |
| `validar_firma(headers, data_id)` | — (HMAC-SHA256 con `MERCADOPAGO_WEBHOOK_SECRET`) | `bool` | — |

### 4. Interfaz interna con el Escenario 06
| Dirección | Firma | Contrato |
|---|---|---|
| 06 -> 38 | `generar_checkout_cuota(cuota) -> { mp_preference_id, init_point }` | STEP 2. No hace commit. Lanza error transitorio `MERCADOPAGO_UNAVAILABLE` ante falla de `MercadoPago`. |
| 38 -> 06 | `confirmar_primera_cuota(pago, cuota) -> None` | STEP 3, solo `numero_cuota == 1` y `approved`. Dentro de la transacción del webhook y antes del commit; si lanza -> rollback y `503`. |

---

## Cleanup Inventory

| Resource | Created at step | Destroyed by | Destroy method |
|---|---|---|---|
| Actualización `cuotas.mp_preference_id` | STEP 2 | `ABORT_CLEANUP` | `session.rollback()` |
| Actualización `cuotas.estado`, `pagos.estado`, `avisos` (+ efectos del Esc. 06) | STEP 3 / STEP 4 | `ABORT_CLEANUP` | `session.rollback()` |

---

## Reality Checker Findings

| # | Finding | Severity | Spec section affected | Resolution |
|---|---|---|---|---|
| RC-1 | La tabla `cuotas` y el cliente `mercadopago_client` aún no existen en `app/src/`. | High | Todos los pasos | El modelo y la migración los provee el Escenario 06; `mercadopago_client.py` es de este escenario ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)). |
| RC-2 | La v1.0 duplicaba con el Escenario 06 el webhook y la creación de la preferencia, y contradecía la regla de rechazo (aquí solo la cuota; en el 06 `Pago -> RECHAZADO`). | High | STEP 2, STEP 3, Handoff Contracts | v1.1: webhook único para todas las cuotas, `generar_checkout_cuota` reutilizable, regla de rechazo unificada por `numero_cuota` y punto de contacto `confirmar_primera_cuota`. |

---

## Test Cases

| Test | Trigger | Expected behavior |
|---|---|---|
| **TC-01: Happy path pago de cuota #2 y actualización parcial** | `POST /api/v1/cuotas/202/pagar` + webhook `approved` en plan de 3 cuotas. | `Cuota #2 == PAGADA`; `Pago.estado` sigue `PARCIAL` (falta cuota #3). |
| **TC-02: Pago de última cuota completa el plan** | Webhook `approved` para `Cuota #3` de 3 cuando #1 y #2 ya están `PAGADA`. | `Cuota #3 == PAGADA` y `Pago.estado` pasa a `PAGADO`. |
| **TC-03: Rechazo al intentar pagar cuota no pagable** | `POST /api/v1/cuotas/{id}/pagar` sobre cuota `PAGADA`, `ANULADA` o sobre la cuota #1. | `409 Conflict` (`CUOTA_NO_PAGABLE`). |
| **TC-04: Job de vencimiento marca cuotas impagas vencidas** | Cuota `PENDIENTE` con `fecha_vencimiento` de ayer procesada por `marcar_cuotas_vencidas`. | Pasa a `EstadoCuota.VENCIDA` y genera `Aviso` al `Paciente`. |
| **TC-05: Pago de cuota vencida vía MercadoPago** | `POST /api/v1/cuotas/202/pagar` cuando está `VENCIDA` + webhook `approved`. | Transiciona `VENCIDA -> PAGADA` normalmente. |
| **TC-06: Cuota #1 approved con N=1** | Webhook `approved` para la única cuota de un `Pago` `PENDIENTE`. | `Cuota #1 == PAGADA`, `Pago.estado == PAGADO`, `confirmar_primera_cuota` invocada una vez. |
| **TC-07: Cuota #1 approved con N=3** | Webhook `approved` para la cuota #1 de 3. | `Pago.estado == PARCIAL`, `confirmar_primera_cuota` invocada una vez. |
| **TC-08: Cuota #1 rechazada** | Webhook `rejected` para la cuota #1. | `Cuota #1 == RECHAZADA`, `Pago.estado == RECHAZADO`; `confirmar_primera_cuota` **no** se invoca. |
| **TC-09: Cuota #2 rechazada** | Webhook `rejected` para la cuota #2. | `Cuota #2 == RECHAZADA`, `Pago.estado` sigue `PARCIAL`. |
| **TC-10: Idempotencia ante webhook duplicado** | Dos webhooks `approved` idénticos para el mismo `mp_payment_id`. | Ambos `200 OK`; no se duplican `Avisos` ni la invocación de `confirmar_primera_cuota`. |
| **TC-11: Firma de webhook inválida** | `POST /api/v1/webhooks/mercadopago` con `x-signature` adulterado. | `401 INVALID_MERCADOPAGO_SIGNATURE` sin modificar la base. |
| **TC-12: Pago `pending` / `in_process`** | Webhook con `status = "pending"`. | Cuota y `Pago` siguen `PENDIENTE`; se guardan `mp_payment_id` y `mp_status_detail`. |
| **TC-13: Falla dentro de `confirmar_primera_cuota`** | Webhook `approved` cuota #1 y `confirmar_primera_cuota` lanza error. | Rollback completo (cuota sigue `PENDIENTE`) y `503`. |
| **TC-14: `generar_checkout_cuota` con MercadoPago caído** | `crear_preferencia` falla 3 veces. | Error `MERCADOPAGO_UNAVAILABLE` (`retryable: true`); `mp_preference_id` sin cambios. |

---

## Assumptions

| # | Assumption | Where verified | Risk if wrong |
|---|---|---|---|
| A1 | El pago de una cuota vencida no aplica intereses moratorios automáticos salvo que se defina una tasa en `configuracion`. | Requerimientos 1 y 3 (sin recargo explícito). | Bajo. |
| A2 | Los nombres `generar_checkout_cuota`, `confirmar_primera_cuota` y los métodos de `MercadoPagoClient` se mantienen entre ambos escenarios. | [ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md) | Medio: un cambio debe reflejarse en las specs 06 y 38 a la vez. |

## Open Questions

- ¿El monto en USD de la cuota se convierte a ARS al tipo de cambio oficial/configurado al momento de generar cada preferencia en MercadoPago? *(Se recomienda parametrizar `cotizacion_usd_ars` en la tabla `configuracion` y que la conversión la haga `generar_checkout_cuota` antes de llamar a `crear_preferencia`.)* — movida desde el Escenario 06 v2.0.

## Spec vs Reality Audit Log

| Date | Finding | Action taken |
|---|---|---|
| 2026-11-17 | Especificación creada para soporte de pago de cuotas con `MercadoPago` (Req. 1). | Marcada como `Approved`. |
| 2026-11-30 | Duplicación con el Escenario 06 (webhook, preferencia, reglas de `Pago.estado`) y contradicción en el rechazo (RC-2). | v1.1: este escenario concentra toda la integración con `MercadoPago` ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)): `generar_checkout_cuota` para cualquier cuota, webhook único con reglas unificadas e invocación de `confirmar_primera_cuota`, contrato de `MercadoPagoClient`. Test cases de webhook traídos del 06. |
