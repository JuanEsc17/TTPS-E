"""Tests del Escenario 5: Reautorizar un estudio rechazado.

Spec: docs/specs/escenario-05-reautorizar-un-estudio-rechazado.md (v2.0)
"""
from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from src.clients import EmailClient
from src.clients.cupones_client import CuponesClient
from src.clients.exceptions import ClienteConexionError, ClienteValidacionError
from src.clients.obra_social_client import ObraSocialClient
from src.core.models import Medico, Paciente, Patologia, Usuario
from src.core.models.auditoria import RegistroModificacion
from src.core.models.economia import (
    Autorizacion,
    Cupon,
    Demanda,
    ObraSocial,
    Pago,
    Presupuesto,
)
from src.core.models.enums import (
    CanalAviso,
    EstadoEstudio,
    ResultadoAutorizacion,
    Rol,
    TipoPago,
)
from src.core.models.estudios import Estudio
from src.core.models.usuarios import Aviso
from src.core.repos.economia_repo import EconomiaRepo
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token

PDF_VALIDO = b"%PDF-1.4\n" + b"0" * 2048 + b"\n%%EOF\n"
MAX_PDF = 5 * 1024 * 1024


def _auth(app, usuario: Usuario) -> dict[str, str]:
    token = emitir_token(str(app.config["SECRET_KEY"]), usuario_id=usuario.id,
                         rol=usuario.rol.value, scope=SCOPE_ACCESO_COMPLETO, ttl_segundos=3600)
    return {"Authorization": f"Bearer {token}"}


def _url_demanda(estudio_id: int) -> str:
    return f"/api/v1/estudios/{estudio_id}/demandas"


def _url_autorizacion(estudio_id: int) -> str:
    return f"/api/v1/estudios/{estudio_id}/autorizaciones"


def _subir(client, app, usuario, estudio_id, contenido=PDF_VALIDO, nombre="fallo.pdf",
           mime="application/pdf"):
    return client.post(_url_demanda(estudio_id), headers=_auth(app, usuario),
                       data={"archivo_pdf": (io.BytesIO(contenido), nombre, mime)},
                       content_type="multipart/form-data")


def _pdfs_guardados(tmp_path) -> list:
    carpeta = tmp_path / "demandas"
    return list(carpeta.iterdir()) if carpeta.exists() else []


def _pagos_de(session, estudio_id: int) -> list[Pago]:
    stmt = select(Pago).join(Presupuesto).where(Presupuesto.estudio_id == estudio_id)
    return list(session.scalars(stmt).all())


@pytest.fixture(autouse=True)
def mocks(app, tmp_path, monkeypatch):
    app.config.update(STORAGE_DIR=str(tmp_path), USAR_STORAGE_REMOTO=False)
    monkeypatch.setattr("src.core.services.autorizacion_service.time.sleep", lambda _s: None)

    api = {"estado": "rechazada", "porcentaje": None}
    urls = {"autorizar": "https://api/simulacion/tok/autorizar",
            "rechazar": "https://api/simulacion/tok/rechazar"}
    obra_social = MagicMock(spec=ObraSocialClient)

    def _presentar(_sid, _contenido, *_a, **_k):
        api["estado"] = "demanda_en_curso"
        return {"id": _sid, "estado": "demanda_en_curso", "urls_simulacion": urls}

    def _autorizar(_url, porcentaje=None):
        api.update(estado="autorizada", porcentaje=porcentaje)
        return {}

    obra_social.presentar_demanda.side_effect = _presentar
    obra_social.consultar_solicitud.side_effect = lambda sid: {
        "id": sid, "estado": api["estado"], "urls_simulacion": urls,
        "porcentaje_cobertura": api["porcentaje"] if api["estado"] == "autorizada" else None,
    }
    obra_social.simular_autorizacion.side_effect = _autorizar
    obra_social.simular_rechazo.side_effect = lambda *_a, **_k: api.update(estado="rechazada") or {}

    email = MagicMock(spec=EmailClient)
    cupones = MagicMock(spec=CuponesClient)
    cupones.listar_cupones.return_value = {"items": [{"codigo_cupon": "CUPON20"}], "total": 1}
    cupones.canjear_cupon.return_value = True
    app.config.update(OBRA_SOCIAL_CLIENT=obra_social, EMAIL_CLIENT=email, CUPONES_CLIENT=cupones)
    return {"obra_social": obra_social, "api": api, "email": email, "cupones": cupones}


