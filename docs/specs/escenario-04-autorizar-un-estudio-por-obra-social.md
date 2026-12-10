# WORKFLOW: Escenario 4 – Autorizar un estudio por obra social
**Versión**: 1.4
**Fecha**: 2026-12-10
**Autor**: Workflow Architect
**Estado**: Approved
**Implementa**: `.ai/3-Escenarios.md#Escenario-4`

---

## Símbolos LEL utilizados

| Categoría LEL | Símbolos utilizados |
|---|---|
| **Sujetos** | `Administrativo`, `Paciente` |
| **Objetos** | `Estudio`, `Presupuesto`, `Obra social`, `API de obras sociales`, `Cupón`, `API de cupones`, `Registro de modificaciones`, `Aviso` |
| **Verbos** | `Sacar turno`, `Registrar modificación` *(habilitado si el estudio resulta `Autorizado`)* |
| **Estados** | `Creado`, `Pendiente de autorización`, `Autorizado`, `Rechazado` |

---

## Overview

- **Objetivo**: Registrar la decisión de la `Obra social` (aprobación o rechazo) sobre un `Estudio` con `Presupuesto` emitido y, cuando la `Obra social` lo autoriza, pasar el `Estudio` al estado `Autorizado` y descontar su cobertura (`porcentaje_cobertura`, acumulable con un `Cupón`). Si la cobertura (más cupón opcional) cubre el 100%, se registra el `Pago` como `PAGADO` y se habilita inmediatamente al `Paciente` para `Sacar turno`; si queda saldo pendiente (coseguro), se registra el `Pago` inicial en estado `PENDIENTE` por el saldo restante y se habilita al `Paciente` a elegir cómo abonarlo mediante `MercadoPago` (en 1 pago o en cuotas, con cupón opcional) en el Escenario 6.
- **Contexto**: El `Presupuesto` ya fue emitido y el `Paciente` utiliza una `Obra social` (el `Estudio` se encuentra en `Pendiente de autorización`, o bien el `Paciente` acaba de elegir su `Obra social` desde el estado `Creado` pasando a `Pendiente de autorización`). El `Administrativo` gestiona la autorización con la `Obra social` (o recibe la resolución de la `API de obras sociales`) y carga en el sistema si la `Obra social` autorizó o rechazó el `Estudio`.
- **Recursos**: `Estudio` (`estudio_id`), `Presupuesto`, `Obra social` (`porcentaje_cobertura`), registro `Autorizacion` (`ResultadoAutorizacion`), registro financiero `Pago` (`TipoPago.OBRA_SOCIAL`), `Cupón` opcional acumulable.
- **Episodios**:
  1. El `Administrativo` gestiona la autorización del `Estudio` ante la `Obra social` (previa elección de `Obra social` por el `Paciente` si el `Estudio` estaba en `Creado`).
  2. El `Administrativo` registra el resultado de la decisión de la `Obra social` (`ResultadoAutorizacion.AUTORIZADA` o `ResultadoAutorizacion.RECHAZADA`).
  3. Cuando la `Obra social` aprueba el `Estudio`, el sistema actualiza el `Estudio` al estado `Autorizado` (`EstadoEstudio.AUTORIZADO`); si la `Obra social` lo rechaza, el sistema actualiza el `Estudio` al estado `Rechazado` (`EstadoEstudio.RECHAZADO`).
  4. Cuando el `Estudio` queda `Autorizado`, el sistema calcula `cobertura_obra_social_usd`, eventual `descuento_cupon_usd` y `saldo_pendiente_usd = max(0, total - cobertura - descuento)`. Si `saldo_pendiente_usd == 0`, registra el `Pago` (`TipoPago.OBRA_SOCIAL`, `EstadoPago.PAGADO`) y habilita `Sacar turno`; si `saldo_pendiente_usd > 0`, registra el `Pago` (`TipoPago.OBRA_SOCIAL`, `EstadoPago.PENDIENTE`, `monto_usd = saldo_pendiente_usd`) y notifica al `Paciente` para que elija cómo pagar el saldo pendiente (Escenario 6).

---

## Actors

