# WORKFLOW: Escenario 5 – Reautorizar un estudio rechazado
**Versión**: 2.0
**Fecha**: 2026-12-04
**Autor**: Workflow Architect
**Estado**: Approved
**Implementa**: `.ai/3-Escenarios.md#Escenario-5`

---

## Símbolos LEL utilizados

| Categoría LEL | Símbolos utilizados |
|---|---|
| **Sujetos** | `Paciente`, `Administrativo` |
| **Objetos** | `Estudio`, `Obra social`, `API de obras sociales`, `Demanda`, `Presupuesto`, `Cupón`, `Registro de modificaciones`, `Aviso` |
| **Verbos** | `Sacar turno`, `Registrar modificación` *(habilitado si la reautorización resulta `Autorizado`)* |
| **Estados** | `Rechazado`, `Pendiente de autorización`, `Autorizado` |

---

## Overview

- **Objetivo**: Permitir que el `Paciente` cargue una `Demanda` (decisión judicial favorable en PDF) sobre un `Estudio` rechazado por su `Obra social`. El sistema la presenta ante la `API de obras sociales` y devuelve el `Estudio` a `Pendiente de autorización`. Luego el `Administrativo` registra la resolución de la reautorización: si la `Obra social` autoriza, el `Estudio` pasa a `Autorizado` con su `Pago`; si vuelve a rechazar, el `Estudio` vuelve a `Rechazado`.
- **Contexto**: La `Obra social` rechazó la autorización inicial (Escenario 04), así que el `Estudio` está en `EstadoEstudio.RECHAZADO` y tiene una fila `Autorizacion` con `resultado = RECHAZADA` y `solicitud_externa_id` (la solicitud de la `API de obras sociales`). El `Paciente` obtiene un fallo judicial favorable en PDF.
- **Recursos**: PDF de la decisión judicial (`Demanda.pdf_path`, guardado vía `almacenamiento_service`), solicitud de reautorización (nueva fila `Autorizacion` con `demanda_id` y la misma `solicitud_externa_id`), demanda presentada en la `API de obras sociales` (`POST /solicitudes/{id}/demanda`) y registro financiero `Pago`.
- **Episodios** (mapeo con `.ai/3-Escenarios.md`):
  1. *El paciente carga la decisión judicial favorable* → STEP 1–2: el `Paciente` sube el PDF; el sistema registra la `Demanda`.
  2. *El personal administrativo solicita la reautorización* → STEP 2.5: el sistema presenta automáticamente la `Demanda` ante la `API de obras sociales`, sobre la misma solicitud rechazada, crea la nueva `Autorizacion` (`PENDIENTE`), devuelve el `Estudio` a `Pendiente de autorización` y avisa al `Administrativo`, que lo ve en su bandeja.
  3. *El personal administrativo registra la nueva autorización* → STEP 3–5: el `Administrativo` carga la resolución (`autorizada` o `rechazada`), que se informa a la API.
  4. *El estudio continúa su proceso* → STEP 6: si fue autorizada, `Pago` + `Aviso` y el `Paciente` queda habilitado para `Sacar turno`.

---

## Actors

| Actor | Rol en este workflow |
|---|---|
| `Paciente` | Titular del `Estudio` rechazado. Sube el PDF de la `Demanda` y recibe la resolución. |
| `Administrativo` | Registra la resolución de la reautorización desde la bandeja de autorizaciones pendientes. |
| `Obra social` / `API de obras sociales` | Recibe la `Demanda` sobre la solicitud rechazada y la autoriza (con `porcentaje`) o la rechaza (con `motivo`). |
| `router` (`demandas_router`, `autorizaciones_router`) | Capa HTTP Flask con `@requiere_sesion(roles=[...], codigo_rol_denegado=...)`: `POST /api/v1/estudios/{estudio_id}/demandas`, `GET /api/v1/estudios/{estudio_id}/demandas/{demanda_id}/pdf` y `POST /api/v1/estudios/{estudio_id}/autorizaciones` (compartido con el 04). |
| `service` (`autorizacion_service`, `obra_social_service`, `almacenamiento_service`, `auditoria_service`) | `AutorizacionService.cargar_demanda` (Parte 1, nuevo) y `AutorizacionService.registrar_autorizacion` (Parte 2, el mismo del 04, que se bifurca si la `Autorizacion` pendiente tiene `demanda_id`). `obra_social_service` encapsula las llamadas a la API. |
| `repo` (`economia_repo`) | Acceso SQLAlchemy a `estudios`, `demandas`, `autorizaciones`, `pagos`, `cupones`, `avisos` (`obtener_estudio_para_presupuesto`, `obtener_autorizacion_pendiente`, `crear_autorizacion`, `crear_pago`, `crear_aviso`). |
| `clients` (`ObraSocialClient`, `EmailClient`, `CuponesClient`, `SupabaseStorageClient`) | `presentar_demanda`, `consultar_solicitud`, `simular_autorizacion(url, porcentaje)`, `simular_rechazo(url, motivo)`, envío de mail y almacenamiento remoto opcional. |
| `PostgreSQL` | Conserva el historial completo de `autorizaciones` y `demandas` del `Estudio`. |

---

## Prerequisites

- **Parte 1 (carga de la `Demanda` por el `Paciente`)**:
  - Usuario autenticado con `Usuario.rol == Rol.PACIENTE` que es titular del `Estudio` (`estudio.paciente.usuario_id == usuario_actual.id`).
  - `estudio.estado == EstadoEstudio.RECHAZADO`.
  - Existe una fila `Autorizacion` con `resultado == RECHAZADA` y `solicitud_externa_id is not None` (creada por el Escenario 04).
  - Archivo PDF válido de 5 MB como máximo (límite de la `API de obras sociales`, `MAX_PDF_BYTES` en `obra_social_client.py`).
