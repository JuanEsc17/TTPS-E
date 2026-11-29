"""Tests integrales para Escenario 13 - Paso 1: CSV automatico al cerrar SampleSet."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from sqlalchemy import select
from src.core.database import db
from src.core.models import (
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
from src.core.services import almacenamiento_service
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

    # Detalle de API incluye csv_path y csv_url
    res_det = client.get(f"/api/sample-sets/{ss_id}", headers=headers_admin)
    assert res_det.status_code == 200
    assert res_det.get_json()["sample_set"]["csv_url"] == f"/api/sample-sets/{ss_id}/csv"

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
