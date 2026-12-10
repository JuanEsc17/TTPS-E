# WORKFLOW: Escenario 6 – Pagar un estudio particular
**Versión**: 2.4
**Fecha**: 2026-12-10
**Autor**: Workflow Architect
**Estado**: Approved
**Implementa**: `.ai/3-Escenarios.md#Escenario-6`
**Frontera con el Escenario 38**: [ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md) — toda la integración con la `API de MercadoPago` (cliente, preferencias, webhook) se especifica en el [Escenario 38](./escenario-38-pagar-cuota-con-mercadopago.md).

---

## Símbolos LEL utilizados

| Categoría LEL | Símbolos utilizados |
|---|---|
| **Sujetos** | `Paciente`, `Administrativo` *(consulta posterior de cuotas)* |
| **Objetos** | `Estudio`, `Presupuesto`, `API de MercadoPago`, `Cuota`, `Cupón`, `API de cupones`, `Registro de modificaciones`, `Aviso` |
| **Verbos** | `Pagar presupuesto`, `Pagar cuota`, `Sacar turno` *(habilitado al confirmarse pago único o cuota 1)*, `Registrar modificación` |
| **Estados** | `Creado` *(permanece en `Creado` con pago vigente hasta que el paciente ejecuta `Sacar turno` y pasa a `Turno sacado`)* |

---

## Overview

- **Objetivo**: Iniciar el pago del `Presupuesto` de un `Estudio` —ya sea particular (`EstadoEstudio.CREADO`) o el **saldo restante / coseguro** de un estudio autorizado con cobertura parcial de `Obra social` (`EstadoEstudio.AUTORIZADO`)— en **un solo pago o en cuotas**, aplicando opcionalmente un `Cupón` de descuento validado contra la `API de cupones` (acumulable con la cobertura de la obra social), generando el registro financiero en `pagos` y el cronograma en `cuotas`, y aplicar los efectos de negocio cuando se confirma el pago único o la primera `Cuota` (habilitar `Sacar turno`).
- **Contexto**: El `Paciente` realiza el `Estudio` de forma particular, el `Estudio` se encuentra en estado `Creado` (`EstadoEstudio.CREADO`) y cuenta con su `Presupuesto` emitido por el `Administrativo`. Conforme al [ADR-001](../ADRs/ADR-001-pagos-en-cuotas-mercadopago.md), el cobro se hace con la `API de MercadoPago` admitiendo `cantidad_cuotas >= 1` (por ejemplo `1, 3, 6, 12`). Conforme al [ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md), este escenario **no habla directamente con MercadoPago**: para cobrar la cuota #1 invoca la operación `generar_checkout_cuota` del Escenario 38, y el webhook del Escenario 38 invoca `confirmar_primera_cuota` (definida acá) cuando esa cuota se aprueba. Si el `Paciente` perdió un pago previo por acumular 5 ausencias (`Pago.anulado == True`), puede iniciar un nuevo plan de pago.
- **Recursos**: `Estudio` en estado `Creado`, `Presupuesto` emitido, tabla `pagos`, tabla `cuotas`, `Cupón` opcional (Escenario 30), `API de cupones`, operación `generar_checkout_cuota` y webhook del Escenario 38, tabla `registro_modificaciones`.
- **Episodios**:
  1. El `Paciente` selecciona el pago particular para su `Estudio` con `Presupuesto` emitido, elige si abona en 1 pago o en `N` `Cuotas` (ej. `1, 3, 6, 12`) y opcionalmente ingresa un `Cupón`.
  2. El sistema valida la vigencia del `Cupón` en la `API de cupones` (sin consumirlo todavía), calcula el monto neto y crea el registro `Pago` (`estado = PENDIENTE`) y las `N` filas en `cuotas`, y solicita al Escenario 38 el checkout de `MercadoPago` para la cuota #1 (o el pago único).
  3. El `Paciente` completa el pago en el checkout de `MercadoPago` *(Escenario 38)*.
  4. Cuando el webhook del Escenario 38 confirma la cuota #1 como aprobada, este escenario consume el `Cupón` en la `API de cupones` (si aplicó), reinicia `estudio.ausencias = 0` si correspondía (registrándolo en `registro_modificaciones`), avisa al `Paciente` y lo habilita para `Sacar turno` (Escenario 7).

---

## Actors

| Actor | Rol en este workflow |
|---|---|
| `Paciente` | Sujeto LEL que elige modalidad (1 pago o `N` cuotas), aplica un `Cupón` opcional y completa el pago en `MercadoPago`. |
| `API de cupones` | Objeto LEL externo que valida la vigencia del `Cupón` y lo vence cuando el pago es confirmado. |
| `Escenario 38` (`generar_checkout_cuota`, webhook) | Dueño de toda la integración con la `API de MercadoPago` ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)). Crea la preferencia de la cuota #1 y, al confirmarse, invoca `confirmar_primera_cuota`. |
| `router` (`pagos_router`) | Capa HTTP Flask: `POST /api/v1/estudios/{estudio_id}/pagos`. |
| `service` (`economia_service`, `auditoria_service`) | Capa de negocio que arma el plan de `Cuotas`, valida el `Cupón`, coordina con el Escenario 38 y aplica los efectos de la cuota #1 (`confirmar_primera_cuota`). |
| `repo` (`economia_repo`, `estudio_repo`, `auditoria_repo`, `usuario_repo`) | Capa de acceso a datos SQLAlchemy sobre `estudios`, `presupuestos`, `pagos`, `cuotas`, `cupones`, `registro_modificaciones`, `avisos`. |
| `clients` (`cupones_client`) | Cliente HTTP (`httpx`) hacia la `API de cupones`. *(`mercadopago_client` lo usa solo el Escenario 38.)* |
| `PostgreSQL` | Base de datos relacional que garantiza integridad transaccional del `Pago` y su plan de `Cuotas`. |