- **Parte 2 (resolución por el `Administrativo`)**:
  - Usuario autenticado con `Usuario.rol == Rol.ADMINISTRATIVO`.
  - `estudio.estado == EstadoEstudio.PENDIENTE_AUTORIZACION`, con `Presupuesto` y `Obra social` asociados, y la última `Autorizacion` en `PENDIENTE` con `demanda_id is not None`.

---

## Trigger

1. **Parte 1 (`Paciente`)**: `POST /api/v1/estudios/{estudio_id}/demandas` (`multipart/form-data`, campo `archivo_pdf`).
2. **Parte 2 (`Administrativo`)**: `POST /api/v1/estudios/{estudio_id}/autorizaciones` (`application/json`, mismo endpoint y contrato que el Escenario 04).

---

## Workflow Tree

### STEP 1: Validación de rol, titularidad, estado y PDF
**Actor**: `router` (`demandas_router`) -> `service` (`autorizacion_service`) -> `repo` (`economia_repo`)
**Action**:
1. `@requiere_sesion(roles=[Rol.PACIENTE], codigo_rol_denegado="FORBIDDEN_ROLE")`.
2. El tamaño del request se corta antes de leerlo (`MAX_CONTENT_LENGTH` de 5 MB más un margen para el multipart).
3. Carga el `Estudio` con `SELECT ... FOR UPDATE` y verifica que el usuario autenticado sea el titular.
4. Verifica que `estudio.estado == EstadoEstudio.RECHAZADO` y que exista la `Autorizacion` rechazada con `solicitud_externa_id`.
5. Valida `archivo_pdf`: presente, no vacío, de 5 MB como máximo y que empiece con los magic bytes `%PDF-`. El MIME y la extensión que declara el cliente se registran, pero **no** alcanzan como prueba.
**Timeout**: `3s`
**Input**: `estudio_id`, `archivo_pdf` (bytes), `usuario_actual`.
**Output on SUCCESS**: `Estudio` bloqueado, `Autorizacion` rechazada y bytes del PDF validados -> `GO TO STEP 2`
**Output on FAILURE**:
  - `FAILURE(forbidden_role)`: el usuario no es `Rol.PACIENTE` -> `403` (`code: "FORBIDDEN_ROLE"`).
  - `FAILURE(forbidden_owner)`: el `Estudio` es de otro paciente -> `403` (`code: "FORBIDDEN_NOT_OWNER"`).
  - `FAILURE(not_found)`: el `estudio_id` no existe -> `404` (`code: "ESTUDIO_NO_ENCONTRADO"`).
  - `FAILURE(invalid_state)`: `estudio.estado != RECHAZADO` (incluye un segundo envío concurrente que esperó el lock) -> `409` (`code: "ESTADO_ESTUDIO_INVALIDO"`, `"Solo se puede cargar una demanda para un estudio en estado Rechazado"`).
  - `FAILURE(validation_error)`: el `Estudio` rechazado no tiene `solicitud_externa_id` -> `422` (`code: "DATOS_AUTORIZACION_INVALIDOS"`).
  - `FAILURE(validation_error)`: archivo faltante, vacío, de más de 5 MB o que no es PDF -> `400` (`code: "PDF_DEMANDA_INVALIDO"`).
  - Sin efectos: no se guarda nada.

**Observable states during this step**:
  - **Paciente sees**: `"Subiendo fallo judicial en PDF..."`.
  - **Database**: lock `FOR UPDATE` sobre `estudios.id`.
  - **Logs**: `[autorizacion_service] STEP 1 demanda iniciada estudio_id=<id> usuario_id=<uid>`

---

### STEP 2: Almacenamiento del PDF
**Actor**: `service` (`autorizacion_service`) -> `almacenamiento_service`
**Action**:
1. Genera la ruta lógica **del lado del servidor**: `storage/demandas/estudio_<estudio_id>_demanda_<timestamp_ns>.pdf`. El nombre que manda el cliente nunca se usa en la ruta.
2. `almacenamiento_service.guardar_bytes(ruta, contenido, content_type="application/pdf")`, que escribe en disco local (de forma atómica) o en Supabase Storage y valida la ruta con `resolver_ruta_local`.
**Timeout**: `3s`
**Output on SUCCESS**: `ruta` guardada -> `GO TO STEP 2.5`
**Output on FAILURE**:
  - `FAILURE(io_error)`: falla la escritura -> `GO TO ABORT_CLEANUP_PARTE_1` -> `500` (`code: "ERROR_ALMACENAMIENTO"`, `retryable: true`).

**Observable states during this step**:
  - **Database**: sin cambios.
  - **Logs**: `[autorizacion_service] STEP 2 pdf guardado estudio_id=<id> bytes=<n>`

---

### STEP 2.5: Presentación de la `Demanda` en la `API de obras sociales` y persistencia
**Actor**: `service` (`autorizacion_service` -> `obra_social_service`) -> `clients` (`ObraSocialClient`) -> `repo` (`economia_repo`) -> `PostgreSQL`
**Action**:
1. `ObraSocialClient.presentar_demanda(solicitud_externa_id, contenido, "demanda.pdf")` -> `POST /solicitudes/{solicitud_externa_id}/demanda` (campo `archivo`). La API responde `201`.
2. Inserta una fila en `demandas` (`estudio_id`, `pdf_path = ruta`, `fecha = now()`).
3. Inserta una **nueva** fila en `autorizaciones` y deja intacta la fila `RECHAZADA` (*"Una reautorizacion es una nueva fila para el mismo estudio"*, `economia.py`):
   - `estudio_id = estudio.id`
   - `resultado = ResultadoAutorizacion.PENDIENTE`
   - `demanda_id = demanda.id`
   - `solicitud_externa_id = <la misma de la fila rechazada>` (en la API es la misma solicitud)
   - `registrada_por_id = None`