| Actor | Rol en este workflow |
|---|---|
| `Administrativo` | Sujeto LEL del laboratorio central que gestiona el trámite y carga si la `Obra social` autorizó o rechazó el `Estudio`. |
| `Paciente` | Sujeto LEL que elige tramitar por `Obra social`, recibe la notificación de resolución (`Autorizado` o `Rechazado`) y, si fue autorizado, queda habilitado para `Sacar turno`. |
| `Obra social` / `API de obras sociales` | Objeto LEL que informa el porcentaje de cobertura y autoriza o rechaza el `Estudio`. |
| `router` (`autorizaciones_router`) | Capa HTTP Flask (`POST /api/v1/estudios/{estudio_id}/solicitar-autorizacion` y `POST /api/v1/estudios/{estudio_id}/autorizaciones`). |
| `service` (`economia_service`) | Capa de negocio que valida la máquina de estados (`Creado` -> `Pendiente de autorización` -> `Autorizado` \| `Rechazado`), calcula importes cubiertos y registra `Autorizacion` y `Pago`. |
| `repo` (`economia_repo`, `estudio_repo`, `usuario_repo`) | Capa de acceso a datos SQLAlchemy sobre `estudios`, `presupuestos`, `obras_sociales`, `autorizaciones`, `pagos`, `cupones`, `avisos`. |
| `clients` (`obras_sociales_client`, `cupones_client`, `notificacion_client`) | Clientes HTTP hacia `API de obras sociales`, `API de cupones` (si el paciente acumula cupón con obra social) y servicio de correo/avisos. |
| `PostgreSQL` | Base de datos relacional que asegura atomicidad entre el cambio a `Autorizado` y el registro del `Pago`. |

---

## Prerequisites

- Para que el `Administrativo` registre el resultado de la autorización:
  - El usuario autenticado posee `Usuario.rol == Rol.ADMINISTRATIVO`.
  - El `Estudio` (`estudios.id == estudio_id`) existe, tiene un `Presupuesto` emitido (`estudio.presupuesto is not None`), tiene una `Obra social` asociada (`estudio.obra_social_id is not None`) y se encuentra en `estudio.estado == EstadoEstudio.PENDIENTE_AUTORIZACION` (o en `EstadoEstudio.CREADO` si el administrativo inicia y resuelve el trámite en un mismo acto).
  - Si el `Estudio` estaba en `EstadoEstudio.CREADO` porque el `Paciente` aún no había elegido modalidad, el `Paciente` (o `Administrativo`) selecciona primero la `Obra social`, pasando el `Estudio` a `EstadoEstudio.PENDIENTE_AUTORIZACION`.

---

## Trigger

- **Subflujo A (Elección de Obra social por el Paciente si estaba en `Creado`)**: `POST /api/v1/estudios/{estudio_id}/obra-social` (autenticado como `Paciente` titular, pasa `Estudio` de `Creado` a `Pendiente de autorización`).
- **Flujo Principal (Registro de resolución de la Obra social por el Administrativo)**: El `Administrativo` ingresa el resultado de la gestión con la `Obra social` mediante `POST /api/v1/estudios/{estudio_id}/autorizaciones` (autenticado con rol `administrativo`).

---

## Workflow Tree

### STEP 1: Validación de rol del `Administrativo`, existencia de `Presupuesto`, `Obra social` y estado `Pendiente de autorización`
**Actor**: `router` (`autorizaciones_router`) -> `service` (`economia_service`) -> `repo` (`estudio_repo`, `economia_repo`)
**Action**:
1. Verifica que el usuario autenticado tenga `Usuario.rol == Rol.ADMINISTRATIVO`.
2. Carga el `Estudio` con bloqueo pesimista (`SELECT ... FOR UPDATE`), su `Presupuesto` y su `ObraSocial`.
3. Verifica que `estudio.presupuesto is not None` y `estudio.obra_social is not None`.
4. Verifica que `estudio.estado == EstadoEstudio.PENDIENTE_AUTORIZACION`.
5. Valida que el campo `resultado` del payload sea `"autorizada"` (`ResultadoAutorizacion.AUTORIZADA`) o `"rechazada"` (`ResultadoAutorizacion.RECHAZADA`).
**Timeout**: `2s`
**Input**: `estudio_id`, `resultado` (`"autorizada"` | `"rechazada"`), `codigo_cupon` (opcional), `solicitud_externa_id` (opcional), `usuario_actual`.
**Output on SUCCESS**: `Estudio`, `Presupuesto`, `ObraSocial` y `Autorizacion` pendiente (si existe) -> `GO TO STEP 2`
**Output on FAILURE**:
  - `FAILURE(forbidden)`: El usuario no tiene `Rol.ADMINISTRATIVO` -> `return 403 Forbidden` (`code: "FORBIDDEN_ROLE"`).
  - `FAILURE(not_found)`: `estudio_id` no existe -> `return 404 Not Found` (`code: "ESTUDIO_NO_ENCONTRADO"`).
  - `FAILURE(validation_error)`: El `Estudio` no tiene `Presupuesto` emitido o no tiene `Obra social` asociada, o `resultado` no es `"autorizada"` ni `"rechazada"` -> `return 422 Unprocessable Entity` (`code: "DATOS_AUTORIZACION_INVALIDOS"`).
  - `FAILURE(invalid_state)` / `FAILURE(conflict)`: `estudio.estado != EstadoEstudio.PENDIENTE_AUTORIZACION` (por ejemplo, ya estaba `Autorizado` o `Rechazado`) -> `return 409 Conflict` (`{"ok": false, "error": "El estudio no se encuentra en estado Pendiente de autorización", "code": "ESTADO_ESTUDIO_INVALIDO", "retryable": false}`).

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: Spinner `"Registrando resolución de la obra social..."`.
  - **Operator sees**: Lock transaccional sobre `estudios.id == estudio_id`.
  - **Database**: Lectura `FOR UPDATE` en `estudios`, `presupuestos`, `obras_sociales`, `autorizaciones`.
  - **Logs**: `[economia_service] STEP 1 iniciado estudio_id=<id> resultado=<res> admin_id=<uid>`