---

## Prerequisites

- El usuario autenticado tiene `Usuario.rol == Rol.PACIENTE`, `debe_cambiar_password == False` y es titular del `Estudio` (`estudio.paciente.usuario_id == usuario_actual.id`).
- El `Estudio` (`estudios.id == estudio_id`) existe y está en `estudio.estado in (EstadoEstudio.CREADO, EstadoEstudio.AUTORIZADO)`. En `AUTORIZADO`, descuenta la `cobertura_obra_social_usd` aprobada en el Escenario 4 (y cualquier descuento de cupón ya consumido en la autorización) y cobra únicamente el saldo restante.
- Existe un `Presupuesto` emitido para el `Estudio` (`estudio.presupuesto is not None`).
- No existe ningún registro en `pagos` para ese `presupuesto_id` con `anulado == False` y `estado in (EstadoPago.PAGADO, EstadoPago.PARCIAL)`. (Si existía un `Pago` previo en estado `PENDIENTE` o `RECHAZADO` de un checkout abandonado o fallido, puede reemplazarse o reintentarse).
- El modelo `Pago` extendido, la tabla `cuotas` y los enums `EstadoPago`, `EstadoCuota`, `MedioPago` existen (**este escenario es dueño de esa migración**, ver RC-1).
- La operación `generar_checkout_cuota` del Escenario 38 está disponible (en tests puede mockearse).

---

## Trigger

1. **Inicio de pago**: El `Paciente` presiona `"Pagar con MercadoPago"` eligiendo `cantidad_cuotas` y `codigo_cupon` opcional -> `POST /api/v1/estudios/{estudio_id}/pagos`.
2. **Confirmación de la cuota #1**: El webhook del Escenario 38 (`POST /api/v1/webhooks/mercadopago`) confirma `approved` para una `Cuota` con `numero_cuota == 1` e invoca `economia_service.confirmar_primera_cuota(pago, cuota)` (STEP 4).

---

## Workflow Tree

### STEP 1: Validación de titularidad, estado `Creado`, `Presupuesto` y `cantidad_cuotas`
**Actor**: `router` (`pagos_router`) -> `service` (`economia_service`) -> `repo` (`estudio_repo`, `economia_repo`)
**Action**:
1. Verifica que el usuario autenticado tenga `Usuario.rol == Rol.PACIENTE` y `estudio.paciente.usuario_id == usuario_actual.id`.
2. Bloquea el `Estudio` (`SELECT ... FOR UPDATE`) y verifica `estudio.estado in (EstadoEstudio.CREADO, EstadoEstudio.AUTORIZADO)` y `estudio.presupuesto is not None`.
3. Valida `cantidad_cuotas` (`int >= 1` y dentro del máximo permitido configurado en `configuracion`, ej. `1..12`).
4. Antes de anular pagos previos no confirmados, si `estudio.estado == EstadoEstudio.AUTORIZADO`, rescata del `Pago` no anulado vigente la `cobertura_obra_social_usd` (y si existía un cupón ya consumido por el administrativo en la autorización, su `descuento_cupon_usd` previo). Comprueba que no exista ningún `Pago` vigente ya confirmado (`anulado == False` y `estado in (EstadoPago.PAGADO, EstadoPago.PARCIAL)`). Si existe un `Pago` previo en `PENDIENTE` o `RECHAZADO` sin cuotas pagadas, lo marca `anulado = True` y sus cuotas no pagadas pasan a `ANULADA` antes de emitir el nuevo plan.
**Timeout**: `2s`
**Input**: `estudio_id`, `cantidad_cuotas`, `codigo_cupon` (opcional), `usuario_actual`.
**Output on SUCCESS**: `Estudio`, `Presupuesto` y `cantidad_cuotas` validados -> `GO TO STEP 2`
**Output on FAILURE**:
  - `FAILURE(forbidden)`: No es `Rol.PACIENTE` o no es titular -> `return 403 Forbidden` (`code: "FORBIDDEN_NOT_OWNER"`).
  - `FAILURE(not_found)`: `estudio_id` inexistente -> `return 404 Not Found` (`code: "ESTUDIO_NO_ENCONTRADO"`).
  - `FAILURE(invalid_state)`: El `Estudio` no está en `Creado` ni en `Autorizado` -> `return 409 Conflict` (`code: "ESTADO_ESTUDIO_INVALIDO"`).
  - `FAILURE(validation_error)`: Sin `Presupuesto` (`SIN_PRESUPUESTO`) o `cantidad_cuotas` fuera del rango permitido (`CANTIDAD_CUOTAS_INVALIDA`) -> `return 422 Unprocessable Entity`.
  - `FAILURE(conflict)`: Ya existe un `Pago` activo confirmado (`PAGADO` o `PARCIAL` con `anulado == False`) -> `return 409 Conflict` (`code: "PAGO_YA_REGISTRADO"`).

