"""Tests integrales para Escenario 32: Seguir una muestra en el mapa."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from src.clients import OptimizacionClient
from src.clients.exceptions import ClienteServicioError
from src.core.models import (
    CentroExtraccion,
    EstadoEstudio,
    Estudio,
    Medico,
    MotivoDescarte,
    Muestra,
    Paciente,
    Patologia,
    PosicionTransporte,
    Rol,
    Transportista,
    Turno,
    Usuario,
)
from src.core.models.reglas import LAB_CENTRAL_COORDS
from src.core.services import logistica_service as logistica_service_mod
from src.core.services import mapa_seguimiento_service as mapa_service_mod
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token


def _auth_header_para(app, usuario: Usuario) -> dict[str, str]:
    """Genera cabecera Authorization con un Bearer token valido para el usuario."""
    token = emitir_token(
        str(app.config["SECRET_KEY"]),
        usuario_id=usuario.id,
        rol=usuario.rol.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    return {"Authorization": f"Bearer {token}"}


def _fijar_reloj(monkeypatch, momento_fijo: datetime) -> None:
    """Fija date.today() y datetime.now() en logistica y mapa para timestamps deterministicos."""

    class _FakeDate(date):
        @classmethod
        def today(cls) -> date:
            return momento_fijo.date()

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None) -> datetime:  # type: ignore[override]
            return momento_fijo if tz is None else momento_fijo.replace(tzinfo=tz)

    monkeypatch.setattr(logistica_service_mod, "date", _FakeDate)
    monkeypatch.setattr(logistica_service_mod, "datetime", _FakeDateTime)
    monkeypatch.setattr(mapa_service_mod, "datetime", _FakeDateTime)


def _deshabilitar_osrm(app) -> None:
    mock_opt = MagicMock(spec=OptimizacionClient)
    mock_opt.optimizar_recorrido.side_effect = ClienteServicioError("offline", codigo_http=503)
    app.config["OPTIMIZACION_CLIENT"] = mock_opt


@pytest.fixture
def datos_mapa(app, session, tmp_path):
    """Prepara centros, transportistas, medico, pacientes y estudios para Escenario 32."""
    app.config["STORAGE_DIR"] = str(tmp_path)
    _deshabilitar_osrm(app)

    patologia = Patologia(nombre="Pompe", descripcion="Enfermedad de Pompe")
    centro_sur = CentroExtraccion(
        nombre="Centro Sur",
        direccion="Calle 7 Nro 850",
        provincia="Buenos Aires",
        latitud=-34.9152,
        longitud=-57.9479,
    )
    centro_norte = CentroExtraccion(
        nombre="Centro Norte",
        direccion="Av. Cabildo 2000",
        provincia="Buenos Aires",
        latitud=-34.5500,
        longitud=-58.4600,
    )

    u_transp_ba = Usuario(
        email="transp.ba.m32@lab.com",
        password_hash="hash",
        rol=Rol.TRANSPORTISTA,
        nombre="Lucas",
        apellido="Vega",
        telefono="11223344",
    )
    u_transp_cba = Usuario(
        email="transp.cba.m32@lab.com",
        password_hash="hash",
        rol=Rol.TRANSPORTISTA,
        nombre="Mario",
        apellido="Diaz",
        telefono="351112233",
    )
    u_med = Usuario(
        email="med.m32@lab.com",
        password_hash="hash",
        rol=Rol.MEDICO,
        nombre="Ana",
        apellido="Lopez",
        telefono="11556677",
    )
    u_pac1 = Usuario(
        email="pac1.m32@gmail.com",
        password_hash="hash",
        rol=Rol.PACIENTE,
        nombre="Juan",
        apellido="Perez",
        telefono="11998801",
    )
    u_pac2 = Usuario(
        email="pac2.m32@gmail.com",
        password_hash="hash",
        rol=Rol.PACIENTE,
        nombre="Maria",
        apellido="Gomez",
        telefono="11998802",
    )
    u_pac3 = Usuario(
        email="pac3.m32@gmail.com",
        password_hash="hash",
        rol=Rol.PACIENTE,
        nombre="Pedro",
        apellido="Suarez",
        telefono="11998803",
    )
    session.add_all(
        [
            patologia,
            centro_sur,
            centro_norte,
            u_transp_ba,
            u_transp_cba,
            u_med,
            u_pac1,
            u_pac2,
            u_pac3,
        ]
    )
    session.flush()

    transp_ba = Transportista(usuario_id=u_transp_ba.id, provincia="Buenos Aires")
    transp_cba = Transportista(usuario_id=u_transp_cba.id, provincia="Cordoba")
    medico = Medico(usuario_id=u_med.id, matricula="MP-3201")
    session.add_all([transp_ba, transp_cba, medico])
    session.flush()

    pac1 = Paciente(
        usuario_id=u_pac1.id,
        medico_id=medico.id,
        dni="32000001",
        fecha_nacimiento=date(1990, 1, 10),
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica="HC-3201",
        tipo_sospecha="Clinica",
    )
    pac2 = Paciente(
        usuario_id=u_pac2.id,
        medico_id=medico.id,
        dni="32000002",
        fecha_nacimiento=date(1992, 5, 14),
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica="HC-3202",
        tipo_sospecha="Clinica",
    )
    pac3 = Paciente(
        usuario_id=u_pac3.id,
        medico_id=medico.id,
        dni="32000003",
        fecha_nacimiento=date(1995, 8, 20),
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica="HC-3203",
        tipo_sospecha="Clinica",
    )
    session.add_all([pac1, pac2, pac3])
    session.flush()

    est_sur = Estudio(
        paciente_id=pac1.id,
        medico_id=medico.id,
        patologia_sospechada_id=patologia.id,
        estado=EstadoEstudio.LISTA_PARA_RETIRAR,
    )
    est_norte = Estudio(
        paciente_id=pac2.id,
        medico_id=medico.id,
        patologia_sospechada_id=patologia.id,
        estado=EstadoEstudio.LISTA_PARA_RETIRAR,
    )
    est_sin_recoger = Estudio(
        paciente_id=pac3.id,
        medico_id=medico.id,
        patologia_sospechada_id=patologia.id,
        estado=EstadoEstudio.TURNO_SACADO,
    )
    session.add_all([est_sur, est_norte, est_sin_recoger])
    session.flush()

    t_toma = datetime(2026, 11, 17, 9, 0, 0)
    turno_sur = Turno(
        centro_id=centro_sur.id,
        paciente_id=pac1.id,
        estudio_id=est_sur.id,
        inicio=t_toma,
        activo=False,
        asistio=True,
    )
    turno_norte = Turno(
        centro_id=centro_norte.id,
        paciente_id=pac2.id,
        estudio_id=est_norte.id,
        inicio=t_toma,
        activo=False,
        asistio=True,
    )
    turno_pendiente = Turno(
        centro_id=centro_sur.id,
        paciente_id=pac3.id,
        estudio_id=est_sin_recoger.id,
        inicio=t_toma + timedelta(minutes=30),
        activo=True,
        asistio=None,
    )
    session.add_all([turno_sur, turno_norte, turno_pendiente])
    session.flush()

    muestra_sur = Muestra(estudio_id=est_sur.id, turno_id=turno_sur.id, tomada_en=t_toma)
    muestra_norte = Muestra(estudio_id=est_norte.id, turno_id=turno_norte.id, tomada_en=t_toma)
    session.add_all([muestra_sur, muestra_norte])
    session.commit()

    return {
        "patologia": patologia,
        "centro_sur": centro_sur,
        "centro_norte": centro_norte,
        "usuario_transp_ba": u_transp_ba,
        "usuario_transp_cba": u_transp_cba,
        "usuario_medico": u_med,
        "usuario_pac1": u_pac1,
        "usuario_pac2": u_pac2,
        "usuario_pac3": u_pac3,
        "pac3": pac3,
        "medico": medico,
        "est_sur": est_sur,
        "est_norte": est_norte,
        "est_sin_recoger": est_sin_recoger,
        "muestra_sur": muestra_sur,
        "muestra_norte": muestra_norte,
    }


def _parada_por_centro(orden_data: dict, centro_id: int) -> dict:
    return next(p for p in orden_data["paradas"] if p["centro_id"] == centro_id)


def test_tc01_recogida_con_gps_opcional_y_rechazo_coordenadas_invalidas(
    app, client, session, monkeypatch, datos_mapa
):
    """TC-01: Recoger acepta GPS opcional consistente con retirada_en y rechaza coords invalidas."""
    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 9, 45, 0))
    headers = _auth_header_para(app, datos_mapa["usuario_transp_ba"])

    orden_data = client.get("/api/logistica/ordenes-del-dia/hoy", headers=headers).get_json()[
        "data"
    ]
    orden_id = orden_data["orden_id"]
    parada_sur = _parada_por_centro(orden_data, datos_mapa["centro_sur"].id)

    # Coordenadas fuera de rango en /recoger -> 422 sin mutar estado
    resp_invalida = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_sur['parada_id']}/recoger",
        json={"latitud": 95.0, "longitud": -57.95},
        headers=headers,
    )
    assert resp_invalida.status_code == 422
    assert "COORDENADAS_INVALIDAS" in resp_invalida.get_json()["error"]
    session.refresh(datos_mapa["est_sur"])
    assert datos_mapa["est_sur"].estado == EstadoEstudio.LISTA_PARA_RETIRAR

    # Recogida con coordenadas GPS explicitas
    t_recogida = datetime(2026, 11, 17, 10, 15, 0)
    _fijar_reloj(monkeypatch, t_recogida)
    resp_ok = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_sur['parada_id']}/recoger",
        json={"latitud": -34.916, "longitud": -57.949},
        headers=headers,
    )
    assert resp_ok.status_code == 200
    data_ok = resp_ok.get_json()["data"]
    assert data_ok["retirada_en"] == t_recogida.isoformat()
    assert data_ok["estudios_en_camino_ids"] == [datos_mapa["est_sur"].id]

    session.refresh(datos_mapa["est_sur"])
    assert datos_mapa["est_sur"].estado == EstadoEstudio.EN_CAMINO_LAB_CENTRAL

    pos = session.query(PosicionTransporte).filter_by(orden_id=orden_id).one()
    assert pos.latitud == pytest.approx(-34.916)
    assert pos.longitud == pytest.approx(-57.949)
    assert pos.registrada_en == t_recogida


def test_tc02_telemetria_y_consulta_mapa_filtra_desde_recogida_por_parada(
    app, client, session, monkeypatch, datos_mapa
):
    """TC-02: Registra posiciones en transito y el paciente ve solo el tramo posterior a su retiro."""
    h_transp = _auth_header_para(app, datos_mapa["usuario_transp_ba"])
    h_pac1 = _auth_header_para(app, datos_mapa["usuario_pac1"])
    h_pac2 = _auth_header_para(app, datos_mapa["usuario_pac2"])

    # t0: posicion inicial de la manana antes de retirar muestras (debe excluirse del mapa)
    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 8, 30, 0))
    orden_data = client.get(
        "/api/logistica/ordenes-del-dia/hoy?lat=-34.92&lon=-57.94",
        headers=h_transp,
    ).get_json()["data"]
    orden_id = orden_data["orden_id"]
    parada_sur = _parada_por_centro(orden_data, datos_mapa["centro_sur"].id)
    parada_norte = _parada_por_centro(orden_data, datos_mapa["centro_norte"].id)

    # t1: recogida en Centro Sur (sin GPS en body -> usa coords del centro)
    t1 = datetime(2026, 11, 17, 10, 0, 0)
    _fijar_reloj(monkeypatch, t1)
    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_sur['parada_id']}/recoger",
            headers=h_transp,
        ).status_code
        == 200
    )

    # t2: posicion intermedia antes de pasar por Centro Norte
    t2 = datetime(2026, 11, 17, 10, 20, 0)
    _fijar_reloj(monkeypatch, t2)
    resp_p1 = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
        json={"latitud": -34.75, "longitud": -58.20},
        headers=h_transp,
    )
    assert resp_p1.status_code == 201
    p1_data = resp_p1.get_json()["data"]
    assert p1_data["orden_id"] == orden_id
    assert p1_data["registrada_en"] == t2.isoformat()

    # t3: recogida en Centro Norte
    t3 = datetime(2026, 11, 17, 10, 45, 0)
    _fijar_reloj(monkeypatch, t3)
    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_norte['parada_id']}/recoger",
            headers=h_transp,
        ).status_code
        == 200
    )

    # t4: nueva posicion ya con ambas muestras a bordo
    t4 = datetime(2026, 11, 17, 11, 10, 0)
    _fijar_reloj(monkeypatch, t4)
    resp_p2 = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
        json={"latitud": -34.81, "longitud": -58.05},
        headers=h_transp,
    )
    assert resp_p2.status_code == 201

    # Consulta del Paciente 1 (retirado en t1 -> ve t1, t2, t3, t4, nunca t0)
    resp_m1 = client.get(
        f"/api/estudios/{datos_mapa['est_sur'].id}/mapa-seguimiento",
        headers=h_pac1,
    )
    assert resp_m1.status_code == 200
    assert resp_m1.headers.get("Cache-Control") == "private, no-store"
    assert resp_m1.headers.get("X-Content-Type-Options") == "nosniff"
    m1 = resp_m1.get_json()["data"]
    assert m1["estudio_id"] == datos_mapa["est_sur"].id
    assert m1["estado_estudio"] == "En camino al laboratorio central"
    assert m1["en_transito"] is True
    assert m1["muestra_id"] == datos_mapa["muestra_sur"].id
    assert m1["centro_extraccion"]["id"] == datos_mapa["centro_sur"].id
    assert m1["laboratorio_central"]["latitud"] == pytest.approx(LAB_CENTRAL_COORDS["lat"])
    assert m1["laboratorio_central"]["longitud"] == pytest.approx(LAB_CENTRAL_COORDS["lon"])
    assert m1["tomada_en"] is not None
    assert m1["retirada_en"] == t1.isoformat()
    assert m1["llegada_lab_central"] is None
    assert m1["transportista"]["nombre"] == "Lucas Vega"
    assert m1["transportista"]["provincia"] == "Buenos Aires"
    assert m1["transportista"]["telefono"] == "11223344"
    assert m1["posicion_actual"]["latitud"] == pytest.approx(-34.81)
    assert m1["posicion_actual"]["registrada_en"] == t4.isoformat()
    assert m1["posicion_actual"]["etiqueta"] == "Ubicación en tránsito (GPS)"
    assert [p["registrada_en"] for p in m1["historial_posiciones"]] == [
        t1.isoformat(),
        t2.isoformat(),
        t3.isoformat(),
        t4.isoformat(),
    ]
    assert [p["etiqueta"] for p in m1["historial_posiciones"]] == [
        "Retiro en Centro Sur",
        "Ubicación en tránsito (GPS)",
        "Recogida en ruta · Centro Norte",
        "Ubicación en tránsito (GPS)",
    ]

    # Consulta del Paciente 2 (retirado en t3 -> ve solo t3 y t4, excluye t0/t1/t2)
    resp_m2 = client.get(
        f"/api/estudios/{datos_mapa['est_norte'].id}/mapa-seguimiento",
        headers=h_pac2,
    )
    assert resp_m2.status_code == 200
    m2 = resp_m2.get_json()["data"]
    assert m2["centro_extraccion"]["id"] == datos_mapa["centro_norte"].id
    assert m2["retirada_en"] == t3.isoformat()
    assert m2["transportista"]["nombre"] == "Lucas Vega"
    assert [p["registrada_en"] for p in m2["historial_posiciones"]] == [
        t3.isoformat(),
        t4.isoformat(),
    ]
    assert [p["etiqueta"] for p in m2["historial_posiciones"]] == [
        "Retiro en Centro Norte",
        "Ubicación en tránsito (GPS)",
    ]


def test_tc03_llegada_lab_central_cierra_transito_y_conserva_mapa(
    app, client, session, monkeypatch, datos_mapa
):
    """TC-03: Al llegar al lab central, cambia estado a EN_LAB_CENTRAL / EN_ESPERA_RETIRO y cierra transito."""
    h_transp = _auth_header_para(app, datos_mapa["usuario_transp_ba"])
    h_pac1 = _auth_header_para(app, datos_mapa["usuario_pac1"])

    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 10, 0, 0))
    orden_data = client.get("/api/logistica/ordenes-del-dia/hoy", headers=h_transp).get_json()[
        "data"
    ]
    orden_id = orden_data["orden_id"]
    parada_sur = _parada_por_centro(orden_data, datos_mapa["centro_sur"].id)

    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_sur['parada_id']}/recoger",
            headers=h_transp,
        ).status_code
        == 200
    )

    t_pos = datetime(2026, 11, 17, 10, 30, 0)
    _fijar_reloj(monkeypatch, t_pos)
    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
            json={"latitud": -34.919, "longitud": -57.942},
            headers=h_transp,
        ).status_code
        == 201
    )

    t_llegada = datetime(2026, 11, 17, 11, 0, 0)
    _fijar_reloj(monkeypatch, t_llegada)
    resp_lleg = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/llegada-laboratorio-central",
        headers=h_transp,
    )
    assert resp_lleg.status_code == 200

    # Posicion luego de haber cerrado todas las paradas recogidas -> 409 RECORRIDO_NO_ACTIVO
    resp_pos_post = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
        json={"latitud": -34.92, "longitud": -57.93},
        headers=h_transp,
    )
    assert resp_pos_post.status_code == 409
    assert resp_pos_post.get_json()["code"] == "RECORRIDO_NO_ACTIVO"

    # Paciente sigue viendo el mapa con en_transito=False y llegada sellada
    resp_mapa = client.get(
        f"/api/estudios/{datos_mapa['est_sur'].id}/mapa-seguimiento",
        headers=h_pac1,
    )
    assert resp_mapa.status_code == 200
    mapa = resp_mapa.get_json()["data"]
    assert mapa["en_transito"] is False
    assert mapa["estado_estudio"] == "En laboratorio central"
    assert mapa["llegada_lab_central"] == t_llegada.isoformat()
    assert mapa["posicion_actual"]["latitud"] == pytest.approx(-34.919)

    # Si un SampleSet cierra (Pompe urgente -> En espera de retiro), tambien es consultable
    est_pompe = Estudio(
        paciente_id=datos_mapa["pac3"].id,
        medico_id=datos_mapa["medico"].id,
        patologia_sospechada_id=datos_mapa["patologia"].id,
        estado=EstadoEstudio.LISTA_PARA_RETIRAR,
        es_pompe_urgente=True,
    )
    session.add(est_pompe)
    session.flush()
    turno_pompe = Turno(
        centro_id=datos_mapa["centro_norte"].id,
        paciente_id=datos_mapa["pac3"].id,
        estudio_id=est_pompe.id,
        inicio=datetime(2026, 11, 17, 9, 15, 0),
        activo=False,
        asistio=True,
    )
    session.add(turno_pompe)
    session.flush()
    session.add(
        Muestra(
            estudio_id=est_pompe.id,
            turno_id=turno_pompe.id,
            tomada_en=datetime(2026, 11, 17, 9, 15, 0),
        )
    )
    session.commit()

    parada_norte = _parada_por_centro(orden_data, datos_mapa["centro_norte"].id)
    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 11, 20, 0))
    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_norte['parada_id']}/recoger",
            headers=h_transp,
        ).status_code
        == 200
    )
    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 12, 0, 0))
    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/llegada-laboratorio-central",
            headers=h_transp,
        ).status_code
        == 200
    )

    resp_mapa_pompe = client.get(
        f"/api/estudios/{est_pompe.id}/mapa-seguimiento",
        headers=_auth_header_para(app, datos_mapa["usuario_pac3"]),
    )
    assert resp_mapa_pompe.status_code == 200
    data_pompe = resp_mapa_pompe.get_json()["data"]
    assert data_pompe["en_transito"] is False
    assert data_pompe["estado_estudio"] == "En espera de retiro"


def test_tc04_autorizacion_y_estudio_inexistente_en_mapa(
    app, client, monkeypatch, datos_mapa
):
    """TC-04: Rechaza acceso anonimo (401), estudio ajeno/otro rol (403) e inexistente (404)."""
    est_id = datos_mapa["est_sur"].id

    # Sin autenticacion -> 401
    assert client.get(f"/api/estudios/{est_id}/mapa-seguimiento").status_code == 401

    # Otro paciente -> 403 ESTUDIO_AJENO
    resp_ajeno = client.get(
        f"/api/estudios/{est_id}/mapa-seguimiento",
        headers=_auth_header_para(app, datos_mapa["usuario_pac2"]),
    )
    assert resp_ajeno.status_code == 403
    assert resp_ajeno.get_json()["code"] == "ESTUDIO_AJENO"

    # Medico / Transportista -> 403 ESTUDIO_AJENO
    resp_med = client.get(
        f"/api/estudios/{est_id}/mapa-seguimiento",
        headers=_auth_header_para(app, datos_mapa["usuario_medico"]),
    )
    assert resp_med.status_code == 403
    assert resp_med.get_json()["code"] == "ESTUDIO_AJENO"

    # Estudio inexistente -> 404 ESTUDIO_NO_ENCONTRADO
    resp_404 = client.get(
        "/api/estudios/999999/mapa-seguimiento",
        headers=_auth_header_para(app, datos_mapa["usuario_pac1"]),
    )
    assert resp_404.status_code == 404
    assert resp_404.get_json()["code"] == "ESTUDIO_NO_ENCONTRADO"


def test_tc05_rechazo_mapa_antes_de_recogida_o_muestra_descartada(
    app, client, session, datos_mapa
):
    """TC-05: Consultar el mapa antes de recoger la muestra o tras descartarla retorna 409."""
    # En TURNO_SACADO -> 409 MUESTRA_AUN_NO_EN_CAMINO
    resp_turno = client.get(
        f"/api/estudios/{datos_mapa['est_sin_recoger'].id}/mapa-seguimiento",
        headers=_auth_header_para(app, datos_mapa["usuario_pac3"]),
    )
    assert resp_turno.status_code == 409
    assert resp_turno.get_json()["code"] == "MUESTRA_AUN_NO_EN_CAMINO"

    # En LISTA_PARA_RETIRAR -> 409 MUESTRA_AUN_NO_EN_CAMINO
    resp_lista = client.get(
        f"/api/estudios/{datos_mapa['est_sur'].id}/mapa-seguimiento",
        headers=_auth_header_para(app, datos_mapa["usuario_pac1"]),
    )
    assert resp_lista.status_code == 409
    assert resp_lista.get_json()["code"] == "MUESTRA_AUN_NO_EN_CAMINO"

    # En REMUESTREO_REQUERIDO (muestra descartada) -> 409 MUESTRA_AUN_NO_EN_CAMINO
    datos_mapa["muestra_sur"].motivo_descarte = MotivoDescarte.DESNATURALIZADA
    datos_mapa["est_sur"].estado = EstadoEstudio.REMUESTREO_REQUERIDO
    session.commit()

    resp_remuestreo = client.get(
        f"/api/estudios/{datos_mapa['est_sur'].id}/mapa-seguimiento",
        headers=_auth_header_para(app, datos_mapa["usuario_pac1"]),
    )
    assert resp_remuestreo.status_code == 409
    assert resp_remuestreo.get_json()["code"] == "MUESTRA_AUN_NO_EN_CAMINO"


def test_tc06_rechazo_posiciones_usuario_ajeno_u_orden_inexistente(
    app, client, session, monkeypatch, datos_mapa
):
    """TC-06: Rechaza reporte de posicion anonimo, de otra provincia, de paciente u orden 404."""
    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 10, 0, 0))
    h_ba = _auth_header_para(app, datos_mapa["usuario_transp_ba"])
    orden_id = client.get("/api/logistica/ordenes-del-dia/hoy", headers=h_ba).get_json()["data"][
        "orden_id"
    ]

    payload = {"latitud": -34.91, "longitud": -57.95}
    assert client.post(f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones", json=payload).status_code == 401

    resp_cba = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
        json=payload,
        headers=_auth_header_para(app, datos_mapa["usuario_transp_cba"]),
    )
    assert resp_cba.status_code == 403
    assert resp_cba.get_json()["code"] == "ORDEN_AJENA"

    resp_pac = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
        json=payload,
        headers=_auth_header_para(app, datos_mapa["usuario_pac1"]),
    )
    assert resp_pac.status_code == 403
    assert resp_pac.get_json()["code"] == "ORDEN_AJENA"

    resp_404 = client.post(
        "/api/logistica/ordenes-del-dia/999999/posiciones",
        json=payload,
        headers=h_ba,
    )
    assert resp_404.status_code == 404
    assert resp_404.get_json()["code"] == "ORDEN_NO_ENCONTRADA"
    assert session.query(PosicionTransporte).count() == 0


def test_tc07_rechazo_posiciones_sin_recogida_y_doble_marcacion(
    app, client, session, monkeypatch, datos_mapa
):
    """TC-07: Rechaza posiciones antes de iniciar recogidas (409) y doble recogida (409)."""
    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 10, 0, 0))
    h_ba = _auth_header_para(app, datos_mapa["usuario_transp_ba"])
    orden_data = client.get("/api/logistica/ordenes-del-dia/hoy", headers=h_ba).get_json()["data"]
    orden_id = orden_data["orden_id"]
    parada_id = orden_data["paradas"][0]["parada_id"]

    # Antes de recoger cualquier parada -> 409 RECORRIDO_NO_ACTIVO
    resp_sin_inicio = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
        json={"latitud": -34.91, "longitud": -57.95},
        headers=h_ba,
    )
    assert resp_sin_inicio.status_code == 409
    assert resp_sin_inicio.get_json()["code"] == "RECORRIDO_NO_ACTIVO"

    # Doble recogida sobre la misma parada -> 409 PARADA_YA_RETIRADA
    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_id}/recoger",
            headers=h_ba,
        ).status_code
        == 200
    )
    resp_dup = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_id}/recoger",
        headers=h_ba,
    )
    assert resp_dup.status_code == 409
    assert "PARADA_YA_RETIRADA" in resp_dup.get_json()["error"]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"latitud": -34.9},
        {"longitud": -57.9},
        {"latitud": True, "longitud": -57.9},
        {"latitud": -34.9, "longitud": False},
        {"latitud": "no-numero", "longitud": -57.9},
        {"latitud": "nan", "longitud": -57.9},
        {"latitud": "inf", "longitud": -57.9},
        {"latitud": 90.01, "longitud": -57.9},
        {"latitud": -90.01, "longitud": -57.9},
        {"latitud": -34.9, "longitud": 180.01},
        {"latitud": -34.9, "longitud": -180.01},
    ],
)
def test_validacion_coordenadas_invalidas_en_posiciones(
    app, client, monkeypatch, datos_mapa, payload
):
    """Valida limites, tipos y NaN/Inf en POST /posiciones retornando 422 COORDENADAS_INVALIDAS."""
    _fijar_reloj(monkeypatch, datetime(2026, 11, 17, 10, 0, 0))
    h_ba = _auth_header_para(app, datos_mapa["usuario_transp_ba"])
    orden_data = client.get("/api/logistica/ordenes-del-dia/hoy", headers=h_ba).get_json()["data"]
    orden_id = orden_data["orden_id"]
    parada_id = orden_data["paradas"][0]["parada_id"]

    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{orden_id}/paradas/{parada_id}/recoger",
            headers=h_ba,
        ).status_code
        == 200
    )

    resp = client.post(
        f"/api/logistica/ordenes-del-dia/{orden_id}/posiciones",
        json=payload,
        headers=h_ba,
    )
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "COORDENADAS_INVALIDAS"
