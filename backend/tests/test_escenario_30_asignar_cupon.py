"""Tests de aceptacion del Escenario 30: Asignar un cupon (gerente -> medico -> paciente).

Spec: docs/specs/escenario-30-asignar-y-aplicar-un-cupon.md (v2.0)
Endpoints:
  POST /api/v1/cupones/{cupon_id}/asignar-medico
  POST /api/v1/cupones/{cupon_id}/asignar-paciente
  GET  /api/v1/cupones
  GET  /api/v1/pacientes/mi-perfil/cupones

La aplicacion del cupon al pagar es del Escenario 06 (ver test_escenario_06_pagar_estudio.py).
Escritos antes de la implementacion (TDD).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from src.clients.exceptions import (
    ClienteConexionError,
    ClienteServicioError,
    ClienteValidacionError,
)
from src.core.models import (
    Aviso,
    CanalAviso,
    Cupon,
    EstadoEstudio,
    Estudio,
    Medico,
    Paciente,
    Patologia,
    Rol,
    Usuario,
)
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token

CLIENTE = "src.core.services.cupon_service.CuponesClient"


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


def _codigo(resp) -> str | None:
    """Codigo de error del JSON (None si la respuesta no es JSON, p. ej. 404 de ruta inexistente)."""
    return (resp.get_json(silent=True) or {}).get("code")


def _url_medico(cupon_id: int) -> str:
    return f"/api/v1/cupones/{cupon_id}/asignar-medico"


def _url_paciente(cupon_id: int) -> str:
    return f"/api/v1/cupones/{cupon_id}/asignar-paciente"


def _contar(session, modelo, *condiciones) -> int:
    return session.scalar(select(func.count()).select_from(modelo).where(*condiciones))


def _crear_usuario(session, rol: Rol, email: str, nombre: str = "Test") -> Usuario:
    usuario = Usuario(
        email=email, password_hash="hash", rol=rol, nombre=nombre, apellido=rol.value,
        telefono="1144556677", debe_cambiar_password=False,
    )
    session.add(usuario)
    session.flush()
    return usuario


def _crear_medico(session, rol: Rol, email: str, matricula: str) -> tuple[Usuario, Medico]:
    usuario = _crear_usuario(session, rol, email)
    medico = Medico(usuario_id=usuario.id, matricula=matricula)
    session.add(medico)
    session.flush()
    return usuario, medico


def _cupon(session, codigo: str, gerente: Medico, *, medico: Medico | None = None,
           paciente: Paciente | None = None, usado: bool = False, vence_en_dias: int = 10) -> Cupon:
    cupon = Cupon(
        codigo=codigo,
        descuento_porcentaje=Decimal("20.00"),
        gerente_id=gerente.id,
        medico_id=medico.id if medico else None,
        paciente_id=paciente.id if paciente else None,
        usado=usado,
        usado_en=datetime.now() if usado else None,
        vigente_hasta=datetime.now() + timedelta(days=vence_en_dias),
    )
    session.add(cupon)
    session.commit()
    return cupon


# ---------------------------------------------------------------------------
# Fake de la API de cupones
# ---------------------------------------------------------------------------

class _CuponesFake:
    """Reemplaza al CuponesClient: registra las asignaciones y lanza el error configurado."""

    def __init__(self):
        self.error: Exception | None = None
        self.llamadas: list[tuple[str, dict]] = []

    def asignar_cupon_a_medico(self, gerente_id, medico_id, codigo):
        self.llamadas.append(("medico", {"gerente_id": gerente_id, "medico_id": medico_id, "codigo": codigo}))
        if self.error:
            raise self.error
        return True

    def asignar_cupon_a_paciente(self, medico_id, paciente_id, codigo):
        self.llamadas.append(("paciente", {"medico_id": medico_id, "paciente_id": paciente_id, "codigo": codigo}))
        if self.error:
            raise self.error
        return True


@pytest.fixture(autouse=True)
def api_cupones(monkeypatch) -> _CuponesFake:
    fake = _CuponesFake()
    monkeypatch.setattr(CLIENTE, lambda *args, **kwargs: fake)
    return fake


# ---------------------------------------------------------------------------
# Datos
# ---------------------------------------------------------------------------

@pytest.fixture
def datos_cupon(session):
    """Gerente, otro gerente, medicos A y B, pacientes con distintos vinculos y un cupon disponible."""
    patologia = Patologia(nombre="Enfermedad de Fabry", descripcion="Lisosomal")
    session.add(patologia)
    session.flush()

    u_gerente, gerente = _crear_medico(session, Rol.GERENTE_MEDICO, "gerente@lab.org", "MP-G1")
    u_gerente2, gerente2 = _crear_medico(session, Rol.GERENTE_MEDICO, "gerente2@lab.org", "MP-G2")
    u_med_a, med_a = _crear_medico(session, Rol.MEDICO, "medico.a@lab.org", "MP-A1")
    u_med_b, med_b = _crear_medico(session, Rol.MEDICO, "medico.b@lab.org", "MP-B1")
    u_admin = _crear_usuario(session, Rol.ADMINISTRATIVO, "admin@lab.org")

    def _paciente(email: str, dni: str, medico: Medico) -> tuple[Usuario, Paciente]:
        usuario = _crear_usuario(session, Rol.PACIENTE, email, nombre=f"Pac{dni[-2:]}")
        paciente = Paciente(
            usuario_id=usuario.id, medico_id=medico.id, dni=dni, fecha_nacimiento=date(1990, 1, 1),
            diagnostico_presuntivo_id=patologia.id, historia_clinica="HC", tipo_sospecha="clinica",
        )
        session.add(paciente)
        session.flush()
        return usuario, paciente

    u_pac_a, pac_a = _paciente("pac.a@mail.com", "30000001", med_a)           # lo dio de alta A
    u_pac_est, pac_est = _paciente("pac.est@mail.com", "30000002", med_b)     # de B, con estudio de A
    u_pac_ajeno, pac_ajeno = _paciente("pac.ajeno@mail.com", "30000003", med_b)
    u_pac_ger, pac_ger = _paciente("pac.ger@mail.com", "30000004", gerente)   # del gerente
    session.add(Estudio(paciente_id=pac_est.id, medico_id=med_a.id,
                        patologia_sospechada_id=patologia.id, estado=EstadoEstudio.CREADO))
    session.commit()

    disponible = _cupon(session, "CUP-DISP", gerente)

    return {
        "u_gerente": u_gerente, "gerente": gerente, "u_gerente2": u_gerente2, "gerente2": gerente2,
        "u_med_a": u_med_a, "med_a": med_a, "u_med_b": u_med_b, "med_b": med_b, "u_admin": u_admin,
        "u_pac_a": u_pac_a, "pac_a": pac_a, "u_pac_est": u_pac_est, "pac_est": pac_est,
        "u_pac_ajeno": u_pac_ajeno, "pac_ajeno": pac_ajeno, "u_pac_ger": u_pac_ger, "pac_ger": pac_ger,
        "disponible": disponible,
    }


@pytest.fixture
def cupon_de_a(session, datos_cupon) -> Cupon:
    """Cupon ya asignado al medico A, listo para darselo a un paciente."""
    return _cupon(session, "CUP-MED-A", datos_cupon["gerente"], medico=datos_cupon["med_a"])


# ===========================================================================
# Flujo A: gerente -> medico
# ===========================================================================

def test_tc01_asignar_a_medico(app, client, session, datos_cupon, api_cupones):
    cupon = datos_cupon["disponible"]
    med_a = datos_cupon["med_a"]

    resp = client.post(_url_medico(cupon.id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": med_a.id})

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["id"] == cupon.id
    assert data["medico_id"] == med_a.id
    assert data["paciente_id"] is None
    assert data["estado"] == "medico"
    assert api_cupones.llamadas == [
        ("medico", {"gerente_id": "MP-G1", "medico_id": "MP-A1", "codigo": "CUP-DISP"})
    ]
    session.expire_all()
    assert session.get(Cupon, cupon.id).medico_id == med_a.id


def test_tc02a_asignar_a_medico_sin_token(client, datos_cupon, api_cupones):
    resp = client.post(_url_medico(datos_cupon["disponible"].id), json={"medico_id": 1})
    assert resp.status_code == 401
    assert api_cupones.llamadas == []


@pytest.mark.parametrize("clave_usuario", ["u_med_a", "u_pac_a", "u_admin"])
def test_tc02b_asignar_a_medico_rol_no_autorizado(app, client, datos_cupon, api_cupones, clave_usuario):
    resp = client.post(_url_medico(datos_cupon["disponible"].id),
                       headers=_headers(app, datos_cupon[clave_usuario]),
                       json={"medico_id": datos_cupon["med_a"].id})
    assert resp.status_code == 403
    assert _codigo(resp) == "FORBIDDEN_ROLE"
    assert api_cupones.llamadas == []


def test_tc03_cupon_de_otro_gerente(app, client, session, datos_cupon, api_cupones):
    ajeno = _cupon(session, "CUP-G2", datos_cupon["gerente2"])

    resp = client.post(_url_medico(ajeno.id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": datos_cupon["med_a"].id})

    assert resp.status_code == 403
    assert _codigo(resp) == "CUPON_NO_PERTENECE_AL_GERENTE"
    assert api_cupones.llamadas == []


@pytest.mark.parametrize("caso", ["ya_con_medico", "con_paciente", "usado", "vencido"])
def test_tc04_cupon_no_disponible_para_medico(app, client, session, datos_cupon, api_cupones, caso):
    gerente, med_b = datos_cupon["gerente"], datos_cupon["med_b"]
    if caso == "ya_con_medico":
        cupon = _cupon(session, "CUP-X", gerente, medico=med_b)
    elif caso == "con_paciente":
        cupon = _cupon(session, "CUP-X", gerente, medico=med_b, paciente=datos_cupon["pac_ajeno"])
    elif caso == "usado":
        cupon = _cupon(session, "CUP-X", gerente, usado=True)
    else:
        cupon = _cupon(session, "CUP-X", gerente, vence_en_dias=-1)

    resp = client.post(_url_medico(cupon.id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": datos_cupon["med_a"].id})

    assert resp.status_code == 409
    assert _codigo(resp) == "CUPON_NO_DISPONIBLE"
    assert api_cupones.llamadas == []


def test_tc05a_cupon_inexistente(app, client, datos_cupon, api_cupones):
    resp = client.post(_url_medico(99999), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": datos_cupon["med_a"].id})
    assert resp.status_code == 404
    assert _codigo(resp) == "CUPON_NO_ENCONTRADO"


def test_tc05b_medico_inexistente(app, client, session, datos_cupon, api_cupones):
    cupon = datos_cupon["disponible"]
    resp = client.post(_url_medico(cupon.id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": 99999})
    assert resp.status_code == 404
    assert _codigo(resp) == "MEDICO_NO_ENCONTRADO"
    assert api_cupones.llamadas == []
    session.expire_all()
    assert session.get(Cupon, cupon.id).medico_id is None


@pytest.mark.parametrize("payload", [{}, {"medico_id": None}, {"medico_id": "x"},
                                     {"medico_id": True}, {"medico_id": 0}, {"medico_id": 1.5}])
def test_tc06_medico_id_invalido(app, client, datos_cupon, api_cupones, payload):
    resp = client.post(_url_medico(datos_cupon["disponible"].id),
                       headers=_headers(app, datos_cupon["u_gerente"]), json=payload)
    assert resp.status_code == 422
    assert _codigo(resp) == "MEDICO_ID_INVALIDO"
    assert api_cupones.llamadas == []


@pytest.mark.parametrize(
    ("error", "status"),
    [(ClienteConexionError("timeout"), 503), (ClienteServicioError("caida", codigo_http=503), 502)],
)
def test_tc07_api_caida_al_asignar_a_medico(app, client, session, datos_cupon, api_cupones, error, status):
    api_cupones.error = error
    cupon = datos_cupon["disponible"]

    resp = client.post(_url_medico(cupon.id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": datos_cupon["med_a"].id})

    assert resp.status_code == status
    body = resp.get_json()
    assert body["code"] == "CUPONES_API_NO_DISPONIBLE"
    assert body["retryable"] is True
    session.expire_all()
    assert session.get(Cupon, cupon.id).medico_id is None


def test_tc08_api_rechaza_asignacion_a_medico(app, client, session, datos_cupon, api_cupones):
    api_cupones.error = ClienteValidacionError("no corresponde", codigo_http=404)
    cupon = datos_cupon["disponible"]

    resp = client.post(_url_medico(cupon.id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": datos_cupon["med_a"].id})

    assert resp.status_code == 502
    assert _codigo(resp) == "CUPONES_API_RECHAZO"
    session.expire_all()
    assert session.get(Cupon, cupon.id).medico_id is None


def test_tc09_falla_commit_tras_asignar_en_api(app, client, session, datos_cupon, api_cupones,
                                               monkeypatch, caplog):
    cupon_id = datos_cupon["disponible"].id

    def _fallar_commit():
        raise SQLAlchemyError("Fallo simulado en commit")

    monkeypatch.setattr(session, "commit", _fallar_commit)
    resp = client.post(_url_medico(cupon_id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"medico_id": datos_cupon["med_a"].id})

    assert resp.status_code == 500
    body = resp.get_json()
    assert body["code"] == "DB_ERROR"
    assert body["retryable"] is True
    assert len(api_cupones.llamadas) == 1
    assert "VOUCHER_DESYNC_ALERT" in caplog.text
    session.expire_all()
    assert session.get(Cupon, cupon_id).medico_id is None


# ===========================================================================
# Flujo B: medico -> paciente
# ===========================================================================

def test_tc10_asignar_a_paciente(app, client, session, datos_cupon, cupon_de_a, api_cupones):
    pac_a = datos_cupon["pac_a"]

    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": pac_a.id})

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["paciente_id"] == pac_a.id
    assert data["estado"] == "paciente"
    assert api_cupones.llamadas == [
        ("paciente", {"medico_id": "MP-A1", "paciente_id": str(pac_a.id), "codigo": "CUP-MED-A"})
    ]
    session.expire_all()
    assert session.get(Cupon, cupon_de_a.id).paciente_id == pac_a.id

    avisos = session.scalars(select(Aviso).where(Aviso.usuario_id == datos_cupon["u_pac_a"].id)).all()
    assert len(avisos) == 1
    assert avisos[0].canal == CanalAviso.APP
    assert "20" in avisos[0].mensaje
    assert "CUP-MED-A" not in avisos[0].mensaje   # el codigo es canjeable: no va en el aviso


def test_tc11_gerente_como_medico(app, client, session, datos_cupon, api_cupones):
    gerente = datos_cupon["gerente"]
    propio = _cupon(session, "CUP-GER", gerente, medico=gerente)

    resp = client.post(_url_paciente(propio.id), headers=_headers(app, datos_cupon["u_gerente"]),
                       json={"paciente_id": datos_cupon["pac_ger"].id})

    assert resp.status_code == 200
    assert api_cupones.llamadas[0][1]["medico_id"] == "MP-G1"


def test_tc12_paciente_vinculado_por_estudio(app, client, datos_cupon, cupon_de_a, api_cupones):
    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": datos_cupon["pac_est"].id})
    assert resp.status_code == 200


def test_tc13_cupon_de_otro_medico(app, client, session, datos_cupon, cupon_de_a, api_cupones):
    """IDOR: el medico B no puede asignar un cupon que es del medico A."""
    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_b"]),
                       json={"paciente_id": datos_cupon["pac_ajeno"].id})

    assert resp.status_code == 403
    assert _codigo(resp) == "CUPON_NO_PERTENECE_AL_MEDICO"
    assert api_cupones.llamadas == []
    session.expire_all()
    assert session.get(Cupon, cupon_de_a.id).paciente_id is None


def test_tc14_paciente_no_vinculado(app, client, datos_cupon, cupon_de_a, api_cupones):
    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": datos_cupon["pac_ajeno"].id})
    assert resp.status_code == 403
    assert _codigo(resp) == "PACIENTE_NO_VINCULADO"
    assert api_cupones.llamadas == []


@pytest.mark.parametrize("caso", ["con_paciente", "usado", "vencido", "sin_medico"])
def test_tc15_cupon_no_disponible_para_paciente(app, client, session, datos_cupon, api_cupones, caso):
    gerente, med_a = datos_cupon["gerente"], datos_cupon["med_a"]
    if caso == "con_paciente":
        cupon = _cupon(session, "CUP-X", gerente, medico=med_a, paciente=datos_cupon["pac_est"])
    elif caso == "usado":
        cupon = _cupon(session, "CUP-X", gerente, medico=med_a, usado=True)
    elif caso == "vencido":
        cupon = _cupon(session, "CUP-X", gerente, medico=med_a, vence_en_dias=-1)
    else:   # nunca asignado a un medico: no es "de" A
        cupon = datos_cupon["disponible"]
    status, codigo = (403, "CUPON_NO_PERTENECE_AL_MEDICO") if caso == "sin_medico" else (409, "CUPON_NO_DISPONIBLE")

    resp = client.post(_url_paciente(cupon.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": datos_cupon["pac_a"].id})

    assert resp.status_code == status
    assert _codigo(resp) == codigo
    assert api_cupones.llamadas == []


def test_tc16_paciente_ya_tiene_cupon_usado(app, client, session, datos_cupon, cupon_de_a, api_cupones):
    """La API no admite un segundo cupon por paciente, aunque el primero este usado."""
    _cupon(session, "CUP-VIEJO", datos_cupon["gerente"], medico=datos_cupon["med_a"],
           paciente=datos_cupon["pac_a"], usado=True)

    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": datos_cupon["pac_a"].id})

    assert resp.status_code == 409
    assert _codigo(resp) == "PACIENTE_YA_TIENE_CUPON"
    assert api_cupones.llamadas == []


def test_tc17_api_responde_409_paciente_con_cupon(app, client, session, datos_cupon, cupon_de_a, api_cupones):
    api_cupones.error = ClienteValidacionError("el paciente ya tiene un cupon", codigo_http=409)

    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": datos_cupon["pac_a"].id})

    assert resp.status_code == 409
    assert _codigo(resp) == "PACIENTE_YA_TIENE_CUPON"
    session.expire_all()
    assert session.get(Cupon, cupon_de_a.id).paciente_id is None
    assert _contar(session, Aviso, Aviso.usuario_id == datos_cupon["u_pac_a"].id) == 0


def test_tc18a_paciente_inexistente(app, client, datos_cupon, cupon_de_a, api_cupones):
    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": 99999})
    assert resp.status_code == 404
    assert _codigo(resp) == "PACIENTE_NO_ENCONTRADO"


@pytest.mark.parametrize("clave_usuario", ["u_pac_a", "u_admin"])
def test_tc18b_asignar_a_paciente_rol_no_autorizado(app, client, datos_cupon, cupon_de_a, api_cupones,
                                                    clave_usuario):
    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon[clave_usuario]),
                       json={"paciente_id": datos_cupon["pac_a"].id})
    assert resp.status_code == 403
    assert _codigo(resp) == "FORBIDDEN_ROLE"


@pytest.mark.parametrize("payload", [{}, {"paciente_id": "x"}, {"paciente_id": True}, {"paciente_id": -3}])
def test_tc18c_paciente_id_invalido(app, client, datos_cupon, cupon_de_a, api_cupones, payload):
    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json=payload)
    assert resp.status_code == 422
    assert _codigo(resp) == "PACIENTE_ID_INVALIDO"


def test_tc19_api_caida_al_asignar_a_paciente(app, client, session, datos_cupon, cupon_de_a, api_cupones):
    api_cupones.error = ClienteConexionError("timeout")

    resp = client.post(_url_paciente(cupon_de_a.id), headers=_headers(app, datos_cupon["u_med_a"]),
                       json={"paciente_id": datos_cupon["pac_a"].id})

    assert resp.status_code == 503
    assert resp.get_json()["retryable"] is True
    session.expire_all()
    assert session.get(Cupon, cupon_de_a.id).paciente_id is None
    assert _contar(session, Aviso, Aviso.usuario_id == datos_cupon["u_pac_a"].id) == 0


# ===========================================================================
# Consultas
# ===========================================================================

@pytest.fixture
def cartera(session, datos_cupon) -> dict[str, Cupon]:
    """Cupones del gerente en cada estado + uno del otro gerente."""
    g, med_a, med_b = datos_cupon["gerente"], datos_cupon["med_a"], datos_cupon["med_b"]
    return {
        "disponible": datos_cupon["disponible"],
        "medico_a": _cupon(session, "CUP-A", g, medico=med_a),
        "medico_b": _cupon(session, "CUP-B", g, medico=med_b),
        "paciente": _cupon(session, "CUP-P", g, medico=med_a, paciente=datos_cupon["pac_a"]),
        "usado": _cupon(session, "CUP-U", g, medico=med_a, paciente=datos_cupon["pac_est"], usado=True),
        "vencido": _cupon(session, "CUP-V", g, vence_en_dias=-1),
        "otro_gerente": _cupon(session, "CUP-G2", datos_cupon["gerente2"]),
    }


def test_tc20_listar_como_gerente(app, client, datos_cupon, cartera):
    resp = client.get("/api/v1/cupones", headers=_headers(app, datos_cupon["u_gerente"]))

    assert resp.status_code == 200
    estados = {c["codigo"]: c["estado"] for c in resp.get_json()["data"]}
    assert estados == {
        "CUP-DISP": "disponible",
        "CUP-A": "medico",
        "CUP-B": "medico",
        "CUP-P": "paciente",
        "CUP-U": "usado",
        "CUP-V": "vencido",
    }


def test_tc21_listar_como_medico(app, client, datos_cupon, cartera):
    resp = client.get("/api/v1/cupones", headers=_headers(app, datos_cupon["u_med_a"]))

    assert resp.status_code == 200
    assert {c["codigo"] for c in resp.get_json()["data"]} == {"CUP-A", "CUP-P", "CUP-U"}


@pytest.mark.parametrize("clave_usuario", ["u_pac_a", "u_admin"])
def test_tc22_listar_rol_no_autorizado(app, client, datos_cupon, cartera, clave_usuario):
    resp = client.get("/api/v1/cupones", headers=_headers(app, datos_cupon[clave_usuario]))
    assert resp.status_code == 403
    assert _codigo(resp) == "FORBIDDEN_ROLE"


def test_tc23_mis_cupones(app, client, datos_cupon, cartera):
    """El paciente ve solo sus cupones no usados, con el codigo para pagar (Esc. 06)."""
    resp = client.get("/api/v1/pacientes/mi-perfil/cupones", headers=_headers(app, datos_cupon["u_pac_a"]))

    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "private, no-store"
    data = resp.get_json()["data"]
    assert [c["codigo"] for c in data] == ["CUP-P"]
    assert data[0]["descuento_porcentaje"] == 20.0
    assert data[0]["vigente_hasta"] is not None


def test_tc23b_mis_cupones_no_muestra_usados_ni_ajenos(app, client, datos_cupon, cartera):
    resp = client.get("/api/v1/pacientes/mi-perfil/cupones", headers=_headers(app, datos_cupon["u_pac_est"]))
    assert resp.status_code == 200
    assert resp.get_json()["data"] == []   # su unico cupon esta usado


def test_tc23c_mis_cupones_solo_paciente(app, client, datos_cupon):
    resp = client.get("/api/v1/pacientes/mi-perfil/cupones", headers=_headers(app, datos_cupon["u_med_a"]))
    assert resp.status_code == 403

def test_tc24_listar_medicos_asignables(app, client, datos_cupon):
    resp = client.get("/api/v1/cupones/medicos", headers=_headers(app, datos_cupon["u_gerente"]))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert {m["matricula"] for m in data} >= {"MP-G1", "MP-A1", "MP-B1"}
    assert [m["id"] for m in data if m["es_usuario_actual"]] == [datos_cupon["gerente"].id]


@pytest.mark.parametrize("clave_usuario", ["u_med_a", "u_pac_a"])
def test_tc25_listar_medicos_solo_gerente(app, client, datos_cupon, clave_usuario):
    resp = client.get("/api/v1/cupones/medicos", headers=_headers(app, datos_cupon[clave_usuario]))
    assert resp.status_code == 403
    assert _codigo(resp) == "FORBIDDEN_ROLE"