4. `estudio.estado = EstadoEstudio.PENDIENTE_AUTORIZACION` y `auditoria_service.registrar_modificacion(entidad_tipo=ESTUDIO, accion=CAMBIO_ESTADO, usuario_id=usuario_actual.id, motivo="El paciente cargó una demanda judicial y pidió la reautorización", cambios={"estado": {"anterior": "Rechazado", "nuevo": "Pendiente de autorizacion"}})`.
5. Crea un `Aviso` (`CanalAviso.APP`) para cada usuario con `Rol.ADMINISTRATIVO`: `"El paciente del estudio #<id> cargó una demanda judicial favorable. Registrar la resolución de la reautorización."`
6. `EconomiaRepo.guardar_cambios()` -> `201 Created`.
**Timeout**: `5s` (API) + `2s` (DB). La llamada HTTP se hace con el lock abierto, igual que el STEP 1.5 del 04 (ver A3).
**Output on SUCCESS**: `Demanda` y `Autorizacion` (`PENDIENTE`) persistidas; `Estudio` en `Pendiente de autorización` -> fin de la Parte 1 (espera al `Administrativo`).
**Output on FAILURE**:
  - `FAILURE(transient_external_error)`: API caída o timeout -> `GO TO ABORT_CLEANUP_PARTE_1` -> `502` (`code: "OBRAS_SOCIALES_API_UNAVAILABLE"`, `retryable: true`).
  - `CONCILIACIÓN (409 de la API)`: la API responde `409` (`{"error": {"codigo": "ESTADO_INVALIDO", "mensaje": "Ya hay una demanda en curso para esta solicitud", "detalle": {"estado_actual": "demanda_en_curso"}}}`, verificado 2026-12-04). Se confirma con `consultar_solicitud` que `estado == "demanda_en_curso"`. Como solo este sistema presenta demandas sobre su solicitud, y localmente el `Estudio` sigue `Rechazado`, esa demanda es de un intento anterior nuestro que falló al guardarse. **Se toma como presentada y se sigue con los puntos 2–6.** Si el `estado_actual` es otro (por ejemplo, `autorizada`), es un conflicto real -> `ABORT_CLEANUP_PARTE_1` -> `409` (`code: "RESULTADO_DISTINTO_EN_OBRA_SOCIAL"`). Se loguea `WARNING [autorizacion_service] STEP 2.5 conciliacion demanda ya presente en API solicitud=<sid>`. Ver D1.
  - `FAILURE(validation_error)`: la API rechaza el archivo (`ClienteValidacionError`) -> `GO TO ABORT_CLEANUP_PARTE_1` -> `400` (`code: "PDF_DEMANDA_INVALIDO"`).
  - `FAILURE(db_error)`: falla el commit -> `GO TO ABORT_CLEANUP_PARTE_1` -> `500` (`code: "ERROR_BASE_DATOS"`, `retryable: true`).

**Observable states during this step**:
  - **Paciente sees**: `"Demanda judicial cargada correctamente. Su estudio volvió al estado Pendiente de autorización"`.
  - **Administrativo sees**: un `Aviso` nuevo y el `Estudio` en la bandeja `GET /api/v1/autorizaciones/pendientes` con `demanda_id != null` (reautorización), más un enlace a Handoff 3 para descargar el PDF.
  - **Database**: fila nueva en `demandas`; 2.ª fila en `autorizaciones` (`PENDIENTE`, `demanda_id`, `solicitud_externa_id`); `estudios.estado = PENDIENTE_AUTORIZACION`; fila en `registro_modificaciones`; `avisos`.
  - **Logs**: `[autorizacion_service] STEP 2.5 demanda_id=<did> autorizacion_id=<aid> solicitud=<sid> estudio_id=<eid>`

---

### STEP 3: Validación de la resolución por el `Administrativo`
**Actor**: `router` (`autorizaciones_router`) -> `service` (`autorizacion_service.registrar_autorizacion`) -> `repo` (`economia_repo`)
**Action**: es el STEP 1 del Escenario 04, sin cambios:
1. `@requiere_sesion(roles=[Rol.ADMINISTRATIVO], codigo_rol_denegado="FORBIDDEN_ROLE")`.
2. Carga el `Estudio` con `FOR UPDATE`, más su `Presupuesto` y su `ObraSocial`.
3. Verifica que tenga `Presupuesto` y `Obra social`, que `estado == PENDIENTE_AUTORIZACION` y que `resultado` sea `"autorizada"` o `"rechazada"`. Si es `rechazada`, también `motivo_rechazo` (de 3 a 500 caracteres).
4. Obtiene la última `Autorizacion` en `PENDIENTE` (`EconomiaRepo.obtener_autorizacion_pendiente`). **Si tiene `demanda_id`, el flujo es una reautorización.** Si el payload trae `demanda_id`, tiene que coincidir.
**Timeout**: `2s`
**Output on SUCCESS**: -> `GO TO STEP 4`
**Output on FAILURE**:
  - `FAILURE(forbidden)`: no es `Rol.ADMINISTRATIVO` -> `403` (`code: "FORBIDDEN_ROLE"`).
  - `FAILURE(not_found)`: -> `404` (`code: "ESTUDIO_NO_ENCONTRADO"`).
  - `FAILURE(validation_error)`: falta presupuesto u obra social, `resultado` o `motivo_rechazo` inválidos, o `demanda_id` no coincide con la autorización pendiente -> `422` (`code: "DATOS_AUTORIZACION_INVALIDOS"`).
  - `FAILURE(invalid_state)`: `estado != PENDIENTE_AUTORIZACION` -> `409` (`code: "ESTADO_ESTUDIO_INVALIDO"`).