**Observable states during this step**:
  - **Customer/Actor (`Paciente`) sees**: Indicador `"Preparando pago en MercadoPago..."`.
  - **Operator (`Administrativo`) sees**: Sin cambios aún en cuotas activas.
  - **Database**: Lectura `FOR UPDATE` sobre `estudios`, `presupuestos` y `pagos`.
  - **Logs**: `[economia_service] STEP 1 pago_iniciado estudio_id=<id> cuotas=<n>`

---

### STEP 2: Validación previa del `Cupón` y cálculo de cuotas
**Actor**: `service` (`economia_service`) -> `repo` (`economia_repo`) + `clients` (`cupones_client`)
**Action**:
1. Determina la base a cargo del paciente tras obra social: `saldo_base_usd = max(Decimal("0.00"), presupuesto.monto_total_usd - cobertura_obra_social_usd - descuento_cupon_previo_usd)`.
2. Si `codigo_cupon` fue informado:
   - Si ya existe un cupón consumido en la autorización (`descuento_cupon_previo_usd > 0`) -> `422 CUPON_INVALIDO_O_VENCIDO`.
   - Verifica en `cupones` que exista, `cupon.usado == False` y `cupon.paciente_id == estudio.paciente_id`.
   - Verifica que el cupón no esté reservado por otro `Pago` con `anulado == False` y estado `PENDIENTE`/`PARCIAL`/`PAGADO` de **otro** `Presupuesto` (evita aplicar el mismo descuento en dos estudios del paciente). Si lo está -> `CUPON_INVALIDO_O_VENCIDO`.
   - Consulta vigencia en `API de cupones` con `GET /cupones?estado=paciente` (paginado de a 100; la API no filtra por código, así que se busca el código en las páginas). Si el ítem informa vencimiento, se verifica que no esté vencido (*"Disponible no garantiza vigencia: revisar la fecha"*, `API_Cupones.md`). **No lo consume todavía** para evitar perder el cupón si el paciente abandona el checkout de `MercadoPago`. Al ser una lectura, se reintenta hasta 2 veces.
   - Calcula `descuento_bruto = round(presupuesto.monto_total_usd * (cupon.descuento_porcentaje / 100), 2)` y `descuento_cupon_usd = min(saldo_base_usd, descuento_bruto)` (acumulable con la cobertura de la obra social, topeado al saldo pendiente).
   - Calcula `monto_neto_usd = max(Decimal("0.00"), saldo_base_usd - descuento_cupon_usd)`.
3. Si no hay nuevo cupón: `descuento_cupon_usd = descuento_cupon_previo_usd` y `monto_neto_usd = saldo_base_usd`.
4. Si `monto_neto_usd == Decimal("0.00")` (cupón 100%, o cobertura de obra social + cupón cubren el 100%): registra directamente el `Pago` en estado `PAGADO` (`1` cuota en `0.00` pagada), ejecuta los efectos de `confirmar_primera_cuota` (STEP 4) y habilita `Sacar turno` **sin pasar por `MercadoPago`** -> `201 Created` sin `init_point`.
5. De lo contrario, divide `monto_neto_usd` en `cantidad_cuotas` partes iguales (`monto_cuota_base = floor(monto_neto_usd / cantidad_cuotas, 2)` —redondeo hacia abajo para que la cuota 1 nunca quede negativa—, ajustando la diferencia de centavos en la cuota 1 para que la suma exacta sea `monto_neto_usd`), con `fecha_vencimiento` mensual (`hoy` para cuota 1, `+30 días * (i - 1)` o mismo día del mes siguiente para cuotas `2..N`). Si `monto_cuota_base == 0.00` -> `422 CANTIDAD_CUOTAS_INVALIDA`.
**Timeout**: `5s`
**Input**: `Presupuesto`, `cantidad_cuotas`, `codigo_cupon` (opcional).
**Output on SUCCESS**: `monto_neto_usd`, `descuento_cupon_usd`, lista de `N` montos y vencimientos de `Cuota` -> `GO TO STEP 3`
**Output on FAILURE**:
  - `FAILURE(validation_error)`: `Cupón` inválido, ajeno, usado o vencido -> `return 422 Unprocessable Entity` (`code: "CUPON_INVALIDO_O_VENCIDO"`).
  - `FAILURE(transient_external_error)`: `API de cupones` no disponible tras 2 reintentos -> `return 502 Bad Gateway` (`code: "CUPONES_API_UNAVAILABLE", "retryable": true`).

**Observable states during this step**:
  - **Customer/Actor (`Paciente`) sees**: Resumen del plan (`N` cuotas de `$X`, vencimientos y descuento aplicado).
  - **Operator (`Administrativo`) sees**: Sin plan definitivo aún.
  - **Database**: Lectura de `cupones`.
  - **Logs**: `[economia_service] STEP 2 plan_calculado monto_neto=<monto> cuotas=<n> cupon_id=<id|none>`

---