---
### STEP 1.5: Resolución en la `API de obras sociales`
**Actor**: `service` (`economia_service`) -> `clients` (`obras_sociales_client`)
**Action**:
1. Si la `Autorizacion` pendiente no tiene `solicitud_externa_id` (la API estaba caída al crearla), se da de alta la solicitud (`POST /solicitudes`).
2. Se consulta la solicitud (`GET /solicitudes/{id}`). Si está `pendiente`, se informa la decisión del `Administrativo` llamando a `urls_simulacion.autorizar` o `urls_simulacion.rechazar` (con `motivo_rechazo`) y se vuelve a consultar.
3. El estado que confirma la API debe coincidir con el `resultado` pedido. Si ya estaba resuelto igual (reintento), se continúa sin volver a simular.
4. Si es autorizada, el `porcentaje_cobertura` que devuelve la API se usa en STEP 2 (si no viene, el de la `Obra social` local).
**Timeout**: `5s`
**Input**: `Estudio`, `Autorizacion` pendiente, `resultado`, `motivo_rechazo`.
**Output on SUCCESS**: `porcentaje_cobertura` confirmado por la API -> `GO TO STEP 2`
**Output on FAILURE**:
  - `FAILURE(transient_external_error)`: API caída -> `return 502 Bad Gateway` (`code: "OBRAS_SOCIALES_API_UNAVAILABLE"`, `retryable: true`); el `Estudio` sigue en `Pendiente de autorización`.
  - `FAILURE(conflict)`: la API tiene la solicitud con el resultado contrario -> `return 409 Conflict` (`code: "RESULTADO_DISTINTO_EN_OBRA_SOCIAL"`).

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: `"Informando la resolución a la obra social..."`.
  - **Database**: `autorizaciones.solicitud_externa_id` se completa si estaba vacío; sin otros cambios.
  - **Logs**: `[economia_service] STEP 1.5 estudio_id=<id> solicitud=<sid> porcentaje_api=<pct>`

---

### STEP 2: Consulta de cobertura a `API de obras sociales` y validación de `Cupón` acumulable (si fue aprobado)
**Actor**: `service` (`economia_service`) -> `clients` (`obras_sociales_client`, `cupones_client`)
**Action**:
- **Rama 2A (`resultado == "rechazada"`)**: No requiere cálculo de pago ni validación de cupón -> pasa directo a `STEP 3`.
- **Rama 2B (`resultado == "autorizada"`)**:
  1. Obtiene `porcentaje_cobertura` de `estudio.obra_social.porcentaje_cobertura` (refrescándolo desde la `API de obras sociales` si está disponible).
  2. Calcula `cobertura_obra_social_usd = round(presupuesto.monto_total_usd * (porcentaje_cobertura / Decimal("100")), 2)`.
  3. Si existe un `Cupón` asignado/aplicado al estudio (`codigo_cupon`), consulta su vigencia en la `API de cupones` (`GET /api/v1/cupones/{codigo}/vigencia`) y verifica que `cupon.paciente_id == estudio.paciente_id` y `cupon.usado == False`. El descuento del cupón se acumula con la cobertura de la obra social:
     - `descuento_cupon_usd = min(presupuesto.monto_total_usd - cobertura_obra_social_usd, round(presupuesto.monto_total_usd * (cupon.descuento_porcentaje / Decimal("100")), 2))`
  4. Calcula `saldo_pendiente_usd = max(Decimal("0.00"), presupuesto.monto_total_usd - cobertura_obra_social_usd - descuento_cupon_usd)`.
     - Si `saldo_pendiente_usd == Decimal("0.00")`: el estudio queda cubierto al 100%, `estado_pago = EstadoPago.PAGADO` y `monto_usd = presupuesto.monto_total_usd - descuento_cupon_usd` (`== cobertura_obra_social_usd`).
     - Si `saldo_pendiente_usd > Decimal("0.00")`: la cobertura actúa como un descuento previo; `estado_pago = EstadoPago.PENDIENTE` y `monto_usd = saldo_pendiente_usd` (coseguro a abonar por el `Paciente` vía Escenario 6).