**Observable states during this step**:
  - **Administrativo sees**: `"Registrando resolución de la reautorización..."`.
  - **Logs**: `[autorizacion_service] STEP 1 iniciado estudio_id=<id> resultado=<res> admin_id=<uid>`

---

### STEP 4: Resolución de la `Demanda` en la `API de obras sociales`
**Actor**: `service` (`obra_social_service.resolver_solicitud`) -> `clients` (`ObraSocialClient`)
**Action**: es el STEP 1.5 del 04, aplicado a la demanda (`.ai/APIs/API_Obra_Social.md` pág. 15):
1. `consultar_solicitud(solicitud_externa_id)`. Si `estado == "demanda_en_curso"` (estado de la API mientras la demanda no está resuelta, verificado 2026-12-04), se llama a las mismas `urls_simulacion` de la solicitud: `simular_autorizacion(url_autorizar, porcentaje)` o `simular_rechazo(url_rechazar, motivo_rechazo)`. En una demanda, `porcentaje` va **siempre** en el body (pág. 15): se usa el `porcentaje_cobertura` del payload si vino, y si no, el de la `Obra social` local. *Cambio en el código:* `obra_social_service.resolver_solicitud` hoy solo simula con `estado == "pendiente"` y llama a `simular_autorizacion(url)` sin porcentaje. Hay que hacer que acepte también `"demanda_en_curso"` y que pase el `porcentaje`.
2. Vuelve a consultar. El estado que confirma la API tiene que coincidir con el `resultado` pedido. Si ya estaba resuelto igual (reintento), se sigue sin volver a simular.
3. Si se autorizó, el `porcentaje_cobertura` que confirma la API (puede ser distinto del de la obra social por defecto, pág. 15) se usa en el STEP 5. Si no viene, se usa el de la `Obra social` local.
**Timeout**: `5s`
**Output on SUCCESS**: `porcentaje_cobertura` confirmado -> `GO TO STEP 5`
**Output on FAILURE**:
  - `FAILURE(transient_external_error)`: -> `502` (`code: "OBRAS_SOCIALES_API_UNAVAILABLE"`, `retryable: true`). El `Estudio` sigue en `Pendiente de autorización`.
  - `FAILURE(conflict)`: la API tiene el resultado contrario o no acepta la resolución -> `409` (`code: "RESULTADO_DISTINTO_EN_OBRA_SOCIAL"`).

**Observable states during this step**:
  - **Administrativo sees**: `"Informando la resolución a la obra social..."`.
  - **Database**: sin cambios.
  - **Logs**: `[autorizacion_service] STEP 1.5 estudio_id=<id> solicitud=<sid> porcentaje_api=<pct>`

---

### STEP 5: Persistencia de la resolución
**Actor**: `service` (`autorizacion_service`) -> `repo` (`economia_repo`) -> `PostgreSQL`
**Action**:
- **Rama 5A (`autorizada`)**:
  1. Importes con `AutorizacionService._calcular_importes_obra_social(estudio, codigo_cupon, porcentaje_api)` (cobertura más el `Cupón` acumulable, igual que el STEP 2B del 04).
  2. En la `Autorizacion` pendiente (la que tiene `demanda_id`): `resultado = AUTORIZADA`, `registrada_por_id = usuario_actual.id`, `fecha = now()`.
  3. `estudio.estado = EstadoEstudio.AUTORIZADO` y auditoría `cambios={"estado": {"anterior": "Pendiente de autorizacion", "nuevo": "Autorizado"}}`, `motivo="Reautorización por demanda #<did>: autorizada"`.
  4. `EconomiaRepo.crear_pago(presupuesto_id, tipo=TipoPago.OBRA_SOCIAL, medio_pago=MedioPago.OBRA_SOCIAL, estado=EstadoPago.PAGADO si saldo_pendiente == 0 else EstadoPago.PENDIENTE, cantidad_cuotas=1, monto_usd, cupon_id, descuento_cupon_usd, cobertura_obra_social_usd, anulado=False)` (igual que el STEP 3 del 04: si cubre el 100% queda `PAGADO` y habilita `Sacar turno`; si queda saldo restante, queda `PENDIENTE` para que el `Paciente` elija cómo pagarlo en el Escenario 6). Si hay `Cupón`, se consume (`_consumir_cupon_obra_social`).
- **Rama 5B (`rechazada`)**:
  1. En la `Autorizacion` pendiente: `resultado = RECHAZADA`, `registrada_por_id`, `fecha`.
  2. `estudio.estado = EstadoEstudio.RECHAZADO` y auditoría con `motivo="Reautorización por demanda #<did>: rechazada. Motivo: <motivo_rechazo>"`.
  3. Sin `Pago`. El `Paciente` puede cargar otra `Demanda`: la API lo permite cuando la anterior ya está resuelta (pág. 15).
**Timeout**: `5s`
**Output on SUCCESS**: -> `GO TO STEP 6`
**Output on FAILURE**:
  - `FAILURE(validation_error)`: `Cupón` inválido -> `422` (`code: "CUPON_NO_VIGENTE"`).
  - `FAILURE(transient_external_error)`: la `API de cupones` falla al consumir el cupón tras 2 reintentos -> `GO TO ABORT_CLEANUP_PARTE_2` -> `502` (`code: "CUPONES_API_UNAVAILABLE"`).
  - `FAILURE(db_error)`: -> `GO TO ABORT_CLEANUP_PARTE_2` -> `500` (`code: "ERROR_BASE_DATOS"`).

**Observable states during this step**:
  - **Database**: 2.ª fila de `autorizaciones` en `AUTORIZADA` o `RECHAZADA`; `estudios.estado` en `AUTORIZADO` o `RECHAZADO`; `pagos` solo en la rama 5A.
  - **Logs**: `[autorizacion_service] STEP 3 estudio_id=<id> nuevo_estado=<estado> pago_id=<pid>`

