"""Tests de aceptacion para Escenario 29: Crear un cupon."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from src.clients.exceptions import (
    ClienteConexionError,
    ClienteServicioError,
    ClienteValidacionError,
)
from src.core.models import Cupon, Medico, Rol, Usuario
from src.core.services.seguridad import (
    SCOPE_ACCESO_COMPLETO,
    emitir_token,
    hashear_password,
)

RUTA = "/api/v1/cupones"
CLIENTE = "src.core.services.cupon_service.CuponesClient"


def _crear_usuario(session, rol: Rol, email: str, *, matricula: str | None = None):
    usuario = Usuario(
        email=email,
        password_hash=hashear_password("Clave1234"),
        rol=rol,
        nombre="Test",
        apellido="Usuario",
        telefono="1144556677",
        debe_cambiar_password=False,
    )
    session.add(usuario)
    session.flush()
    medico = None
    if matricula:
        medico = Medico(usuario_id=usuario.id, matricula=matricula)
        session.add(medico)
    session.commit()
    return usuario, medico


def _headers(app, usuario: Usuario) -> dict:
    token = emitir_token(
        str(app.config["SECRET_KEY"]),
        usuario_id=usuario.id,
        rol=usuario.rol.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    return {"Authorization": f"Bearer {token}"}


class _CuponesFake:
    """Reemplaza al CuponesClient real: registra llamadas y devuelve/lanza lo configurado."""

    def __init__(self, respuesta=None, error: Exception | None = None):
        self.respuesta = respuesta
        self.error = error
        self.llamadas: list[dict] = []

    def generar_cupones_gerencia(self, gerente_id, cantidad, porcentaje_descuento):
        self.llamadas.append(
            {"gerente_id": gerente_id, "cantidad": cantidad, "porcentaje_descuento": porcentaje_descuento}
        )
        if self.error:
            raise self.error
        if self.respuesta is not None:
            return self.respuesta
        return [{"codigo_cupon": f"COD{i:05d}", "porcentaje": porcentaje_descuento} for i in range(cantidad)]


def _usar_fake(monkeypatch, fake: _CuponesFake) -> _CuponesFake:
    monkeypatch.setattr(CLIENTE, lambda: fake)
    return fake


@pytest.fixture
def gerente(session):
    return _crear_usuario(session, Rol.GERENTE_MEDICO, "gerente@lab.org", matricula="MP-G1")


# ---------- Happy paths ----------

def test_tc01_crear_un_cupon(app, client, session, monkeypatch, gerente):
    usuario, medico = gerente
    fake = _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 201
    body = resp.get_json()
    assert body["ok"] is True
    assert len(body["data"]) == 1
    item = body["data"][0]
    assert item["codigo"] == "COD00000"
    assert item["descuento_porcentaje"] == 20.0
    assert item["gerente_id"] == medico.id
    assert item["medico_id"] is None
    assert item["paciente_id"] is None
    assert item["usado"] is False
    assert item["qr_url"] is None

    assert fake.llamadas == [
        {"gerente_id": "MP-G1", "cantidad": 1, "porcentaje_descuento": 20.0}
    ]

    cupon = session.scalar(select(Cupon).where(Cupon.codigo == "COD00000"))
    assert cupon is not None
    assert cupon.gerente_id == medico.id
    assert cupon.descuento_porcentaje == Decimal("20.00")
    assert cupon.usado is False
    assert cupon.usado_en is None
    esperado = datetime.now() + timedelta(days=30)
    assert abs((cupon.vigente_hasta - esperado).total_seconds()) < 60


def test_tc02_crear_lote_de_cupones(app, client, session, monkeypatch, gerente):
    usuario, _ = gerente
    fake = _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(
        RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 15.5, "cantidad": 3}
    )

    assert resp.status_code == 201
    assert len(resp.get_json()["data"]) == 3
    assert fake.llamadas[0]["cantidad"] == 3
    cupones = session.scalars(select(Cupon)).all()
    assert len(cupones) == 3
    assert all(c.descuento_porcentaje == Decimal("15.50") for c in cupones)


# ---------- Autenticacion / autorizacion ----------

def test_tc03_sin_sesion(client, session, monkeypatch):
    fake = _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(RUTA, json={"descuento_porcentaje": 20})

    assert resp.status_code == 401
    assert fake.llamadas == []


@pytest.mark.parametrize("rol", [Rol.MEDICO, Rol.ADMINISTRATIVO, Rol.PACIENTE])
def test_tc04_rol_no_autorizado(app, client, session, monkeypatch, rol):
    usuario, _ = _crear_usuario(session, rol, f"{rol.value}@lab.org")
    fake = _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 403
    assert resp.get_json()["code"] == "ROL_NO_AUTORIZADO"
    assert fake.llamadas == []
    assert session.scalars(select(Cupon)).all() == []


# ---------- Validaciones de entrada ----------

@pytest.mark.parametrize("descuento", [0, -5, 100.01, 120, "abc", None, 10.555, True])
def test_tc05_descuento_invalido(app, client, session, monkeypatch, gerente, descuento):
    usuario, _ = gerente
    fake = _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": descuento})

    assert resp.status_code == 422
    assert resp.get_json()["code"] == "DESCUENTO_INVALIDO"
    assert fake.llamadas == []
    assert session.scalars(select(Cupon)).all() == []


def test_tc05b_descuento_100_es_valido(app, client, session, monkeypatch, gerente):
    usuario, _ = gerente
    _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 100})

    assert resp.status_code == 201


@pytest.mark.parametrize("cantidad", [0, -1, 21, "dos", 1.5, True])
def test_tc06_cantidad_invalida(app, client, session, monkeypatch, gerente, cantidad):
    usuario, _ = gerente
    fake = _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(
        RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20, "cantidad": cantidad}
    )

    assert resp.status_code == 422
    assert resp.get_json()["code"] == "CANTIDAD_INVALIDA"
    assert fake.llamadas == []


def test_tc07_gerente_sin_perfil_medico(app, client, session, monkeypatch):
    usuario, _ = _crear_usuario(session, Rol.GERENTE_MEDICO, "gerente.sin.perfil@lab.org")
    fake = _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "PERFIL_GERENTE_INCOMPLETO"
    assert fake.llamadas == []


# ---------- Fallas de la API de cupones ----------

@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ClienteConexionError("timeout"), 503),
        (ClienteServicioError("caida", codigo_http=503), 502),
    ],
)
def test_tc08_api_no_disponible(app, client, session, monkeypatch, gerente, error, status):
    usuario, _ = gerente
    fake = _usar_fake(monkeypatch, _CuponesFake(error=error))

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == status
    body = resp.get_json()
    assert body["code"] == "CUPONES_API_NO_DISPONIBLE"
    assert body["retryable"] is True
    assert len(fake.llamadas) == 1  # la API pide no reintentar escrituras
    assert session.scalars(select(Cupon)).all() == []


def test_tc09_api_grupo_con_otro_gerente(app, client, session, monkeypatch, gerente):
    usuario, _ = gerente
    _usar_fake(monkeypatch, _CuponesFake(error=ClienteValidacionError("otro gerente", codigo_http=403)))

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "GRUPO_CON_OTRO_GERENTE"


def test_tc10_api_rechaza_peticion(app, client, session, monkeypatch, gerente):
    usuario, _ = gerente
    _usar_fake(monkeypatch, _CuponesFake(error=ClienteValidacionError("invalido", codigo_http=400)))

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 502
    body = resp.get_json()
    assert body["code"] == "CUPONES_API_RECHAZO"
    assert body["retryable"] is False


@pytest.mark.parametrize("respuesta", [[], {"x": 1}, [{"porcentaje": 20}]])
def test_tc11_api_respuesta_invalida(app, client, session, monkeypatch, gerente, respuesta):
    usuario, _ = gerente
    _usar_fake(monkeypatch, _CuponesFake(respuesta=respuesta))

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 502
    assert resp.get_json()["code"] == "CUPONES_API_RESPUESTA_INVALIDA"
    assert session.scalars(select(Cupon)).all() == []


# ---------- Persistencia / ABORT_CLEANUP ----------

def test_tc12_codigo_duplicado(app, client, session, monkeypatch, gerente, caplog):
    usuario, medico = gerente
    session.add(Cupon(codigo="COD00000", descuento_porcentaje=Decimal("10"), gerente_id=medico.id))
    session.commit()
    _usar_fake(monkeypatch, _CuponesFake())

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "CODIGO_CUPON_DUPLICADO"
    assert len(session.scalars(select(Cupon)).all()) == 1
    assert "ORPHAN_VOUCHER_ALERT" in caplog.text


def test_tc13_falla_commit_hace_rollback(app, client, session, monkeypatch, gerente, caplog):
    usuario, _ = gerente
    _usar_fake(monkeypatch, _CuponesFake())

    def _fallar_commit():
        raise SQLAlchemyError("Fallo simulado en commit")

    monkeypatch.setattr(session, "commit", _fallar_commit)

    resp = client.post(RUTA, headers=_headers(app, usuario), json={"descuento_porcentaje": 20})

    assert resp.status_code == 500
    body = resp.get_json()
    assert body["code"] == "DB_ERROR"
    assert body["retryable"] is True
    assert session.scalars(select(Cupon)).all() == []
    assert "ORPHAN_VOUCHER_ALERT" in caplog.text