**Timeout**: `5s`
**Input**: `Estudio`, `Presupuesto`, `ObraSocial`, `codigo_cupon` (opcional).
**Output on SUCCESS**: Importes calculados (`cobertura_obra_social_usd`, `descuento_cupon_usd`, `monto_usd`, `saldo_pendiente_usd`) -> `GO TO STEP 3`
**Output on FAILURE**:
  - `FAILURE(validation_error)`: Se indicó un `codigo_cupon` que no existe, pertenece a otro paciente o no está vigente en la `API de cupones` -> `return 422 Unprocessable Entity` (`code: "CUPON_NO_VIGENTE"`).
  - `FAILURE(transient_external_error)`: Si la `API de cupones` da timeout al validar un cupón provisto -> reintentar 2 veces con backoff `1s`, `2s`; si persiste -> `return 502 Bad Gateway` (`code: "CUPONES_API_UNAVAILABLE", "retryable": true`).

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: `"Calculando cobertura financiera de la obra social..."`.
  - **Operator sees**: Consulta a `API de obras sociales` / `API de cupones` (si aplica).
  - **Database**: Sin modificaciones aún.
  - **Logs**: `[economia_service] STEP 2 estudio_id=<id> cobertura_usd=<cob> descuento_cupon_usd=<desc>`

---

### STEP 3: Persistencia de `Autorizacion`, `Pago` (si fue autorizada) y transición de `EstadoEstudio`
**Actor**: `service` (`economia_service`) -> `repo` (`economia_repo`, `estudio_repo`) -> `PostgreSQL`
**Action**:
1. Actualiza la fila `Autorizacion` pendiente de ese `estudio_id` (o inserta una nueva fila en `autorizaciones` si no existía fila previa):
   - `estudio_id = estudio.id`
   - `resultado = ResultadoAutorizacion.AUTORIZADA` o `ResultadoAutorizacion.RECHAZADA`
   - `registrada_por_id = usuario_actual.id` (`Administrativo`)
   - `solicitud_externa_id = input.solicitud_externa_id` (si se informó)
   - `fecha = func.now()`
2. **Si `resultado == ResultadoAutorizacion.AUTORIZADA`**:
   - Cambia `estudio.estado = EstadoEstudio.AUTORIZADO` (`"Autorizado"`).
   - Registra la modificación en `registro_modificaciones` (`entidad_tipo = 'estudio'`, `entidad_id = estudio.id`, `accion = 'cambio_estado'`, `usuario_id = usuario_actual.id`, `cambios = {"estado": {"anterior": "Pendiente de autorizacion", "nuevo": "Autorizado"}}`).
   - Inserta una fila en `pagos`:
     - `presupuesto_id = presupuesto.id`
     - `tipo = TipoPago.OBRA_SOCIAL`
     - `medio_pago = MedioPago.OBRA_SOCIAL`
     - `estado = EstadoPago.PAGADO` si `saldo_pendiente_usd == 0.00`, o `EstadoPago.PENDIENTE` si `saldo_pendiente_usd > 0.00`
     - `cantidad_cuotas = 1`
     - `monto_usd = monto_usd` (`cobertura_obra_social_usd` si cubre el 100%; `saldo_pendiente_usd` si resta coseguro)
     - `cupon_id = cupon.id if cupon else None`
     - `descuento_cupon_usd = descuento_cupon_usd`
     - `cobertura_obra_social_usd = cobertura_obra_social_usd`
     - `anulado = False`
   - Si se usó `Cupón`, marca `cupon.usado = True`, `cupon.usado_en = func.now()` e invoca a la `API de cupones` (`POST /api/v1/cupones/{codigo}/consumir`) para vencerlo.
3. **Si `resultado == ResultadoAutorizacion.RECHAZADA`**:
   - Cambia `estudio.estado = EstadoEstudio.RECHAZADO` (`"Rechazado"`).
   - Registra la modificación en `registro_modificaciones` (`entidad_tipo = 'estudio'`, `entidad_id = estudio.id`, `accion = 'cambio_estado'`, `usuario_id = usuario_actual.id`, `cambios = {"estado": {"anterior": "Pendiente de autorizacion", "nuevo": "Rechazado"}}`).
   - No inserta fila en `pagos`. *(Nota: también se registra en `registro_modificaciones` el cambio de `obra_social_id` y `estado` cuando el paciente selecciona obra social en el subflujo `/obra-social` desde `Creado`).*