---

### STEP 6: Notificación al `Paciente` y commit
**Actor**: `service` (`autorizacion_service`) -> `repo` (`economia_repo`) + `clients` (`EmailClient`)
**Action**: es el STEP 4 del 04:
1. `Aviso` `CanalAviso.APP` para el `Paciente`:
   - 5A con saldo `0.00`: `"Su estudio #<id> fue reautorizado por la obra social. Ya puede solicitar su turno de extracción."`
   - 5A con saldo `> 0.00`: `"Su estudio #<id> fue reautorizado por la obra social (cobertura USD <cob>). Queda un saldo pendiente de pago de USD <saldo> para completar desde el portal."`
   - 5B: `"La obra social rechazó nuevamente su estudio #<id>. Motivo: <motivo>. Puede presentar otra demanda en PDF."`
2. Mail no bloqueante. `Aviso` `CanalAviso.MAIL` con `enviado = True/False` según el resultado del envío.
3. `EconomiaRepo.guardar_cambios()` -> `200 OK`.
**Timeout**: `4s`
**Output on SUCCESS**: `WORKFLOW COMPLETE`
**Output on FAILURE**:
  - `FAILURE(transient_mail_error)`: queda `avisos.enviado = False` para reintento y **se confirma igual** la transacción.

**Observable states during this step**:
  - **Administrativo sees**: `"Reautorización registrada: Estudio #<id> ahora en estado <Autorizado|Rechazado>"`.
  - **Paciente sees**: en 5A, el botón `"Sacar turno"`; en 5B, el botón `"Cargar demanda judicial (PDF)"` habilitado de nuevo.
  - **Logs**: `[autorizacion_service] STEP 4 completado estudio_id=<id> estado=<estado>`

---

### ABORT_CLEANUP_PARTE_1: Reversión de la carga de la demanda
**Triggered by**: fallos en STEP 2 o STEP 2.5.
**Actions** (en orden inverso a la creación):
  1. `EconomiaRepo.deshacer_cambios()`: no quedan filas en `demandas` ni en `autorizaciones`, y `estudios.estado` sigue en `RECHAZADO`.
  2. `almacenamiento_service.eliminar_archivo(ruta)` si el PDF llegó a guardarse (best-effort, local o remoto).
  3. Si la API **ya aceptó** la demanda y lo que falló fue el commit: no se puede revertir en la API. Se loguea `ERROR` con `solicitud_externa_id` y, al reintentar, se aplica la conciliación del STEP 2.5 (D1).
**What Paciente sees**: un mensaje de error con `retryable` según el código; el estudio sigue `Rechazado`.
**What operator sees**: un log con el detalle y sin archivos ni filas huérfanas.

### ABORT_CLEANUP_PARTE_2: Reversión de la resolución
**Triggered by**: fallos en STEP 5.
**Actions**: `EconomiaRepo.deshacer_cambios()`: se revierten `pagos`, `cupones`, `autorizaciones` y `estudios.estado`, que vuelve a `PENDIENTE_AUTORIZACION`. La resolución ya informada a la API en el STEP 4 no se revierte; un reintento la encuentra igual y sigue (STEP 4.2).
**What Administrativo sees**: un error con `retryable: true`; el estudio sigue en la bandeja.

---

## State Transitions

```
[Estudio.estado = RECHAZADO ("Rechazado")]
   |-- (STEP 1-2.5: Paciente sube PDF; demanda presentada en la API)
   |       --> Demanda creada; 2.ª Autorizacion (PENDIENTE, demanda_id, misma solicitud_externa_id)
   v
[Estudio.estado = PENDIENTE_AUTORIZACION ("Pendiente de autorizacion")]
   |
   |-- (STEP 3-6, resultado = autorizada)
   |       --> Autorizacion = AUTORIZADA; Pago (OBRA_SOCIAL, PAGADO) con % confirmado por la API
   |       v
   |   [Estudio.estado = AUTORIZADO ("Autorizado")] --> Habilita Sacar turno (Escenario 07)
   |
   |-- (STEP 3-6, resultado = rechazada)
   |       --> Autorizacion = RECHAZADA; sin Pago
   |       v
   |   [Estudio.estado = RECHAZADO] --> Puede cargar otra Demanda (vuelve a STEP 1)
   |
   +-- (Fallo en STEP 2/2.5 -> ABORT_CLEANUP_PARTE_1) --> permanece RECHAZADO
   +-- (Fallo en STEP 4/5   -> ABORT_CLEANUP_PARTE_2) --> permanece PENDIENTE_AUTORIZACION
```

*Fuera de alcance:* el pase de un `Estudio` `Rechazado` a pago particular (`Creado` → Escenario 06) es otro workflow; acá no se especifica.

---

## Handoff Contracts

### 1. Frontend Paciente -> Backend (`POST /api/v1/estudios/{estudio_id}/demandas`)
**Content-Type**: `multipart/form-data`
**Payload**: `archivo_pdf`, un PDF (`%PDF-`) de 5 MB como máximo.
**Success response** (`201 Created`):
```json
{
  "ok": true,
  "data": {
    "demanda_id": 9,
    "estudio_id": 101,
    "autorizacion_id": 16,
    "resultado_autorizacion": "pendiente",
    "estado_estudio": "Pendiente de autorizacion"
  }
}
```
- No se devuelve `pdf_path`, para no exponer rutas internas. El PDF se descarga con el Handoff 3.

