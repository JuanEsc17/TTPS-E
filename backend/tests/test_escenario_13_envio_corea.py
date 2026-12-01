"""Tests integrales para Escenario 13 (CSV automatico y programacion de retiro FedEx)."""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import select
from src.clients import FedexClient
from src.core.database import db
from src.core.models import (
    Aviso,
    CanalAviso,
    CentroExtraccion,
    EntidadAuditable,
    EstadoEstudio,
    EstadoSampleSet,
    Estudio,
    Medico,
    Muestra,
    OrdenDelDia,
    OrdenDelDiaParada,
    Paciente,
    Patologia,
    RegistroModificacion,
    Rol,
    SampleSet,
    TipoAccionAuditoria,
    Transportista,
    Turno,
    Usuario,
)
from src.core.services import almacenamiento_service, exportacion_corea_service
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token


def _auth_header_para(app, usuario: Usuario) -> dict[str, str]:
    token = emitir_token(
        str(app.config["SECRET_KEY"]),
        usuario_id=usuario.id,
        rol=usuario.rol.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    return {"Authorization": f"Bearer {token}"}


def _preparar_lote_en_camino(
    session,
    *,
    cantidad: int,
    fecha_orden: date,
    es_pompe_urgente: bool = False,
) -> dict:
    nombre_pat = "Enfermedad de Pompe" if es_pompe_urgente else "Enfermedad de Fabry"
    patologia = session.scalar(select(Patologia).where(Patologia.nombre == nombre_pat))
    if patologia is None:
        patologia = Patologia(nombre=nombre_pat, descripcion=f"Patologia {nombre_pat}")
        session.add(patologia)

    centro = session.scalar(select(CentroExtraccion).where(CentroExtraccion.nombre == "Centro CSV 13"))
    if centro is None:
        centro = CentroExtraccion(
            nombre="Centro CSV 13",
            direccion="Calle 50 Nro 1200",
            provincia="Buenos Aires",
            latitud=-34.92,
            longitud=-57.95,
        )
        session.add(centro)

    u_admin = session.scalar(select(Usuario).where(Usuario.email == "admin.csv13@lab.com"))
    if u_admin is None:
        u_admin = Usuario(
            email="admin.csv13@lab.com",
            password_hash="hash",
            rol=Rol.ADMINISTRATIVO,
            nombre="Sofia",
            apellido="Admin",
            telefono="11445500",
        )
        session.add(u_admin)

    u_med = session.scalar(select(Usuario).where(Usuario.email == "med.csv13@lab.com"))
    if u_med is None:
        u_med = Usuario(
            email="med.csv13@lab.com",
            password_hash="hash",
            rol=Rol.MEDICO,
            nombre="Carlos",
            apellido="Medico",
            telefono="11445501",
        )
        session.add(u_med)

    u_transp = session.scalar(select(Usuario).where(Usuario.email == "transp.csv13@lab.com"))
    if u_transp is None:
        u_transp = Usuario(
            email="transp.csv13@lab.com",
            password_hash="hash",
            rol=Rol.TRANSPORTISTA,
            nombre="Lucas",
            apellido="Transp",
            telefono="11778899",
        )
        session.add(u_transp)
    session.flush()

    medico = session.scalar(select(Medico).where(Medico.usuario_id == u_med.id))
    if medico is None:
        medico = Medico(usuario_id=u_med.id, matricula="MN-13001")
        session.add(medico)

    transp = session.scalar(select(Transportista).where(Transportista.usuario_id == u_transp.id))
    if transp is None:
        transp = Transportista(usuario_id=u_transp.id, provincia="Buenos Aires")
        session.add(transp)
    session.flush()

    base_idx = session.query(Paciente).count() + 1
    ahora = datetime.now()
    muestras: list[Muestra] = []
    estudios: list[Estudio] = []

    for i in range(cantidad):
        idx = base_idx + i
        u_pac = Usuario(
            email=f"pac.csv13.{idx}@mail.com",
            password_hash="hash",
            rol=Rol.PACIENTE,
            nombre=f"Nombre{idx}",
            apellido=f"Apellido{idx}",
            telefono=f"119900{idx:03d}",
        )
        session.add(u_pac)
        session.flush()

        pac = Paciente(
            usuario_id=u_pac.id,
            medico_id=medico.id,
            dni=f"600{idx:05d}",
            fecha_nacimiento=date(2026, 10, 1) if es_pompe_urgente else date(1991, 3, 15),
            diagnostico_presuntivo_id=patologia.id,
            historia_clinica=f"HC-CSV-{idx}",
            tipo_sospecha="clinica",
        )
        session.add(pac)
        session.flush()

        est = Estudio(
            paciente_id=pac.id,
            medico_id=medico.id,
            patologia_sospechada_id=patologia.id,
            estado=EstadoEstudio.EN_CAMINO_LAB_CENTRAL,
            es_pompe_urgente=es_pompe_urgente,
        )
        session.add(est)
        session.flush()

        turno = Turno(
            centro_id=centro.id,
            paciente_id=pac.id,
            estudio_id=est.id,
            inicio=ahora - timedelta(hours=3),
            activo=False,
            asistio=True,
        )
        session.add(turno)
        session.flush()

        muestra = Muestra(
            estudio_id=est.id,
            turno_id=turno.id,
            tomada_en=ahora - timedelta(hours=2),
        )
        session.add(muestra)
        session.flush()
        muestras.append(muestra)
        estudios.append(est)

    orden = OrdenDelDia(transportista_id=transp.id, fecha=fecha_orden)
    session.add(orden)
    session.flush()
    session.add(
        OrdenDelDiaParada(
            orden_id=orden.id,
            centro_id=centro.id,
            posicion=1,
            retirada_en=ahora - timedelta(minutes=30),
        )
    )
    session.commit()
    return {
        "u_admin": u_admin,
        "u_med": u_med,
        "u_transp": u_transp,
        "orden": orden,
        "muestras": muestras,
        "estudios": estudios,
    }


def test_csv_automatico_al_cerrar_sample_set_de_10_y_descarga(app, client, session):
    """Al completarse 10 muestras genera CSV UTF-8, audita csv_path y habilita descarga."""
    viaje = _preparar_lote_en_camino(session, cantidad=10, fecha_orden=date(2026, 11, 20))
    headers_transp = _auth_header_para(app, viaje["u_transp"])
    headers_admin = _auth_header_para(app, viaje["u_admin"])
    headers_med = _auth_header_para(app, viaje["u_med"])

    resp = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    assert resp.status_code == 200
    ss_id = resp.get_json()["data"]["sample_sets_afectados_ids"][0]

    lote = session.get(SampleSet, ss_id)
    assert lote is not None
    assert lote.estado == EstadoSampleSet.CERRADO
    assert lote.csv_path == f"storage/sample_sets/sample_set_{ss_id}.csv"

    with app.app_context():
        csv_bytes = almacenamiento_service.leer_bytes(lote.csv_path)
    assert csv_bytes is not None

    filas = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8"))))
    assert filas[0] == [
        "muestra_id",
        "estudio_id",
        "paciente_dni",
        "paciente_nombre",
        "paciente_apellido",
        "fecha_nacimiento",
        "patologia_sospechada",
    ]
    assert len(filas) == 11
    assert filas[1][6] == "Enfermedad de Fabry"
    assert filas[1][5] == "1991-03-15"

    # Audita generacion de csv_path sobre el SampleSet
    reg_csv = session.scalar(
        select(RegistroModificacion).where(
            RegistroModificacion.entidad_tipo == EntidadAuditable.SAMPLE_SET,
            RegistroModificacion.entidad_id == ss_id,
            RegistroModificacion.accion == TipoAccionAuditoria.MODIFICACION,
            RegistroModificacion.motivo.like("%CSV%"),
        )
    )
    assert reg_csv is not None
    assert reg_csv.cambios["csv_path"] == {
        "anterior": None,
        "nuevo": f"storage/sample_sets/sample_set_{ss_id}.csv",
    }

    # Detalle de API incluye csv_path, csv_url y habilitacion directa para FedEx (Ministerio omitido por ahora)
    res_det = client.get(f"/api/sample-sets/{ss_id}", headers=headers_admin)
    assert res_det.status_code == 200
    detalle = res_det.get_json()["sample_set"]
    assert detalle["csv_url"] == f"/api/sample-sets/{ss_id}/csv"
    assert detalle["autorizacion_ministerio_pdf_path"] is None
    assert detalle["autorizado_para_envio"] is True
    assert detalle["habilitado_fedex"] is True
    assert detalle["autorizacion_ministerio_omitida"] is True

    # Descarga de CSV por administrativo
    res_csv = client.get(f"/api/sample-sets/{ss_id}/csv", headers=headers_admin)
    assert res_csv.status_code == 200
    assert "text/csv" in res_csv.mimetype
    assert f"sample_set_{ss_id}.csv" in res_csv.headers.get("Content-Disposition", "")
    assert res_csv.data == csv_bytes

    # Permisos y 404
    assert client.get(f"/api/sample-sets/{ss_id}/csv", headers=headers_med).status_code == 403
    assert client.get("/api/sample-sets/999999/csv", headers=headers_admin).status_code == 404


def test_csv_automatico_en_pompe_urgente_y_bloqueo_en_lote_abierto(app, client, session):
    """Lote abierto (<10 sin Pompe) no genera CSV y retorna 409; al entrar Pompe urgente lo genera."""
    viaje_normal = _preparar_lote_en_camino(
        session, cantidad=2, fecha_orden=date(2026, 11, 20), es_pompe_urgente=False
    )
    headers_transp = _auth_header_para(app, viaje_normal["u_transp"])
    headers_admin = _auth_header_para(app, viaje_normal["u_admin"])

    res_abierto = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje_normal['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    assert res_abierto.status_code == 200
    ss_id = res_abierto.get_json()["data"]["sample_sets_afectados_ids"][0]
    lote = session.get(SampleSet, ss_id)
    assert lote is not None
    assert lote.estado == EstadoSampleSet.ABIERTO
    assert lote.csv_path is None
    res_det_abierto = client.get(f"/api/sample-sets/{ss_id}", headers=headers_admin)
    assert res_det_abierto.status_code == 200
    det_abierto = res_det_abierto.get_json()["sample_set"]
    assert det_abierto["autorizado_para_envio"] is False
    assert det_abierto["habilitado_fedex"] is False
    assert client.get(f"/api/sample-sets/{ss_id}/csv", headers=headers_admin).status_code == 409

    # Ingresa Pompe urgente: cierra lote parcial de 3 muestras y genera CSV de 3 filas
    viaje_pompe = _preparar_lote_en_camino(
        session, cantidad=1, fecha_orden=date(2026, 11, 21), es_pompe_urgente=True
    )
    res_cerrado = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje_pompe['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    assert res_cerrado.status_code == 200
    session.refresh(lote)
    assert lote.estado == EstadoSampleSet.CERRADO
    assert lote.es_pompe_urgente is True
    assert lote.csv_path == f"storage/sample_sets/sample_set_{ss_id}.csv"

    res_det_pompe = client.get(f"/api/sample-sets/{ss_id}", headers=headers_admin)
    assert res_det_pompe.status_code == 200
    det_pompe = res_det_pompe.get_json()["sample_set"]
    assert det_pompe["autorizado_para_envio"] is True
    assert det_pompe["habilitado_fedex"] is True
    assert det_pompe["autorizacion_ministerio_omitida"] is True

    res_avisos = client.get("/api/avisos", headers=headers_admin)
    assert res_avisos.status_code == 200
    aviso_pompe = next(
        (a for a in res_avisos.get_json()["avisos"] if a.get("sample_set_id") == ss_id),
        None,
    )
    assert aviso_pompe is not None
    assert "FedEx" in aviso_pompe["mensaje"]

    # Si falta en disco, descarga lo regenera al vuelo
    with app.app_context():
        almacenamiento_service.eliminar_archivo(lote.csv_path)
        assert almacenamiento_service.leer_bytes(lote.csv_path) is None

    res_csv = client.get(f"/api/sample-sets/{ss_id}/csv", headers=headers_admin)
    assert res_csv.status_code == 200
    filas = list(csv.reader(io.StringIO(res_csv.data.decode("utf-8"))))
    assert len(filas) == 4  # header + 3 pacientes
    assert any(fila[6] == "Enfermedad de Pompe" for fila in filas[1:])


def test_abort_cleanup_elimina_csv_si_falla_almacenamiento_o_commit(
    app, client, session, monkeypatch
):
    """Ante fallo al persistir CSV o commit, hace rollback y no deja CSV huerfano."""
    viaje = _preparar_lote_en_camino(
        session, cantidad=1, fecha_orden=date(2026, 11, 22), es_pompe_urgente=True
    )
    headers_transp = _auth_header_para(app, viaje["u_transp"])

    # 1. Fallo de escritura en storage
    def _fallar_guardar(*args, **kwargs):
        raise OSError("Disco lleno simulado")

    monkeypatch.setattr(almacenamiento_service, "guardar_bytes", _fallar_guardar)
    res_502 = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    assert res_502.status_code == 502
    assert session.scalars(select(SampleSet)).all() == []

    # 2. Fallo de commit despues de escribir CSV -> limpia el archivo creado
    monkeypatch.undo()
    from sqlalchemy.exc import SQLAlchemyError

    original_commit = db.session.commit

    def _fallar_commit():
        raise SQLAlchemyError("Fallo simulado en commit")

    monkeypatch.setattr(db.session, "commit", _fallar_commit)
    res_500 = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    monkeypatch.setattr(db.session, "commit", original_commit)
    assert res_500.status_code == 500
    assert session.scalars(select(SampleSet)).all() == []
    with app.app_context():
        assert almacenamiento_service.leer_bytes("storage/sample_sets/sample_set_1.csv") is None


def test_programar_retiro_fedex_exitoso_y_auditoria(app, client, session):
    """El Administrativo programa el retiro con FedEx sobre un SampleSet cerrado y audita los datos."""
    viaje = _preparar_lote_en_camino(
        session, cantidad=10, fecha_orden=date(2026, 11, 23), es_pompe_urgente=False
    )
    headers_transp = _auth_header_para(app, viaje["u_transp"])
    headers_admin = _auth_header_para(app, viaje["u_admin"])

    res_llegada = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    assert res_llegada.status_code == 200
    ss_id = res_llegada.get_json()["data"]["sample_sets_afectados_ids"][0]

    peticiones: list[dict[str, object]] = []
    pedido_uuid = "f274b15b-c227-4211-a554-4f367bb4e1ae"
    url_fedex = f"https://blcecvxqrkvotawkunxk.supabase.co/functions/v1/fedex/retiros/{pedido_uuid}"

    def _handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("Authorization"),
                "json": json.loads(request.content),
            }
        )
        return httpx.Response(
            201,
            json={
                "mensaje": "Retiro programado correctamente",
                "retiro": {
                    "id": pedido_uuid,
                    "lugar": "Laboratorio Central - Calle 50 Nro 1200, La Plata",
                    "fecha_programada": "2027-03-10T14:00:00-03:00",
                    "url_seguimiento": url_fedex,
                },
            },
        )

    app.config["FEDEX_CLIENT"] = FedexClient(
        usuario="grupo01",
        password="secreto",
        client=httpx.Client(transport=httpx.MockTransport(_handler)),
    )

    try:
        res = client.post(
            f"/api/sample-sets/{ss_id}/retiro-fedex",
            headers=headers_admin,
            json={
                "fecha_retiro": "2027-03-10T14:00:00",
                "lugar_retiro": "Laboratorio Central - Calle 50 Nro 1200, La Plata",
            },
        )
        assert res.status_code == 200
        body = res.get_json()
        assert body["ok"] is True
        ss_json = body["sample_set"]
        assert ss_json["id"] == ss_id
        assert ss_json["estado"] == "cerrado"
        assert ss_json["retiro_fedex_pedido_id"] == pedido_uuid
        assert ss_json["retiro_fedex_fecha"] == "2027-03-10T14:00:00"
        assert ss_json["retiro_fedex_lugar"] == "Laboratorio Central - Calle 50 Nro 1200, La Plata"
        assert ss_json["retiro_fedex_url"] == url_fedex
        assert ss_json["habilitado_fedex"] is False

        assert len(peticiones) == 1
        assert peticiones[0]["method"] == "POST"
        assert str(peticiones[0]["url"]).endswith("/retiros")
        assert str(peticiones[0]["auth"]).startswith("Basic ")
        assert peticiones[0]["json"] == {
            "lugar": "Laboratorio Central - Calle 50 Nro 1200, La Plata",
            "fecha_programada": "2027-03-10T14:00:00",
        }

        lote = session.get(SampleSet, ss_id)
        assert lote is not None
        assert lote.estado == EstadoSampleSet.CERRADO
        assert lote.retiro_fedex_pedido_id == pedido_uuid
        assert lote.retiro_fedex_url == url_fedex
        assert lote.retiro_fedex_fecha == datetime(2027, 3, 10, 14, 0, 0)

        # Estudios siguen en En espera de retiro hasta que FedEx retire (STEP 4)
        for est in viaje["estudios"]:
            session.refresh(est)
            assert est.estado == EstadoEstudio.EN_ESPERA_RETIRO

        # Audita los campos de FedEx
        reg = session.scalar(
            select(RegistroModificacion).where(
                RegistroModificacion.entidad_tipo == EntidadAuditable.SAMPLE_SET,
                RegistroModificacion.entidad_id == ss_id,
                RegistroModificacion.accion == TipoAccionAuditoria.MODIFICACION,
                RegistroModificacion.motivo.like("%FedEx%"),
            )
        )
        assert reg is not None
        assert reg.usuario_id == viaje["u_admin"].id
        assert reg.origen == "usuario"
        assert reg.cambios["retiro_fedex_pedido_id"]["nuevo"] == pedido_uuid

        # Segundo intento sobre el mismo lote -> 409 RETIRO_FEDEX_YA_PROGRAMADO
        res_dup = client.post(
            f"/api/sample-sets/{ss_id}/retiro-fedex",
            headers=headers_admin,
            json={
                "fecha_retiro": "2027-03-11T10:00:00",
                "lugar_retiro": "Laboratorio Central",
            },
        )
        assert res_dup.status_code == 409
        assert res_dup.get_json()["code"] == "RETIRO_FEDEX_YA_PROGRAMADO"
    finally:
        app.config.pop("FEDEX_CLIENT", None)


def test_programar_retiro_fedex_validaciones_permisos_y_lote_abierto(app, client, session):
    """Valida rol administrativo, lote cerrado, dias habiles/feriados, banda 09-18 y formato."""
    viaje_abierto = _preparar_lote_en_camino(
        session, cantidad=2, fecha_orden=date(2026, 11, 24), es_pompe_urgente=False
    )
    headers_transp = _auth_header_para(app, viaje_abierto["u_transp"])
    headers_admin = _auth_header_para(app, viaje_abierto["u_admin"])
    headers_med = _auth_header_para(app, viaje_abierto["u_med"])

    res_abierto = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje_abierto['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    assert res_abierto.status_code == 200
    ss_id = res_abierto.get_json()["data"]["sample_sets_afectados_ids"][0]

    # Permisos y 404/409
    assert (
        client.post(
            f"/api/sample-sets/{ss_id}/retiro-fedex",
            headers=headers_med,
            json={"fecha_retiro": "2027-03-10T14:00:00", "lugar_retiro": "La Plata"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/sample-sets/999999/retiro-fedex",
            headers=headers_admin,
            json={"fecha_retiro": "2027-03-10T14:00:00", "lugar_retiro": "La Plata"},
        ).status_code
        == 404
    )
    res_lote_abierto = client.post(
        f"/api/sample-sets/{ss_id}/retiro-fedex",
        headers=headers_admin,
        json={"fecha_retiro": "2027-03-10T14:00:00", "lugar_retiro": "La Plata"},
    )
    assert res_lote_abierto.status_code == 409
    assert res_lote_abierto.get_json()["code"] == "SAMPLE_SET_NO_HABILITADO_FEDEX"

    # Cerramos con Pompe urgente para validar reglas de calendario/horario sin llamar a FedEx
    viaje_pompe = _preparar_lote_en_camino(
        session, cantidad=1, fecha_orden=date(2026, 11, 25), es_pompe_urgente=True
    )
    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{viaje_pompe['orden'].id}/llegada-laboratorio-central",
            headers=headers_transp,
        ).status_code
        == 200
    )

    casos_invalidos = [
        ("2027-03-13T14:00:00", "La Plata"),  # Sabado
        ("2027-03-14T14:00:00", "La Plata"),  # Domingo
        ("2027-05-25T14:00:00", "La Plata"),  # Feriado nacional (25 de Mayo, martes)
        ("2027-03-10T08:59:00", "La Plata"),  # Antes de 09:00
        ("2027-03-10T18:01:00", "La Plata"),  # Despues de 18:00
        ("2020-01-15T14:00:00", "La Plata"),  # Fecha pasada
        ("2027-03-10T14:00:00Z", "La Plata"),  # Sufijo horario Z rechazado
        ("2027-03-10T14:00:00", "   "),        # Lugar vacio
    ]
    for fecha_invalida, lugar_invalido in casos_invalidos:
        res_400 = client.post(
            f"/api/sample-sets/{ss_id}/retiro-fedex",
            headers=headers_admin,
            json={"fecha_retiro": fecha_invalida, "lugar_retiro": lugar_invalido},
        )
        assert res_400.status_code == 400


def test_programar_retiro_fedex_reintentos_y_rollback_si_falla(
    app, client, session, monkeypatch
):
    """Reintenta 2 veces con backoff 1s ante 503; si falla totalmente retorna 502 sin ensuciar el lote."""
    viaje = _preparar_lote_en_camino(
        session, cantidad=1, fecha_orden=date(2026, 11, 26), es_pompe_urgente=True
    )
    headers_transp = _auth_header_para(app, viaje["u_transp"])
    headers_admin = _auth_header_para(app, viaje["u_admin"])

    res_cierre = client.post(
        f"/api/logistica/ordenes-del-dia/{viaje['orden'].id}/llegada-laboratorio-central",
        headers=headers_transp,
    )
    assert res_cierre.status_code == 200
    ss_id = res_cierre.get_json()["data"]["sample_sets_afectados_ids"][0]

    sleeps: list[float] = []
    monkeypatch.setattr(exportacion_corea_service.time_mod, "sleep", lambda s: sleeps.append(s))

    intentos = 0

    def _handler_caido(_req: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        return httpx.Response(503, json={"error": "FedEx caido"})

    app.config["FEDEX_CLIENT"] = FedexClient(
        usuario="grupo01",
        password="secreto",
        client=httpx.Client(transport=httpx.MockTransport(_handler_caido)),
    )

    try:
        res_502 = client.post(
            f"/api/sample-sets/{ss_id}/retiro-fedex",
            headers=headers_admin,
            json={"fecha_retiro": "2027-03-10T11:30:00", "lugar_retiro": "La Plata"},
        )
        assert res_502.status_code == 502
        assert res_502.get_json()["code"] == "FEDEX_NO_DISPONIBLE"
        assert res_502.get_json()["retryable"] is True
        assert intentos == 3
        assert sleeps == [1.0, 1.0]

        lote = session.get(SampleSet, ss_id)
        assert lote is not None
        assert lote.retiro_fedex_pedido_id is None
        assert lote.retiro_fedex_fecha is None

        # Al recuperarse FedEx (falla 1 vez y responde 201 en el 2do intento) el admin puede reintentar
        sleeps.clear()
        intentos_rec = 0

        def _handler_recupera(_req: httpx.Request) -> httpx.Response:
            nonlocal intentos_rec
            intentos_rec += 1
            if intentos_rec == 1:
                return httpx.Response(503, json={"error": "Timeout transitorio"})
            return httpx.Response(
                201,
                json={
                    "mensaje": "OK",
                    "retiro": {
                        "id": "uuid-recuperado-1",
                        "url_seguimiento": "https://fedex.test/retiros/uuid-recuperado-1",
                    },
                },
            )

        app.config["FEDEX_CLIENT"] = FedexClient(
            usuario="grupo01",
            password="secreto",
            client=httpx.Client(transport=httpx.MockTransport(_handler_recupera)),
        )
        res_ok = client.post(
            f"/api/sample-sets/{ss_id}/retiro-fedex",
            headers=headers_admin,
            json={"fecha_retiro": "2027-03-10T11:30", "lugar_retiro": "La Plata"},
        )
        assert res_ok.status_code == 200
        assert intentos_rec == 2
        assert sleeps == [1.0]
        assert res_ok.get_json()["sample_set"]["retiro_fedex_pedido_id"] == "uuid-recuperado-1"
    finally:
        app.config.pop("FEDEX_CLIENT", None)


def test_sincronizar_fedex_programado_luego_retirado_y_idempotencia(app, client, session):
    """Consulta FedEx: si sigue PROGRAMADO no muta; al informar RETIRADO pasa lote y estudios a En viaje a Corea."""
    viaje = _preparar_lote_en_camino(
        session, cantidad=10, fecha_orden=date(2026, 11, 27), es_pompe_urgente=False
    )
    headers_transp = _auth_header_para(app, viaje["u_transp"])
    headers_admin = _auth_header_para(app, viaje["u_admin"])

    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{viaje['orden'].id}/llegada-laboratorio-central",
            headers=headers_transp,
        ).status_code
        == 200
    )
    ss_id = session.scalars(select(SampleSet)).one().id

    pedido_uuid = "uuid-step4-10"
    estado_remoto = {"estado": "PROGRAMADO"}
    consultas_fedex = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal consultas_fedex
        if request.method == "POST" and request.url.path.endswith("/retiros"):
            return httpx.Response(
                201,
                json={
                    "retiro": {
                        "id": pedido_uuid,
                        "url_seguimiento": f"https://fedex.test/retiros/{pedido_uuid}",
                    }
                },
            )
        if request.method == "GET" and request.url.path.endswith(f"/retiros/{pedido_uuid}"):
            consultas_fedex += 1
            return httpx.Response(
                200,
                json={
                    "id": pedido_uuid,
                    "estado": estado_remoto["estado"],
                    "fecha_programada": "2027-03-10T14:00:00-03:00",
                },
            )
        return httpx.Response(404)

    app.config["FEDEX_CLIENT"] = FedexClient(
        usuario="grupo01",
        password="secreto",
        client=httpx.Client(transport=httpx.MockTransport(_handler)),
    )

    try:
        assert (
            client.post(
                f"/api/sample-sets/{ss_id}/retiro-fedex",
                headers=headers_admin,
                json={"fecha_retiro": "2027-03-10T14:00:00", "lugar_retiro": "La Plata"},
            ).status_code
            == 200
        )

        # 1) Mientras FedEx responde PROGRAMADO, no transiciona nada
        res_prog = client.post(
            f"/api/sample-sets/{ss_id}/sincronizar-fedex",
            headers=headers_admin,
        )
        assert res_prog.status_code == 200
        body_prog = res_prog.get_json()
        assert body_prog["retiro_fedex_estado"] == "PROGRAMADO"
        assert body_prog["transicion_realizada"] is False
        assert body_prog["sample_set"]["estado"] == "cerrado"

        # 2) FedEx alcanza la fecha y devuelve RETIRADO -> lote y 10 estudios pasan a En viaje a Corea
        estado_remoto["estado"] = "RETIRADO"
        res_ret = client.post(
            f"/api/sample-sets/{ss_id}/sincronizar-fedex",
            headers=headers_admin,
        )
        assert res_ret.status_code == 200
        body_ret = res_ret.get_json()
        assert body_ret["retiro_fedex_estado"] == "RETIRADO"
        assert body_ret["transicion_realizada"] is True
        assert len(body_ret["estudios_actualizados_ids"]) == 10
        assert body_ret["sample_set"]["estado"] == "en_viaje_a_corea"

        lote = session.get(SampleSet, ss_id)
        assert lote is not None
        assert lote.estado == EstadoSampleSet.EN_VIAJE_COREA
        for est in viaje["estudios"]:
            session.refresh(est)
            assert est.estado == EstadoEstudio.EN_VIAJE_COREA

        # Audita transicion de SampleSet y de cada Estudio
        reg_ss = session.scalar(
            select(RegistroModificacion).where(
                RegistroModificacion.entidad_tipo == EntidadAuditable.SAMPLE_SET,
                RegistroModificacion.entidad_id == ss_id,
                RegistroModificacion.accion == TipoAccionAuditoria.CAMBIO_ESTADO,
                RegistroModificacion.motivo.like("%FedEx%"),
            )
        )
        assert reg_ss is not None
        assert reg_ss.cambios["estado"] == {
            "anterior": "cerrado",
            "nuevo": "en_viaje_a_corea",
        }
        regs_est = session.scalars(
            select(RegistroModificacion).where(
                RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
                RegistroModificacion.accion == TipoAccionAuditoria.CAMBIO_ESTADO,
                RegistroModificacion.motivo.like("%FedEx%"),
            )
        ).all()
        assert len(regs_est) == 10

        # Aviso in-app al administrativo
        avisos = session.scalars(
            select(Aviso).where(
                Aviso.usuario_id == viaje["u_admin"].id,
                Aviso.canal == CanalAviso.APP,
            )
        ).all()
        assert any("En viaje a Corea" in av.mensaje and f"#{ss_id}" in av.mensaje for av in avisos)

        # 3) Re-sincronizacion posterior es idempotente sin volver a consultar FedEx
        consultas_antes = consultas_fedex
        res_idem = client.post(
            f"/api/sample-sets/{ss_id}/sincronizar-fedex",
            headers=headers_admin,
        )
        assert res_idem.status_code == 200
        assert res_idem.get_json()["transicion_realizada"] is False
        assert consultas_fedex == consultas_antes
    finally:
        app.config.pop("FEDEX_CLIENT", None)