**Timeout**: `5s`
**Input**: `Estudio`, `Presupuesto`, `ResultadoAutorizacion`, importes calculados, `Cupon` (opcional).
**Output on SUCCESS**: `Autorizacion` y `Pago` (si aplica) persistidos -> `GO TO STEP 4`
**Output on FAILURE**:
  - `FAILURE(transient_external_error)`: Si se usó `Cupón` y la `API de cupones` falla al consumirlo tras 2 reintentos -> `GO TO ABORT_CLEANUP` (`return 502 Bad Gateway`).
  - `FAILURE(db_error)` / `FAILURE(timeout)`: Error de escritura en `PostgreSQL` -> `GO TO ABORT_CLEANUP`.

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: `"Guardando estado del estudio y registro financiero..."`.
  - **Operator sees**: `estudios.estado` actualizado a `'Autorizado'` o `'Rechazado'`.
  - **Database**: `autorizaciones.resultado` actualizado; `estudios.estado` en `AUTORIZADO` o `RECHAZADO`; fila en `pagos` (`tipo = 'obra_social'`, `anulado = False`) si fue autorizado.
  - **Logs**: `[economia_repo] STEP 3 estudio_id=<id> nuevo_estado=<estado> pago_id=<pid>`

---

### STEP 4: Notificación (`Aviso` y mail) al `Paciente`
**Actor**: `service` (`economia_service`) -> `repo` (`usuario_repo`) + `clients` (`notificacion_client`)
**Action**:
1. Crea un `Aviso` en la tabla `avisos` para el `Paciente` (`usuario_id = estudio.paciente.usuario_id`):
   - Si `AUTORIZADA` y `saldo_pendiente_usd == 0.00`: `"Su estudio #<id> fue autorizado por la obra social. Ya puede solicitar su turno de extracción."`
   - Si `AUTORIZADA` y `saldo_pendiente_usd > 0.00`: `"Su estudio #<id> fue autorizado por la obra social (cobertura USD <cob>). Queda un saldo pendiente de pago de USD <saldo> para completar desde el portal."`
   - Si `RECHAZADA`: `"Su estudio #<id> fue rechazado por la obra social. Puede presentar una demanda con decisión judicial favorable en PDF para solicitar la reautorización."`
2. Envía el correo electrónico correspondiente al `Paciente` y ejecuta `session.commit()`.
**Timeout**: `4s`
**Input**: `Estudio`, `ResultadoAutorizacion`
**Output on SUCCESS**: Respuesta `200 OK` con el detalle de la autorización y del pago registrado -> `WORKFLOW COMPLETE`
**Output on FAILURE**:
  - `FAILURE(transient_mail_error)`: Si falla el envío de correo SMTP tras 2 reintentos, deja `avisos.enviado = False` para reintento por cola pero confirma la transacción en BD (`session.commit()`) para no revertir una autorización financiera ya aprobada.

**Observable states during this step**:
  - **Customer/Actor (`Administrativo`) sees**: Confirmación `"Autorización registrada: Estudio #<id> ahora en estado <Autorizado|Rechazado>"`.
  - **Actor (`Paciente`) sees**:
    - Si `Autorizado` con saldo `0.00`: Botón `"Sacar turno"` habilitado en la vista de su `Estudio`.
    - Si `Autorizado` con saldo `> 0.00`: Botón `"Pagar saldo pendiente"` en la vista de su `Estudio` para elegir cuotas/cupón y abonar la diferencia en `MercadoPago` (Escenario 6).
    - Si `Rechazado`: Botón `"Cargar demanda judicial (PDF)"` habilitado (Escenario 5).
  - **Database**: Transacción confirmada en `autorizaciones`, `estudios`, `pagos` y `avisos`.
  - **Logs**: `[economia_service] STEP 4 completado estudio_id=<id> estado=<estado>`

---

### ABORT_CLEANUP: Reversión de registro de autorización
**Triggered by**: Fallos en `STEP 3` (error de base de datos o imposibilidad de consumir `Cupón` en `API de cupones`).
**Actions**:
  1. Ejecutar `session.rollback()` revirtiendo los cambios en `pagos`, `cupones`, `autorizaciones` y `estudios.estado` (que vuelve a `EstadoEstudio.PENDIENTE_AUTORIZACION`).
  2. Registrar el error en logs y retornar respuesta HTTP `500` / `502` con `retryable: true`.
**What customer (`Administrativo`) sees**: Mensaje de error indicando que no se pudo registrar la decisión de la obra social; el estudio permanece en `Pendiente de autorización`.
**What operator sees**: Alerta en logs sin pagos huérfanos ni cambios de estado parciales.

---

## State Transitions