@pytest.fixture
def datos(session, mocks):
    os_ = ObraSocial(nombre="OSDE", rnos="115404", porcentaje_cobertura=Decimal("80.00"))
    patologia = Patologia(nombre="Pompe", descripcion="Glucogenosis II")
    u_admin = Usuario(email="adm5@lab.com", password_hash="h", rol=Rol.ADMINISTRATIVO,
                      nombre="Sofia", apellido="Ruiz", telefono="1")
    u_med = Usuario(email="med5@lab.com", password_hash="h", rol=Rol.MEDICO,
                    nombre="Laura", apellido="Mendez", telefono="2")
    u_pac = Usuario(email="pac5@gmail.com", password_hash="h", rol=Rol.PACIENTE,
                    nombre="Martin", apellido="Gomez", telefono="3")
    u_otro = Usuario(email="otro5@gmail.com", password_hash="h", rol=Rol.PACIENTE,
                     nombre="Ana", apellido="Paz", telefono="4")
    session.add_all([os_, patologia, u_admin, u_med, u_pac, u_otro])
    session.flush()
    medico = Medico(usuario_id=u_med.id, matricula="MP-50505")
    session.add(medico)
    session.flush()
    paciente = Paciente(usuario_id=u_pac.id, medico_id=medico.id, dni="30555666",
                        fecha_nacimiento=date(1990, 1, 1), diagnostico_presuntivo_id=patologia.id,
                        historia_clinica="HC-5", tipo_sospecha="clinica")
    otro = Paciente(usuario_id=u_otro.id, medico_id=medico.id, dni="30777888",
                    fecha_nacimiento=date(1991, 1, 1), diagnostico_presuntivo_id=patologia.id,
                    historia_clinica="HC-5b", tipo_sospecha="clinica")
    session.add_all([paciente, otro])
    session.flush()

    def _estudio(estado: EstadoEstudio) -> Estudio:
        est = Estudio(paciente_id=paciente.id, medico_id=medico.id,
                      patologia_sospechada_id=patologia.id, estado=estado, obra_social_id=os_.id)
        session.add(est)
        session.flush()
        session.add(Presupuesto(estudio_id=est.id, emitido_por_id=u_admin.id,
                                cantidad_genes=4, monto_total_usd=Decimal("500.00")))
        session.add(Autorizacion(estudio_id=est.id, resultado=ResultadoAutorizacion.RECHAZADA,
                                 registrada_por_id=u_admin.id, solicitud_externa_id="sol-1"))
        session.flush()
        return est

    rechazado = _estudio(EstadoEstudio.RECHAZADO)

    # Reautorización ya presentada (estado de partida para la Parte 2)
    en_reautorizacion = _estudio(EstadoEstudio.PENDIENTE_AUTORIZACION)
    demanda = Demanda(estudio_id=en_reautorizacion.id, pdf_path="storage/demandas/previa.pdf")
    session.add(demanda)
    session.flush()
    session.add(Autorizacion(estudio_id=en_reautorizacion.id, resultado=ResultadoAutorizacion.PENDIENTE,
                             demanda_id=demanda.id, solicitud_externa_id="sol-1"))
    creado = Estudio(paciente_id=paciente.id, medico_id=medico.id,
                     patologia_sospechada_id=patologia.id, estado=EstadoEstudio.CREADO)
    cupon = Cupon(codigo="CUPON20", descuento_porcentaje=Decimal("20.00"),
                  gerente_id=medico.id, paciente_id=paciente.id)
    session.add_all([creado, cupon])
    session.commit()
    return {"u_admin": u_admin, "u_med": u_med, "u_pac": u_pac, "u_otro": u_otro, "os": os_,
            "rechazado": rechazado, "en_reautorizacion": en_reautorizacion, "demanda": demanda,
            "creado": creado, "cupon": cupon}


def _autorizaciones_de(session, estudio_id: int) -> list[Autorizacion]:
    stmt = select(Autorizacion).where(Autorizacion.estudio_id == estudio_id).order_by(Autorizacion.id)
    return list(session.scalars(stmt).all())


def _demandas_de(session, estudio_id: int) -> list[Demanda]:
    return list(session.scalars(select(Demanda).where(Demanda.estudio_id == estudio_id)).all())