**Failure response** (`400 PDF_DEMANDA_INVALIDO` / `403 FORBIDDEN_ROLE` / `403 FORBIDDEN_NOT_OWNER` / `404 ESTUDIO_NO_ENCONTRADO` / `409 ESTADO_ESTUDIO_INVALIDO` / `422 DATOS_AUTORIZACION_INVALIDOS` / `500` / `502 OBRAS_SOCIALES_API_UNAVAILABLE`):
```json
{
  "ok": false,
  "error": "Solo se puede cargar una demanda para un estudio en estado Rechazado",
  "code": "ESTADO_ESTUDIO_INVALIDO",
  "retryable": false
}
```
**Timeout**: `10s`
**ON FAILURE**: `ABORT_CLEANUP_PARTE_1`.

---

### 2. Frontend Administrativo -> Backend (`POST /api/v1/estudios/{estudio_id}/autorizaciones`)
Es el **mismo endpoint y contrato** que el Handoff 1 del Escenario 04. Diferencias:
**Payload**:
```json
{
  "resultado": "autorizada",
  "motivo_rechazo": null,
  "codigo_cupon": null,
  "demanda_id": 9,
  "porcentaje_cobertura": "70.00"
}
```
- `porcentaje_cobertura`: **opcional**, solo para reautorizaciones con `resultado == "autorizada"` (de 0 a 100). Es el porcentaje que fija la obra social ante la demanda y puede ser distinto del que tiene por defecto (pág. 15). Si no viene, se usa `obra_social.porcentaje_cobertura`. Fuera de rango: `422 DATOS_AUTORIZACION_INVALIDOS`.
- `demanda_id`: **opcional**. El servidor toma la `Autorizacion` pendiente; si viene, tiene que coincidir (`422` si no).
- `motivo_rechazo`: obligatorio si `resultado == "rechazada"` (de 3 a 500 caracteres).
- `solicitud_externa_id`: no se envía; lo gestiona el sistema.

**Success response** (`200 OK`):
```json
{
  "ok": true,
  "data": {
    "autorizacion_id": 16,
    "estudio_id": 101,
    "demanda_id": 9,
    "resultado": "autorizada",
    "estado_estudio": "Autorizado",
    "registrada_por_id": 12,
    "pago": {
      "pago_id": 92,
      "presupuesto_id": 33,
      "tipo": "obra_social",
      "monto_usd": "560.00",
      "cobertura_obra_social_usd": "448.00",
      "descuento_cupon_usd": "0.00",
      "anulado": false
    }
  }
}
```
(`pago: null` si `resultado == "rechazada"`.)
**Failure response**: los del 04 (`403 FORBIDDEN_ROLE`, `404`, `409 ESTADO_ESTUDIO_INVALIDO`, `409 RESULTADO_DISTINTO_EN_OBRA_SOCIAL`, `422 DATOS_AUTORIZACION_INVALIDOS`, `422 CUPON_NO_VIGENTE`, `502 OBRAS_SOCIALES_API_UNAVAILABLE`, `502 CUPONES_API_UNAVAILABLE`).
**Timeout**: `10s`
**ON FAILURE**: `ABORT_CLEANUP_PARTE_2`.

---

### 3. Frontend Administrativo / Paciente -> Backend (descarga del PDF de la demanda)
**Endpoint**: `GET /api/v1/estudios/{estudio_id}/demandas/{demanda_id}/pdf`
**Autorización**: `Rol.ADMINISTRATIVO`, o `Rol.PACIENTE` titular del `Estudio`. Se verifica además que `demanda.estudio_id == estudio_id` (evita IDOR).
**Success response** (`200 OK`): `Content-Type: application/pdf`, `Content-Disposition: attachment; filename="demanda_estudio_<id>.pdf"`, `X-Content-Type-Options: nosniff`. Los bytes se leen con `almacenamiento_service.leer_bytes(demanda.pdf_path)`.
**Failure response**: `403 FORBIDDEN_ROLE` / `403 FORBIDDEN_NOT_OWNER`, `404 DEMANDA_NO_ENCONTRADA` (no existe, es de otro estudio o el archivo ya no está).
**Timeout**: `5s`

---

### 4. Backend -> `API de obras sociales` (presentación de la demanda)
**Endpoint**: `POST {OBRA_SOCIAL_API_URL}/solicitudes/{solicitud_externa_id}/demanda` (header `x-api-key`)
**Payload**: `multipart/form-data`, campo `archivo` (PDF de 5 MB como máximo).
**Success**: `201 Created` con la solicitud y la demanda registradas.
**Failure**: `409` (ya hay una demanda sin resolver) -> conciliación: se toma como presentada (STEP 2.5, D1); `4xx` de validación -> `PDF_DEMANDA_INVALIDO`; `5xx`/timeout -> `OBRAS_SOCIALES_API_UNAVAILABLE`.
**Timeout**: `5s`

### 5. Dependencia hacia el Escenario 04 (bandeja)
`GET /api/v1/autorizaciones/pendientes` suma `demanda_id` (`int | null`) a cada ítem, para que el `Administrativo` distinga las reautorizaciones y pueda abrir el Handoff 3.

---

## Cleanup Inventory

| Resource | Created at step | Destroyed by | Destroy method |
|---|---|---|---|
| PDF en `storage/demandas/estudio_<id>_demanda_<ts>.pdf` (local o Supabase) | STEP 2 | `ABORT_CLEANUP_PARTE_1` | `almacenamiento_service.eliminar_archivo(ruta)` |
| Demanda presentada en la `API de obras sociales` | STEP 2.5 | — | **No reversible.** Un reintento recibe `409` y se concilia (D1). |
| Fila en `demandas` | STEP 2.5 | `ABORT_CLEANUP_PARTE_1` | `EconomiaRepo.deshacer_cambios()` |
| 2.ª fila en `autorizaciones` (`PENDIENTE`) | STEP 2.5 | `ABORT_CLEANUP_PARTE_1` | `EconomiaRepo.deshacer_cambios()` |
| `estudios.estado = PENDIENTE_AUTORIZACION`, `registro_modificaciones` y `avisos` | STEP 2.5 | `ABORT_CLEANUP_PARTE_1` | `EconomiaRepo.deshacer_cambios()` |
| Resolución informada a la API | STEP 4 | — | No reversible; un reintento la encuentra igual y sigue. |
| `autorizaciones.resultado`, `pagos`, `cupones.usado` y `estudios.estado` | STEP 5 | `ABORT_CLEANUP_PARTE_2` | `EconomiaRepo.deshacer_cambios()` |