```
[Estudio.estado = CREADO]
   |-- (Paciente/Administrativo asocia Obra social con Presupuesto emitido)
   v
[Estudio.estado = PENDIENTE_AUTORIZACION ("Pendiente de autorizacion")]
   |
   |-- (Administrativo registra resultado = AUTORIZADA en STEP 1-4)
   |       --> Autorizacion.resultado = ResultadoAutorizacion.AUTORIZADA ("autorizada")
   |       --> Pago creado (tipo = TipoPago.OBRA_SOCIAL, anulado = False):
   |             - si cobertura + cupón >= presupuesto: estado = PAGADO  -> [Habilita Sacar turno]
   |             - si queda saldo pendiente > 0:       estado = PENDIENTE -> [Paciente paga saldo en Esc. 06]
   |       --> Estudio.estado = EstadoEstudio.AUTORIZADO ("Autorizado")
   |
   |-- (Administrativo registra resultado = RECHAZADA en STEP 1-4)
   |       --> Autorizacion.resultado = ResultadoAutorizacion.RECHAZADA ("rechazada")
   |       --> Sin registro en Pago
   |       --> Estudio.estado = EstadoEstudio.RECHAZADO ("Rechazado") [Habilita Cargar demanda]
   |
   +-- (Fallo en STEP 3 -> ABORT_CLEANUP)
           --> Permanece en Estudio.estado = EstadoEstudio.PENDIENTE_AUTORIZACION
```

---

## Handoff Contracts

### 1. Frontend Administrativo -> Backend (`router` -> `service`)
**Endpoint**: `POST /api/v1/estudios/{estudio_id}/autorizaciones`
**Payload**:
```json
{
  "resultado": "rechazada",
  "motivo_rechazo": "Prestación no incluida en el plan del afiliado",
  "codigo_cupon": null
}
```
- `motivo_rechazo`: obligatorio si `resultado == "rechazada"` (3 a 500 caracteres); se informa a la `API de obras sociales` y al `Paciente`.
- `solicitud_externa_id`: ya no se envía; lo gestiona el sistema con la `API de obras sociales` (STEP 1.5).
**Success response** (`200 OK`):
```json
{
  "ok": true,
  "data": {
    "autorizacion_id": 15,
    "estudio_id": 101,
    "resultado": "autorizada",
    "estado_estudio": "Autorizado",
    "registrada_por_id": 12,
    "pago": {
      "pago_id": 88,
      "presupuesto_id": 33,
      "tipo": "obra_social",
      "estado": "pendiente",
      "monto_usd": "112.00",
      "cobertura_obra_social_usd": "448.00",
      "descuento_cupon_usd": "0.00",
      "saldo_pendiente_usd": "112.00",
      "anulado": false
    }
  }
}
```
**Failure response** (`403` / `404` / `409` / `422` / `502`; incluye `409 RESULTADO_DISTINTO_EN_OBRA_SOCIAL` y `502 OBRAS_SOCIALES_API_UNAVAILABLE` del STEP 1.5):
```json
{
  "ok": false,
  "error": "El estudio no se encuentra en estado Pendiente de autorización",
  "code": "ESTADO_ESTUDIO_INVALIDO",
  "retryable": false
}
```
**Timeout**: `10s`
**ON FAILURE**: Rollback completo mediante `ABORT_CLEANUP`.

---

### 2. Frontend Paciente -> Backend (Selección de Obra social desde estado `Creado`)
**Endpoint**: `POST /api/v1/estudios/{estudio_id}/obra-social`
**Payload**:
```json
{
  "obra_social_rnos": "DEMO-001"
}
```
**Success response** (`200 OK`):
```json
{
  "ok": true,
  "data": {
    "estudio_id": 101,
    "obra_social_id": 5,
    "estado_estudio": "Pendiente de autorizacion",
    "autorizacion_id": 15,
    "resultado_autorizacion": "pendiente"
  }
}
```
**Failure response**:
```json
{
  "ok": false,
  "error": "Solo se puede seleccionar obra social para un estudio en estado Creado",
  "code": "ESTADO_ESTUDIO_INVALIDO",
  "retryable": false
}
```
- El backend vuelve a buscar el RNOS en la `API de obras sociales`, actualiza la `Obra social` local con el % vigente y da de alta la solicitud (`POST /solicitudes`).
- Errores adicionales: `403 FORBIDDEN_ROLE` (el usuario no es `Paciente`), `403 FORBIDDEN_NOT_OWNER` (es paciente pero no titular del estudio), `404 OBRA_SOCIAL_NO_ENCONTRADA` (el RNOS no está en la API), `502 OBRAS_SOCIALES_API_UNAVAILABLE`.
**Timeout**: `5s`
**ON FAILURE**: No modifica el estado del `Estudio`.