def _porcentaje_enviado(mock_simular_autorizacion) -> float | None:
    """Extrae el porcentaje con que se llamo a simular_autorizacion (posicional o keyword)."""
    args, kwargs = mock_simular_autorizacion.call_args
    valor = kwargs.get("porcentaje", args[1] if len(args) > 1 else None)
    return None if valor is None else float(valor)


# =====================================================================================
# Parte 1: el Paciente carga la demanda (POST /estudios/{id}/demandas)
# =====================================================================================

def test_tc01_paciente_carga_demanda_happy_path(app, client, session, datos, mocks, tmp_path):
    est = datos["rechazado"]
    resp = _subir(client, app, datos["u_pac"], est.id)

    assert resp.status_code == 201
    data = resp.get_json()["data"]
    assert data["estudio_id"] == est.id
    assert data["resultado_autorizacion"] == "pendiente"
    assert data["estado_estudio"] == "Pendiente de autorizacion"
    assert "pdf_path" not in data                     # no se exponen rutas internas

    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.PENDIENTE_AUTORIZACION
    [demanda] = _demandas_de(session, est.id)
    assert data["demanda_id"] == demanda.id
    rechazada, nueva = _autorizaciones_de(session, est.id)
    assert rechazada.resultado == ResultadoAutorizacion.RECHAZADA      # historial intacto
    assert nueva.id == data["autorizacion_id"]
    assert nueva.resultado == ResultadoAutorizacion.PENDIENTE
    assert nueva.demanda_id == demanda.id
    assert nueva.solicitud_externa_id == "sol-1"                       # misma solicitud en la API

    mocks["obra_social"].presentar_demanda.assert_called_once()
    assert mocks["obra_social"].presentar_demanda.call_args.args[0] == "sol-1"

    [archivo] = _pdfs_guardados(tmp_path)
    assert archivo.read_bytes() == PDF_VALIDO
    assert "fallo.pdf" not in archivo.name           # el nombre lo genera el servidor

    assert session.scalar(select(func.count()).select_from(RegistroModificacion).where(
        RegistroModificacion.entidad_id == est.id)) >= 1
    assert session.scalar(select(func.count()).select_from(Aviso).where(
        Aviso.usuario_id == datos["u_admin"].id, Aviso.canal == CanalAviso.APP)) == 1


@pytest.mark.parametrize("clave_estudio", ["creado", "en_reautorizacion"])
def test_tc04_estudio_no_rechazado_409(app, client, datos, mocks, tmp_path, clave_estudio):
    resp = _subir(client, app, datos["u_pac"], datos[clave_estudio].id)

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "ESTADO_ESTUDIO_INVALIDO"
    mocks["obra_social"].presentar_demanda.assert_not_called()
    assert _pdfs_guardados(tmp_path) == []


@pytest.mark.parametrize(("contenido", "nombre", "mime"), [
    (b"esto es texto plano", "fallo.txt", "text/plain"),
    (b"MZ\x90\x00" + b"\x00" * 2048, "fallo.pdf", "application/pdf"),   # MIME falso: es un .exe
])
def test_tc05_archivo_no_pdf_400(app, client, datos, mocks, tmp_path, contenido, nombre, mime):
    resp = _subir(client, app, datos["u_pac"], datos["rechazado"].id,
                  contenido=contenido, nombre=nombre, mime=mime)

    assert resp.status_code == 400
    assert resp.get_json()["code"] == "PDF_DEMANDA_INVALIDO"
    mocks["obra_social"].presentar_demanda.assert_not_called()
    assert _pdfs_guardados(tmp_path) == []


def test_tc05b_archivo_faltante_o_vacio_400(app, client, datos, mocks):
    est = datos["rechazado"]
    sin_archivo = client.post(_url_demanda(est.id), headers=_auth(app, datos["u_pac"]),
                              data={}, content_type="multipart/form-data")
    vacio = _subir(client, app, datos["u_pac"], est.id, contenido=b"")

    for resp in (sin_archivo, vacio):
        assert resp.status_code == 400
        assert resp.get_json()["code"] == "PDF_DEMANDA_INVALIDO"
    mocks["obra_social"].presentar_demanda.assert_not_called()


def test_tc06_pdf_mayor_a_5mb(app, client, datos, mocks, tmp_path):
    grande = b"%PDF-1.4\n" + b"0" * (MAX_PDF + 1 - len(b"%PDF-1.4\n"))
    assert len(grande) == MAX_PDF + 1

    resp = _subir(client, app, datos["u_pac"], datos["rechazado"].id, contenido=grande)

    # Lo puede cortar MAX_CONTENT_LENGTH (413) o la validacion (400); nunca llega a la API.
    assert resp.status_code in (400, 413)
    if resp.status_code == 400:
        assert resp.get_json()["code"] == "PDF_DEMANDA_INVALIDO"
    mocks["obra_social"].presentar_demanda.assert_not_called()
    assert _pdfs_guardados(tmp_path) == []