def test_sincronizar_fedex_errores_permisos_y_recuperacion(app, client, session, monkeypatch):
    """Valida permisos/estado 409, errores de red 502/404 y recuperacion posterior por endpoint."""
    viaje = _preparar_lote_en_camino(
        session, cantidad=1, fecha_orden=date(2026, 11, 28), es_pompe_urgente=True
    )
    headers_transp = _auth_header_para(app, viaje["u_transp"])
    headers_admin = _auth_header_para(app, viaje["u_admin"])
    headers_med = _auth_header_para(app, viaje["u_med"])

    assert (
        client.post(
            f"/api/logistica/ordenes-del-dia/{viaje['orden'].id}/llegada-laboratorio-central",
            headers=headers_transp,
        ).status_code
        == 200
    )
    ss_id = session.scalars(select(SampleSet)).one().id

    # Sin retiro programado -> 409 RETIRO_FEDEX_NO_PROGRAMADO; 403 medico; 404 inexistente
    assert (
        client.post(f"/api/sample-sets/{ss_id}/sincronizar-fedex", headers=headers_med).status_code
        == 403
    )
    assert (
        client.post("/api/sample-sets/999999/sincronizar-fedex", headers=headers_admin).status_code
        == 404
    )
    res_sin_fedex = client.post(
        f"/api/sample-sets/{ss_id}/sincronizar-fedex", headers=headers_admin
    )
    assert res_sin_fedex.status_code == 409
    assert res_sin_fedex.get_json()["code"] == "RETIRO_FEDEX_NO_PROGRAMADO"

    # Programamos retiro con FedEx
    modo = {"estado": "503"}

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json={"retiro": {"id": "uuid-cli-1"}})
        if modo["estado"] == "503":
            return httpx.Response(503, json={"error": "FedEx caido"})
        if modo["estado"] == "404":
            return httpx.Response(404, json={"error": "UUID no encontrado"})
        return httpx.Response(200, json={"id": "uuid-cli-1", "estado": "RETIRADO"})

    app.config["FEDEX_CLIENT"] = FedexClient(
        usuario="grupo01",
        password="secreto",
        client=httpx.Client(transport=httpx.MockTransport(_handler)),
    )
    monkeypatch.setattr(exportacion_corea_service.time_mod, "sleep", lambda _s: None)

    try:
        assert (
            client.post(
                f"/api/sample-sets/{ss_id}/retiro-fedex",
                headers=headers_admin,
                json={"fecha_retiro": "2027-03-10T10:00:00", "lugar_retiro": "La Plata"},
            ).status_code
            == 200
        )

        # Error 503 de FedEx -> 502 FEDEX_NO_DISPONIBLE sin alterar lote
        res_502 = client.post(
            f"/api/sample-sets/{ss_id}/sincronizar-fedex", headers=headers_admin
        )
        assert res_502.status_code == 502
        assert res_502.get_json()["code"] == "FEDEX_NO_DISPONIBLE"

        # Error 404 de FedEx -> 404 FEDEX_RETIRO_NO_ENCONTRADO
        modo["estado"] = "404"
        res_404 = client.post(
            f"/api/sample-sets/{ss_id}/sincronizar-fedex", headers=headers_admin
        )
        assert res_404.status_code == 404
        assert res_404.get_json()["code"] == "FEDEX_RETIRO_NO_ENCONTRADO"

        # Al recuperarse FedEx y devolver RETIRADO, el endpoint sincroniza el lote parcial Pompe urgente
        modo["estado"] = "RETIRADO"
        res_ok = client.post(
            f"/api/sample-sets/{ss_id}/sincronizar-fedex", headers=headers_admin
        )
        assert res_ok.status_code == 200
        assert res_ok.get_json()["transicion_realizada"] is True

        lote = session.get(SampleSet, ss_id)
        assert lote is not None
        assert lote.estado == EstadoSampleSet.EN_VIAJE_COREA
    finally:
        app.config.pop("FEDEX_CLIENT", None)