### 3. Frontend Administrativo -> Backend (Bandeja de autorizaciones pendientes)
**Endpoint**: `GET /api/v1/autorizaciones/pendientes?dni=<opcional>` (rol `administrativo`, `FORBIDDEN_ROLE` si no)
**Success response** (`200 OK`):
```json
{
  "ok": true,
  "data": [{
    "estudio_id": 101, "es_pompe_urgente": false,
    "paciente_nombre": "Martin Gomez", "paciente_dni": "30111333",
    "obra_social": {"id": 5, "nombre": "OSDE", "porcentaje_cobertura": "80.00"},
    "presupuesto_id": 33, "monto_total_usd": "560.00", "cobertura_estimada_usd": "448.00",
    "autorizacion_id": 15, "solicitud_externa_id": "sol-981", "solicitada_en": "2026-12-01T10:00:00",
    "demanda_id": null
  }]
}
```
- `demanda_id`: `null` en una autorización inicial; con valor si es una reautorización por demanda (Escenario 05, PDF descargable en `GET /api/v1/estudios/{id}/demandas/{demanda_id}/pdf`).
---
### 4. Frontend Paciente -> Backend (Búsqueda de obra social en la API)
**Endpoint**: `GET /api/v1/obras-sociales/buscar?texto=<2..100 caracteres>` (rol `paciente`, `FORBIDDEN_ROLE` si no)
**Success response** (`200 OK`):
`{"ok": true, "data": [{"rnos": "DEMO-001", "nombre": "OSDE", "sigla": "OSDE", "porcentaje_cobertura": "80.00"}]}`
**Failure response**: `422 TEXTO_BUSQUEDA_INVALIDO`, `502 OBRAS_SOCIALES_API_UNAVAILABLE`.

## Cleanup Inventory

| Resource | Created at step | Destroyed by | Destroy method |
|---|---|---|---|
| Actualización/Inserción en `autorizaciones` | STEP 3 | `ABORT_CLEANUP` | `session.rollback()` |
| Inserción en `pagos` (`TipoPago.OBRA_SOCIAL`) | STEP 3 | `ABORT_CLEANUP` | `session.rollback()` |
| Actualización de `estudios.estado` a `AUTORIZADO` o `RECHAZADO` | STEP 3 | `ABORT_CLEANUP` | `session.rollback()` |
| Marcado de `cupones.usado = True` | STEP 3 | `ABORT_CLEANUP` | `session.rollback()` |

---

## Reality Checker Findings

| # | Finding | Severity | Spec section affected | Resolution |
|---|---|---|---|---|
| RC-1 | En `app/src/core/models/economia.py`, `Autorizacion` tiene `estudio_id`, `resultado` (`Enum(ResultadoAutorizacion)`), `registrada_por_id`, `demanda_id` y `solicitud_externa_id`. | Low | STEP 3 | 100% alineado con las columnas de `Autorizacion`. |
| RC-2 | En `app/src/core/models/economia.py`, `Pago` tiene `presupuesto_id`, `tipo` (`TipoPago.OBRA_SOCIAL`), `monto_usd`, `cupon_id`, `descuento_cupon_usd`, `cobertura_obra_social_usd` y `anulado`. | Low | STEP 2 & STEP 3 | Coincidencia exacta con el modelo `Pago`. |
| RC-3 | Según `.ai/2-Glosario_LEL.md` (`Objeto: Cupón`), el `Cupón` *"se acumula con la cobertura de la obra social"*, por lo que `Pago` incluye tanto `cobertura_obra_social_usd` como `descuento_cupon_usd`. | Low | STEP 2 | Contemplada la acumulación en STEP 2. |

---

## Test Cases