@pytest.mark.parametrize("clave_usuario", ["u_med", "u_admin"])
def test_tc07_rol_incorrecto_403(app, client, datos, clave_usuario):
    resp = _subir(client, app, datos[clave_usuario], datos["rechazado"].id)

    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_ROLE"


def test_tc08_paciente_no_titular_403(app, client, session, datos, mocks):
    est = datos["rechazado"]
    resp = _subir(client, app, datos["u_otro"], est.id)

    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_NOT_OWNER"
    mocks["obra_social"].presentar_demanda.assert_not_called()
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.RECHAZADO


def test_estudio_inexistente_404(app, client, datos):
    resp = _subir(client, app, datos["u_pac"], 99999)

    assert resp.status_code == 404
    assert resp.get_json()["code"] == "ESTUDIO_NO_ENCONTRADO"


def test_tc10_api_caida_502_limpia_todo(app, client, session, datos, mocks, tmp_path):
    mocks["obra_social"].presentar_demanda.side_effect = ClienteConexionError("timeout")
    est = datos["rechazado"]

    resp = _subir(client, app, datos["u_pac"], est.id)

    assert resp.status_code == 502
    body = resp.get_json()
    assert body["code"] == "OBRAS_SOCIALES_API_UNAVAILABLE"
    assert body["retryable"] is True
    assert _pdfs_guardados(tmp_path) == []                 # ABORT_CLEANUP borro el PDF
    session.expire_all()
    assert _demandas_de(session, est.id) == []
    assert len(_autorizaciones_de(session, est.id)) == 1   # solo la rechazada original
    assert session.get(Estudio, est.id).estado == EstadoEstudio.RECHAZADO


def _error_409_demanda_en_curso() -> ClienteValidacionError:
    """Mismo cuerpo que devolvio la API real el 2026-12-04 al segundo POST /demanda."""
    return ClienteValidacionError(
        "Error en peticion a API Obras Sociales (409): Ya hay una demanda en curso para esta solicitud",
        codigo_http=409,
        respuesta={"error": {"codigo": "ESTADO_INVALIDO",
                             "mensaje": "Ya hay una demanda en curso para esta solicitud",
                             "detalle": {"estado_actual": "demanda_en_curso"}}},
    )


def test_tc11_conciliacion_409_demanda_ya_en_curso(app, client, session, datos, mocks):
    """D1: la demanda quedo en la API por un intento previo que fallo al guardar localmente."""
    mocks["api"]["estado"] = "demanda_en_curso"
    mocks["obra_social"].presentar_demanda.side_effect = _error_409_demanda_en_curso()
    est = datos["rechazado"]

    resp = _subir(client, app, datos["u_pac"], est.id)

    assert resp.status_code == 201
    mocks["obra_social"].consultar_solicitud.assert_called()     # se confirma con GET
    session.expire_all()
    assert len(_demandas_de(session, est.id)) == 1
    assert _autorizaciones_de(session, est.id)[-1].resultado == ResultadoAutorizacion.PENDIENTE
    assert session.get(Estudio, est.id).estado == EstadoEstudio.PENDIENTE_AUTORIZACION


def test_tc11b_409_con_estado_distinto_es_conflicto(app, client, session, datos, mocks, tmp_path):
    mocks["api"]["estado"] = "autorizada"
    mocks["obra_social"].presentar_demanda.side_effect = _error_409_demanda_en_curso()
    est = datos["rechazado"]

    resp = _subir(client, app, datos["u_pac"], est.id)

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "RESULTADO_DISTINTO_EN_OBRA_SOCIAL"
    assert _pdfs_guardados(tmp_path) == []
    session.expire_all()
    assert _demandas_de(session, est.id) == []
    assert session.get(Estudio, est.id).estado == EstadoEstudio.RECHAZADO