---

## Reality Checker Findings

| # | Finding | Severity | Spec section affected | Resolution |
|---|---|---|---|---|
| RC-1 | En `economia.py`, `Demanda` tiene `estudio_id`, `pdf_path` (`String(500)`) y `fecha`; `Autorizacion` tiene `demanda_id` y `solicitud_externa_id`, con el comentario *"Una reautorizacion es una nueva fila para el mismo estudio"*. | Low | STEP 2.5 | Se inserta una nueva fila con `demanda_id` y la misma `solicitud_externa_id`. |
| RC-2 | `.ai/2-Glosario_LEL.md` (`Estado: Rechazado`): *"El paciente carga una demanda y pide la reautorización. El estudio vuelve a Pendiente de autorización"*. | Low | State Transitions | Alineado con los 14 estados. |
| RC-3 | La v1.1 permitía PDFs de hasta 10 MB, pero la `API de obras sociales` acepta hasta 5 MB (`MAX_PDF_BYTES`, pág. 13). | High | STEP 1 | El límite pasa a 5 MB. |
| RC-4 | La v1.1 no presentaba la demanda en la API ni informaba allí la resolución; la v1.3 del 04 sí integra la API (STEP 1.5). | High | STEP 2.5, STEP 4 | Se agregaron STEP 2.5 y STEP 4, que reutilizan `presentar_demanda` y el patrón de `resolver_solicitud`. |
| RC-5 | La v1.1 guardaba en disco con `os.remove`; el proyecto usa `almacenamiento_service` (local o Supabase). | Medium | STEP 2, Cleanup | Se usa `guardar_bytes` / `eliminar_archivo` / `leer_bytes`. |
| RC-6 | El servicio real es `autorizacion_service` / `obra_social_service`, no `economia_service`. | Low | Actors | Nombres corregidos. |
| RC-7 | El endpoint `/obra-social` del 04 devuelve `FORBIDDEN_NOT_OWNER` también para el rol equivocado (`web/api/autorizaciones.py`). | Low | — (Escenario 04) | Corregido el 2026-12-04: el router devuelve `FORBIDDEN_ROLE` y hay un test. |
| RC-8 | La API tiene un estado `demanda_en_curso` que **no figura** en `.ai/APIs/API_Obra_Social.md`. `obra_social_service.resolver_solicitud` solo simula con `"pendiente"` y no manda `porcentaje`. | High | STEP 2.5, STEP 4 | Spec actualizada; hay que adaptar `resolver_solicitud` al implementar. |

---

## Test Cases

| Test | Trigger | Expected behavior |
|---|---|---|
| **TC-01: Happy path Parte 1** | `POST /demandas` con un PDF válido por el titular de un estudio `Rechazado`. API responde `201`. | `201`; fila en `demandas`; 2.ª `Autorizacion` (`PENDIENTE`, `demanda_id`, misma `solicitud_externa_id`); estado `PENDIENTE_AUTORIZACION`; auditoría; `Aviso` a los administrativos; la respuesta **no** contiene `pdf_path`. |
| **TC-02: Happy path Parte 2, autorizada** | `POST /autorizaciones` con `{"resultado": "autorizada"}` sobre una reautorización pendiente. | `200`; la 2.ª fila pasa a `AUTORIZADA` y la 1.ª sigue `RECHAZADA`; `Pago` `OBRA_SOCIAL` con el % confirmado por la API; estado `AUTORIZADO`; `Aviso` APP + MAIL. |
| **TC-03: Parte 2, rechazada** | `{"resultado": "rechazada", "motivo_rechazo": "..."}`. | `200`; `Autorizacion` `RECHAZADA`; sin `Pago`; estado `RECHAZADO`; se puede cargar otra demanda (TC-01 de nuevo da `201`). |
| **TC-04: Estudio no Rechazado** | `POST /demandas` sobre un estudio `Creado` o `Pendiente de autorización`. | `409 ESTADO_ESTUDIO_INVALIDO`; sin archivo ni filas. |
| **TC-05: Archivo que no es PDF** | `.txt`, o un archivo con MIME `application/pdf` que no empieza con `%PDF-`. | `400 PDF_DEMANDA_INVALIDO`. |
| **TC-06: PDF de más de 5 MB** | PDF de 5 MB + 1 byte. | `400 PDF_DEMANDA_INVALIDO` (o `413` del framework antes de leer); no se llama a la API. |
| **TC-07: Rol incorrecto en Parte 1** | `POST /demandas` hecho por un `Médico`. | `403 FORBIDDEN_ROLE`. |
| **TC-08: Paciente no titular** | `POST /demandas` de otro paciente. | `403 FORBIDDEN_NOT_OWNER`. |
| **TC-09: Rol incorrecto en Parte 2** | `POST /autorizaciones` hecho por el `Paciente`. | `403 FORBIDDEN_ROLE`. |
| **TC-10: API caída al presentar la demanda** | `presentar_demanda` lanza `ClienteError`. | `502 OBRAS_SOCIALES_API_UNAVAILABLE`; PDF borrado; sin filas; sigue `RECHAZADO`. |
| **TC-11: Reintento tras un commit fallido (conciliación)** | Estudio `Rechazado`; `presentar_demanda` responde `409` (la demanda ya está en la API). | `201`; se crean `Demanda` y `Autorizacion` (`PENDIENTE`) normalmente; log `WARNING` de conciliación. |
| **TC-12: Falla de DB después de guardar el PDF** | Excepción forzada en el commit del STEP 2.5. | `ABORT_CLEANUP_PARTE_1`: `eliminar_archivo` llamado; rollback; sigue `RECHAZADO`. |
| **TC-13: Doble envío concurrente** | Dos `POST /demandas` simultáneos del titular. | Uno da `201`; el otro, `409 ESTADO_ESTUDIO_INVALIDO`; una sola `Demanda`. |
| **TC-14: Resultado distinto en la API** | La API tiene la demanda rechazada y el `Administrativo` manda `autorizada`. | `409 RESULTADO_DISTINTO_EN_OBRA_SOCIAL`; sin cambios. |
| **TC-15: `demanda_id` que no coincide** | `POST /autorizaciones` con un `demanda_id` distinto del de la autorización pendiente. | `422 DATOS_AUTORIZACION_INVALIDOS`. |
| **TC-16: Descarga del PDF** | `GET /demandas/{id}/pdf` por un administrativo, por el titular, por otro paciente y con un `demanda_id` de otro estudio. | `200` (`application/pdf`, `attachment`), `200`, `403 FORBIDDEN_NOT_OWNER` y `404 DEMANDA_NO_ENCONTRADA`. |
| **TC-18: Porcentaje fijado ante la demanda** | Solicitud en `demanda_en_curso`; `{"resultado": "autorizada", "porcentaje_cobertura": "70.00"}` (la obra social tiene 80 % por defecto). | Se llama a `simular_autorizacion(url, 70)`; `Pago.cobertura_obra_social_usd` se calcula con el % que confirma la API. |
| **TC-17: Reautorización con cupón** | `{"resultado": "autorizada", "codigo_cupon": "CUPON20"}` vigente. | El `Pago` registra la cobertura y el `descuento_cupon_usd`; el cupón queda usado. |

