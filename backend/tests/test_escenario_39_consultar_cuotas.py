"""Tests de aceptación del Escenario 39: Consultar las cuotas de los pacientes.

Spec: docs/specs/escenario-39-consultar-cuotas-de-pacientes.md (v1.1)
Un test (o grupo parametrizado) por cada TC de la spec, más paginación, reintento y logs.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import OperationalError
from src.core.models import (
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
from src.core.repos.economia_repo import EconomiaRepo
from src.core.services import cuotas_service
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token

URL_ADMIN = "/api/v1/administracion/cuotas"
HISTORIA_CLINICA_MARCADOR = "HC-SECRETA-39"
MP_STATUS_DETAIL_MARCADOR = "cc_rejected_insufficient_amount"
CAMPOS_CUOTA = {
    "cuota_id", "numero_cuota", "monto_usd", "fecha_vencimiento", "estado", "pago_id", "estudio_id",
    "paciente", "cantidad_cuotas", "pagada_en", "mp_preference_id", "mp_payment_id", "pago_anulado",
}
CAMPOS_PACIENTE = {"id", "dni", "nombre", "apellido"}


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


def _url_paciente(paciente_id: int) -> str:
    return f"/api/v1/pacientes/{paciente_id}/cuotas"


# ---------------------------------------------------------------------------
# Datos: 2 pacientes y 5 cuotas con vencimientos distintos (orden predecible)
#   pac1: #1 pagada 100 (hoy-40) | #2 vencida 100 (hoy-10) | #3 pendiente 100 (hoy+20)
#   pac2: #1 pagada  50 (hoy-30) | #2 pendiente 50 (hoy+40)
# ---------------------------------------------------------------------------

@pytest.fixture
def datos(session):
    hoy = date.today()
    patologia = Patologia(nombre="Enfermedad de Pompe", descripcion="Glucogenosis tipo II")
    session.add(patologia)
    session.flush()

    def _usuario(rol: Rol, email: str, apellido: str) -> Usuario:
        u = Usuario(
            email=email,
            password_hash="hash",
            rol=rol,
            nombre="Nombre",
            apellido=apellido,
            telefono="1155556666",
            debe_cambiar_password=False,
        )
        session.add(u)
        session.flush()
        return u

    u_admin = _usuario(Rol.ADMINISTRATIVO, "admin39@lab.test", "Admin")
    u_med = _usuario(Rol.MEDICO, "med39@lab.test", "Medico")
    u_pac1 = _usuario(Rol.PACIENTE, "pac39a@lab.test", "Perez")
    u_pac2 = _usuario(Rol.PACIENTE, "pac39b@lab.test", "Gomez")
    u_trans = _usuario(Rol.TRANSPORTISTA, "trans39@lab.test", "Transporte")

    medico = Medico(usuario_id=u_med.id, matricula="MN-39001")
    session.add(medico)
    session.flush()

    def _paciente(usuario: Usuario, dni: str) -> Paciente:
        p = Paciente(
            usuario_id=usuario.id,
            medico_id=medico.id,
            dni=dni,
            fecha_nacimiento=date(1990, 5, 10),
            diagnostico_presuntivo_id=patologia.id,
            historia_clinica=HISTORIA_CLINICA_MARCADOR,
            tipo_sospecha="clinica",
        )
        session.add(p)
        session.flush()
        return p

    pac1 = _paciente(u_pac1, "39000001")
    pac2 = _paciente(u_pac2, "39000002")

    def _plan(paciente: Paciente, definicion: list[tuple[EstadoCuota, str, int]]):
        est = Estudio(
            paciente_id=paciente.id,
            medico_id=medico.id,
            patologia_sospechada_id=patologia.id,
            estado=EstadoEstudio.CREADO,
        )
        session.add(est)
        session.flush()
        total = sum((Decimal(monto) for _, monto, _ in definicion), Decimal(0))
        pres = Presupuesto(
            estudio_id=est.id, emitido_por_id=u_admin.id, cantidad_genes=4, monto_total_usd=total)
        session.add(pres)
        session.flush()
        pago = Pago(
            presupuesto_id=pres.id,
            tipo=TipoPago.PARTICULAR,
            medio_pago=MedioPago.MERCADOPAGO,
            estado=EstadoPago.PARCIAL,
            cantidad_cuotas=len(definicion),
            monto_usd=total,
            descuento_cupon_usd=Decimal("0.00"),
            mp_external_reference=f"estudio:{est.id}:pago:39",
        )
        session.add(pago)
        session.flush()
        cuotas = []
        for numero, (estado, monto, dias) in enumerate(definicion, start=1):
            pagada = estado == EstadoCuota.PAGADA
            cuota = Cuota(
                pago_id=pago.id,
                numero_cuota=numero,
                monto_usd=Decimal(monto),
                fecha_vencimiento=hoy + timedelta(days=dias),
                estado=estado,
                mp_preference_id=f"pref-{est.id}-{numero}",
                mp_payment_id=f"pay-{est.id}-{numero}" if pagada else None,
                mp_status_detail=MP_STATUS_DETAIL_MARCADOR if estado == EstadoCuota.VENCIDA else "accredited",
                pagada_en=datetime.now() if pagada else None,
            )
            session.add(cuota)
            cuotas.append(cuota)
        session.flush()
        return est, cuotas

    est1, cuotas1 = _plan(pac1, [
        (EstadoCuota.PAGADA, "100.00", -40),
        (EstadoCuota.VENCIDA, "100.00", -10),
        (EstadoCuota.PENDIENTE, "100.00", 20),
    ])
    est2, cuotas2 = _plan(pac2, [
        (EstadoCuota.PAGADA, "50.00", -30),
        (EstadoCuota.PENDIENTE, "50.00", 40),
    ])
    session.commit()
    return {
        "admin": u_admin, "medico": u_med, "u_pac1": u_pac1, "u_pac2": u_pac2, "transportista": u_trans,
        "pac1": pac1, "pac2": pac2, "est1": est1, "est2": est2, "cuotas1": cuotas1, "cuotas2": cuotas2,
    }


# ---------------------------------------------------------------------------
# TC-01: listado completo con resumen
# ---------------------------------------------------------------------------

def test_tc01_admin_lista_todas_las_cuotas_con_resumen(app, client, datos):
    resp = client.get(URL_ADMIN, headers=_auth_headers(app, datos["admin"]))

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["paginacion"] == {"pagina": 1, "limite": 20, "total": 5}
    assert len(data["items"]) == 5
    assert data["resumen"] == {
        "total_pagado_usd": "150.00",
        "total_pendiente_usd": "150.00",
        "total_vencido_usd": "100.00",
        "cantidad_cuotas_vencidas": 1,
    }
    vencimientos = [item["fecha_vencimiento"] for item in data["items"]]
    assert vencimientos == sorted(vencimientos)          # fecha_vencimiento ASC
    assert [item["estado"] for item in data["items"]] == [
        "pagada", "pagada", "vencida", "pendiente", "pendiente"]


def test_tc01_item_respeta_el_contrato(app, client, datos):
    resp = client.get(URL_ADMIN, headers=_auth_headers(app, datos["admin"]))

    vencida = next(i for i in resp.get_json()["data"]["items"] if i["estado"] == "vencida")
    assert set(vencida) == CAMPOS_CUOTA
    assert set(vencida["paciente"]) == CAMPOS_PACIENTE
    assert vencida["paciente"]["dni"] == "39000001"
    assert vencida["paciente"]["apellido"] == "Perez"
    assert vencida["estudio_id"] == datos["est1"].id
    assert vencida["numero_cuota"] == 2
    assert vencida["cantidad_cuotas"] == 3
    assert vencida["monto_usd"] == "100.00"
    assert vencida["pagada_en"] is None
    assert vencida["pago_anulado"] is False


# ---------------------------------------------------------------------------
# TC-02: filtros
# ---------------------------------------------------------------------------

def test_tc02_filtro_por_estado_y_paciente(app, client, datos):
    resp = client.get(
        f"{URL_ADMIN}?estado=vencida&paciente_id={datos['pac1'].id}",
        headers=_auth_headers(app, datos["admin"]),
    )

    data = resp.get_json()["data"]
    assert resp.status_code == 200
    assert [i["cuota_id"] for i in data["items"]] == [datos["cuotas1"][1].id]
    assert data["resumen"] == {
        "total_pagado_usd": "0.00",
        "total_pendiente_usd": "0.00",
        "total_vencido_usd": "100.00",
        "cantidad_cuotas_vencidas": 1,
    }


def test_tc02_filtro_dni_es_coincidencia_exacta(app, client, datos):
    headers = _auth_headers(app, datos["admin"])

    exacto = client.get(f"{URL_ADMIN}?dni=39000002", headers=headers).get_json()["data"]
    parcial = client.get(f"{URL_ADMIN}?dni=3900000", headers=headers).get_json()["data"]

    assert {i["paciente"]["dni"] for i in exacto["items"]} == {"39000002"}
    assert exacto["paginacion"]["total"] == 2
    assert parcial["items"] == []                       # sin LIKE: un prefijo no trae a nadie


def test_tc02_filtro_por_rango_de_vencimiento(app, client, datos):
    hoy = date.today()
    resp = client.get(
        f"{URL_ADMIN}?fecha_desde={(hoy - timedelta(days=15)).isoformat()}"
        f"&fecha_hasta={(hoy + timedelta(days=25)).isoformat()}",
        headers=_auth_headers(app, datos["admin"]),
    )

    ids = [i["cuota_id"] for i in resp.get_json()["data"]["items"]]
    assert ids == [datos["cuotas1"][1].id, datos["cuotas1"][2].id]


def test_paginacion_no_afecta_el_resumen(app, client, datos):
    resp = client.get(f"{URL_ADMIN}?limite=2&pagina=2", headers=_auth_headers(app, datos["admin"]))

    data = resp.get_json()["data"]
    assert data["paginacion"] == {"pagina": 2, "limite": 2, "total": 5}
    assert [i["cuota_id"] for i in data["items"]] == [datos["cuotas1"][1].id, datos["cuotas1"][2].id]
    assert data["resumen"]["total_pagado_usd"] == "150.00"   # sobre todo el conjunto, no solo la página


# ---------------------------------------------------------------------------
# TC-03: roles no administrativos
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("clave_usuario", ["u_pac1", "medico", "transportista"])
def test_tc03_roles_no_administrativos_reciben_403(app, client, datos, clave_usuario):
    resp = client.get(URL_ADMIN, headers=_auth_headers(app, datos[clave_usuario]))

    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_ROLE"


def test_tc03_sin_token_recibe_401(client, datos):
    resp = client.get(URL_ADMIN)

    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# TC-04: ruta por paciente
# ---------------------------------------------------------------------------

def test_tc04_paciente_inexistente_da_404_al_admin(app, client, datos):
    resp = client.get(_url_paciente(99999), headers=_auth_headers(app, datos["admin"]))

    assert resp.status_code == 404
    assert resp.get_json()["code"] == "PACIENTE_NO_ENCONTRADO"


def test_tc04_ruta_por_paciente_filtra_y_manda_sobre_el_query_param(app, client, datos):
    resp = client.get(
        f"{_url_paciente(datos['pac1'].id)}?paciente_id={datos['pac2'].id}",
        headers=_auth_headers(app, datos["admin"]),
    )

    data = resp.get_json()["data"]
    assert resp.status_code == 200
    assert {i["paciente"]["id"] for i in data["items"]} == {datos["pac1"].id}
    assert data["paginacion"]["total"] == 3


# ---------------------------------------------------------------------------
# TC-05: filtros inválidos
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("query", [
    "estado=foo",
    "limite=101",
    "limite=0",
    "pagina=0",
    "dni=12ab",
    "dni=123",
    "paciente_id=-1",
    "estudio_id=abc",
    "fecha_desde=2026-12-10&fecha_hasta=2026-12-01",
    "fecha_desde=10/12/2026",
    "fecha_hasta=2026-02-30",
    "pagina=99999999999",
])
def test_tc05_filtros_invalidos_dan_400(app, client, datos, query):
    resp = client.get(f"{URL_ADMIN}?{query}", headers=_auth_headers(app, datos["admin"]))

    assert resp.status_code == 400
    assert resp.get_json()["code"] == "FILTROS_INVALIDOS"


def test_tc05_parametros_desconocidos_se_ignoran(app, client, datos):
    resp = client.get(f"{URL_ADMIN}?orden=DROP&campo=historia_clinica", headers=_auth_headers(app, datos["admin"]))

    assert resp.status_code == 200
    assert resp.get_json()["data"]["paginacion"]["total"] == 5


# ---------------------------------------------------------------------------
# TC-06: la ruta por paciente es solo para el Administrativo
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("paciente", ["propio", "inexistente"])
def test_tc06_paciente_recibe_403_y_nunca_404(app, client, datos, paciente):
    paciente_id = datos["pac1"].id if paciente == "propio" else 99999

    resp = client.get(_url_paciente(paciente_id), headers=_auth_headers(app, datos["u_pac1"]))

    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_ROLE"


def test_tc06_rol_se_valida_antes_que_los_filtros(app, client, datos):
    resp = client.get(f"{URL_ADMIN}?estado=foo", headers=_auth_headers(app, datos["u_pac1"]))

    assert resp.status_code == 403                       # no 400: no le revela qué filtros existen


# ---------------------------------------------------------------------------
# TC-07: minimización de datos y caché
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ruta", ["admin", "paciente"])
def test_tc07_sin_datos_sensibles_y_sin_cache(app, client, datos, ruta):
    url = URL_ADMIN if ruta == "admin" else _url_paciente(datos["pac1"].id)

    resp = client.get(url, headers=_auth_headers(app, datos["admin"]))

    cuerpo = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "mp_status_detail" not in cuerpo
    assert MP_STATUS_DETAIL_MARCADOR not in cuerpo
    assert HISTORIA_CLINICA_MARCADOR not in cuerpo
    assert "historia_clinica" not in cuerpo
    assert resp.headers["Cache-Control"] == "private, no-store"


# ---------------------------------------------------------------------------
# STEP 1 (logs) y STEP 2 (reintento / ABORT_CLEANUP)
# ---------------------------------------------------------------------------

def test_log_enmascara_el_dni(app, client, datos, caplog):
    caplog.set_level(logging.INFO, logger="src.core.services.cuotas_service")

    client.get(f"{URL_ADMIN}?dni=39000001", headers=_auth_headers(app, datos["admin"]))

    assert "***001" in caplog.text
    assert "39000001" not in caplog.text


def test_reintenta_una_vez_si_falla_la_base(app, client, datos, monkeypatch):
    original = EconomiaRepo.listar_cuotas_administracion
    llamadas = {"n": 0}

    def falla_una_vez(filtros):
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise OperationalError("SELECT", {}, Exception("conexion caida"))
        return original(filtros)

    monkeypatch.setattr(cuotas_service, "ESPERA_REINTENTO_SEGUNDOS", 0)
    monkeypatch.setattr(EconomiaRepo, "listar_cuotas_administracion", staticmethod(falla_una_vez))

    resp = client.get(URL_ADMIN, headers=_auth_headers(app, datos["admin"]))

    assert resp.status_code == 200
    assert llamadas["n"] == 2


def test_si_falla_dos_veces_responde_503_reintentable(app, client, datos, monkeypatch):
    def siempre_falla(filtros):
        raise OperationalError("SELECT", {}, Exception("conexion caida"))

    monkeypatch.setattr(cuotas_service, "ESPERA_REINTENTO_SEGUNDOS", 0)
    monkeypatch.setattr(EconomiaRepo, "listar_cuotas_administracion", staticmethod(siempre_falla))

    resp = client.get(URL_ADMIN, headers=_auth_headers(app, datos["admin"]))

    assert resp.status_code == 503
    assert resp.get_json()["retryable"] is True

def test_plan_anulado_no_suma_deuda_pero_si_lo_cobrado(app, client, datos, session):
    # pac2 pierde su plan: su cuota #1 ya estaba pagada (50) y la #2 sigue pendiente (50)
    datos["cuotas2"][0].pago.anulado = True
    session.commit()

    resp = client.get(URL_ADMIN, headers=_auth_headers(app, datos["admin"]))

    data = resp.get_json()["data"]
    assert data["resumen"] == {
        "total_pagado_usd": "150.00",        # lo cobrado del plan anulado sigue contando
        "total_pendiente_usd": "100.00",     # antes 150: los 50 del plan anulado ya no son deuda
        "total_vencido_usd": "100.00",
        "cantidad_cuotas_vencidas": 1,
    }
    assert data["paginacion"]["total"] == 5   # en el listado siguen apareciendo
    anulada = next(i for i in data["items"] if i["cuota_id"] == datos["cuotas2"][1].id)
    assert anulada["estado"] == "pendiente"
    assert anulada["pago_anulado"] is True