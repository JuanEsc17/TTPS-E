# ADR-005: Frontera de responsabilidades entre el Escenario 06 y el Escenario 38 (MercadoPago)

## Status
Accepted (2026-11-30) — refina [ADR-001](./ADR-001-pagos-en-cuotas-mercadopago.md)

## Context
El [Escenario 06](../specs/escenario-06-pagar-un-estudio-particular.md) (v2.0, pagar un estudio particular) y el [Escenario 38](../specs/escenario-38-pagar-cuota-con-mercadopago.md) (v1.0, pagar una cuota con MercadoPago) especificaban por duplicado las mismas piezas de la integración con la `API de MercadoPago`, y en un caso se contradecían:

| # | Pieza | Esc. 06 v2.0 | Esc. 38 v1.0 | Problema |
|---|---|---|---|---|
| S1 | Webhook `POST /api/v1/webhooks/mercadopago` (firma `x-signature`, `GET /v1/payments/{id}`, idempotencia, `FOR UPDATE`) | STEP 4 + Handoff 2 | STEP 3 | Dos especificaciones del mismo endpoint |
| S2 | Creación de la preferencia (`MercadoPagoClient.crear_preferencia`) | STEP 3 (cuota #1) | STEP 2 (cuotas `>= 2`) | Misma operación descrita dos veces |
| S3 | `Pago.estado` al aprobarse una `Cuota` | `N == 1 -> PAGADO`, `N > 1 -> PARCIAL` | "Todas pagadas -> `PAGADO`, si no `PARCIAL`" | Dos redacciones de la misma regla |
| S4 | Rechazo de una `Cuota` | `Pago.estado = RECHAZADO` | Solo `Cuota.estado = RECHAZADA` | **Contradicción** |
| S5 | Contrato de `MercadoPagoClient` | Solo nombra `crear_preferencia` | Ídem | Consultar pago y validar firma sin nombre ni contrato |
| S6 | Modelo (`cuotas`, campos MP de `pagos`, `EstadoPago`, `EstadoCuota`, `MedioPago`) | RC-1 | RC-1 | Sin dueño: riesgo de dos migraciones Alembic (dos *heads*) |

Además, los escenarios los implementan personas distintas (06 y 38 están asignados a integrantes diferentes del equipo). Sin una frontera explícita, ambos tocarían el mismo webhook y el mismo `economia_service`.

## Decision
**Toda la integración con la `API de MercadoPago` vive en el Escenario 38.** El Escenario 06 queda como lógica de negocio del alta del plan de pago y de los efectos de la primera cuota, y delega en el 38 todo lo que hable con MercadoPago.

### Responsabilidades

| Pieza | Dueño | Notas |
|---|---|---|
| `clients/mercadopago_client.py` (`MercadoPagoClient`) | **Esc. 38** | Contrato abajo. |
| `economia_service.generar_checkout_cuota(cuota)` | **Esc. 38** | Crea la preferencia de **cualquier** `Cuota` (incluida la #1). **No hace commit**: confirma quien la invoca. |
| `POST /api/v1/cuotas/{cuota_id}/pagar` y `GET /api/v1/estudios/{estudio_id}/cuotas` | **Esc. 38** | Cuotas `numero_cuota >= 2`. |
| Webhook `POST /api/v1/webhooks/mercadopago` (`webhooks_router`) | **Esc. 38** | Único para todas las cuotas. |
| Job diario de vencimiento (`marcar_cuotas_vencidas`) | **Esc. 38** | — |
| Modelo y **única** migración de `pagos` / `cuotas` + enums | **Esc. 06** | El 38 lo declara como dependencia. |
| `POST /api/v1/estudios/{estudio_id}/pagos` | **Esc. 06** | Validaciones, cupón, prorrateo, persistencia del plan, caso cupón 100% sin MP. |
| `economia_service.confirmar_primera_cuota(pago, cuota)` | **Esc. 06** | Canje del cupón, `ausencias = 0` con auditoría, aviso y habilitación de `Sacar turno`. |

### Puntos de contacto entre ambos escenarios
1. **06 -> 38 (inicio del pago):** el STEP 3 del 06 persiste `Pago` + `Cuotas` y luego invoca `generar_checkout_cuota(cuota_1)` dentro de la misma transacción; si MercadoPago falla, el 06 ejecuta `rollback` y no queda ninguna fila.
2. **38 -> 06 (confirmación de la cuota #1):** cuando el webhook del 38 confirma `approved` para una `Cuota` con `numero_cuota == 1`, invoca `confirmar_primera_cuota(pago, cuota)` **en la misma transacción y antes del commit**. Si falla, `rollback` y `503` para que MercadoPago reintente el webhook.

### Reglas unificadas
- **S3 — `Pago.estado` ante `approved`:** si todas las `Cuotas` del `Pago` quedan `PAGADA` -> `PAGADO`; si no -> `PARCIAL`. (Para la cuota #1 equivale a `N == 1 -> PAGADO`, `N > 1 -> PARCIAL`.)
- **S4 — rechazo (`rejected` / `cancelled`):**
  - Cuota #1 -> `Cuota.estado = RECHAZADA` y `Pago.estado = RECHAZADO`. El plan nunca se activó: el `Paciente` reinicia desde el Esc. 06 (el `Pago` anterior se anula en su STEP 1).
  - Cuota `>= 2` -> `Cuota.estado = RECHAZADA`; `Pago.estado` se mantiene `PARCIAL`. El `Paciente` reintenta por el Esc. 38.

### Contrato de `MercadoPagoClient` (S5)
Los nombres son la propuesta de este ADR. Cualquier cambio se acuerda entre los dueños del 06 y del 38 y se refleja en la spec del 38.

```python
crear_preferencia(*, titulo: str, monto: Decimal, external_reference: str,
                  notification_url: str, back_urls: dict[str, str]) -> {"id": str, "init_point": str}
obtener_pago(payment_id: str) -> {"id": str, "status": str, "status_detail": str, "external_reference": str}
validar_firma(headers: Mapping[str, str], data_id: str) -> bool
```
- `external_reference` siempre con formato `"pago:{pago_id}:cuota:{cuota_id}"`.
- Errores de conexión/timeout o `5xx` -> excepción transitoria (el servicio responde `502 MERCADOPAGO_UNAVAILABLE`, `retryable: true`).

## Consequences
- **Positivas:** una sola especificación del webhook y de la creación de preferencias; desaparece la contradicción en el rechazo; una sola migración; cada integrante puede trabajar en paralelo contra un contrato fijo (el 06 con `MercadoPagoClient` mockeado).
- **Negativas / Trade-offs:** el 06 y el 38 quedan acoplados por dos llamadas directas entre funciones de `economia_service` (en lugar de eventos). Se acepta porque ambos están en el mismo módulo y la misma transacción, y un esquema de eventos agregaría complejidad sin beneficio en este proyecto.
- **Orden de implementación:** el modelo y la migración (06) deben existir antes de que el 38 pueda probarse contra la base; `MercadoPagoClient` (38) puede mockearse en los tests del 06 mientras tanto.
- **Reversibilidad:** alta. Si más adelante se prefiere desacoplar, los dos puntos de contacto pueden convertirse en eventos de dominio sin cambiar el comportamiento observable.
