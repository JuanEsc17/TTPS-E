"""Tests del Escenario 4: Autorizar un estudio por obra social.

Spec: docs/specs/escenario-04-autorizar-un-estudio-por-obra-social.md (v1.2)
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select
from src.clients import EmailClient
from src.clients.cupones_client import CuponesClient
from src.clients.obra_social_client import ObraSocialClient
from src.core.models import Medico, Paciente, Patologia, Usuario
from src.core.models.auditoria import RegistroModificacion
from src.core.models.economia import Autorizacion, Cupon, ObraSocial, Pago, Presupuesto
from src.core.models.enums import (
    CanalAviso,
    EstadoEstudio,
    EstadoPago,
    MedioPago,
    ResultadoAutorizacion,
    Rol,
    TipoPago,
)
from src.core.models.estudios import Estudio
from src.core.models.usuarios import Aviso
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token
from src.core.services.turno_service import TurnoService


def _auth(app, usuario: Usuario) -> dict[str, str]:
    token = emitir_token(str(app.config["SECRET_KEY"]), usuario_id=usuario.id,
                         rol=usuario.rol.value, scope=SCOPE_ACCESO_COMPLETO, ttl_segundos=3600)
    return {"Authorization": f"Bearer {token}"}


def _url(estudio_id: int) -> str:
    return f"/api/v1/estudios/{estudio_id}/autorizaciones"


def _pagos_de(session, estudio_id: int) -> list[Pago]:
    stmt = select(Pago).join(Presupuesto).where(Presupuesto.estudio_id == estudio_id)
    return list(session.scalars(stmt).all())


@pytest.fixture(autouse=True)
def mocks(app, monkeypatch):
    monkeypatch.setattr("src.core.services.autorizacion_service.time.sleep", lambda _s: None)
    email = MagicMock(spec=EmailClient)
    cupones = MagicMock(spec=CuponesClient)
    cupones.listar_cupones.return_value = {"items": [{"codigo_cupon": "CUPON20"}], "total": 1}
    cupones.canjear_cupon.return_value = True

    # API de obras sociales simulada: guarda el estado de la solicitud entre llamadas.
    solicitud = {"estado": "pendiente", "porcentaje": 80}
    obra_social = MagicMock(spec=ObraSocialClient)
    obra_social.listar_obras_sociales.return_value = {"datos": [
        {"id": "uuid-osde", "rnos_codigo": "115404", "nombre": "OSDE", "sigla": "OSDE", "porcentaje_cobertura": 80},
    ], "total": 1}
    obra_social.crear_solicitud.return_value = {"id": "sol-nueva"}
    obra_social.consultar_solicitud.side_effect = lambda _id: {
        "id": _id,
        "estado": solicitud["estado"],
        "porcentaje_cobertura": solicitud["porcentaje"] if solicitud["estado"] == "autorizada" else None,
        "urls_simulacion": {"autorizar": "https://api/simulacion/tok/autorizar",
                            "rechazar": "https://api/simulacion/tok/rechazar"},
    }
    obra_social.simular_autorizacion.side_effect = lambda *_a, **_k: solicitud.update(estado="autorizada") or {}
    obra_social.simular_rechazo.side_effect = lambda *_a, **_k: solicitud.update(estado="rechazada") or {}
    app.config.update(EMAIL_CLIENT=email, CUPONES_CLIENT=cupones, OBRA_SOCIAL_CLIENT=obra_social)
    return {"email": email, "cupones": cupones, "obra_social": obra_social, "solicitud": solicitud}


@pytest.fixture
def datos(session):
    os_ = ObraSocial(nombre="OSDE", rnos="115404", porcentaje_cobertura=Decimal("80.00"))
    patologia = Patologia(nombre="Pompe", descripcion="Glucogenosis II")
    u_admin = Usuario(email="adm4@lab.com", password_hash="h", rol=Rol.ADMINISTRATIVO,
                      nombre="Sofia", apellido="Ruiz", telefono="1")
    u_med = Usuario(email="med4@lab.com", password_hash="h", rol=Rol.MEDICO,
                    nombre="Laura", apellido="Mendez", telefono="2")
    u_pac = Usuario(email="pac4@gmail.com", password_hash="h", rol=Rol.PACIENTE,
                    nombre="Martin", apellido="Gomez", telefono="3")
    session.add_all([os_, patologia, u_admin, u_med, u_pac])
    session.flush()
    medico = Medico(usuario_id=u_med.id, matricula="MP-40404")
    session.add(medico)
    session.flush()
    paciente = Paciente(usuario_id=u_pac.id, medico_id=medico.id, dni="30444555",
                        fecha_nacimiento=date(1990, 1, 1), diagnostico_presuntivo_id=patologia.id,
                        historia_clinica="HC-4", tipo_sospecha="clinica")
    session.add(paciente)
    session.flush()

    def _estudio(estado, obra_social_id=None, con_autorizacion=False) -> Estudio:
        est = Estudio(paciente_id=paciente.id, medico_id=medico.id,
                      patologia_sospechada_id=patologia.id, estado=estado,
                      obra_social_id=obra_social_id)
        session.add(est)
        session.flush()
        session.add(Presupuesto(estudio_id=est.id, emitido_por_id=u_admin.id,
                                cantidad_genes=4, monto_total_usd=Decimal("500.00")))
        if con_autorizacion:
            session.add(Autorizacion(estudio_id=est.id, resultado=ResultadoAutorizacion.PENDIENTE,
                                     solicitud_externa_id="sol-1"))
        session.flush()
        return est

    pendiente = _estudio(EstadoEstudio.PENDIENTE_AUTORIZACION, os_.id, con_autorizacion=True)
    ya_autorizado = _estudio(EstadoEstudio.AUTORIZADO, os_.id)
    particular = _estudio(EstadoEstudio.CREADO)
    cupon = Cupon(codigo="CUPON20", descuento_porcentaje=Decimal("20.00"),
                  gerente_id=medico.id, paciente_id=paciente.id)
    session.add(cupon)
    session.commit()
    return {"u_admin": u_admin, "u_med": u_med, "u_pac": u_pac, "os": os_, "cupon": cupon,
            "pendiente": pendiente, "ya_autorizado": ya_autorizado, "particular": particular}


def test_tc01_obra_social_autoriza(app, client, session, datos, mocks):
    """Cobertura parcial (80% de 500): deja saldo pendiente de USD 100 para pagar en Esc. 06."""
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})

    assert resp.status_code == 200
    body = resp.get_json()["data"]
    assert body["estado_estudio"] == "Autorizado"
    assert body["pago"]["cobertura_obra_social_usd"] == "400.00"
    assert body["pago"]["monto_usd"] == "100.00"
    assert body["pago"]["saldo_pendiente_usd"] == "100.00"
    assert body["pago"]["estado"] == "pendiente"

    session.expire_all()
    est_db = session.get(Estudio, est.id)
    assert est_db.estado == EstadoEstudio.AUTORIZADO
    aut = session.scalars(select(Autorizacion).where(Autorizacion.estudio_id == est.id)).one()
    assert aut.resultado == ResultadoAutorizacion.AUTORIZADA
    assert aut.registrada_por_id == datos["u_admin"].id
    assert aut.solicitud_externa_id == "sol-1"
    mocks["obra_social"].simular_autorizacion.assert_called_once()
    [pago] = _pagos_de(session, est.id)
    assert (pago.tipo, pago.medio_pago, pago.estado) == (
        TipoPago.OBRA_SOCIAL, MedioPago.OBRA_SOCIAL, EstadoPago.PENDIENTE)
    assert TurnoService.estudio_admite_nuevo_turno(est_db) is False
    aviso = session.scalars(select(Aviso).where(
        Aviso.usuario_id == datos["u_pac"].id, Aviso.canal == CanalAviso.APP)).one()
    assert "saldo pendiente de pago" in aviso.mensaje
    assert session.scalar(select(func.count()).select_from(RegistroModificacion).where(
        RegistroModificacion.entidad_id == est.id)) >= 1


def test_tc01b_obra_social_autoriza_cobertura_100_habilita_turno(app, client, session, datos, mocks):
    """Cobertura 100%: el pago queda PAGADO y habilita inmediatamente sacar turno."""
    mocks["solicitud"]["porcentaje"] = 100
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})

    assert resp.status_code == 200
    pago_data = resp.get_json()["data"]["pago"]
    assert pago_data["cobertura_obra_social_usd"] == "500.00"
    assert pago_data["saldo_pendiente_usd"] == "0.00"
    assert pago_data["estado"] == "pagado"

    session.expire_all()
    est_db = session.get(Estudio, est.id)
    [pago] = _pagos_de(session, est.id)
    assert pago.estado == EstadoPago.PAGADO
    assert TurnoService.estudio_admite_nuevo_turno(est_db) is True
    aviso = session.scalars(select(Aviso).where(
        Aviso.usuario_id == datos["u_pac"].id, Aviso.canal == CanalAviso.APP)).one()
    assert "solicitar su turno" in aviso.mensaje


def test_tc02_obra_social_rechaza(app, client, session, datos):
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "rechazada", "motivo_rechazo": "No cubre la prestación"})

    assert resp.status_code == 200
    assert resp.get_json()["data"]["pago"] is None
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.RECHAZADO
    assert _pagos_de(session, est.id) == []
    aviso = session.scalars(select(Aviso).where(Aviso.canal == CanalAviso.APP)).one()
    assert "rechazado" in aviso.mensaje


def test_tc03_cupon_acumulable(app, client, session, datos, mocks):
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada", "codigo_cupon": "CUPON20"})

    assert resp.status_code == 200
    pago = resp.get_json()["data"]["pago"]
    # cobertura 400; cupon 20% = 100 -> min(500-400, 100) = 100
    assert pago["cobertura_obra_social_usd"] == "400.00"
    assert pago["descuento_cupon_usd"] == "100.00"
    assert pago["monto_usd"] == "400.00"
    session.expire_all()
    assert session.get(Cupon, datos["cupon"].id).usado is True
    mocks["cupones"].canjear_cupon.assert_called_once()


def test_tc04_paciente_selecciona_obra_social(app, client, session, datos):
    est = datos["particular"]
    resp = client.post(f"/api/v1/estudios/{est.id}/obra-social",
                       headers=_auth(app, datos["u_pac"]), json={"obra_social_rnos": "115404"})

    assert resp.status_code == 200
    assert resp.get_json()["data"]["resultado_autorizacion"] == "pendiente"
    session.expire_all()
    est_db = session.get(Estudio, est.id)
    assert est_db.estado == EstadoEstudio.PENDIENTE_AUTORIZACION
    assert est_db.obra_social_id == datos["os"].id
    aut = session.scalars(select(Autorizacion).where(Autorizacion.estudio_id == est.id)).one()
    assert aut.resultado == ResultadoAutorizacion.PENDIENTE
    assert aut.solicitud_externa_id == "sol-nueva"


@pytest.mark.parametrize("rol_usuario", ["u_admin", "u_med"])
def test_seleccionar_obra_social_rol_no_paciente_403(app, client, session, datos, rol_usuario):
    est = datos["particular"]
    resp = client.post(f"/api/v1/estudios/{est.id}/obra-social",
                       headers=_auth(app, datos[rol_usuario]), json={"obra_social_rnos": "115404"})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_ROLE"
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.CREADO


def test_tc05_estado_invalido_no_duplica_pago(app, client, session, datos):
    est = datos["ya_autorizado"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})

    assert resp.status_code == 409
    assert resp.get_json()["code"] == "ESTADO_ESTUDIO_INVALIDO"
    assert _pagos_de(session, est.id) == []


@pytest.mark.parametrize("rol_usuario", ["u_pac", "u_med"])
def test_tc06_rol_no_administrativo(app, client, datos, rol_usuario):
    resp = client.post(_url(datos["pendiente"].id), headers=_auth(app, datos[rol_usuario]),
                       json={"resultado": "autorizada"})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "FORBIDDEN_ROLE"


def test_resultado_invalido_422(app, client, datos):
    resp = client.post(_url(datos["pendiente"].id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "pendiente"})
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "DATOS_AUTORIZACION_INVALIDOS"


def test_api_cupones_caida_hace_rollback(app, client, session, datos, mocks):
    mocks["cupones"].canjear_cupon.side_effect = OSError("timeout")
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada", "codigo_cupon": "CUPON20"})

    assert resp.status_code == 502
    assert resp.get_json()["code"] == "CUPONES_API_UNAVAILABLE"
    assert mocks["cupones"].canjear_cupon.call_count == 3      # 1 intento + 2 reintentos
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.PENDIENTE_AUTORIZACION
    assert _pagos_de(session, est.id) == []
    assert session.get(Cupon, datos["cupon"].id).usado is False


def test_mail_caido_no_revierte_autorizacion(app, client, session, datos, mocks):
    mocks["email"].enviar_aviso.side_effect = OSError("smtp caido")
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})

    assert resp.status_code == 200
    session.expire_all()
    aviso_mail = session.scalars(select(Aviso).where(Aviso.canal == CanalAviso.MAIL)).one()
    assert aviso_mail.enviado is False


def test_bandeja_filtra_por_dni(app, client, datos):
    headers = _auth(app, datos["u_admin"])
    resp = client.get("/api/v1/autorizaciones/pendientes?dni=30444", headers=headers)
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert [d["estudio_id"] for d in data] == [datos["pendiente"].id]
    assert data[0]["cobertura_estimada_usd"] == "400.00"

    resp = client.get("/api/v1/autorizaciones/pendientes?dni=99999", headers=headers)
    assert resp.get_json()["data"] == []

def test_tc07_buscar_obras_sociales(app, client, datos):
    resp = client.get("/api/v1/obras-sociales/buscar?texto=osde", headers=_auth(app, datos["u_pac"]))
    assert resp.status_code == 200
    assert resp.get_json()["data"] == [
        {"rnos": "115404", "nombre": "OSDE", "sigla": "OSDE", "porcentaje_cobertura": "80.00"}]


def test_tc08_buscar_texto_corto_422(app, client, datos):
    resp = client.get("/api/v1/obras-sociales/buscar?texto=o", headers=_auth(app, datos["u_pac"]))
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "TEXTO_BUSQUEDA_INVALIDO"


def test_tc09_buscar_api_caida_502(app, client, datos, mocks):
    mocks["obra_social"].listar_obras_sociales.side_effect = OSError("timeout")
    resp = client.get("/api/v1/obras-sociales/buscar?texto=osde", headers=_auth(app, datos["u_pac"]))
    assert resp.status_code == 502
    assert resp.get_json()["code"] == "OBRAS_SOCIALES_API_UNAVAILABLE"


def test_tc10_rnos_inexistente_no_cambia_estado(app, client, session, datos):
    est = datos["particular"]
    resp = client.post(f"/api/v1/estudios/{est.id}/obra-social",
                       headers=_auth(app, datos["u_pac"]), json={"obra_social_rnos": "NO-EXISTE"})
    assert resp.status_code == 404
    assert resp.get_json()["code"] == "OBRA_SOCIAL_NO_ENCONTRADA"
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.CREADO


def test_tc11_rechazo_sin_motivo_422(app, client, datos):
    resp = client.post(_url(datos["pendiente"].id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "rechazada"})
    assert resp.status_code == 422


def test_tc12_api_con_resultado_contrario_409(app, client, session, datos, mocks):
    mocks["solicitud"]["estado"] = "rechazada"
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]), json={"resultado": "autorizada"})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "RESULTADO_DISTINTO_EN_OBRA_SOCIAL"
    mocks["obra_social"].simular_autorizacion.assert_not_called()
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.PENDIENTE_AUTORIZACION


def test_tc12b_ya_autorizada_en_api_no_vuelve_a_simular(app, client, datos, mocks):
    mocks["solicitud"]["estado"] = "autorizada"
    resp = client.post(_url(datos["pendiente"].id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})
    assert resp.status_code == 200
    mocks["obra_social"].simular_autorizacion.assert_not_called()


def test_tc13_api_caida_al_resolver_no_registra(app, client, session, datos, mocks):
    mocks["obra_social"].consultar_solicitud.side_effect = OSError("timeout")
    est = datos["pendiente"]
    resp = client.post(_url(est.id), headers=_auth(app, datos["u_admin"]), json={"resultado": "autorizada"})
    assert resp.status_code == 502
    session.expire_all()
    assert session.get(Estudio, est.id).estado == EstadoEstudio.PENDIENTE_AUTORIZACION
    assert _pagos_de(session, est.id) == []


def test_porcentaje_aprobado_por_api_se_usa_en_el_pago(app, client, datos, mocks):
    mocks["solicitud"]["porcentaje"] = 60
    resp = client.post(_url(datos["pendiente"].id), headers=_auth(app, datos["u_admin"]),
                       json={"resultado": "autorizada"})
    assert resp.get_json()["data"]["pago"]["cobertura_obra_social_usd"] == "300.00"   # 60% de 500