### STEP 3: Persistencia del `Pago` y las `Cuotas` y checkout de la cuota #1 (Escenario 38)
**Actor**: `service` (`economia_service`) -> `repo` (`economia_repo`) -> `generar_checkout_cuota` (**Escenario 38**) -> `PostgreSQL`
**Action**:
1. Inserta en `pagos` (`presupuesto_id`, `tipo = TipoPago.OBRA_SOCIAL` si `cobertura_obra_social_usd > 0` o `estudio.estado == EstadoEstudio.AUTORIZADO` else `TipoPago.PARTICULAR`, `medio_pago = MedioPago.MERCADOPAGO`, `estado = EstadoPago.PENDIENTE`, `cantidad_cuotas`, `monto_usd = monto_neto_usd`, `cupon_id`, `descuento_cupon_usd`, `cobertura_obra_social_usd`, `anulado = False`, `mp_external_reference = f"estudio:{estudio.id}:pago:{uuid}"`) y hace `flush()` para obtener los IDs.
2. Inserta las `N` filas en `cuotas`: `pago_id`, `numero_cuota = 1..N`, `monto_usd = monto_cuota_i`, `fecha_vencimiento`, `estado = EstadoCuota.PENDIENTE`.
3. Invoca `economia_service.generar_checkout_cuota(cuota_1)` del **Escenario 38**, que crea la preferencia en `MercadoPago` por el monto de la cuota #1 (el total si `N == 1`), guarda `mp_preference_id` en la `Cuota` y devuelve `init_point`. Esa operación **no hace commit**.
4. Copia `mp_preference_id` también en `pagos` y ejecuta `session.commit()`.
5. Retorna `201 Created` con `init_point` para que el frontend redirija al `Paciente` a `MercadoPago`.
**Timeout**: `10s` (incluye el presupuesto de `8s` de `generar_checkout_cuota`).
**Input**: `Pago`, lista de `Cuota`, datos del `Estudio`.
**Output on SUCCESS**: `{ pago_id, mp_preference_id, init_point, cuotas: [...] }` -> el `Paciente` paga en `MercadoPago`; la confirmación llega por el webhook del Escenario 38, que invoca el `STEP 4`.
**Output on FAILURE**:
  - `FAILURE(external_api_error)` / `FAILURE(timeout)`: `generar_checkout_cuota` informa que `MercadoPago` no está disponible -> `GO TO ABORT_CLEANUP` (`session.rollback()`) -> `return 502 Bad Gateway` (`code: "MERCADOPAGO_UNAVAILABLE", "retryable": true`).
  - `FAILURE(db_error)`: Error de base de datos -> `GO TO ABORT_CLEANUP` -> `return 500` (`DB_ERROR`, `retryable: true`).

**Observable states during this step**:
  - **Customer/Actor (`Paciente`) sees**: Redirección al checkout oficial de `MercadoPago` (`init_point`).
  - **Operator (`Administrativo`) sees**: Plan de pago y `N` cuotas en estado `pendiente` en su panel de cuotas (Escenario 39).
  - **Database**: Fila en `pagos` (`estado = 'pendiente'`), `N` filas en `cuotas` (`estado = 'pendiente'`), `mp_preference_id` en la cuota #1 y en el pago.
  - **Logs**: `[economia_service] STEP 3 plan_persistido pago_id=<pid> cuotas=<n> mp_preference_id=<pref>`

---

### STEP 4: Efectos de la confirmación de la cuota #1 (`confirmar_primera_cuota`)
**Actor**: webhook del **Escenario 38** -> `service` (`economia_service.confirmar_primera_cuota`, `auditoria_service`) -> `clients` (`cupones_client`) -> `repo`
**Precondición**: el webhook del Escenario 38 ya validó la firma, consultó el pago en `MercadoPago`, aplicó la idempotencia, marcó `cuota_1.estado = PAGADA` y actualizó `pago.estado` (`PAGADO` si `N == 1`, `PARCIAL` si `N > 1`). Este paso corre **en la misma transacción y antes del commit** del webhook ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)). También se ejecuta desde el STEP 2.3 (cupón 100%).
**Action**:
1. Si `pago.cupon_id is not None`: marca `cupon.usado = True`, `cupon.usado_en = now()` e invoca `cupones_client.canjear_cupon(p_paciente_id = str(paciente.id), p_codigo)` (`POST /canjear_cupon`). El canje es una escritura y **no se reintenta automáticamente** (`API_Cupones.md`):
   - **Error transitorio** (sin conexión, `5xx`): se propaga al webhook -> `ABORT_CLEANUP` -> `503` para que `MercadoPago` reintente.
   - **Error de negocio** (`400` vencido, `404` código/paciente no corresponde, `409` ya canjeado): registra alerta `CRITICAL` `VOUCHER_DESYNC_ALERT` y **continúa**. El pago ya fue cobrado en `MercadoPago` con el descuento aplicado; frenar la confirmación haría que `MercadoPago` reintente indefinidamente. El caso típico es un reintento del webhook después de un canje exitoso cuyo commit local falló.
   - Si el cupón ya estaba `usado` localmente, no llama a la API y registra la misma alerta.
