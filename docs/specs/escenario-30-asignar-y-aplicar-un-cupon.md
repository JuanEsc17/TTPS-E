# WORKFLOW: Escenario 30 – Asignar y aplicar un cupón
**Versión**: 2.1
**Fecha**: 2026-12-03
**Autor**: Workflow Architect
**Estado**: Approved
**Implementa**: `.ai/3-Escenarios.md#Escenario-30`
**Frontera con el Escenario 06**: la **aplicación** del `Cupón` al pagar (validar vigencia, descontar antes de prorratear, consumirlo al confirmarse la cuota #1) está especificada e implementada en el [Escenario 06](./escenario-06-pagar-un-estudio-particular.md) (STEP 2 y STEP 4). Este escenario especifica la **asignación** del `Cupón` (`Gerente médico` -> `Médico` -> `Paciente`) y las consultas que necesitan los tres actores. Misma partición que el [ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md) entre el 06 y el 38.

---

## Símbolos LEL utilizados

| Categoría LEL | Símbolos utilizados |
|---|---|
| **Sujetos** | `Gerente médico`, `Médico`, `Paciente` |
| **Objetos** | `Cupón`, `API de cupones`, `Aviso`, `Estudio` *(vínculo médico-paciente)* |
| **Verbos** | `Pagar presupuesto` *(Escenario 06, donde se aplica el cupón)* |
| **Estados** | *(No modifica `EstadoEstudio`.)* |

---

## Overview

- **Objetivo**: Que el `Gerente médico` entregue un `Cupón` a un `Médico`, que el `Médico` lo entregue a uno de sus `Pacientes`, y que el `Paciente` pueda verlo para aplicarlo al pagar su `Estudio` (Escenario 06).
- **Contexto**: Existe un `Cupón` creado por el `Gerente médico` (Escenario 29) en la tabla `cupones` y en la `API de cupones`. Según la entrevista (`.ai/1-Entrevista.md`, líneas 362-366): *"Hay un gerente médico que puede asignar a los médicos directamente los cupones […] Y después el médico se los va a asignar al paciente que quiera asignárselo. Tiene una cantidad limitada"*.
- **Recursos**: `cupones`, `medicos`, `pacientes`, `estudios`, `avisos`, `API de cupones` (`asignar_cupon_a_medico`, `asignar_cupon_a_paciente`).
- **Episodios** (`.ai/3-Escenarios.md#Escenario-30`):
  1. El `Médico` asigna el `Cupón` al `Paciente` (previamente el `Gerente médico` lo asignó al `Médico`). *(Este escenario.)*
  2. El `Paciente` aplica el `Cupón` al iniciar el pago. *(Escenario 06, STEP 2.)*
  3. El sistema consulta a la `API de cupones` si está vigente. *(Escenario 06, STEP 2.)*
  4. El sistema aplica el descuento antes de generar las cuotas. *(Escenario 06, STEP 2.)*
  5. Al confirmarse el pago, el sistema avisa a la `API de cupones` para que venza. *(Escenario 06, STEP 4.)*

### Recorrido del `Cupón` (`API_Cupones.md`)

| Estado en la `API de cupones` | Estado local derivado (`cupones`) | Se llega por |
|---|---|---|
| `disponible` | `medico_id IS NULL`, `paciente_id IS NULL`, `usado = False` | Escenario 29 |
| `medico` | `medico_id` informado, `paciente_id IS NULL` | Flujo A (este escenario) |
| `paciente` | `paciente_id` informado, `usado = False` | Flujo B (este escenario) |
| `usado` | `usado = True` | Escenario 06, STEP 4 |
| *(vencido)* | `vigente_hasta < now()` y `usado = False` | Paso del tiempo (30 días, `API_Cupones.md`) |

---

## Actors

| Actor | Rol en este workflow |
|---|---|
| `Gerente médico` | Sujeto LEL. Asigna uno de sus cupones `disponible` a un `Médico`. |
| `Médico` | Sujeto LEL. Asigna uno de sus cupones a un `Paciente` que atiende. Un `Gerente médico` también es `Médico` (`Medico` con `Rol.GERENTE_MEDICO`) y puede asignar a sus pacientes. |
| `Paciente` | Sujeto LEL. Recibe el `Aviso` y consulta sus cupones para aplicarlos al pagar (Escenario 06). |
| `router` (`cupones_bp`, `pacientes_bp`) | Capa HTTP Flask. |
| `service` (`cupon_service`) | Reglas de asignación, vínculo médico-paciente, coordinación con la `API de cupones` y atomicidad. |
| `repo` (`cupon_repo`) | Acceso a `cupones`, `medicos`, `pacientes`, `estudios`, `avisos`. Lectura con `SELECT ... FOR UPDATE` sobre el `Cupón` al asignar. |
| `clients` (`cupones_client`) | `asignar_cupon_a_medico`, `asignar_cupon_a_paciente`. |

---

## Prerequisites

- Flujo A: sesión activa con `Rol.GERENTE_MEDICO` y perfil `Medico` (con `matricula`).
- Flujo B: sesión activa con `Rol.MEDICO` o `Rol.GERENTE_MEDICO` y perfil `Medico`.
- Consultas: `Rol.GERENTE_MEDICO`/`Rol.MEDICO` (`GET /cupones`), `Rol.GERENTE_MEDICO` (`GET /cupones/medicos`) o `Rol.PACIENTE` (`GET /pacientes/mi-perfil/cupones`).- **Identificadores enviados a la `API de cupones`** (la API guarda strings y no los verifica, `API_Cupones.md`): gerente y médico = `Medico.matricula` (como el Escenario 29); paciente = `str(Paciente.id)` (como el canje del Escenario 06). Deben ser los mismos en los tres escenarios o el canje del 06 falla.

---

## Trigger

1. **Flujo A**: `POST /api/v1/cupones/{cupon_id}/asignar-medico`, body `{"medico_id": <int>}`.
2. **Flujo B**: `POST /api/v1/cupones/{cupon_id}/asignar-paciente`, body `{"paciente_id": <int>}`.
3. **Consultas**: `GET /api/v1/cupones`, `GET /api/v1/cupones/medicos` y `GET /api/v1/pacientes/mi-perfil/cupones`.

---

## Workflow Tree

### STEP A1: Validación de la asignación a médico
**Actor**: `router` -> `service` (`cupon_service.asignar_cupon_a_medico`) -> `repo`
**Action** (en este orden):
1. Rol `GERENTE_MEDICO` (decorador). Perfil `Medico` del gerente.
2. `medico_id` es entero positivo (sin `bool`).
3. Carga el `Cupón` con `FOR UPDATE`. Debe existir y `cupon.gerente_id == gerente.id`.
4. El `Cupón` debe estar `disponible`: `medico_id IS NULL`, `paciente_id IS NULL`, `usado = False` y `vigente_hasta` no vencido.
5. El `Medico` destino debe existir.
**Timeout**: `2s`
**Output on SUCCESS**: `Cupón`, `gerente`, `medico` -> `GO TO STEP A2`
**Output on FAILURE**:
  - `FAILURE(unauthenticated)` -> `401`.
  - `FAILURE(forbidden_role)`: rol distinto de `GERENTE_MEDICO` -> `403 FORBIDDEN_ROLE`.
  - `FAILURE(validation_error)`: `medico_id` faltante o no entero -> `422 MEDICO_ID_INVALIDO`.
  - `FAILURE(not_found)`: cupón inexistente -> `404 CUPON_NO_ENCONTRADO`; médico inexistente -> `404 MEDICO_NO_ENCONTRADO`.
  - `FAILURE(forbidden)`: el cupón es de otro gerente -> `403 CUPON_NO_PERTENECE_AL_GERENTE`.
  - `FAILURE(conflict)`: ya asignado, usado o vencido -> `409 CUPON_NO_DISPONIBLE`.
  - Ninguna de estas fallas llama a la `API de cupones`.

**Observable states**: Gerente ve `"Asignando cupón…"`. Database: lectura `FOR UPDATE` sobre `cupones`. Logs: `[cupon_service] step=A1_validacion cupon_id=<id> medico_id=<mid>`.

### STEP A2: Asignación en la `API de cupones` y persistencia
**Actor**: `service` -> `clients` (`cupones_client.asignar_cupon_a_medico`) -> `repo` -> `PostgreSQL`
**Action**:
1. `asignar_cupon_a_medico(gerente_id=gerente.matricula, medico_id=medico.matricula, codigo=cupon.codigo)`. **Sin reintentos automáticos** (escritura; `API_Cupones.md`: *"No repetir escrituras automáticamente ante timeout"*).
2. `cupon.medico_id = medico.id` y `session.commit()`.
3. Responde `200 OK` con el cupón serializado.
**Timeout**: `8s`
**Output on FAILURE**:
  - `FAILURE(connection)`: sin conexión o timeout -> `503 CUPONES_API_NO_DISPONIBLE` (`retryable: true`). Log `WARNING` *posible asignación aplicada* (la API pudo procesarla).
  - `FAILURE(external_5xx)` -> `502 CUPONES_API_NO_DISPONIBLE` (`retryable: true`).
  - `FAILURE(external_auth)`: `401` de la API -> `502 CUPONES_API_CONFIGURACION`.
  - `FAILURE(external_rejected)`: otro `4xx` -> `502 CUPONES_API_RECHAZO`.
  - `FAILURE(db_error)` después de que la API asignó -> `ABORT_CLEANUP`.

**Observable states**: Gerente ve el cupón como *"Asignado a Dr./Dra. <apellido>"*. Database: `cupones.medico_id`. Logs: `[cupon_service] step=A2_asignado cupon_id=<id> medico_id=<mid>`.

### STEP B1: Validación de la asignación a paciente
**Actor**: `router` -> `service` (`cupon_service.asignar_cupon_a_paciente`) -> `repo`
**Action** (en este orden):
1. Rol `MEDICO` o `GERENTE_MEDICO` (decorador). Perfil `Medico` del usuario.
2. `paciente_id` es entero positivo (sin `bool`).
3. Carga el `Cupón` con `FOR UPDATE`. Debe existir y `cupon.medico_id == medico_actual.id`.
4. El `Cupón` debe estar asignado al médico y libre: `paciente_id IS NULL`, `usado = False`, `vigente_hasta` no vencido.
5. El `Paciente` debe existir.
6. **Vínculo médico-paciente**: `paciente.medico_id == medico_actual.id` **o** existe un `Estudio` con `paciente_id == paciente.id` y `medico_id == medico_actual.id`.
7. **Un cupón por paciente** (`API_Cupones.md`: *"Si el paciente ya tiene un cupón en el grupo, incluso usado: 409"*): no existe ningún `Cupón` local con `paciente_id == paciente.id`, esté usado o no.
**Timeout**: `2s`
**Output on FAILURE**:
  - `FAILURE(unauthenticated)` -> `401`.
  - `FAILURE(forbidden_role)` -> `403 FORBIDDEN_ROLE`.
  - `FAILURE(validation_error)` -> `422 PACIENTE_ID_INVALIDO`.
  - `FAILURE(not_found)` -> `404 CUPON_NO_ENCONTRADO` / `404 PACIENTE_NO_ENCONTRADO`.
  - `FAILURE(forbidden)`: el cupón no está asignado a este médico -> `403 CUPON_NO_PERTENECE_AL_MEDICO`; el paciente no está vinculado -> `403 PACIENTE_NO_VINCULADO`.
  - `FAILURE(conflict)`: cupón con paciente, usado o vencido -> `409 CUPON_NO_DISPONIBLE`; paciente con un cupón previo -> `409 PACIENTE_YA_TIENE_CUPON`.
  - Ninguna de estas fallas llama a la `API de cupones`.

**Observable states**: Médico ve `"Asignando cupón…"`. Logs: `[cupon_service] step=B1_validacion cupon_id=<id> paciente_id=<pid>`.

### STEP B2: Asignación en la `API de cupones`, aviso y persistencia
**Actor**: `service` -> `clients` (`cupones_client.asignar_cupon_a_paciente`) -> `repo` -> `PostgreSQL`
**Action**:
1. `asignar_cupon_a_paciente(medico_id=medico.matricula, paciente_id=str(paciente.id), codigo=cupon.codigo)`. Sin reintentos automáticos.
2. `cupon.paciente_id = paciente.id`.
3. Crea un `Aviso` (`CanalAviso.APP`) para `paciente.usuario_id`: *"Tenés un cupón de descuento del <X>% para el pago de tu estudio. Lo vas a encontrar al momento de pagar."* **El aviso no incluye el código del cupón** (el código es canjeable; el paciente lo ve en `GET /pacientes/mi-perfil/cupones`, autenticado).
4. `session.commit()` y responde `200 OK`.
**Timeout**: `8s`
**Output on FAILURE**:
  - `FAILURE(external_conflict)`: la API responde `409` (el paciente ya tiene un cupón en el grupo) -> `409 PACIENTE_YA_TIENE_CUPON`, sin cambios locales.
  - Conexión / `5xx` / `401` / otro `4xx` -> mismos códigos que STEP A2. Sin cambios locales ni `Aviso`.
  - `FAILURE(db_error)` después de que la API asignó -> `ABORT_CLEANUP`.

**Observable states**: Médico ve el cupón como *"Asignado a <nombre apellido>"*. Paciente ve el `Aviso` en su campana. Database: `cupones.paciente_id`, fila en `avisos`. Logs: `[cupon_service] step=B2_asignado cupon_id=<id> paciente_id=<pid>` (sin el código).

### STEP C: Consultas
1. `GET /api/v1/cupones` (`GERENTE_MEDICO`, `MEDICO`):
   - `GERENTE_MEDICO`: los cupones que creó (`gerente_id == gerente.id`) **y** los asignados a él como médico.
   - `MEDICO`: los asignados a él (`medico_id == medico.id`).
   - Cada ítem incluye `estado` derivado: `usado` > `vencido` > `paciente` > `medico` > `disponible` (se evalúa en ese orden).
   - Orden: `id` descendente.
2. `GET /api/v1/pacientes/mi-perfil/cupones` (`PACIENTE`): sus cupones con `usado = False`, con `codigo`, `descuento_porcentaje` y `vigente_hasta`. Respuesta con `Cache-Control: private, no-store`.
3. `GET /api/v1/cupones/medicos` (`GERENTE_MEDICO`): todos los `Médicos` (incluido el propio `Gerente médico`) para elegir el destino del Flujo A. Cada ítem: `id`, `nombre`, `apellido`, `matricula` y `es_usuario_actual` (`true` solo para el perfil `Medico` del usuario autenticado; el front lo usa para saber qué cupones en estado `medico` puede pasar a un `Paciente`). Orden: `apellido`, `nombre`.
**Output on FAILURE**: `401` sin sesión; `403 FORBIDDEN_ROLE` con otro rol.

---

### ABORT_CLEANUP: La API asignó pero el commit local falló
**Triggered by**: `FAILURE(db_error)` en STEP A2 o B2.
**Actions**:
1. `session.rollback()` (revierte `cupones.medico_id`/`paciente_id` y el `Aviso`).
2. Log `CRITICAL` `VOUCHER_DESYNC_ALERT cupon_id=<id> paso=<A2|B2>` para conciliación manual: la `API de cupones` no ofrece desasignar.
3. Responde `500 DB_ERROR` (`retryable: true`). Un reintento del mismo request vuelve a llamar a la API, que puede responder `4xx` porque el cupón ya cambió de estado allá; queda registrado por la alerta.
**What actor sees**: *"No se pudo completar la asignación. Intente nuevamente."*

---

## State Transitions

```
Cupon (cupones / API de cupones):
  [disponible] -- STEP A (gerente -> médico) --> [medico]
  [medico]     -- STEP B (médico -> paciente) --> [paciente]
  [paciente]   -- Escenario 06 STEP 4 (canje) --> [usado]
  [cualquiera no usado] -- vigente_hasta < now --> [vencido]
```

---

## Handoff Contracts

### 1. Gerente -> Backend: asignar a médico
**Endpoint**: `POST /api/v1/cupones/{cupon_id}/asignar-medico`
**Payload**: `{ "medico_id": 12 }`
**Success** (`200 OK`):
```json
{
  "ok": true,
  "data": {
    "id": 105, "codigo": "53399388", "qr_url": null, "descuento_porcentaje": 20.0,
    "gerente_id": 4, "medico_id": 12, "paciente_id": null,
    "usado": false, "usado_en": null, "vigente_hasta": "2026-12-31T23:59:59",
    "estado": "medico"
  }
}
```
**Failure**: `{"ok": false, "error": "...", "code": "CUPON_NO_DISPONIBLE", "retryable": false}`

### 2. Médico -> Backend: asignar a paciente
**Endpoint**: `POST /api/v1/cupones/{cupon_id}/asignar-paciente`
**Payload**: `{ "paciente_id": 45 }`
**Success** (`200 OK`): mismo formato, con `paciente_id: 45` y `estado: "paciente"`.

### 3. Gerente/Médico -> Backend: listar cupones
**Endpoint**: `GET /api/v1/cupones`
**Success** (`200 OK`): `{ "ok": true, "data": [ <cupón serializado con estado>, ... ] }`

### 4. Paciente -> Backend: mis cupones
**Endpoint**: `GET /api/v1/pacientes/mi-perfil/cupones`
**Success** (`200 OK`):
```json
{ "ok": true, "data": [ { "id": 105, "codigo": "53399388", "descuento_porcentaje": 20.0, "vigente_hasta": "2026-12-31T23:59:59" } ] }
```
### 5. Gerente -> Backend: médicos asignables
**Endpoint**: `GET /api/v1/cupones/medicos`
**Success** (`200 OK`):
```json
{
  "ok": true,
  "data": [
    { "id": 4, "nombre": "Ana", "apellido": "García", "matricula": "MP-G1", "es_usuario_actual": true },
    { "id": 12, "nombre": "Luis", "apellido": "Pérez", "matricula": "MP-A1", "es_usuario_actual": false }
  ]
}
```
**Failure**: `401` sin sesión; `403 FORBIDDEN_ROLE` con otro rol.

### 6. Backend -> `API de cupones` (`API_Cupones.md`)
| Operación | Body | Éxito | Errores relevantes |
|---|---|---|---|
| `POST /asignar_cupon_a_medico` | `{p_gerente_id, p_medico_id, p_codigo}` | `true` | `400`/`404` estado o actor no corresponde |
| `POST /asignar_cupon_a_paciente` | `{p_medico_id, p_paciente_id, p_codigo}` | `true` | `409` el paciente ya tiene un cupón en el grupo |

---

## Cleanup Inventory

| Resource | Created at step | Destroyed by | Destroy method |
|---|---|---|---|
| Asignación en la `API de cupones` | A2 / B2 | — | No se puede deshacer: `VOUCHER_DESYNC_ALERT` para conciliación manual |
| `cupones.medico_id` / `cupones.paciente_id` | A2 / B2 | `ABORT_CLEANUP` | `session.rollback()` |
| Fila en `avisos` | B2 | `ABORT_CLEANUP` | `session.rollback()` |

---

## Reality Checker Findings

| # | Finding | Severity | Spec section affected | Resolution |
|---|---|---|---|---|
| RC-1 | La v1.1 especificaba la aplicación del cupón con consumo **antes** de persistir el pago, contradiciendo el Anexo de la entrevista (*"se consume al confirmarse el pago inicial / primera cuota vía webhook"*) y el Escenario 06. | High | Overview, STEPs 2-5 v1.1 | v2.0: la aplicación remite al Escenario 06. |
| RC-2 | La v1.1 usaba endpoints de la `API de cupones` que no existen (`/external/vouchers/{codigo}/vigencia`, `/consumir`, `/restaurar`). | High | Handoff 3 v1.1 | v2.0: solo `asignar_cupon_a_medico` y `asignar_cupon_a_paciente` (`API_Cupones.md`). No existe desasignar ni restaurar. |
| RC-3 | La `API de cupones` rechaza con `409` asignar un segundo cupón al mismo paciente, aunque el primero esté usado. | Medium | STEP B1, B2 | Regla local `PACIENTE_YA_TIENE_CUPON` antes de llamar a la API, y mapeo del `409` externo. |
| RC-4 | Los códigos de error de la API difieren entre Escenario 29 (`CUPONES_API_NO_DISPONIBLE`) y 06 (`CUPONES_API_UNAVAILABLE`). | Low | STEP A2, B2 | Este escenario vive en `cupon_service` y usa los del 29. Unificar en una revisión posterior. |

---

## Test Cases

| Test | Trigger | Expected behavior |
|---|---|---|
| **TC-01** Asignar a médico (happy path) | Gerente, cupón disponible, médico existente. | `200`; `medico_id` guardado; API llamada con matrículas y código; `estado = "medico"`. |
| **TC-02** Rol no autorizado | Sin token / médico / paciente en `asignar-medico`. | `401` / `403 FORBIDDEN_ROLE`; API no llamada. |
| **TC-03** Cupón de otro gerente | | `403 CUPON_NO_PERTENECE_AL_GERENTE`. |
| **TC-04** Cupón no disponible | Ya con médico / usado / vencido. | `409 CUPON_NO_DISPONIBLE`; API no llamada. |
| **TC-05** Inexistentes | Cupón o médico inexistente. | `404 CUPON_NO_ENCONTRADO` / `404 MEDICO_NO_ENCONTRADO`. |
| **TC-06** `medico_id` inválido | `null`, `"x"`, `true`, `0`. | `422 MEDICO_ID_INVALIDO`. |
| **TC-07** API caída | Conexión / `5xx`. | `503`/`502 CUPONES_API_NO_DISPONIBLE`, `retryable`; sin cambios locales. |
| **TC-08** API rechaza | `4xx`. | `502 CUPONES_API_RECHAZO`; sin cambios locales. |
| **TC-09** Falla el commit tras asignar en la API | | `500 DB_ERROR`; `VOUCHER_DESYNC_ALERT`; sin cambios locales. |
| **TC-10** Asignar a paciente (happy path) | Médico titular, paciente propio. | `200`; `paciente_id` guardado; API con `str(paciente.id)`; `Aviso` APP **sin el código**. |
| **TC-11** Gerente como médico | Gerente con un cupón asignado a sí mismo y paciente propio. | `200`. |
| **TC-12** Vínculo por estudio | Paciente de otro médico con un `Estudio` del médico actual. | `200`. |
| **TC-13** Cupón de otro médico | | `403 CUPON_NO_PERTENECE_AL_MEDICO`. |
| **TC-14** Paciente no vinculado | | `403 PACIENTE_NO_VINCULADO`. |
| **TC-15** Cupón no disponible para paciente | Con paciente / usado / vencido. | `409 CUPON_NO_DISPONIBLE`. |
| **TC-16** Paciente ya tiene cupón | Cupón previo usado (local). | `409 PACIENTE_YA_TIENE_CUPON`; API no llamada. |
| **TC-17** `409` de la API | | `409 PACIENTE_YA_TIENE_CUPON`; sin cambios locales ni aviso. |
| **TC-18** Inexistentes / rol | Paciente inexistente; administrativo o paciente. | `404 PACIENTE_NO_ENCONTRADO` / `403 FORBIDDEN_ROLE`. |
| **TC-19** API caída al asignar a paciente | | `502`/`503`; sin cambios ni aviso. |
| **TC-20** Listar como gerente | | Ve los suyos con `estado` derivado. |
| **TC-21** Listar como médico | | Solo los asignados a él. |
| **TC-22** Listar como paciente | `GET /cupones`. | `403 FORBIDDEN_ROLE`. |
| **TC-23** Mis cupones | Paciente. | Solo los suyos no usados, con código; `Cache-Control: private, no-store`. |
| **TC-24** Listar médicos asignables | Gerente. | `200`; incluye a todos los médicos; solo el propio perfil con `es_usuario_actual = true`. |
| **TC-25** Médicos asignables solo gerente | Médico / paciente. | `403 FORBIDDEN_ROLE`. |

---

## Assumptions

| # | Assumption | Where verified | Risk if wrong |
|---|---|---|---|
| A1 | El vínculo médico-paciente es "lo dio de alta" (`pacientes.medico_id`) o "tiene un estudio suyo" (`estudios.medico_id`). Los médicos autorizados a ver la historia clínica (Escenario 40) **no** cuentan. | Entrevista: *"el médico se los va a asignar al paciente que quiera"* (sus pacientes). | Bajo: ampliarlo es agregar una condición. |
| A2 | Identificadores para la `API de cupones`: matrícula (gerente/médico) y `str(paciente.id)` (paciente). | Escenario 29 (`gerente.matricula`) y Escenario 06 (`canjear_cupon(str(paciente.id))`). | Alto si cambia en uno solo: el canje del 06 falla. |
| A3 | El paciente ve el código del cupón dentro de la app (`mi-perfil/cupones`), no en el aviso. El PDF con QR queda fuera de alcance (*"si no, lo pueden hacer con un código numérico y listo"*, entrevista línea 367). | Entrevista líneas 365-367. | Bajo. |

## Open Questions

- ¿El cupón puede usarse en un estudio con obra social? El glosario dice *"se acumula con la cobertura de la obra social"*, pero la entrevista dice que el estudio autorizado por obra social se asume *"autorizado y pagado"* (línea 295). Pendiente de consulta al cliente; no afecta la asignación.

## Spec vs Reality Audit Log

| Date | Finding | Action taken |
|---|---|---|
| 2026-10-28 | Especificación inicial creada. | Aprobada. |
| 2026-11-17 | Adaptada al pago en cuotas con `MercadoPago` (Esc. 06 v2.0). | Actualizada a v1.1. |
| 2026-12-01 | RC-1 a RC-4: la aplicación duplicaba (y contradecía) al Escenario 06; endpoints de la API inexistentes; regla de un cupón por paciente; códigos de error. | v2.0: alcance reducido a la asignación y consultas; aplicación remitida al 06; endpoints y reglas según `API_Cupones.md`. |
| 2026-12-03 | El `Gerente médico` no tenía cómo listar `Médicos` para elegir el destino del Flujo A (`GET /medicos` es exclusivo de `Rol.PACIENTE`, Escenario 40). | v2.1: se agrega `GET /cupones/medicos` (STEP C.3, Handoff 5, TC-24/TC-25) con `es_usuario_actual`. |