def test_tc12_falla_db_borra_pdf(app, client, session, datos, monkeypatch, tmp_path):
    def _explota() -> None:
        raise SQLAlchemyError("commit fallido")

    monkeypatch.setattr(EconomiaRepo, "guardar_cambios", staticmethod(_explota))
    est = datos["rechazado"]

    resp = _subir(client, app, datos["u_pac"], est.id)

    assert resp.status_code == 500
    assert _pdfs_guardados(tmp_path) == []                 # no quedan archivos huerfanos
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.RECHAZADO
    assert _demandas_de(session, est.id) == []


def test_tc13_doble_envio_segundo_409(app, client, session, datos, mocks):
    """SQLite no soporta FOR UPDATE: se prueba la consecuencia (el 2do ve el estado nuevo)."""
    est = datos["rechazado"]

    primero = _subir(client, app, datos["u_pac"], est.id)
    segundo = _subir(client, app, datos["u_pac"], est.id)

    assert primero.status_code == 201
    assert segundo.status_code == 409
    assert segundo.get_json()["code"] == "ESTADO_ESTUDIO_INVALIDO"
    assert mocks["obra_social"].presentar_demanda.call_count == 1
    session.expire_all()
    assert len(_demandas_de(session, est.id)) == 1


# =====================================================================================
# Parte 2: el Administrativo registra la resolucion (POST /estudios/{id}/autorizaciones)
# =====================================================================================