2. Si `estudio.ausencias > 0` (por ciclo previo perdido tras 5 ausencias), reinicia `estudio.ausencias = 0` y registra la modificación en `registro_modificaciones` (`entidad_tipo = 'estudio'`, `origen = 'webhook_mercadopago'`, `cambios = {"ausencias": {"anterior": 5, "nuevo": 0}}`).
3. Crea `Aviso` (`CanalAviso.APP` y `CanalAviso.MAIL`) para el `Paciente` informando que el pago/cuota 1 fue aprobado y ya puede `Sacar turno`.
4. Devuelve el control al webhook del Escenario 38, que ejecuta `session.commit()`.
**Timeout**: `5s` (dentro del presupuesto de `8s` del webhook).
**Input**: `pago`, `cuota_1` (bloqueados `FOR UPDATE` por el webhook).
**Output on SUCCESS**: `habilitado_sacar_turno = True` -> `WORKFLOW COMPLETE` (cuotas `2..N` continúan en el Escenario 38).
**Output on FAILURE**:
  - `FAILURE(transient_external_error)`: La `API de cupones` no responde o devuelve `5xx` al canjear -> se propaga al webhook -> `ABORT_CLEANUP` -> `503 Service Unavailable` para que `MercadoPago` reintente.
  - `FAILURE(business_error)`: La `API de cupones` rechaza el canje (`400`/`404`/`409`) -> `VOUCHER_DESYNC_ALERT` y se continúa (no aborta).
  - `FAILURE(db_error)`: Falla al auditar o crear el aviso -> ídem.

**Observable states during this step**:
  - **Customer/Actor (`Paciente`) sees**: Confirmación de pago exitoso en su panel, detalle de cuotas restantes (si `N > 1`) y botón `"Sacar turno de extracción"` habilitado.
  - **Operator (`Administrativo`) sees**: En su vista de cuotas (Escenario 39), la cuota #1 aparece `pagada` y las cuotas `2..N` en `pendiente` con sus fechas de vencimiento.
  - **Database**: `cupones.usado` (si aplicó), `registro_modificaciones` (si cambió `ausencias`), `avisos`.
  - **Logs**: `[economia_service] STEP 4 primera_cuota_confirmada pago_id=<pid> cupon=<cod|none> ausencias_reiniciadas=<bool>`

---

### ABORT_CLEANUP: Reversión del alta del plan o de los efectos de la cuota #1
**Triggered by**: Fallo de `generar_checkout_cuota` (Escenario 38) o de `PostgreSQL` en `STEP 3`; fallo de la `API de cupones` o de `PostgreSQL` en `STEP 4`.
**Actions**:
  1. Ejecutar `session.rollback()` para revertir inserciones parciales en `pagos`, `cuotas`, `cupones`, `registro_modificaciones` y `avisos`.
  2. Si falló en `STEP 4` después de consumir externamente un `Cupón` pero antes del `commit`, emitir alerta `CRITICAL` (`VOUCHER_DESYNC_ALERT`) para conciliación (la `API de cupones` no ofrece anulación).
  3. Retornar `502` al `Paciente` (STEP 3) o `503` a `MercadoPago` (STEP 4, vía el webhook del Escenario 38), con `retryable: true`.
**What customer (`Paciente`) sees**: Mensaje de error permitiendo reintentar sin quedar con un cupón consumido sin pago.
**What operator sees**: Log estructurado con `estudio_id`, `pago_id` y `mp_payment_id`.

---

## State Transitions

```
Pago (pagos.estado) & Cuota #1 (cuotas.estado) en este escenario:
  [Sin Pago activo]
    -- (STEP 1-3: Paciente inicia pago en 1 o N cuotas) --> [Pago: PENDIENTE, Cuotas 1..N: PENDIENTE]
    -- (STEP 2.3: cupón 100%) --> [Pago: PAGADO, Cuota 1: PAGADA (0.00)] -> STEP 4 -> (Habilita Sacar turno)

Transiciones por webhook (especificadas en el Escenario 38, STEP 3):
  [Pago: PENDIENTE] -- approved cuota 1 & N=1 --> [Pago: PAGADO]  -> STEP 4 de este escenario -> (Habilita Sacar turno)
  [Pago: PENDIENTE] -- approved cuota 1 & N>1 --> [Pago: PARCIAL] -> STEP 4 de este escenario -> (Habilita Sacar turno)
  [Pago: PENDIENTE] -- rejected cuota 1 ---------> [Pago: RECHAZADO, Cuota 1: RECHAZADA] -> (No habilita turno; reinicia por STEP 1)
```

---

## Handoff Contracts

### 1. Frontend Paciente -> Backend (`POST /api/v1/estudios/{estudio_id}/pagos`)
**Payload**:
```json
{
  "cantidad_cuotas": 3,
  "codigo_cupon": "53399388"
}
```
**Success response** (`201 Created`):
```json
{
  "ok": true,
  "data": {
    "pago_id": 104,
    "estudio_id": 101,
    "presupuesto_id": 33,
    "medio_pago": "mercadopago",
    "estado": "pendiente",
    "cantidad_cuotas": 3,
    "monto_presupuesto_usd": "560.00",
    "cobertura_obra_social_usd": "0.00",
    "descuento_cupon_usd": "112.00",
    "monto_neto_usd": "448.00",
    "mp_preference_id": "123456789-abcdef-1234",
    "init_point": "https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id=123456789-abcdef-1234",
    "cuotas": [
      { "cuota_id": 201, "numero_cuota": 1, "monto_usd": "149.34", "fecha_vencimiento": "2026-11-17", "estado": "pendiente" },
      { "cuota_id": 202, "numero_cuota": 2, "monto_usd": "149.33", "fecha_vencimiento": "2026-12-17", "estado": "pendiente" },
      { "cuota_id": 203, "numero_cuota": 3, "monto_usd": "149.33", "fecha_vencimiento": "2027-01-17", "estado": "pendiente" }
    ]
  }
}
```
*(Con cupón 100%: `estado = "pagado"`, `monto_neto_usd = "0.00"`, `mp_preference_id = null`, `init_point = null`.)*