| Test | Trigger | Expected behavior |
|---|---|---|
| **TC-01: Happy path obra social autoriza con cobertura parcial (80%)** | `POST /api/v1/estudios/{id}/autorizaciones` con `{"resultado": "autorizada"}` por un `Administrativo` sobre un estudio en `Pendiente de autorización` con cobertura 80% sobre USD 500. | Retorna `200 OK`; `Estudio.estado == EstadoEstudio.AUTORIZADO`; `Autorizacion.resultado == ResultadoAutorizacion.AUTORIZADA`; se crea `Pago` con `tipo = TipoPago.OBRA_SOCIAL`, `estado = EstadoPago.PENDIENTE`, `cobertura_obra_social_usd = 400.00`, `monto_usd = 100.00`, `saldo_pendiente_usd = 100.00`; el turno NO queda habilitado hasta pagar el saldo; se crea `Aviso` informando el saldo pendiente. |
| **TC-01b: Happy path obra social autoriza con cobertura 100%** | `POST /api/v1/estudios/{id}/autorizaciones` con `{"resultado": "autorizada"}` cuando la API confirma cobertura `100%`. | Retorna `200 OK`; `Estudio.estado == EstadoEstudio.AUTORIZADO`; `Pago` con `estado = EstadoPago.PAGADO`, `cobertura_obra_social_usd = 500.00`, `saldo_pendiente_usd = 0.00`; habilita inmediatamente `Sacar turno` y envía `Aviso` correspondiente. |
| **TC-02: Happy path obra social rechaza el estudio** | `POST /api/v1/estudios/{id}/autorizaciones` con `{"resultado": "rechazada"}` por un `Administrativo`. | Retorna `200 OK`; `Estudio.estado == EstadoEstudio.RECHAZADO`; `Autorizacion.resultado == ResultadoAutorizacion.RECHAZADA`; 0 filas creadas en `pagos`; se crea `Aviso` informando el rechazo. |
| **TC-03: Autorización con cupón acumulable con cobertura de obra social** | `POST /api/v1/estudios/{id}/autorizaciones` con `{"resultado": "autorizada", "codigo_cupon": "CUPON20"}` vigente. | Retorna `200 OK`; `Pago` registra tanto `cobertura_obra_social_usd` como `descuento_cupon_usd`; `Cupon.usado == True` y se vence en la `API de cupones`. |
| **TC-04: Paciente selecciona obra social desde estado Creado** | `POST /api/v1/estudios/{id}/obra-social` con `{"obra_social_id": 5}` por el `Paciente` titular. | Retorna `200 OK`; `Estudio.estado` cambia de `Creado` a `Pendiente de autorización` y se crea `Autorizacion` en `PENDIENTE`. |
| **TC-05: Intento de autorizar un estudio en estado inválido (ej. ya Autorizado o Turno sacado)** | `POST /api/v1/estudios/{id}/autorizaciones` cuando `estudio.estado == EstadoEstudio.AUTORIZADO`. | Retorna `409 Conflict` (`code: "ESTADO_ESTUDIO_INVALIDO"`); no duplica el `Pago`. |
| **TC-06: Intento de autorizar por usuario sin rol Administrativo** | `POST /api/v1/estudios/{id}/autorizaciones` invocado por el propio `Paciente` o un `Médico`. | Retorna `403 Forbidden` (`code: "FORBIDDEN_ROLE"`). |

---

## Assumptions

| # | Assumption | Where verified | Risk if wrong |
|---|---|---|---|
| A1 | Cuando la obra social autoriza el estudio, su porcentaje de cobertura se descuenta del presupuesto (como un descuento previo acumulable con cupón). Si cubre el 100% (sola o con cupón), se asume saldado (`EstadoPago.PAGADO`) y habilita `Sacar turno`. Si cubre menos del 100%, el saldo restante (coseguro) debe ser abonado por el `Paciente` en 1 pago o en cuotas vía `MercadoPago` (Escenario 6) antes de habilitar `Sacar turno`. | Decisión de producto (2026-12-10) + Escenario 6 v2.4. | Bajo. |

## Open Questions

- *(Resuelto en v1.4)* Cuando la `Obra social` cubre menos del 100% y el `Cupón` no completa el total, el coseguro queda registrado como `Pago(estado=PENDIENTE)` y el `Paciente` lo abona en 1 pago o en cuotas (pudiendo aplicar un cupón) desde el flujo del Escenario 6 antes de `Sacar turno`.

## Spec vs Reality Audit Log

| Date | Finding | Action taken |
|---|---|---|
| 2026-10-28 | Especificación inicial creada y verificada contra `app/src/core/models/economia.py` y `estudios.py`. | Marcada como `Approved`. |
| 2026-11-17 | Actualizada con auditoría en `registro_modificaciones` sobre `Estudio` y campos `medio_pago`/`estado`/`cantidad_cuotas` en `Pago`. | Actualizada a v1.1. |
| 2026-12-03 | Se agrega la bandeja GET /autorizaciones/pendientes que necesita el front | Actualizada a v1.2 |
| 2026-12-04| Integración completa con la API de obras sociales: búsqueda por el paciente (Handoff 4), selección por RNOS (Handoff 2) y resolución informada a la API mediante las URLs de simulación (STEP 1.5) | Actualizada a v1.3 |
| 2026-12-04 | La bandeja (Handoff 3) expone `demanda_id` para distinguir reautorizaciones del Escenario 05 v2.0 | Nota en v1.3 (sin cambio de versión) |
| 2026-12-04 | `POST /obra-social` devolvía `FORBIDDEN_NOT_OWNER` cuando el rol no era `Paciente`; se corrige a `FORBIDDEN_ROLE` en `web/api/autorizaciones.py` (test `test_seleccionar_obra_social_rol_no_paciente_403`) | Nota en v1.3 (sin cambio de versión) |
| 2026-12-10 | Cobertura parcial de obra social: la cobertura ahora descuenta del presupuesto y, si queda saldo pendiente (`> 0`), crea el `Pago` en estado `PENDIENTE` para que el paciente elija cómo abonar la diferencia en el Escenario 6 (en 1 pago o cuotas con MercadoPago y cupón opcional) antes de habilitar `Sacar turno`. Solo habilita turno directo si cubre el 100%. | Actualizada a v1.4 |