---

## Assumptions

| # | Assumption | Where verified | Risk if wrong |
|---|---|---|---|
| A1 | El modelo soporta varios ciclos de demanda: cada uno suma una fila en `demandas` y otra en `autorizaciones` sobre la misma `solicitud_externa_id`. | `economia.py`; `.ai/APIs/API_Obra_Social.md` pág. 15 (*"Luego se puede cargar otra demanda"*). | Bajo. |
| A2 | Las URLs de simulación para resolver la demanda son las mismas `urls_simulacion` de la solicitud, así que no hace falta guardarlas localmente. | **Verificado** (2026-12-04, `POST /solicitudes/{id}/demanda` de prueba sobre una solicitud rechazada): (a) responde `201` con la solicitud completa y las **mismas** `urls_simulacion` (mismo token); (b) la solicitud pasa a `estado = "demanda_en_curso"`, `resuelta_at = null` y `demandas_presentadas` sube en 1, y mantiene el `motivo_rechazo` anterior; (c) un segundo `POST /demanda` da `409` (`codigo: "ESTADO_INVALIDO"`, `detalle.estado_actual: "demanda_en_curso"`) sin cambiar nada. **No hace falta migración.** | Ninguno. Es obligatorio que `resolver_solicitud` acepte `"demanda_en_curso"` (ver STEP 4). |
| A3 | Hacer la llamada HTTP (STEP 2.5) con el lock `FOR UPDATE` abierto es aceptable por consistencia con el STEP 1.5 del 04 (timeout de 5 s). | Escenario 04 v1.3. | Bajo: bloquea solo ese estudio. |

## Decisiones

- **D1 (2026-12-04)**: ante un `409` de `POST /demanda`, el sistema concilia en vez de fallar. Fundamento: solo este sistema presenta demandas sobre su solicitud, y el chequeo local `estado == RECHAZADO` (con lock `FOR UPDATE`) garantiza que no hay otro ciclo de demanda abierto. Así que el `409` solo puede venir de un intento propio que llegó a la API y falló al guardarse localmente. Fallar dejaría al paciente bloqueado sin salida (cada reintento daría `409`).

## Open Questions

- Ninguna. OQ-1 se resolvió con la decisión D1, y OQ-2 se verificó contra la API (A2).

## Spec vs Reality Audit Log

| Date | Finding | Action taken |
|---|---|---|
| 2026-10-28 | Especificación inicial creada y verificada contra `economia.py` y `estudios.py`. | Marcada como `Approved`. |
| 2026-11-17 | Transiciones de `Estudio` registradas en `registro_modificaciones` y compatibilidad con los campos de `Pago` de MercadoPago/cuotas. | Actualizada a v1.1. |
| 2026-12-04 | Alineada con el 04 v1.3 y con la `API de obras sociales`: presentación de la demanda (STEP 2.5) y resolución en la API (STEP 4); PDF de 5 MB como máximo; rama de rechazo; contrato del Handoff 2 igual al del 04 (sin `solicitud_externa_id`, con `motivo_rechazo` y `demanda_id` opcional); `almacenamiento_service`; `pdf_path` fuera de la respuesta; endpoint de descarga (Handoff 3); códigos `FORBIDDEN_ROLE` / `FORBIDDEN_NOT_OWNER`; nombres de servicios reales. | Actualizada a v2.0. |
| 2026-12-04 | Prueba real contra la API: estado `demanda_en_curso`, URLs de simulación iguales, `409 ESTADO_INVALIDO` al segundo envío. Se resuelven A2/OQ-2, la conciliación D1 se confirma con GET y se agrega `porcentaje_cobertura` opcional en el Handoff 2. | v2.0 (ajustes) |