**Failure response** (`403` / `404` / `409` / `422` / `500` / `502`):
```json
{
  "ok": false,
  "error": "El cupón ingresado no es válido, no está asignado a este paciente o ha vencido",
  "code": "CUPON_INVALIDO_O_VENCIDO",
  "retryable": false
}
```
**Timeout**: `10s`

### 2. Interfaz interna con el Escenario 38 ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md))
| Dirección | Firma | Contrato |
|---|---|---|
| 06 -> 38 | `generar_checkout_cuota(cuota) -> { mp_preference_id: str, init_point: str }` | No hace commit. Ante falla de `MercadoPago` lanza error transitorio (`MERCADOPAGO_UNAVAILABLE`, `retryable: true`). |
| 38 -> 06 | `confirmar_primera_cuota(pago, cuota) -> None` | Se invoca con `pago` y `cuota` bloqueados, dentro de la transacción del webhook y antes del commit. Si lanza, el webhook hace rollback y responde `503`. |

*El webhook de `MercadoPago` y el contrato de `MercadoPagoClient` se especifican en el Escenario 38.*

### 3. Frontend Paciente -> Backend (`GET /api/v1/estudios/{estudio_id}/pago`)
Resumen para la pantalla de pago: monto a abonar, máximo de cuotas y pago vigente. Solo lectura, sin bloqueo de filas. Solo para el `Paciente` titular. Responde con `Cache-Control: private, no-store`.

**Success response** (`200 OK`):
```json
{
  "ok": true,
  "data": {
    "estudio_id": 101,
    "estado_estudio": "Creado",
    "presupuesto": { "presupuesto_id": 33, "monto_total_usd": "560.00" },
    "obra_social": null,
    "cobertura_obra_social_usd": "0.00",
    "descuento_cupon_previo_usd": "0.00",
    "monto_a_pagar_usd": "560.00",
    "cupon_ya_aplicado": false,
    "cuotas_maximas": 12,
    "pago_vigente": {
      "pago_id": 104, "tipo": "particular", "medio_pago": "mercadopago", "estado": "parcial", "cantidad_cuotas": 3,
      "cobertura_obra_social_usd": "0.00", "descuento_cupon_usd": "112.00", "monto_neto_usd": "448.00",
      "cuotas": [ { "cuota_id": 201, "numero_cuota": 1, "monto_usd": "149.34", "fecha_vencimiento": "2026-11-17", "estado": "pagada" } ]
    },
    "habilitado_sacar_turno": true
  }
}
```
*(`presupuesto = null` si todavía no fue emitido; `pago_vigente = null` si no hay `Pago` con `anulado == False`. `habilitado_sacar_turno` es `true` solo con `pago_vigente.estado in (pagado, parcial)`.)*

**Failure response**: `401` sin sesión; `403 FORBIDDEN_NOT_OWNER` si no es `Rol.PACIENTE` o no es titular; `404 ESTUDIO_NO_ENCONTRADO`.

### 4. MercadoPago -> Frontend (retorno del checkout)
Las `back_urls` que arma el Escenario 38 apuntan a `/paciente/estudios/{estudio_id}/pago/retorno`. El frontend **no confía** en el `status` del query string: consulta el Handoff 3 hasta ver el `Pago` confirmado por el webhook.
---

## Cleanup Inventory

| Resource | Created at step | Destroyed by | Destroy method |
|---|---|---|---|
| Filas en `pagos` y `cuotas` | STEP 3 | `ABORT_CLEANUP` | `session.rollback()` |
| Preferencia en `MercadoPago` (cuota #1) | STEP 3 (vía Esc. 38) | — | No requiere destrucción: sin la fila local, un pago sobre esa preferencia llega al webhook con `external_reference` inexistente y el Escenario 38 lo registra como alerta. |
| `cupones.usado` + canje en `API de cupones` | STEP 4 | `ABORT_CLEANUP` | `session.rollback()` local + alerta `VOUCHER_DESYNC_ALERT` (sin anulación externa) |
| Registro en `registro_modificaciones` | STEP 4 | `ABORT_CLEANUP` | `session.rollback()` |
| Registro en `avisos` | STEP 4 | `ABORT_CLEANUP` | `session.rollback()` |

---

## Reality Checker Findings

| # | Finding | Severity | Spec section affected | Resolution |
|---|---|---|---|---|
| RC-1 | En `app/src/core/models/economia.py`, `Pago` actualmente solo tiene `tipo`, `monto_usd`, `cupon_id`, `descuento_cupon_usd`, `cobertura_obra_social_usd`, `anulado` y `fecha`; no existen aún la tabla `cuotas` ni los campos `mp_preference_id`, `mp_payment_id`, `estado`, `medio_pago`, `cantidad_cuotas`, ni el cliente `mercadopago_client.py`. | High | `DER.md`, STEP 3 & STEP 4 | **Este escenario es dueño del modelo y de la única migración** de `pagos`/`cuotas` y de los enums `EstadoPago`, `EstadoCuota`, `MedioPago` ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)). `mercadopago_client.py` lo provee el Escenario 38. **Nota (v2.3):** el proyecto no usa Alembic todavía; `flask init-db` (`create_all`) no altera la tabla `pagos` existente, por lo que una base creada antes de esta versión debe recrearse (o agregar las columnas a mano) antes de usar el escenario. |
| RC-2 | El LEL define que el `Estudio` permanece en `EstadoEstudio.CREADO` hasta que el `Paciente` reserva turno (`Turno sacado`). | Medium | State Transitions | Se mantiene `Estudio.estado == CREADO` al confirmarse el pago/cuota 1, habilitando `Sacar turno` en Escenario 7. |
| RC-3 | La v2.0 especificaba el webhook, la creación de la preferencia y las reglas de `Pago.estado` duplicadas con el Escenario 38, con una contradicción en el rechazo (`Pago -> RECHAZADO` vs. solo la cuota). | High | STEP 3, STEP 4, Handoff 2 | v2.1: todo lo de `MercadoPago` pasa al Escenario 38; este escenario define `confirmar_primera_cuota` y usa `generar_checkout_cuota`. Regla de rechazo unificada en el ADR-005. |

