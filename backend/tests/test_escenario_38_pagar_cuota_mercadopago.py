"""Tests unitarios y de aceptacion del Escenario 38: Pagar cuota con MercadoPago.

Spec: docs/specs/escenario-38-pagar-cuota-con-mercadopago.md (v1.1)
ADR:  docs/ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import func, select
from src.clients import (
    ClienteAutenticacionError,
    ClienteConexionError,
    ClienteServicioError,
    ClienteValidacionError,
    EmailClient,
    MercadoPagoClient,
)
from src.core.models import (
    Aviso,
    CanalAviso,
    Configuracion,
    Cuota,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    Estudio,
    Medico,
    MedioPago,
    Paciente,
    Pago,
    Patologia,
    Presupuesto,
    Rol,
    TipoPago,
    Usuario,
)
from src.core.services.economia_service import (
    COTIZACION_USD_ARS_DEFAULT,
    EconomiaService,
)
from src.core.services.excepciones import ErrorDominio
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token

WEBHOOK_SECRET = "secreto-webhook-mp-test-38"
INIT_POINT_BASE = "https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id="


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _auth_headers(app, usuario: Usuario) -> dict[str, str]:
    token = emitir_token(
        str(app.config["SECRET_KEY"]),
        usuario_id=usuario.id,
        rol=usuario.rol.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    return {"Authorization": f"Bearer {token}"}


def _firmar_webhook(
    *,
    data_id: str,
    request_id: str = "req-mp-001",
    ts: str = "1733140000",
    secret: str = WEBHOOK_SECRET,
) -> dict[str, str]:
    partes = []
    if data_id:
        partes.append(f"id:{data_id.lower()};")
    if request_id:
        partes.append(f"request-id:{request_id};")
    partes.append(f"ts:{ts};")
    manifest = "".join(partes)
    v1 = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={v1}", "x-request-id": request_id}


def _contar_avisos(session, usuario_id: int) -> int:
    return session.scalar(select(func.count()).select_from(Aviso).where(Aviso.usuario_id == usuario_id)) or 0


class _MercadoPagoFake(MercadoPagoClient):
    """Fake en memoria que usa la validacion HMAC real de MercadoPagoClient."""

    def __init__(self, webhook_secret: str = WEBHOOK_SECRET) -> None:
        super().__init__(
            base_url="https://api.mercadopago.test",
            access_token="TEST-token-falso",
            webhook_secret=webhook_secret,
        )
        self.preferencias_creadas: list[dict] = []
        self.pagos_remotos: dict[str, dict] = {}
        self.errores_preferencia: list[Exception] = []
        self.error_obtener_pago: Exception | None = None
        self.intentos_preferencia = 0

    def crear_preferencia(
        self,
        *,
        titulo: str,
        monto: Decimal | float,
        external_reference: str,
        notification_url: str,
        back_urls,
        item_id: str | None = None,
    ) -> dict[str, str]:
        self.intentos_preferencia += 1
        if self.errores_preferencia:
            exc = self.errores_preferencia.pop(0)
            raise exc
        pref_id = f"pref-{len(self.preferencias_creadas) + 1}"
        self.preferencias_creadas.append(
            {
                "id": pref_id,
                "titulo": titulo,
                "monto": Decimal(str(monto)),
                "external_reference": external_reference,
                "notification_url": notification_url,
                "back_urls": dict(back_urls),
            }
        )
        return {"id": pref_id, "init_point": f"{INIT_POINT_BASE}{pref_id}"}

    def obtener_pago(self, payment_id: str | int) -> dict[str, str]:
        if self.error_obtener_pago is not None:
            raise self.error_obtener_pago
        return self.pagos_remotos[str(payment_id)]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mp_fake(app) -> _MercadoPagoFake:
    fake = _MercadoPagoFake()
    app.config["MERCADOPAGO_CLIENT"] = fake
    app.config["MERCADOPAGO_NOTIFICATION_URL"] = "https://api.lab.test/api/v1/webhooks/mercadopago"
    app.config["FRONTEND_URL"] = "https://app.lab.test"
    app.config["EMAIL_CLIENT"] = MagicMock(spec=EmailClient)
    return fake


@pytest.fixture
def escenario(session):
    patologia = Patologia(nombre="Enfermedad de Fabry", descripcion="Lisosomal")
    session.add(patologia)
    session.flush()

    def _usuario(rol: Rol, email: str) -> Usuario:
        u = Usuario(
            email=email,
            password_hash="hash",
            rol=rol,
            nombre="Nombre",
            apellido=rol.value,
            telefono="1155556666",
            debe_cambiar_password=False,
        )
        session.add(u)
        session.flush()
        return u

    u_admin = _usuario(Rol.ADMINISTRATIVO, "admin38@lab.test")
    u_med = _usuario(Rol.MEDICO, "med38@lab.test")
    u_pac = _usuario(Rol.PACIENTE, "pac38@lab.test")
    u_otro = _usuario(Rol.PACIENTE, "otro38@lab.test")

    medico = Medico(usuario_id=u_med.id, matricula="MN-38001")
    session.add(medico)
    session.flush()

    pac = Paciente(
        usuario_id=u_pac.id,
        medico_id=medico.id,
        dni="38000001",
        fecha_nacimiento=date(1990, 5, 10),
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica="HC-38",
        tipo_sospecha="clinica",
    )
    otro_pac = Paciente(
        usuario_id=u_otro.id,
        medico_id=medico.id,
        dni="38000002",
        fecha_nacimiento=date(1992, 5, 10),
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica="HC-39",
        tipo_sospecha="clinica",
    )
    session.add_all([pac, otro_pac])
    session.flush()

    def _crear_plan(
        *,
        cantidad_cuotas: int = 3,
        estado_pago: EstadoPago = EstadoPago.PARCIAL,
        estados_cuotas: list[EstadoCuota] | None = None,
        vencimientos: list[date] | None = None,
        anulado: bool = False,
        monto_cuota: str = "150.00",
    ) -> tuple[Estudio, Pago, list[Cuota]]:
        est = Estudio(
            paciente_id=pac.id,
            medico_id=medico.id,
            patologia_sospechada_id=patologia.id,
            estado=EstadoEstudio.CREADO,
        )
        session.add(est)
        session.flush()
        monto_total = Decimal(monto_cuota) * cantidad_cuotas
        pres = Presupuesto(
            estudio_id=est.id,
            emitido_por_id=u_admin.id,
            cantidad_genes=4,
            monto_total_usd=monto_total,
        )
        session.add(pres)
        session.flush()
        pago = Pago(
            presupuesto_id=pres.id,
            tipo=TipoPago.PARTICULAR,
            medio_pago=MedioPago.MERCADOPAGO,
            estado=estado_pago,
            cantidad_cuotas=cantidad_cuotas,
            monto_usd=monto_total,
            descuento_cupon_usd=Decimal("0.00"),
            anulado=anulado,
            mp_external_reference=f"estudio:{est.id}:pago:{est.id}",
        )
        session.add(pago)
        session.flush()
        hoy = date.today()
        cuotas: list[Cuota] = []
        for idx in range(cantidad_cuotas):
            num = idx + 1
            estado_c = (
                estados_cuotas[idx]
                if estados_cuotas is not None
                else (EstadoCuota.PAGADA if num == 1 and estado_pago == EstadoPago.PARCIAL else EstadoCuota.PENDIENTE)
            )
            vence = vencimientos[idx] if vencimientos is not None else hoy + timedelta(days=30 * idx)
            c = Cuota(
                pago_id=pago.id,
                numero_cuota=num,
                monto_usd=Decimal(monto_cuota),
                fecha_vencimiento=vence,
                estado=estado_c,
                pagada_en=datetime.now() if estado_c == EstadoCuota.PAGADA else None,
            )
            session.add(c)
            cuotas.append(c)
        session.flush()
        session.commit()
        return est, pago, cuotas

    session.commit()
    return {
        "u_pac": u_pac,
        "u_otro": u_otro,
        "u_med": u_med,
        "pac": pac,
        "crear_plan": _crear_plan,
    }


# ---------------------------------------------------------------------------
# Tests unitarios de MercadoPagoClient
# ---------------------------------------------------------------------------

def test_mercadopago_client_crear_preferencia_https_y_localhost():
    cuerpos: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer TEST-token-123"
        assert request.url.path == "/checkout/preferences"
        cuerpos.append(json.loads(request.content))
        return httpx.Response(
            201,
            json={
                "id": "pref-xyz",
                "init_point": "https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id=pref-xyz",
            },
        )

    mp = MercadoPagoClient(
        access_token="TEST-token-123",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    res_https = mp.crear_preferencia(
        titulo="Estudio #1 - Cuota 1/3",
        monto=Decimal("180000.50"),
        external_reference="pago:10:cuota:20",
        notification_url="https://api.lab.test/api/v1/webhooks/mercadopago",
        back_urls={"success": "https://app.lab.test/retorno", "failure": "https://app.lab.test/retorno"},
    )
    assert res_https["id"] == "pref-xyz"
    assert cuerpos[0]["items"][0]["currency_id"] == "ARS"
    assert cuerpos[0]["items"][0]["unit_price"] == 180000.5
    assert cuerpos[0]["auto_return"] == "approved"
    assert cuerpos[0]["external_reference"] == "pago:10:cuota:20"
    assert cuerpos[0]["notification_url"] == (
        "https://api.lab.test/api/v1/webhooks/mercadopago?source_news=webhooks"
    )

    mp.crear_preferencia(
        titulo="Estudio #1 - Cuota 2/3",
        monto=Decimal("50000.00"),
        external_reference="pago:10:cuota:21",
        notification_url="https://ngrok.test/api/v1/webhooks/mercadopago",
        back_urls={"success": "http://localhost:5173/retorno"},
    )
    assert "auto_return" not in cuerpos[1]


def test_mercadopago_client_obtener_pago_y_validaciones():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/payments/9876543210":
            return httpx.Response(
                200,
                json={
                    "id": 9876543210,
                    "status": "approved",
                    "status_detail": "accredited",
                    "external_reference": "pago:4:cuota:9",
                },
            )
        if request.url.path == "/v1/payments/401":
            return httpx.Response(401, json={"message": "unauthorized"})
        return httpx.Response(503, json={"message": "unavailable"})

    mp = MercadoPagoClient(
        access_token="TEST-token",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    pago = mp.obtener_pago("9876543210")
    assert pago == {
        "id": "9876543210",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": "pago:4:cuota:9",
    }

    with pytest.raises(ClienteValidacionError):
        mp.obtener_pago("../etc/passwd")
    with pytest.raises(ClienteAutenticacionError):
        mp.obtener_pago("401")
    with pytest.raises(ClienteServicioError):
        mp.obtener_pago("503")


def test_mercadopago_client_validar_firma_hmac():
    mp = MercadoPagoClient(webhook_secret=WEBHOOK_SECRET)
    headers_ok = _firmar_webhook(data_id="9876543210", request_id="req-abc", ts="1700000000")
    assert mp.validar_firma(headers_ok, "9876543210") is True
    assert mp.validar_firma(headers_ok, "9999999999") is False
    assert mp.validar_firma({"x-signature": "ts=1700000000,v1=deadbeef"}, "9876543210") is False
    assert mp.validar_firma({}, "9876543210") is False

    # Sin secreto configurado siempre rechaza (fail-closed)
    mp_sin_secreto = MercadoPagoClient(webhook_secret="")
    assert mp_sin_secreto.validar_firma(headers_ok, "9876543210") is False


# ---------------------------------------------------------------------------
# Tests de aceptacion Escenario 38 (TC-01 a TC-14)
# ---------------------------------------------------------------------------

def test_tc01_happy_path_pago_cuota_2_y_cotizacion_usd_ars(app, client, session, mp_fake, escenario):
    session.add(Configuracion(clave="cotizacion_usd_ars", valor="1350.50"))
    session.commit()

    est, pago, cuotas = escenario["crear_plan"](cantidad_cuotas=3, estado_pago=EstadoPago.PARCIAL, monto_cuota="100.00")
    cuota_2 = cuotas[1]

    resp = client.post(
        f"/api/v1/cuotas/{cuota_2.id}/pagar",
        headers=_auth_headers(app, escenario["u_pac"]),
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["data"]["cuota_id"] == cuota_2.id
    assert body["data"]["pago_id"] == pago.id
    assert body["data"]["numero_cuota"] == 2
    assert body["data"]["monto_usd"] == "100.00"
    assert body["data"]["mp_preference_id"] == "pref-1"
    assert body["data"]["init_point"].startswith(INIT_POINT_BASE)

    # Verifica conversion USD -> ARS usando cotizacion_usd_ars y formato de external_reference
    assert len(mp_fake.preferencias_creadas) == 1
    pref = mp_fake.preferencias_creadas[0]
    assert pref["monto"] == Decimal("135050.00")
    assert pref["external_reference"] == f"pago:{pago.id}:cuota:{cuota_2.id}"
    assert f"/paciente/estudios/{est.id}/pago/retorno?cuota_id={cuota_2.id}" in pref["back_urls"]["success"]

    # Webhook approved para cuota #2 -> Cuota #2 PAGADA y Pago sigue PARCIAL (falta cuota #3)
    mp_fake.pagos_remotos["7001"] = {
        "id": "7001",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuota_2.id}",
    }
    resp_wh = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7001"}},
        headers=_firmar_webhook(data_id="7001"),
    )
    assert resp_wh.status_code == 200
    assert resp_wh.get_json() == {"ok": True}

    session.expire_all()
    c2_db = session.get(Cuota, cuota_2.id)
    pago_db = session.get(Pago, pago.id)
    assert c2_db.estado == EstadoCuota.PAGADA
    assert c2_db.mp_payment_id == "7001"
    assert c2_db.pagada_en is not None
    assert pago_db.estado == EstadoPago.PARCIAL
    assert _contar_avisos(session, escenario["u_pac"].id) == 2  # APP + MAIL


def test_tc02_pago_ultima_cuota_completa_el_plan(client, session, mp_fake, escenario):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=3,
        estado_pago=EstadoPago.PARCIAL,
        estados_cuotas=[EstadoCuota.PAGADA, EstadoCuota.PAGADA, EstadoCuota.PENDIENTE],
    )
    cuota_3 = cuotas[2]
    mp_fake.pagos_remotos["7002"] = {
        "id": "7002",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuota_3.id}",
    }

    resp = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.updated", "data": {"id": "7002"}},
        headers=_firmar_webhook(data_id="7002"),
    )
    assert resp.status_code == 200

    session.expire_all()
    assert session.get(Cuota, cuota_3.id).estado == EstadoCuota.PAGADA
    assert session.get(Pago, pago.id).estado == EstadoPago.PAGADO


def test_tc03_rechazo_al_intentar_pagar_cuota_no_pagable_y_permisos(app, client, mp_fake, escenario):
    est, _, cuotas = escenario["crear_plan"](
        cantidad_cuotas=3,
        estado_pago=EstadoPago.PARCIAL,
        estados_cuotas=[EstadoCuota.PAGADA, EstadoCuota.PAGADA, EstadoCuota.ANULADA],
    )
    headers_pac = _auth_headers(app, escenario["u_pac"])

    # Cuota #1, cuota PAGADA y cuota ANULADA -> 409 CUOTA_NO_PAGABLE
    for c in cuotas:
        resp = client.post(f"/api/v1/cuotas/{c.id}/pagar", headers=headers_pac)
        assert resp.status_code == 409
        assert resp.get_json()["code"] == "CUOTA_NO_PAGABLE"

    # Cuota #1 aunque estuviera PENDIENTE en plan PENDIENTE -> 409 CUOTA_NO_PAGABLE
    _, _, cuotas_pend = escenario["crear_plan"](
        cantidad_cuotas=2,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE],
    )
    resp_c1 = client.post(f"/api/v1/cuotas/{cuotas_pend[0].id}/pagar", headers=headers_pac)
    assert resp_c1.status_code == 409
    assert resp_c1.get_json()["code"] == "CUOTA_NO_PAGABLE"

    # Otro paciente -> 403; cuota inexistente -> 404
    resp_403 = client.post(
        f"/api/v1/cuotas/{cuotas[1].id}/pagar",
        headers=_auth_headers(app, escenario["u_otro"]),
    )
    assert resp_403.status_code == 403
    assert resp_403.get_json()["code"] == "FORBIDDEN_NOT_OWNER"

    resp_404 = client.post("/api/v1/cuotas/999999/pagar", headers=headers_pac)
    assert resp_404.status_code == 404
    assert resp_404.get_json()["code"] == "CUOTA_NO_ENCONTRADA"

    # GET /api/v1/estudios/{id}/cuotas
    resp_list = client.get(f"/api/v1/estudios/{est.id}/cuotas", headers=headers_pac)
    assert resp_list.status_code == 200
    assert resp_list.headers["Cache-Control"] == "private, no-store"
    assert len(resp_list.get_json()["data"]["cuotas"]) == 3

    resp_list_403 = client.get(
        f"/api/v1/estudios/{est.id}/cuotas",
        headers=_auth_headers(app, escenario["u_otro"]),
    )
    assert resp_list_403.status_code == 403


def test_tc04_job_vencimiento_marca_cuotas_impagas_vencidas_y_cli(app, session, mp_fake, escenario):
    ayer = date.today() - timedelta(days=1)
    maniana = date.today() + timedelta(days=1)
    _, _, cuotas = escenario["crear_plan"](
        cantidad_cuotas=3,
        estado_pago=EstadoPago.PARCIAL,
        estados_cuotas=[EstadoCuota.PAGADA, EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE],
        vencimientos=[ayer, ayer, maniana],
    )
    # Plan anulado no debe tocarse
    _, _, cuotas_anuladas = escenario["crear_plan"](
        cantidad_cuotas=2,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE],
        vencimientos=[ayer, ayer],
        anulado=True,
    )

    with app.app_context():
        resumen = EconomiaService.marcar_cuotas_vencidas()
    assert resumen["procesadas"] == 1

    session.expire_all()
    assert session.get(Cuota, cuotas[1].id).estado == EstadoCuota.VENCIDA
    assert session.get(Cuota, cuotas[2].id).estado == EstadoCuota.PENDIENTE
    assert session.get(Cuota, cuotas_anuladas[0].id).estado == EstadoCuota.PENDIENTE
    avisos = session.scalars(select(Aviso).where(Aviso.usuario_id == escenario["u_pac"].id)).all()
    assert {a.canal for a in avisos} == {CanalAviso.APP, CanalAviso.MAIL}

    # Comando CLI registrado e idempotente
    runner = app.test_cli_runner()
    cli_res = runner.invoke(args=["procesar-cuotas-vencidas"])
    assert cli_res.exit_code == 0
    assert "Cuotas marcadas como vencidas: 0" in cli_res.output


def test_tc05_pago_de_cuota_vencida_via_mercadopago(app, client, session, mp_fake, escenario):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=3,
        estado_pago=EstadoPago.PARCIAL,
        estados_cuotas=[EstadoCuota.PAGADA, EstadoCuota.VENCIDA, EstadoCuota.PENDIENTE],
    )
    cuota_2 = cuotas[1]

    resp = client.post(
        f"/api/v1/cuotas/{cuota_2.id}/pagar",
        headers=_auth_headers(app, escenario["u_pac"]),
    )
    assert resp.status_code == 200
    assert mp_fake.preferencias_creadas[0]["monto"] == Decimal("150.00") * COTIZACION_USD_ARS_DEFAULT

    mp_fake.pagos_remotos["7005"] = {
        "id": "7005",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuota_2.id}",
    }
    resp_wh = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7005"}},
        headers=_firmar_webhook(data_id="7005"),
    )
    assert resp_wh.status_code == 200

    session.expire_all()
    assert session.get(Cuota, cuota_2.id).estado == EstadoCuota.PAGADA


def test_tc06_cuota_1_approved_con_n_igual_1(client, session, mp_fake, escenario, monkeypatch):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=1,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE],
    )
    llamadas = []
    original = EconomiaService.confirmar_primera_cuota

    def _espia(pago_arg, cuota_arg, **kwargs):
        llamadas.append((pago_arg.id, cuota_arg.id))
        return original(pago_arg, cuota_arg, **kwargs)

    monkeypatch.setattr(EconomiaService, "confirmar_primera_cuota", classmethod(lambda cls, p, c, **kw: _espia(p, c, **kw)))

    mp_fake.pagos_remotos["7006"] = {
        "id": "7006",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuotas[0].id}",
    }
    resp = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7006"}},
        headers=_firmar_webhook(data_id="7006"),
    )
    assert resp.status_code == 200
    assert llamadas == [(pago.id, cuotas[0].id)]

    session.expire_all()
    assert session.get(Cuota, cuotas[0].id).estado == EstadoCuota.PAGADA
    pago_db = session.get(Pago, pago.id)
    assert pago_db.estado == EstadoPago.PAGADO
    assert pago_db.mp_payment_id == "7006"


def test_tc07_cuota_1_approved_con_n_igual_3(client, session, mp_fake, escenario, monkeypatch):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=3,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE],
    )
    llamadas = []
    original = EconomiaService.confirmar_primera_cuota

    def _espia(cls, p, c, **kw):
        llamadas.append((p.id, c.id))
        return original(p, c, **kw)

    monkeypatch.setattr(EconomiaService, "confirmar_primera_cuota", classmethod(_espia))

    mp_fake.pagos_remotos["7007"] = {
        "id": "7007",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuotas[0].id}",
    }
    resp = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7007"}},
        headers=_firmar_webhook(data_id="7007"),
    )
    assert resp.status_code == 200
    assert llamadas == [(pago.id, cuotas[0].id)]

    session.expire_all()
    assert session.get(Cuota, cuotas[0].id).estado == EstadoCuota.PAGADA
    assert session.get(Pago, pago.id).estado == EstadoPago.PARCIAL


def test_tc08_cuota_1_rechazada(client, session, mp_fake, escenario, monkeypatch):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=3,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE],
    )
    llamada = MagicMock()
    monkeypatch.setattr(EconomiaService, "confirmar_primera_cuota", classmethod(lambda cls, *a, **kw: llamada(*a, **kw)))

    mp_fake.pagos_remotos["7008"] = {
        "id": "7008",
        "status": "rejected",
        "status_detail": "cc_rejected_insufficient_amount",
        "external_reference": f"pago:{pago.id}:cuota:{cuotas[0].id}",
    }
    resp = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7008"}},
        headers=_firmar_webhook(data_id="7008"),
    )
    assert resp.status_code == 200
    llamada.assert_not_called()

    session.expire_all()
    c1 = session.get(Cuota, cuotas[0].id)
    assert c1.estado == EstadoCuota.RECHAZADA
    assert c1.mp_status_detail == "cc_rejected_insufficient_amount"
    assert session.get(Pago, pago.id).estado == EstadoPago.RECHAZADO
    assert _contar_avisos(session, escenario["u_pac"].id) == 2


def test_tc09_cuota_2_rechazada_mantiene_pago_parcial_y_permite_reintento(app, client, session, mp_fake, escenario):
    _, pago, cuotas = escenario["crear_plan"](cantidad_cuotas=3, estado_pago=EstadoPago.PARCIAL)
    cuota_2 = cuotas[1]

    mp_fake.pagos_remotos["7009"] = {
        "id": "7009",
        "status": "rejected",
        "status_detail": "cc_rejected_other_reason",
        "external_reference": f"pago:{pago.id}:cuota:{cuota_2.id}",
    }
    resp = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7009"}},
        headers=_firmar_webhook(data_id="7009"),
    )
    assert resp.status_code == 200

    session.expire_all()
    assert session.get(Cuota, cuota_2.id).estado == EstadoCuota.RECHAZADA
    assert session.get(Pago, pago.id).estado == EstadoPago.PARCIAL

    # Reintentar pago de la cuota rechazada vuelve a PENDIENTE con nueva preferencia
    resp_reintento = client.post(
        f"/api/v1/cuotas/{cuota_2.id}/pagar",
        headers=_auth_headers(app, escenario["u_pac"]),
    )
    assert resp_reintento.status_code == 200
    session.expire_all()
    assert session.get(Cuota, cuota_2.id).estado == EstadoCuota.PENDIENTE
    assert session.get(Cuota, cuota_2.id).mp_preference_id == "pref-1"


def test_tc10_idempotencia_ante_webhook_duplicado(client, session, mp_fake, escenario, monkeypatch):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=1,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE],
    )
    llamadas = []
    original = EconomiaService.confirmar_primera_cuota

    def _espia(cls, p, c, **kw):
        llamadas.append(c.id)
        return original(p, c, **kw)

    monkeypatch.setattr(EconomiaService, "confirmar_primera_cuota", classmethod(_espia))

    mp_fake.pagos_remotos["7010"] = {
        "id": "7010",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuotas[0].id}",
    }
    payload = {"type": "payment", "action": "payment.created", "data": {"id": "7010"}}
    headers = _firmar_webhook(data_id="7010")

    r1 = client.post("/api/v1/webhooks/mercadopago", json=payload, headers=headers)
    r2 = client.post("/api/v1/webhooks/mercadopago", json=payload, headers=headers)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert len(llamadas) == 1
    assert _contar_avisos(session, escenario["u_pac"].id) == 2


def test_tc11_firma_de_webhook_invalida_devuelve_401(client, session, mp_fake, escenario):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=1,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE],
    )
    mp_fake.pagos_remotos["7011"] = {
        "id": "7011",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuotas[0].id}",
    }

    resp = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7011"}},
        headers={"x-signature": "ts=1733140000,v1=firma-adulterada", "x-request-id": "req-bad"},
    )
    assert resp.status_code == 401
    assert resp.get_json()["code"] == "INVALID_MERCADOPAGO_SIGNATURE"

    session.expire_all()
    assert session.get(Cuota, cuotas[0].id).estado == EstadoCuota.PENDIENTE
    assert session.get(Pago, pago.id).estado == EstadoPago.PENDIENTE


def test_tc12_pago_pending_o_in_process_mantiene_pendiente(client, session, mp_fake, escenario):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=1,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE],
    )
    mp_fake.pagos_remotos["7012"] = {
        "id": "7012",
        "status": "pending",
        "status_detail": "pending_waiting_transfer",
        "external_reference": f"pago:{pago.id}:cuota:{cuotas[0].id}",
    }

    resp = client.post(
        "/api/v1/webhooks/mercadopago?data.id=7012&type=payment",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7012"}},
        headers=_firmar_webhook(data_id="7012"),
    )
    assert resp.status_code == 200

    session.expire_all()
    c1 = session.get(Cuota, cuotas[0].id)
    assert c1.estado == EstadoCuota.PENDIENTE
    assert c1.mp_payment_id == "7012"
    assert c1.mp_status_detail == "pending_waiting_transfer"
    assert session.get(Pago, pago.id).estado == EstadoPago.PENDIENTE


def test_tc13_falla_en_confirmar_primera_cuota_hace_rollback_y_devuelve_503(
    client, session, mp_fake, escenario, monkeypatch
):
    _, pago, cuotas = escenario["crear_plan"](
        cantidad_cuotas=1,
        estado_pago=EstadoPago.PENDIENTE,
        estados_cuotas=[EstadoCuota.PENDIENTE],
    )

    def _fallar(cls, p, c, **kw):
        raise ClienteConexionError("API cupones caida")

    monkeypatch.setattr(EconomiaService, "confirmar_primera_cuota", classmethod(_fallar))

    mp_fake.pagos_remotos["7013"] = {
        "id": "7013",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": f"pago:{pago.id}:cuota:{cuotas[0].id}",
    }
    resp = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "7013"}},
        headers=_firmar_webhook(data_id="7013"),
    )
    assert resp.status_code == 503
    assert resp.get_json()["retryable"] is True

    session.expire_all()
    c1 = session.get(Cuota, cuotas[0].id)
    assert c1.estado == EstadoCuota.PENDIENTE
    assert c1.mp_payment_id is None
    assert session.get(Pago, pago.id).estado == EstadoPago.PENDIENTE


def test_tc14_generar_checkout_cuota_con_mercadopago_caido_reintenta_3_veces(
    app, client, session, mp_fake, escenario
):
    _, _, cuotas = escenario["crear_plan"](cantidad_cuotas=3, estado_pago=EstadoPago.PARCIAL)
    cuota_2 = cuotas[1]
    mp_fake.errores_preferencia = [
        ClienteServicioError("500 MP", codigo_http=500),
        ClienteConexionError("timeout MP"),
        ClienteServicioError("503 MP", codigo_http=503),
    ]

    resp = client.post(
        f"/api/v1/cuotas/{cuota_2.id}/pagar",
        headers=_auth_headers(app, escenario["u_pac"]),
    )
    assert resp.status_code == 502
    body = resp.get_json()
    assert body["ok"] is False
    assert body["code"] == "MERCADOPAGO_UNAVAILABLE"
    assert body["retryable"] is True
    assert mp_fake.intentos_preferencia == 3

    session.expire_all()
    assert session.get(Cuota, cuota_2.id).mp_preference_id is None


def test_webhook_ignora_eventos_no_payment_y_pagos_huerfanos(client, mp_fake):
    # Evento distinto de payment -> 200 OK ignorado
    resp_otro = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "merchant_order", "data": {"id": "555"}},
        headers=_firmar_webhook(data_id="555"),
    )
    assert resp_otro.status_code == 200

    # Pago huerfano (cuota inexistente) -> 200 OK sin error
    mp_fake.pagos_remotos["9991"] = {
        "id": "9991",
        "status": "approved",
        "status_detail": "accredited",
        "external_reference": "pago:99999:cuota:99999",
    }
    resp_huerfano = client.post(
        "/api/v1/webhooks/mercadopago",
        json={"type": "payment", "action": "payment.created", "data": {"id": "9991"}},
        headers=_firmar_webhook(data_id="9991"),
    )
    assert resp_huerfano.status_code == 200


def test_generar_checkout_cuota_fallo_transitorio_recuperado_en_segundo_intento(
    app, session, mp_fake, escenario
):
    _, _, cuotas = escenario["crear_plan"](cantidad_cuotas=2, estado_pago=EstadoPago.PARCIAL)
    mp_fake.errores_preferencia = [ClienteServicioError("502 temporal", codigo_http=502)]

    with app.app_context():
        cuota = session.get(Cuota, cuotas[1].id)
        res = EconomiaService.generar_checkout_cuota(cuota)
        assert res["mp_preference_id"] == "pref-1"
        assert mp_fake.intentos_preferencia == 2
        assert cuota.mp_preference_id == "pref-1"
        session.rollback()

    # Verificar que generar_checkout_cuota NO hizo commit por si misma
    session.expire_all()
    assert session.get(Cuota, cuotas[1].id).mp_preference_id is None


def test_generar_checkout_cuota_sin_cliente_devuelve_error_dominio(app, session, escenario):
    _, _, cuotas = escenario["crear_plan"](cantidad_cuotas=2, estado_pago=EstadoPago.PARCIAL)
    with app.app_context():
        cuota = session.get(Cuota, cuotas[1].id)
        with pytest.raises(ErrorDominio) as exc_info:
            EconomiaService.generar_checkout_cuota(cuota)
        assert exc_info.value.codigo == "MERCADOPAGO_UNAVAILABLE"
        assert exc_info.value.http_status == 502
