"""Tests de aceptacion del Escenario 06: Pagar un estudio particular.

Spec: docs/specs/escenario-06-pagar-un-estudio-particular.md (v2.1)
Endpoint: POST /api/v1/estudios/{estudio_id}/pagos
Funcion interna: EconomiaService.confirmar_primera_cuota(pago, cuota)

Escritos antes de la implementacion (TDD). La integracion con MercadoPago es del
Escenario 38 (ADR-005): generar_checkout_cuota se reemplaza por un fake.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from src.clients import EmailClient
from src.clients.exceptions import (
    ClienteConexionError,
    ClienteError,
    ClienteServicioError,
    ClienteValidacionError,
)
from src.core.models import (
    Aviso,
    CanalAviso,
    Cuota,
    Cupon,
    EntidadAuditable,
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
    RegistroModificacion,
    Rol,
    TipoAccionAuditoria,
    TipoPago,
    Usuario,
)
from src.core.services.economia_service import EconomiaService, _armar_plan_cuotas
from src.core.services.excepciones import ErrorDatosInvalidos, ErrorDominio
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token
from src.core.services.turno_service import TurnoService

INIT_POINT = "https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id=pref-1"
CODIGO_CUPON = "53399388"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _headers(app, usuario: Usuario) -> dict[str, str]:
    token = emitir_token(
        str(app.config["SECRET_KEY"]),
        usuario_id=usuario.id,
        rol=usuario.rol.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    return {"Authorization": f"Bearer {token}"}


def _url(estudio_id: int) -> str:
    return f"/api/v1/estudios/{estudio_id}/pagos"


def _contar(session, modelo, *condiciones) -> int:
    return session.scalar(select(func.count()).select_from(modelo).where(*condiciones))


def _sumar_meses(base: date, meses: int) -> date:
    """Mismo dia N meses despues; si ese dia no existe, el ultimo del mes."""
    indice = base.month - 1 + meses
    anio = base.year + indice // 12
    mes = indice % 12 + 1
    dia = min(base.day, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia)


def _cuotas_de(session, pago_id: int) -> list[Cuota]:
    stmt = select(Cuota).where(Cuota.pago_id == pago_id).order_by(Cuota.numero_cuota)
    return list(session.scalars(stmt).all())


def _canales_avisos(session, usuario_id: int) -> set[CanalAviso]:
    return {a.canal for a in session.scalars(select(Aviso).where(Aviso.usuario_id == usuario_id))}


# ---------------------------------------------------------------------------
# Fakes de lo externo
# ---------------------------------------------------------------------------

class _CuponesApiFake:
    """Reemplaza al CuponesClient: vigencia (listar_cupones) y consumo (canjear_cupon)."""

    def __init__(self):
        self.vigentes: list[str] = []
        self.vencidos: list[str] = []
        self.error_listar: Exception | None = None
        self.error_canje: Exception | None = None
        self.consultas: list[dict] = []
        self.canjes: list[dict] = []

    def listar_cupones(self, estado=None, medico_id=None, gerente_id=None, limit=20, offset=0):
        self.consultas.append({"estado": estado, "medico_id": medico_id, "gerente_id": gerente_id})
        if self.error_listar:
            raise self.error_listar
        if estado != "paciente":
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        items = [{"codigo_cupon": c, "estado": "paciente"} for c in self.vigentes]
        items += [
            {"codigo_cupon": c, "estado": "paciente", "fecha_vencimiento": "2020-01-01T00:00:00"}
            for c in self.vencidos
        ]
        return {"items": items[offset:offset + limit], "total": len(items), "limit": limit, "offset": offset}

    def canjear_cupon(self, paciente_id, codigo):
        self.canjes.append({"paciente_id": str(paciente_id), "codigo": codigo})
        if self.error_canje:
            raise self.error_canje
        return True


class _CheckoutFake:
    """Reemplaza EconomiaService.generar_checkout_cuota (Escenario 38)."""

    def __init__(self):
        self.error: Exception | None = None
        self.llamadas: list[dict] = []

    def __call__(self, cuota, *args, **kwargs):
        self.llamadas.append(
            {"cuota_id": cuota.id, "numero_cuota": cuota.numero_cuota, "monto_usd": cuota.monto_usd}
        )
        if self.error:
            raise self.error
        cuota.mp_preference_id = "pref-1"   # contrato del 38: lo guarda en la cuota, sin commit
        return {"mp_preference_id": "pref-1", "init_point": INIT_POINT}


def _mp_caido() -> ErrorDominio:
    return ErrorDominio(
        "MercadoPago no esta disponible. Intente nuevamente.",
        codigo="MERCADOPAGO_UNAVAILABLE",
        http_status=502,
        reintentable=True,
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def clientes_externos(app, monkeypatch):
    """Ningun test habla con APIs reales: cupones, checkout de MP y mail quedan reemplazados."""
    cupones = _CuponesApiFake()
    checkout = _CheckoutFake()
    app.config["CUPONES_CLIENT"] = cupones
    app.config["EMAIL_CLIENT"] = MagicMock(spec=EmailClient)
    monkeypatch.setattr(EconomiaService, "generar_checkout_cuota", staticmethod(checkout))
    return {"cupones": cupones, "checkout": checkout}


def _crear_usuario(session, rol: Rol, email: str) -> Usuario:
    usuario = Usuario(
        email=email, password_hash="hash", rol=rol, nombre="Test", apellido=rol.value,
        telefono="1144556677", debe_cambiar_password=False,
    )
    session.add(usuario)
    session.flush()
    return usuario


@pytest.fixture
def datos_pago(session):
    """Usuarios, paciente titular y otro paciente, y estudios en los distintos casos."""
    patologia = Patologia(nombre="Enfermedad de Pompe", descripcion="Glucogenosis tipo II")
    session.add(patologia)
    session.flush()

    u_admin = _crear_usuario(session, Rol.ADMINISTRATIVO, "admin.pago@lab.com")
    u_med = _crear_usuario(session, Rol.MEDICO, "med.pago@hospital.com")
    u_pac = _crear_usuario(session, Rol.PACIENTE, "pac.pago@gmail.com")
    u_pac2 = _crear_usuario(session, Rol.PACIENTE, "otro.pac.pago@gmail.com")

    medico = Medico(usuario_id=u_med.id, matricula="MP-60606")
    session.add(medico)
    session.flush()

    def _paciente(usuario: Usuario, dni: str) -> Paciente:
        pac = Paciente(
            usuario_id=usuario.id, medico_id=medico.id, dni=dni,
            fecha_nacimiento=date(1990, 3, 15), diagnostico_presuntivo_id=patologia.id,
            historia_clinica="HC-6001", tipo_sospecha="clinica",
        )
        session.add(pac)
        session.flush()
        return pac

    paciente = _paciente(u_pac, "30111666")
    paciente2 = _paciente(u_pac2, "30111667")

    def _estudio(*, estado=EstadoEstudio.CREADO, monto: str | None = "500.00") -> Estudio:
        est = Estudio(
            paciente_id=paciente.id, medico_id=medico.id,
            patologia_sospechada_id=patologia.id, estado=estado,
        )
        session.add(est)
        session.flush()
        if monto is not None:
            session.add(Presupuesto(
                estudio_id=est.id, emitido_por_id=u_admin.id,
                cantidad_genes=4, monto_total_usd=Decimal(monto),
            ))
            session.flush()
        return est

    datos = {
        "u_admin": u_admin, "u_med": u_med, "u_pac": u_pac, "u_pac2": u_pac2,
        "medico": medico, "paciente": paciente, "paciente2": paciente2,
        "est_500": _estudio(),
        "est_100": _estudio(monto="100.00"),
        "est_sin_presupuesto": _estudio(monto=None),
        "est_pendiente_aut": _estudio(estado=EstadoEstudio.PENDIENTE_AUTORIZACION),
    }
    session.commit()
    return datos


@pytest.fixture
def crear_cupon(session, datos_pago, clientes_externos):
    """Fabrica de cupones. Por defecto: 20%, del paciente titular, vigente y conocido por la API."""
    def _crear(codigo=CODIGO_CUPON, *, descuento="20.00", paciente=None, usado=False,
               vigente_hasta=None, en_api=True) -> Cupon:
        medico = datos_pago["medico"]
        cupon = Cupon(
            codigo=codigo,
            descuento_porcentaje=Decimal(descuento),
            gerente_id=medico.id,
            medico_id=medico.id,
            paciente_id=(paciente or datos_pago["paciente"]).id,
            usado=usado,
            usado_en=datetime.now() if usado else None,
            vigente_hasta=vigente_hasta or datetime.now() + timedelta(days=10),
        )
        session.add(cupon)
        session.commit()
        if en_api:
            clientes_externos["cupones"].vigentes.append(codigo)
        return cupon
    return _crear


def _crear_pago(session, estudio: Estudio, *, estado: EstadoPago, estados_cuotas: list[EstadoCuota],
                cupon: Cupon | None = None, anulado: bool = False,
                monto: str = "500.00") -> tuple[Pago, list[Cuota]]:
    """Inserta un Pago y sus Cuotas directamente (sin pasar por el endpoint)."""
    pago = Pago(
        presupuesto_id=estudio.presupuesto.id,
        tipo=TipoPago.PARTICULAR,
        medio_pago=MedioPago.MERCADOPAGO,
        estado=estado,
        cantidad_cuotas=len(estados_cuotas),
        monto_usd=Decimal(monto),
        cupon_id=cupon.id if cupon else None,
        descuento_cupon_usd=Decimal("0.00"),
        anulado=anulado,
    )
    session.add(pago)
    session.flush()
    monto_cuota = (Decimal(monto) / len(estados_cuotas)).quantize(Decimal("0.01"))
    cuotas = []
    for numero, estado_cuota in enumerate(estados_cuotas, start=1):
        cuota = Cuota(
            pago_id=pago.id, numero_cuota=numero, monto_usd=monto_cuota,
            fecha_vencimiento=_sumar_meses(date.today(), numero - 1), estado=estado_cuota,
        )
        session.add(cuota)
        cuotas.append(cuota)
    session.commit()
    return pago, cuotas


# ---------------------------------------------------------------------------
# POST /pagos: happy paths
# ---------------------------------------------------------------------------

def test_tc01_pago_unico(app, client, session, datos_pago, clientes_externos):
    """TC-01: 1 pago -> Pago PENDIENTE + 1 Cuota PENDIENTE con mp_preference_id e init_point."""
    est = datos_pago["est_500"]

    resp = client.post(_url(est.id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1})

    assert resp.status_code == 201
    body = resp.get_json()
    assert body["ok"] is True
    data = body["data"]
    assert data["estudio_id"] == est.id
    assert data["presupuesto_id"] == est.presupuesto.id
    assert data["medio_pago"] == "mercadopago"
    assert data["estado"] == "pendiente"
    assert data["cantidad_cuotas"] == 1
    assert data["monto_presupuesto_usd"] == "500.00"
    assert data["descuento_cupon_usd"] == "0.00"
    assert data["monto_neto_usd"] == "500.00"
    assert data["mp_preference_id"] == "pref-1"
    assert data["init_point"] == INIT_POINT
    assert len(data["cuotas"]) == 1
    assert data["cuotas"][0]["numero_cuota"] == 1
    assert data["cuotas"][0]["monto_usd"] == "500.00"
    assert data["cuotas"][0]["fecha_vencimiento"] == date.today().isoformat()
    assert data["cuotas"][0]["estado"] == "pendiente"

    session.expire_all()
    pago = session.get(Pago, data["pago_id"])
    assert pago.estado == EstadoPago.PENDIENTE
    assert pago.medio_pago == MedioPago.MERCADOPAGO
    assert pago.tipo == TipoPago.PARTICULAR
    assert pago.cantidad_cuotas == 1
    assert pago.monto_usd == Decimal("500.00")
    assert pago.anulado is False
    assert pago.mp_preference_id == "pref-1"
    assert pago.mp_external_reference.startswith(f"estudio:{est.id}:pago:")

    cuotas = _cuotas_de(session, pago.id)
    assert len(cuotas) == 1
    assert cuotas[0].estado == EstadoCuota.PENDIENTE
    assert cuotas[0].monto_usd == Decimal("500.00")
    assert cuotas[0].mp_preference_id == "pref-1"

    assert clientes_externos["checkout"].llamadas == [
        {"cuota_id": cuotas[0].id, "numero_cuota": 1, "monto_usd": Decimal("500.00")}
    ]
    assert session.get(Estudio, est.id).estado == EstadoEstudio.CREADO


def test_tc02_plan_tres_cuotas_redondeo(app, client, session, datos_pago, clientes_externos):
    """TC-02: 100 USD en 3 -> 33.34/33.33/33.33 (centavo en la cuota 1) y vencimientos mensuales."""
    est = datos_pago["est_100"]

    resp = client.post(_url(est.id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 3})

    assert resp.status_code == 201
    data = resp.get_json()["data"]
    hoy = date.today()
    fechas_esperadas = [hoy, _sumar_meses(hoy, 1), _sumar_meses(hoy, 2)]
    assert [c["monto_usd"] for c in data["cuotas"]] == ["33.34", "33.33", "33.33"]
    assert [c["fecha_vencimiento"] for c in data["cuotas"]] == [f.isoformat() for f in fechas_esperadas]

    session.expire_all()
    cuotas = _cuotas_de(session, data["pago_id"])
    assert [c.numero_cuota for c in cuotas] == [1, 2, 3]
    assert [c.monto_usd for c in cuotas] == [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")]
    assert sum(c.monto_usd for c in cuotas) == Decimal("100.00")
    assert [c.fecha_vencimiento for c in cuotas] == fechas_esperadas
    assert all(c.estado == EstadoCuota.PENDIENTE for c in cuotas)
    assert cuotas[1].mp_preference_id is None   # solo la cuota 1 tiene checkout

    llamadas = clientes_externos["checkout"].llamadas
    assert len(llamadas) == 1
    assert llamadas[0]["numero_cuota"] == 1
    assert llamadas[0]["monto_usd"] == Decimal("33.34")


def test_tc03_cupon_se_aplica_antes_del_prorrateo(app, client, session, datos_pago, crear_cupon,
                                                  clientes_externos):
    """TC-03: cupon 20% sobre 500 en 3 cuotas -> neto 400 prorrateado; el cupon NO se consume."""
    est = datos_pago["est_500"]
    cupon = crear_cupon()

    resp = client.post(_url(est.id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 3, "codigo_cupon": CODIGO_CUPON})

    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["monto_presupuesto_usd"] == "500.00"
    assert data["descuento_cupon_usd"] == "100.00"
    assert data["monto_neto_usd"] == "400.00"
    assert [c["monto_usd"] for c in data["cuotas"]] == ["133.34", "133.33", "133.33"]

    session.expire_all()
    pago = session.get(Pago, data["pago_id"])
    assert pago.cupon_id == cupon.id
    assert pago.descuento_cupon_usd == Decimal("100.00")
    assert pago.monto_usd == Decimal("400.00")
    assert sum(c.monto_usd for c in _cuotas_de(session, pago.id)) == Decimal("400.00")

    assert session.get(Cupon, cupon.id).usado is False
    assert clientes_externos["cupones"].canjes == []
    assert clientes_externos["checkout"].llamadas[0]["monto_usd"] == Decimal("133.34")


# ---------------------------------------------------------------------------
# POST /pagos: cupon
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("caso", ["inexistente", "de_otro_paciente", "usado", "vencido"])
def test_tc04_cupon_invalido(app, client, session, datos_pago, crear_cupon, clientes_externos, caso):
    """TC-04: cupon inexistente, ajeno, usado o vencido -> 422 y nada persistido."""
    if caso == "de_otro_paciente":
        crear_cupon(paciente=datos_pago["paciente2"])
    elif caso == "usado":
        crear_cupon(usado=True, en_api=False)
    elif caso == "vencido":
        crear_cupon(vigente_hasta=datetime.now() - timedelta(days=1), en_api=False)
    codigo = "00000000" if caso == "inexistente" else CODIGO_CUPON

    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 3, "codigo_cupon": codigo})

    assert resp.status_code == 422
    body = resp.get_json()
    assert body["code"] == "CUPON_INVALIDO_O_VENCIDO"
    assert body["retryable"] is False
    assert _contar(session, Pago) == 0
    assert _contar(session, Cuota) == 0
    assert clientes_externos["checkout"].llamadas == []


def test_tc04b_api_cupones_caida(app, client, session, datos_pago, crear_cupon, clientes_externos):
    """La API de cupones no responde -> 502 CUPONES_API_UNAVAILABLE reintentable, sin filas."""
    crear_cupon()
    clientes_externos["cupones"].error_listar = ClienteConexionError("timeout")

    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1, "codigo_cupon": CODIGO_CUPON})

    assert resp.status_code == 502
    body = resp.get_json()
    assert body["code"] == "CUPONES_API_UNAVAILABLE"
    assert body["retryable"] is True
    assert len(clientes_externos["cupones"].consultas) >= 1
    assert _contar(session, Pago) == 0


def test_tc15_cupon_reservado_en_otro_estudio(app, client, session, datos_pago, crear_cupon,
                                              clientes_externos):
    """TC-15: un cupon con pago vigente en otro estudio del paciente no se puede reutilizar."""
    crear_cupon()
    headers = _headers(app, datos_pago["u_pac"])

    primero = client.post(_url(datos_pago["est_500"].id), headers=headers,
                          json={"cantidad_cuotas": 1, "codigo_cupon": CODIGO_CUPON})
    assert primero.status_code == 201

    segundo = client.post(_url(datos_pago["est_100"].id), headers=headers,
                          json={"cantidad_cuotas": 1, "codigo_cupon": CODIGO_CUPON})

    assert segundo.status_code == 422
    assert segundo.get_json()["code"] == "CUPON_INVALIDO_O_VENCIDO"
    assert _contar(session, Pago) == 1


def test_tc15b_cupon_reutilizable_al_reemplazar_pago_del_mismo_estudio(
        app, client, session, datos_pago, crear_cupon, clientes_externos):
    """TC-15b: reiniciar el pago del mismo estudio con el mismo cupon sigue permitido."""
    crear_cupon()
    headers = _headers(app, datos_pago["u_pac"])
    url = _url(datos_pago["est_500"].id)

    assert client.post(url, headers=headers,
                       json={"cantidad_cuotas": 1, "codigo_cupon": CODIGO_CUPON}).status_code == 201
    resp = client.post(url, headers=headers, json={"cantidad_cuotas": 3, "codigo_cupon": CODIGO_CUPON})

    assert resp.status_code == 201
    assert resp.get_json()["data"]["descuento_cupon_usd"] == "100.00"


@pytest.mark.parametrize("neto, cantidad", [("100.00", 3), ("0.12", 12), ("0.23", 12), ("200.00", 3)])
def test_tc16_plan_cuotas_suma_exacta_y_sin_negativos(neto, cantidad):
    """TC-16: las cuotas suman el neto, ninguna es <= 0 y la 1 absorbe el ajuste."""
    plan = _armar_plan_cuotas(Decimal(neto), cantidad, date.today())

    montos = [monto for _, monto, _ in plan]
    assert sum(montos) == Decimal(neto)
    assert all(m > 0 for m in montos)
    assert montos[0] >= max(montos[1:], default=montos[0])


def test_tc16b_plan_cuotas_monto_demasiado_bajo(app, client, session, datos_pago, crear_cupon,
                                                clientes_externos):
    """TC-16b: cupon 99.99% sobre 100 USD en 12 cuotas -> cada cuota quedaria en 0.00 -> 422."""
    with pytest.raises(ErrorDatosInvalidos) as exc:
        _armar_plan_cuotas(Decimal("0.10"), 12, date.today())
    assert exc.value.codigo == "CANTIDAD_CUOTAS_INVALIDA"

    crear_cupon(descuento="99.99")
    resp = client.post(_url(datos_pago["est_100"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 12, "codigo_cupon": CODIGO_CUPON})

    assert resp.status_code == 422
    assert resp.get_json()["code"] == "CANTIDAD_CUOTAS_INVALIDA"
    assert _contar(session, Pago) == 0
    assert _contar(session, Cuota) == 0
    assert clientes_externos["checkout"].llamadas == []


def test_tc05_cupon_100_sin_mercadopago(app, client, session, datos_pago, crear_cupon,
                                        clientes_externos):
    """TC-05: cupon 100% -> Pago PAGADO, cuota 0.00 PAGADA, sin MP y con los efectos del STEP 4."""
    cupon = crear_cupon(descuento="100.00")

    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1, "codigo_cupon": CODIGO_CUPON})

    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["estado"] == "pagado"
    assert data["monto_neto_usd"] == "0.00"
    assert data["descuento_cupon_usd"] == "500.00"
    assert data["init_point"] is None
    assert data["mp_preference_id"] is None

    session.expire_all()
    pago = session.get(Pago, data["pago_id"])
    assert pago.estado == EstadoPago.PAGADO
    cuotas = _cuotas_de(session, pago.id)
    assert len(cuotas) == 1
    assert cuotas[0].estado == EstadoCuota.PAGADA
    assert cuotas[0].monto_usd == Decimal("0.00")
    assert clientes_externos["checkout"].llamadas == []

    # Efectos del STEP 4
    cupon = session.get(Cupon, cupon.id)
    assert cupon.usado is True
    assert cupon.usado_en is not None
    assert len(clientes_externos["cupones"].canjes) == 1
    assert clientes_externos["cupones"].canjes[0]["codigo"] == CODIGO_CUPON
    assert {CanalAviso.APP, CanalAviso.MAIL} <= _canales_avisos(session, datos_pago["u_pac"].id)


# ---------------------------------------------------------------------------
# POST /pagos: validaciones del STEP 1
# ---------------------------------------------------------------------------

def test_tc07a_sin_token(client, datos_pago):
    resp = client.post(_url(datos_pago["est_500"].id), json={"cantidad_cuotas": 1})
    assert resp.status_code == 401


@pytest.mark.parametrize("clave_usuario", ["u_med", "u_admin"])
def test_tc07b_rol_no_paciente(app, client, session, datos_pago, clave_usuario):
    resp = client.post(_url(datos_pago["est_500"].id),
                       headers=_headers(app, datos_pago[clave_usuario]), json={"cantidad_cuotas": 1})
    assert resp.status_code == 403
    assert _contar(session, Pago) == 0


def test_tc07c_paciente_no_titular(app, client, session, datos_pago, clientes_externos):
    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac2"]),
                       json={"cantidad_cuotas": 1})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_NOT_OWNER"
    assert _contar(session, Pago) == 0
    assert clientes_externos["checkout"].llamadas == []


def test_tc07d_estudio_inexistente(app, client, datos_pago):
    resp = client.post(_url(99999), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1})
    assert resp.status_code == 404
    assert resp.get_json()["code"] == "ESTUDIO_NO_ENCONTRADO"


def test_tc07e_sin_presupuesto(app, client, session, datos_pago):
    resp = client.post(_url(datos_pago["est_sin_presupuesto"].id),
                       headers=_headers(app, datos_pago["u_pac"]), json={"cantidad_cuotas": 1})
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "SIN_PRESUPUESTO"
    assert _contar(session, Pago) == 0


def test_tc07f_estudio_no_creado(app, client, session, datos_pago):
    """Estado distinto de Creado. El codigo no esta en la spec: agregarlo al implementar."""
    resp = client.post(_url(datos_pago["est_pendiente_aut"].id),
                       headers=_headers(app, datos_pago["u_pac"]), json={"cantidad_cuotas": 1})
    assert resp.status_code in (409, 422)
    assert resp.get_json()["code"] == "ESTADO_ESTUDIO_INVALIDO"
    assert _contar(session, Pago) == 0


@pytest.mark.parametrize("valor", [0, -1, 13, "tres", 1.5, None, True])
def test_tc07g_cantidad_cuotas_invalida(app, client, session, datos_pago, clientes_externos, valor):
    """Fuera de 1..12 o no entero (True tambien: en Python bool es subclase de int)."""
    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": valor})
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "CANTIDAD_CUOTAS_INVALIDA"
    assert _contar(session, Pago) == 0
    assert clientes_externos["checkout"].llamadas == []
    assert clientes_externos["cupones"].consultas == []


@pytest.mark.parametrize("estado_previo", [EstadoPago.PAGADO, EstadoPago.PARCIAL])
def test_tc07h_pago_ya_registrado(app, client, session, datos_pago, estado_previo):
    est = datos_pago["est_500"]
    estados = [EstadoCuota.PAGADA] if estado_previo == EstadoPago.PAGADO else [
        EstadoCuota.PAGADA, EstadoCuota.PENDIENTE, EstadoCuota.PENDIENTE]
    _crear_pago(session, est, estado=estado_previo, estados_cuotas=estados)

    resp = client.post(_url(est.id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1})

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "PAGO_YA_REGISTRADO"
    assert _contar(session, Pago) == 1


def test_tc07i_reemplaza_pago_pendiente_previo(app, client, session, datos_pago):
    """Un checkout abandonado (PENDIENTE sin cuotas pagadas) se anula y se emite un plan nuevo."""
    est = datos_pago["est_500"]
    previo, _ = _crear_pago(session, est, estado=EstadoPago.PENDIENTE,
                            estados_cuotas=[EstadoCuota.PENDIENTE] * 3)

    resp = client.post(_url(est.id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1})

    assert resp.status_code == 201
    nuevo_id = resp.get_json()["data"]["pago_id"]
    assert nuevo_id != previo.id

    session.expire_all()
    assert session.get(Pago, previo.id).anulado is True
    assert all(c.estado == EstadoCuota.ANULADA for c in _cuotas_de(session, previo.id))
    assert session.get(Pago, nuevo_id).anulado is False
    assert _contar(session, Pago, Pago.anulado.is_(False)) == 1


# ---------------------------------------------------------------------------
# POST /pagos: fallas (ABORT_CLEANUP)
# ---------------------------------------------------------------------------

def test_tc06_mercadopago_no_disponible(app, client, session, datos_pago, crear_cupon,
                                        clientes_externos):
    """TC-06: generar_checkout_cuota falla -> 502 reintentable y rollback completo."""
    cupon = crear_cupon()
    clientes_externos["checkout"].error = _mp_caido()

    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 3, "codigo_cupon": CODIGO_CUPON})

    assert resp.status_code == 502
    body = resp.get_json()
    assert body["code"] == "MERCADOPAGO_UNAVAILABLE"
    assert body["retryable"] is True

    session.expire_all()
    assert _contar(session, Pago) == 0
    assert _contar(session, Cuota) == 0
    assert session.get(Cupon, cupon.id).usado is False
    assert clientes_externos["cupones"].canjes == []


def test_tc06b_falla_db_en_commit(app, client, session, datos_pago, monkeypatch):
    """Falla el commit -> 500 DB_ERROR reintentable y sin filas."""
    def _commit_fallido(self):
        raise SQLAlchemyError("Base de datos no disponible")

    with monkeypatch.context() as parche:
        parche.setattr(Session, "commit", _commit_fallido)
        resp = client.post(_url(datos_pago["est_500"].id),
                           headers=_headers(app, datos_pago["u_pac"]), json={"cantidad_cuotas": 1})

    assert resp.status_code == 500
    body = resp.get_json()
    assert body["code"] == "DB_ERROR"
    assert body["retryable"] is True

    session.expire_all()
    assert _contar(session, Pago) == 0
    assert _contar(session, Cuota) == 0


# ---------------------------------------------------------------------------
# confirmar_primera_cuota (STEP 4), invocada como lo haria el webhook del 38
# ---------------------------------------------------------------------------

def test_tc08_confirmar_con_cupon(session, datos_pago, crear_cupon, clientes_externos):
    """TC-08: consume el cupon (local y en la API) y avisa al paciente por APP y MAIL."""
    cupon = crear_cupon()
    pago, cuotas = _crear_pago(session, datos_pago["est_500"], estado=EstadoPago.PAGADO,
                               estados_cuotas=[EstadoCuota.PAGADA], cupon=cupon)

    EconomiaService.confirmar_primera_cuota(pago, cuotas[0])
    session.flush()

    cupon = session.get(Cupon, cupon.id)
    assert cupon.usado is True
    assert cupon.usado_en is not None
    canjes = clientes_externos["cupones"].canjes
    assert len(canjes) == 1
    assert canjes[0]["codigo"] == CODIGO_CUPON
    paciente = datos_pago["paciente"]
    assert canjes[0]["paciente_id"] in {str(paciente.id), paciente.dni}
    assert {CanalAviso.APP, CanalAviso.MAIL} <= _canales_avisos(session, datos_pago["u_pac"].id)


def test_tc08b_confirmar_sin_cupon(session, datos_pago, clientes_externos):
    pago, cuotas = _crear_pago(session, datos_pago["est_500"], estado=EstadoPago.PARCIAL,
                               estados_cuotas=[EstadoCuota.PAGADA, EstadoCuota.PENDIENTE])

    EconomiaService.confirmar_primera_cuota(pago, cuotas[0])
    session.flush()

    assert clientes_externos["cupones"].canjes == []
    assert clientes_externos["cupones"].consultas == []
    assert {CanalAviso.APP, CanalAviso.MAIL} <= _canales_avisos(session, datos_pago["u_pac"].id)


def test_tc09_confirmar_reinicia_ausencias(session, datos_pago):
    """TC-09: tras perder un pago por 5 ausencias, la cuota 1 nueva reinicia ausencias y audita."""
    est = datos_pago["est_500"]
    est.ausencias = 5
    session.commit()
    _crear_pago(session, est, estado=EstadoPago.PAGADO, estados_cuotas=[EstadoCuota.PAGADA],
                anulado=True)
    pago, cuotas = _crear_pago(session, est, estado=EstadoPago.PAGADO,
                               estados_cuotas=[EstadoCuota.PAGADA])

    EconomiaService.confirmar_primera_cuota(pago, cuotas[0])
    session.flush()

    assert session.get(Estudio, est.id).ausencias == 0
    registros = session.scalars(select(RegistroModificacion).where(
        RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
        RegistroModificacion.entidad_id == est.id,
    )).all()
    assert len(registros) == 1
    assert registros[0].accion == TipoAccionAuditoria.MODIFICACION
    assert registros[0].origen == "webhook_mercadopago"
    assert registros[0].cambios == {"ausencias": {"anterior": 5, "nuevo": 0}}


def test_tc09b_confirmar_sin_ausencias_no_audita(session, datos_pago):
    est = datos_pago["est_500"]
    pago, cuotas = _crear_pago(session, est, estado=EstadoPago.PAGADO,
                               estados_cuotas=[EstadoCuota.PAGADA])

    EconomiaService.confirmar_primera_cuota(pago, cuotas[0])
    session.flush()

    assert _contar(session, RegistroModificacion,
                   RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
                   RegistroModificacion.entidad_id == est.id) == 0


def test_tc10_falla_canje_propaga(session, datos_pago, crear_cupon, clientes_externos):
    """TC-10: si falla el canje, la excepcion sube (el webhook del 38 hace rollback y responde 503)."""
    cupon = crear_cupon()
    pago, cuotas = _crear_pago(session, datos_pago["est_500"], estado=EstadoPago.PAGADO,
                               estados_cuotas=[EstadoCuota.PAGADA], cupon=cupon)
    clientes_externos["cupones"].error_canje = ClienteServicioError("API caida", codigo_http=503)

    with pytest.raises((ClienteError, ErrorDominio)):
        EconomiaService.confirmar_primera_cuota(pago, cuotas[0])

    session.rollback()   # lo que haria el webhook del 38
    session.expire_all()
    assert session.get(Cupon, cupon.id).usado is False
    assert _contar(session, Aviso, Aviso.usuario_id == datos_pago["u_pac"].id) == 0


# ---------------------------------------------------------------------------
# Seguridad
# ---------------------------------------------------------------------------

def test_sec01_monto_no_viene_del_cliente(app, client, session, datos_pago, clientes_externos):
    """Campos de monto en el body se ignoran: manda el Presupuesto."""
    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1, "monto_usd": "1.00", "descuento_cupon_usd": "499.00",
                             "estado": "pagado"})

    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["monto_neto_usd"] == "500.00"
    assert data["estado"] == "pendiente"
    session.expire_all()
    pago = session.get(Pago, data["pago_id"])
    assert pago.monto_usd == Decimal("500.00")
    assert pago.descuento_cupon_usd == Decimal("0.00")
    assert clientes_externos["checkout"].llamadas[0]["monto_usd"] == Decimal("500.00")


def test_sec02_codigo_cupon_injection(app, client, session, datos_pago, crear_cupon):
    """Un codigo con SQL injection no matchea ningun cupon: 422, nunca 500."""
    crear_cupon()   # existe un cupon valido que NO debe tomarse

    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1, "codigo_cupon": "' OR 1=1 --"})

    assert resp.status_code == 422
    assert resp.get_json()["code"] == "CUPON_INVALIDO_O_VENCIDO"
    assert _contar(session, Pago) == 0

# ---------------------------------------------------------------------------
# Integracion con Sacar turno (Esc. 07): solo un pago confirmado habilita
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("estado", "habilitado"),
    [
        (EstadoPago.PENDIENTE, False),   # checkout abandonado
        (EstadoPago.RECHAZADO, False),   # MercadoPago rechazo la cuota 1
        (EstadoPago.PARCIAL, True),      # cuota 1 pagada (ADR-001)
        (EstadoPago.PAGADO, True),
    ],
)
def test_tc14_solo_pago_confirmado_habilita_turno(session, datos_pago, estado, habilitado):
    est = datos_pago["est_500"]
    cuota_1 = EstadoCuota.PAGADA if habilitado else EstadoCuota.PENDIENTE
    _crear_pago(session, est, estado=estado, estados_cuotas=[cuota_1])

    session.expire_all()
    estudio = session.get(Estudio, est.id)
    assert TurnoService.estudio_admite_nuevo_turno(estudio) is habilitado

# ---------------------------------------------------------------------------
# GET /pago: resumen para la pantalla del paciente (Handoff 3)
# ---------------------------------------------------------------------------

def _url_resumen(estudio_id: int) -> str:
    return f"/api/v1/estudios/{estudio_id}/pago"


def test_tc11_resumen_sin_pago(app, client, datos_pago):
    est = datos_pago["est_500"]

    resp = client.get(_url_resumen(est.id), headers=_headers(app, datos_pago["u_pac"]))

    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "private, no-store"
    data = resp.get_json()["data"]
    assert data["estudio_id"] == est.id
    assert data["estado_estudio"] == "Creado"
    assert data["presupuesto"] == {"presupuesto_id": est.presupuesto.id, "monto_total_usd": "500.00"}
    assert data["cuotas_maximas"] == 12
    assert data["pago_vigente"] is None
    assert data["habilitado_sacar_turno"] is False


def test_tc11b_resumen_sin_presupuesto(app, client, datos_pago):
    est = datos_pago["est_sin_presupuesto"]

    resp = client.get(_url_resumen(est.id), headers=_headers(app, datos_pago["u_pac"]))

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["presupuesto"] is None
    assert data["pago_vigente"] is None


def test_tc12_resumen_con_pago_vigente(app, client, session, datos_pago):
    est = datos_pago["est_500"]
    _crear_pago(session, est, estado=EstadoPago.PENDIENTE,
                estados_cuotas=[EstadoCuota.ANULADA] * 2, anulado=True)
    pago, _ = _crear_pago(session, est, estado=EstadoPago.PARCIAL,
                          estados_cuotas=[EstadoCuota.PAGADA, EstadoCuota.PENDIENTE])

    resp = client.get(_url_resumen(est.id), headers=_headers(app, datos_pago["u_pac"]))

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    vigente = data["pago_vigente"]
    assert vigente["pago_id"] == pago.id
    assert vigente["estado"] == "parcial"
    assert vigente["cantidad_cuotas"] == 2
    assert vigente["monto_neto_usd"] == "500.00"
    assert [c["estado"] for c in vigente["cuotas"]] == ["pagada", "pendiente"]
    assert data["habilitado_sacar_turno"] is True


@pytest.mark.parametrize("clave_usuario", ["u_pac2", "u_med"])
def test_tc13_resumen_ajeno(app, client, datos_pago, clave_usuario):
    resp = client.get(_url_resumen(datos_pago["est_500"].id),
                      headers=_headers(app, datos_pago[clave_usuario]))
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_NOT_OWNER"


def test_tc13b_resumen_estudio_inexistente(app, client, datos_pago):
    resp = client.get(_url_resumen(99999), headers=_headers(app, datos_pago["u_pac"]))
    assert resp.status_code == 404
    assert resp.get_json()["code"] == "ESTUDIO_NO_ENCONTRADO"

# ---------------------------------------------------------------------------
# v2.3: vigencia con fecha de la API y canje rechazado por negocio
# ---------------------------------------------------------------------------

def test_tc18_cupon_vencido_segun_la_api(app, client, session, datos_pago, crear_cupon,
                                         clientes_externos):
    """El cupón local está vigente, pero la API informa una fecha de vencimiento pasada."""
    crear_cupon(en_api=False)
    clientes_externos["cupones"].vencidos.append(CODIGO_CUPON)

    resp = client.post(_url(datos_pago["est_500"].id), headers=_headers(app, datos_pago["u_pac"]),
                       json={"cantidad_cuotas": 1, "codigo_cupon": CODIGO_CUPON})

    assert resp.status_code == 422
    assert resp.get_json()["code"] == "CUPON_INVALIDO_O_VENCIDO"
    assert clientes_externos["cupones"].consultas[0]["estado"] == "paciente"
    assert _contar(session, Pago) == 0


def test_tc17_canje_rechazado_por_la_api_no_frena_la_confirmacion(session, datos_pago, crear_cupon,
                                                                  clientes_externos, caplog):
    """409 'ya canjeado': alerta y sigue (el pago ya se cobró en MercadoPago)."""
    cupon = crear_cupon()
    pago, cuotas = _crear_pago(session, datos_pago["est_500"], estado=EstadoPago.PAGADO,
                               estados_cuotas=[EstadoCuota.PAGADA], cupon=cupon)
    clientes_externos["cupones"].error_canje = ClienteValidacionError("ya canjeado", codigo_http=409)

    EconomiaService.confirmar_primera_cuota(pago, cuotas[0])
    session.flush()

    assert session.get(Cupon, cupon.id).usado is True
    assert "VOUCHER_DESYNC_ALERT" in caplog.text
    assert {CanalAviso.APP, CanalAviso.MAIL} <= _canales_avisos(session, datos_pago["u_pac"].id)


# ---------------------------------------------------------------------------
# v2.4: pago del saldo restante (coseguro) tras autorizacion parcial de OS
# ---------------------------------------------------------------------------

def _preparar_estudio_autorizado_parcial(session, datos_pago, cobertura=Decimal("400.00")):
    est = datos_pago["est_500"]
    est.estado = EstadoEstudio.AUTORIZADO
    saldo = est.presupuesto.monto_total_usd - cobertura
    pago_os = Pago(
        presupuesto_id=est.presupuesto.id,
        tipo=TipoPago.OBRA_SOCIAL,
        medio_pago=MedioPago.OBRA_SOCIAL,
        estado=EstadoPago.PENDIENTE,
        cantidad_cuotas=1,
        monto_usd=saldo,
        cobertura_obra_social_usd=cobertura,
        descuento_cupon_usd=Decimal("0.00"),
        anulado=False,
    )
    session.add(pago_os)
    session.commit()
    return est


def test_tc19_pago_saldo_restante_obra_social_y_reintento_preserva_cobertura(
    app, client, session, datos_pago, clientes_externos
):
    """Autorizado con cobertura 80% (USD 400): paga saldo USD 100 en cuotas y reintentar preserva cobertura."""
    est = _preparar_estudio_autorizado_parcial(session, datos_pago, cobertura=Decimal("400.00"))

    # Resumen antes de iniciar MP
    resumen_resp = client.get(_url_resumen(est.id), headers=_headers(app, datos_pago["u_pac"]))
    assert resumen_resp.status_code == 200
    resumen = resumen_resp.get_json()["data"]
    assert resumen["cobertura_obra_social_usd"] == "400.00"
    assert resumen["monto_a_pagar_usd"] == "100.00"
    assert resumen["habilitado_sacar_turno"] is False

    # Primer intento: 3 cuotas sobre el saldo de USD 100
    resp1 = client.post(_url(est.id), headers=_headers(app, datos_pago["u_pac"]), json={"cantidad_cuotas": 3})
    assert resp1.status_code == 201
    data1 = resp1.get_json()["data"]
    assert data1["tipo"] == "obra_social"
    assert data1["cobertura_obra_social_usd"] == "400.00"
    assert data1["monto_neto_usd"] == "100.00"
    assert [c["monto_usd"] for c in data1["cuotas"]] == ["33.34", "33.33", "33.33"]
    assert data1["init_point"] == INIT_POINT

    # Abandona y reintenta en 1 pago: la cobertura de USD 400 se conserva intacta
    resp2 = client.post(_url(est.id), headers=_headers(app, datos_pago["u_pac"]), json={"cantidad_cuotas": 1})
    assert resp2.status_code == 201
    data2 = resp2.get_json()["data"]
    assert data2["cobertura_obra_social_usd"] == "400.00"
    assert data2["monto_neto_usd"] == "100.00"
    assert [c["monto_usd"] for c in data2["cuotas"]] == ["100.00"]


def test_tc20_cupon_cubre_total_del_saldo_obra_social_sin_mercadopago(
    app, client, session, datos_pago, crear_cupon, clientes_externos
):
    """Cobertura OS 80% (USD 400) + cupón 20% (USD 100): queda PAGADO sin pasar por MercadoPago."""
    est = _preparar_estudio_autorizado_parcial(session, datos_pago, cobertura=Decimal("400.00"))
    cupon = crear_cupon(descuento="20.00")

    resp = client.post(
        _url(est.id),
        headers=_headers(app, datos_pago["u_pac"]),
        json={"cantidad_cuotas": 1, "codigo_cupon": CODIGO_CUPON},
    )

    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["estado"] == "pagado"
    assert data["cobertura_obra_social_usd"] == "400.00"
    assert data["descuento_cupon_usd"] == "100.00"
    assert data["monto_neto_usd"] == "0.00"
    assert data["init_point"] is None
    assert clientes_externos["checkout"].llamadas == []

    session.expire_all()
    assert session.get(Cupon, cupon.id).usado is True
    assert TurnoService.estudio_admite_nuevo_turno(session.get(Estudio, est.id)) is True