---

## Test Cases

| Test | Trigger | Expected behavior |
|---|---|---|
| **TC-01: Happy path 1 pago** | `POST /api/v1/estudios/{id}/pagos` con `cantidad_cuotas=1` (`generar_checkout_cuota` mockeado). | `201`; se crea `Pago(PENDIENTE)` y 1 `Cuota(PENDIENTE)` con `mp_preference_id`; la respuesta trae `init_point`. |
| **TC-02: Happy path plan en 3 cuotas** | `POST /api/v1/estudios/{id}/pagos` con `cantidad_cuotas=3`. | Se crean 3 `Cuotas` con vencimientos mensuales; la suma de montos es exactamente `monto_neto_usd` (centavos ajustados en la cuota 1). |
| **TC-03: Pago en cuotas aplicando cupón vigente (Escenario 30)** | `POST /api/v1/estudios/{id}/pagos` con `cantidad_cuotas=3` y `codigo_cupon` de 20% sobre 500 USD. | El descuento (`100 USD`) se aplica antes del prorrateo (`400 USD / 3`); el cupón **no** se consume todavía. |
| **TC-04: Cupón inválido, ajeno o vencido** | `codigo_cupon` inexistente, de otro paciente, `usado` o vencido. | `422 CUPON_INVALIDO_O_VENCIDO`; sin filas en `pagos`/`cuotas`; no se llama a `generar_checkout_cuota`. |
| **TC-05: Cupón 100%** | Cupón de 100%. | `201` con `estado = pagado`, `init_point = null`; no se llama a `generar_checkout_cuota`; se ejecutan los efectos del STEP 4. |
| **TC-06: MercadoPago no disponible al iniciar** | `generar_checkout_cuota` lanza error transitorio. | `502 MERCADOPAGO_UNAVAILABLE`, `retryable: true`; rollback: sin filas en `pagos`/`cuotas`. |
| **TC-07: Validaciones de STEP 1** | No titular / estudio inexistente / sin presupuesto / `cantidad_cuotas=0` o `13` / pago ya `PARCIAL`. | `403` / `404` / `422 SIN_PRESUPUESTO` / `422 CANTIDAD_CUOTAS_INVALIDA` / `409 PAGO_YA_REGISTRADO`. |
| **TC-08: `confirmar_primera_cuota` con cupón** | Invocación directa con `pago.cupon_id` informado. | `cupon.usado = True`, `usado_en` seteado, `canjear_cupon` llamado una vez; `Aviso` creado. |
| **TC-09: `confirmar_primera_cuota` tras 5 ausencias** | Invocación para un estudio con `ausencias == 5` y pago previo `anulado == True`. | `estudio.ausencias = 0` y fila nueva en `registro_modificaciones`. |
| **TC-10: Falla transitoria del canje en STEP 4** | `canjear_cupon` lanza error de conexión o `5xx`. | Se propaga (el webhook del Escenario 38 hace rollback y responde `503`); `cupon.usado` sigue `False` localmente. |
| **TC-11: Resumen sin pago** | `GET /api/v1/estudios/{id}/pago` del titular, con presupuesto y sin pago. | `200`; monto del presupuesto, `cuotas_maximas = 12`, `pago_vigente = null`, no habilitado. |
| **TC-12: Resumen con pago vigente** | Ídem con un `Pago(PARCIAL)` y un pago anulado previo. | Devuelve solo el pago no anulado con sus cuotas; `habilitado_sacar_turno = true`. |
| **TC-13: Resumen ajeno** | Otro paciente o un médico. | `403 FORBIDDEN_NOT_OWNER`; estudio inexistente `404`. |
| **TC-14: Solo un pago confirmado habilita el turno** | `Pago` en `PENDIENTE`/`RECHAZADO` vs `PARCIAL`/`PAGADO`. | Solo `PARCIAL` y `PAGADO` habilitan `Sacar turno`. |
| **TC-15: Cupón reservado en otro estudio** | El paciente inicia el pago de dos estudios con el mismo cupón. | El segundo responde `422 CUPON_INVALIDO_O_VENCIDO`; reiniciar el pago del **mismo** estudio con ese cupón sigue permitido. |
| **TC-16: Plan de cuotas con montos chicos** | `monto_neto_usd` de pocos centavos en muchas cuotas. | Las cuotas suman exacto, ninguna es `<= 0`; si la base queda en `0.00` -> `422 CANTIDAD_CUOTAS_INVALIDA`. |
| **TC-17: Canje rechazado por la API (409 ya canjeado)** | `canjear_cupon` responde `409`. | No se propaga: `VOUCHER_DESYNC_ALERT`, `cupon.usado = True` y se crean los avisos. |
| **TC-18: Cupón vencido según la API** | El ítem de `GET /cupones?estado=paciente` tiene vencimiento pasado. | `422 CUPON_INVALIDO_O_VENCIDO`; sin filas en `pagos`/`cuotas`. |
| **TC-19: Pago de saldo restante (coseguro) tras autorización parcial de obra social** | `POST /api/v1/estudios/{id}/pagos` en estudio `Autorizado` con cobertura 80% (USD 400 de USD 500) en `3` cuotas. | `201`; `tipo = obra_social`, `cobertura_obra_social_usd = 400.00`, `monto_neto_usd = 100.00`, 3 cuotas que suman `100.00`; abandonar y reintentar en `1` pago preserva `cobertura_obra_social_usd = 400.00`. |
| **TC-20: Cupón del paciente cubre el 100% del saldo restante tras obra social** | `POST /api/v1/estudios/{id}/pagos` en estudio `Autorizado` (cobertura 80%, saldo USD 100) con cupón 20%. | `201` con `estado = pagado`, `cobertura_obra_social_usd = 400.00`, `descuento_cupon_usd = 100.00`, `monto_neto_usd = 0.00`, `init_point = null`; consume el cupón y habilita `Sacar turno` sin pasar por `MercadoPago`. |