def test_tc02_reautorizacion_autorizada(app, client, session, datos, mocks):
    mocks["api"]["estado"] = "demanda_en_curso"
    est = datos["en_reautorizacion"]

    resp = client.post(_url_autorizacion(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["demanda_id"] == datos["demanda"].id
    assert data["estado_estudio"] == "Autorizado"
    assert data["pago"]["cobertura_obra_social_usd"] == "400.00"   # 80% de 500

    # La demanda se resuelve en la API con las mismas URLs y con porcentaje en el body.
    mocks["obra_social"].simular_autorizacion.assert_called_once()
    assert mocks["obra_social"].simular_autorizacion.call_args.args[0].endswith("/autorizar")
    assert _porcentaje_enviado(mocks["obra_social"].simular_autorizacion) == 80.0

    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.AUTORIZADO
    rechazada, reautorizacion = _autorizaciones_de(session, est.id)
    assert rechazada.resultado == ResultadoAutorizacion.RECHAZADA
    assert reautorizacion.resultado == ResultadoAutorizacion.AUTORIZADA
    assert reautorizacion.registrada_por_id == datos["u_admin"].id
    [pago] = _pagos_de(session, est.id)
    assert pago.tipo == TipoPago.OBRA_SOCIAL
    assert session.scalar(select(func.count()).select_from(Aviso).where(
        Aviso.usuario_id == datos["u_pac"].id, Aviso.canal == CanalAviso.APP)) == 1


def test_tc03_reautorizacion_rechazada_permite_nueva_demanda(app, client, session, datos, mocks):
    mocks["api"]["estado"] = "demanda_en_curso"
    est = datos["en_reautorizacion"]

    resp = client.post(_url_autorizacion(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "rechazada", "motivo_rechazo": "Sigue sin cobertura"})

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["pago"] is None
    assert data["estado_estudio"] == "Rechazado"
    mocks["obra_social"].simular_rechazo.assert_called_once()
    assert "Sigue sin cobertura" in mocks["obra_social"].simular_rechazo.call_args.args
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.RECHAZADO
    assert _pagos_de(session, est.id) == []

    # Ciclo completo: el paciente puede presentar otra demanda.
    otra = _subir(client, app, datos["u_pac"], est.id)
    assert otra.status_code == 201


def test_tc09_paciente_no_puede_resolver_403(app, client, datos):
    resp = client.post(_url_autorizacion(datos["en_reautorizacion"].id),
                       headers=_auth(app, datos["u_pac"]), json={"resultado": "autorizada"})

    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_ROLE"


def test_tc14_resultado_distinto_en_api_409(app, client, session, datos, mocks):
    mocks["api"]["estado"] = "rechazada"           # la API ya rechazo la demanda
    est = datos["en_reautorizacion"]

    resp = client.post(_url_autorizacion(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "RESULTADO_DISTINTO_EN_OBRA_SOCIAL"
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.PENDIENTE_AUTORIZACION
    assert _pagos_de(session, est.id) == []


def test_tc15_demanda_id_no_coincide_422(app, client, datos, mocks):
    mocks["api"]["estado"] = "demanda_en_curso"

    resp = client.post(_url_autorizacion(datos["en_reautorizacion"].id),
                       headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada", "demanda_id": 99999})

    assert resp.status_code == 422
    assert resp.get_json()["code"] == "DATOS_AUTORIZACION_INVALIDOS"
    mocks["obra_social"].simular_autorizacion.assert_not_called()


def test_tc17_reautorizacion_ignora_cupon(app, client, session, datos, mocks):
    """v2.1: el cupon lo aplica el Paciente al pagar el saldo (Esc. 06), no el Administrativo."""
    mocks["api"]["estado"] = "demanda_en_curso"

    resp = client.post(_url_autorizacion(datos["en_reautorizacion"].id),
                       headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada", "codigo_cupon": "CUPON20"})

    assert resp.status_code == 200
    pago = resp.get_json()["data"]["pago"]
    assert pago["cobertura_obra_social_usd"] == "400.00"
    assert pago["descuento_cupon_usd"] == "0.00"
    assert pago["saldo_pendiente_usd"] == "100.00"
    session.expire_all()
    assert session.get(Cupon, datos["cupon"].id).usado is False
    mocks["cupones"].canjear_cupon.assert_not_called()


def test_tc18_porcentaje_fijado_ante_demanda(app, client, datos, mocks):
    mocks["api"]["estado"] = "demanda_en_curso"

    resp = client.post(_url_autorizacion(datos["en_reautorizacion"].id),
                       headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada", "porcentaje_cobertura": "70.00"})

    assert resp.status_code == 200
    assert _porcentaje_enviado(mocks["obra_social"].simular_autorizacion) == 70.0
    assert resp.get_json()["data"]["pago"]["cobertura_obra_social_usd"] == "350.00"   # 70% de 500


@pytest.mark.parametrize("porcentaje", ["150", "-1", "abc"])
def test_porcentaje_fuera_de_rango_422(app, client, datos, mocks, porcentaje):
    mocks["api"]["estado"] = "demanda_en_curso"

    resp = client.post(_url_autorizacion(datos["en_reautorizacion"].id),
                       headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada", "porcentaje_cobertura": porcentaje})

    assert resp.status_code == 422
    assert resp.get_json()["code"] == "DATOS_AUTORIZACION_INVALIDOS"


# =====================================================================================
# Handoff 3: descarga del PDF de la demanda
# =====================================================================================

def _url_pdf(estudio_id: int, demanda_id: int) -> str:
    return f"/api/v1/estudios/{estudio_id}/demandas/{demanda_id}/pdf"


def test_tc16_descarga_pdf_permisos(app, client, datos):
    est = datos["rechazado"]
    subida = _subir(client, app, datos["u_pac"], est.id)
    assert subida.status_code == 201
    url = _url_pdf(est.id, subida.get_json()["data"]["demanda_id"])

    admin = client.get(url, headers=_auth(app, datos["u_admin"]))
    assert admin.status_code == 200
    assert admin.mimetype == "application/pdf"
    assert "attachment" in admin.headers["Content-Disposition"]
    assert admin.headers.get("X-Content-Type-Options") == "nosniff"
    assert admin.data == PDF_VALIDO

    assert client.get(url, headers=_auth(app, datos["u_pac"])).status_code == 200

    ajeno = client.get(url, headers=_auth(app, datos["u_otro"]))
    assert ajeno.status_code == 403
    assert ajeno.get_json()["code"] == "FORBIDDEN_NOT_OWNER"

    medico = client.get(url, headers=_auth(app, datos["u_med"]))
    assert medico.status_code == 403
    assert medico.get_json()["code"] == "FORBIDDEN_ROLE"


def test_descarga_demanda_de_otro_estudio_404(app, client, datos):
    """Anti-IDOR: un demanda_id valido pero de otro estudio no se puede descargar."""
    resp = client.get(_url_pdf(datos["rechazado"].id, datos["demanda"].id),
                      headers=_auth(app, datos["u_admin"]))

    assert resp.status_code == 404
    assert resp.get_json()["code"] == "DEMANDA_NO_ENCONTRADA"


# =====================================================================================
# Handoff 5: la bandeja del 04 distingue reautorizaciones
# =====================================================================================

def test_bandeja_expone_demanda_id(app, client, datos):
    resp = client.get("/api/v1/autorizaciones/pendientes", headers=_auth(app, datos["u_admin"]))

    assert resp.status_code == 200
    item = next(d for d in resp.get_json()["data"] if d["estudio_id"] == datos["en_reautorizacion"].id)
    assert item["demanda_id"] == datos["demanda"].id