*Los casos de webhook (approved/rejected, idempotencia, firma inválida) están en el Escenario 38.*

---

## Assumptions

| # | Assumption | Where verified | Risk if wrong |
|---|---|---|---|
| A1 | El pago de la Cuota #1 confirmada por MercadoPago habilita inmediatamente al paciente para sacar turno de extracción (ver [ADR-001](../ADRs/ADR-001-pagos-en-cuotas-mercadopago.md)). | Requerimientos 1 y 3 + `ADR-001`. | Bajo; puede ajustarse en política si se exigiera cancelar N cuotas antes del turno. |
| A2 | Los nombres `generar_checkout_cuota` y `confirmar_primera_cuota` se mantienen entre ambos escenarios. | [ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md) | Medio: un cambio debe reflejarse en las specs 06 y 38 a la vez. |

## Open Questions

- La conversión USD -> ARS para cobrar en `MercadoPago` se trata en el Escenario 38 (Open Questions).

## Spec vs Reality Audit Log

| Date | Finding | Action taken |
|---|---|---|
| 2026-10-28 | Especificación inicial (v1.0) para pago simulado único. | Marcada como `Approved`. |
| 2026-11-17 | Actualizada a v2.0 para soporte de cuotas vía `MercadoPago`, webhooks idempotentes y registro de auditoría en `registro_modificaciones`. | Actualizada y alineada con `ADR-001` y `DER.md`. |
| 2026-11-30 | Webhook, preferencia y reglas de `Pago.estado` duplicadas con el Escenario 38, con contradicción en el rechazo (RC-3). | v2.1: toda la integración con `MercadoPago` pasa al Escenario 38 ([ADR-005](../ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)). STEP 3 invoca `generar_checkout_cuota`; STEP 4 pasa a ser `confirmar_primera_cuota`. Este escenario queda como dueño de la migración. Test cases de webhook movidos al 38. |
| 2026-12-01 | Frontend necesita el monto antes de pagar; checkout abandonado habilitaba el turno; código de cupón en logs. | v2.2: Handoff 3 (`GET .../pago`) y 4 (retorno MP), `ESTADO_ESTUDIO_INVALIDO`, log con `cupon_id`, TC-11 a TC-14. Regla de habilitación de turno exige `PAGADO`/`PARCIAL`. |
| 2026-12-01 | Revisión de código: el mismo cupón podía descontarse en dos estudios; el redondeo del plan podía dejar la cuota 1 negativa; esquema sin migración. | v2.3: reserva del cupón por `Pago` vigente, base de cuota redondeada hacia abajo, nota de recreación de BD, TC-15 y TC-16. |
| 2026-12-01 | `API_Cupones.md`: la API filtra por `estado` y "Disponible no garantiza vigencia"; un segundo canje da `409` y no se deben reintentar escrituras. | v2.3: vigencia con `estado=paciente` + chequeo de fecha; canje distingue error transitorio (propaga) de error de negocio (`VOUCHER_DESYNC_ALERT` y continúa). TC-10 aclarado, TC-15 y TC-16 nuevos. |
| 2026-12-10 | Pago de saldo restante (coseguro) en estudios `Autorizado` con cobertura parcial de obra social: admite `AUTORIZADO` en STEP 1, descuenta `cobertura_obra_social_usd` como un cupón previo, permite elegir cuotas y acumular cupón de descuento, y expone el desglose en `GET .../pago`. | Actualizada a v2.4 |