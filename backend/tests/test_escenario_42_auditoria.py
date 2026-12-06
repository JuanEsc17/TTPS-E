"""Tests integrales para Escenario 42: Consultar el registro de modificaciones."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select
from src.clients import EmailClient
from src.core.models import (
    CentroExtraccion,
    EntidadAuditable,
    EstadoEstudio,
    EstadoPago,
    Estudio,
    Medico,
    Muestra,
    Paciente,
    PacienteMedicoAutorizado,
    Pago,
    Patologia,
    Presupuesto,
    RegistroModificacion,
    Rol,
    TipoAccionAuditoria,
    TipoPago,
    Turno,
    Usuario,
)
from src.core.repos import auditoria_repo, estudio_repo, paciente_repo
from src.core.services import auditoria_service
from src.core.services.ausencia_service import AusenciaService
from src.core.services.muestra_service import MuestraService
from src.core.services.sample_set_service import SampleSetService
from src.core.services.seguridad import SCOPE_ACCESO_COMPLETO, emitir_token
from src.core.services.turno_service import TurnoService


def _auth_header_para(app, usuario: Usuario) -> dict[str, str]:
    token = emitir_token(
        str(app.config["SECRET_KEY"]),
        usuario_id=usuario.id,
        rol=usuario.rol.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def entorno_auditoria(session):
    """Prepara usuarios de todos los roles, pacientes, estudios, muestra y sample-set."""
    patologia = Patologia(nombre="Fabry", descripcion="Enfermedad de Fabry")
    centro = CentroExtraccion(
        nombre="Centro La Plata",
        direccion="Calle 7 850",
        provincia="Buenos Aires",
        latitud=-34.9214,
        longitud=-57.9544,
    )

    u_admin = Usuario(
        email="admin.e42@lab.com",
        password_hash="h",
        rol=Rol.ADMINISTRATIVO,
        nombre="Laura",
        apellido="Admin",
        telefono="111",
    )
    u_gerente = Usuario(
        email="gerente.e42@lab.com",
        password_hash="h",
        rol=Rol.GERENTE_MEDICO,
        nombre="Marcos",
        apellido="Gerente",
        telefono="222",
    )
    u_admin_gen = Usuario(
        email="general.e42@lab.com",
        password_hash="h",
        rol=Rol.ADMIN_GENERAL,
        nombre="Carla",
        apellido="General",
        telefono="333",
    )
    u_med_1 = Usuario(
        email="med1.e42@lab.com",
        password_hash="h",
        rol=Rol.MEDICO,
        nombre="Ana",
        apellido="Uno",
        telefono="444",
    )
    u_med_2 = Usuario(
        email="med2.e42@lab.com",
        password_hash="h",
        rol=Rol.MEDICO,
        nombre="Bruno",
        apellido="Dos",
        telefono="555",
    )
    u_pac_1 = Usuario(
        email="pac1.e42@lab.com",
        password_hash="h",
        rol=Rol.PACIENTE,
        nombre="Lucia",
        apellido="Uno",
        telefono="666",
    )
    u_pac_2 = Usuario(
        email="pac2.e42@lab.com",
        password_hash="h",
        rol=Rol.PACIENTE,
        nombre="Diego",
        apellido="Dos",
        telefono="777",
    )
    u_bio = Usuario(
        email="bio.e42@lab.com",
        password_hash="h",
        rol=Rol.BIOINFORMATICO,
        nombre="Eva",
        apellido="Bio",
        telefono="888",
    )
    u_trans = Usuario(
        email="trans.e42@lab.com",
        password_hash="h",
        rol=Rol.TRANSPORTISTA,
        nombre="Lucas",
        apellido="Trans",
        telefono="999",
    )

    session.add_all(
        [
            patologia,
            centro,
            u_admin,
            u_gerente,
            u_admin_gen,
            u_med_1,
            u_med_2,
            u_pac_1,
            u_pac_2,
            u_bio,
            u_trans,
        ]
    )
    session.flush()

    med_1 = Medico(usuario_id=u_med_1.id, matricula="MP-4201")
    med_2 = Medico(usuario_id=u_med_2.id, matricula="MP-4202")
    session.add_all([med_1, med_2])
    session.flush()

    pac_1 = Paciente(
        usuario_id=u_pac_1.id,
        medico_id=med_1.id,
        dni="42000111",
        fecha_nacimiento=date(1990, 4, 15),
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica="Texto clinico inicial reservado del paciente 1",
        tipo_sospecha="clinica",
    )
    pac_2 = Paciente(
        usuario_id=u_pac_2.id,
        medico_id=med_2.id,
        dni="42000222",
        fecha_nacimiento=date(1985, 8, 20),
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica="Texto clinico reservado del paciente 2",
        tipo_sospecha="familiar",
    )
    session.add_all([pac_1, pac_2])
    session.flush()

    session.add_all(
        [
            PacienteMedicoAutorizado(
                paciente_id=pac_1.id,
                medico_id=med_1.id,
                otorgada_por_usuario_id=u_med_1.id,
                activa=True,
                otorgada_en=datetime(2026, 12, 1, 9, 0, 0),
            ),
            PacienteMedicoAutorizado(
                paciente_id=pac_2.id,
                medico_id=med_2.id,
                otorgada_por_usuario_id=u_med_2.id,
                activa=True,
                otorgada_en=datetime(2026, 12, 1, 9, 0, 0),
            ),
        ]
    )

    est_1 = Estudio(
        paciente_id=pac_1.id,
        medico_id=med_1.id,
        patologia_sospechada_id=patologia.id,
        estado=EstadoEstudio.TURNO_SACADO,
        ausencias=4,
    )
    est_2 = Estudio(
        paciente_id=pac_2.id,
        medico_id=med_2.id,
        patologia_sospechada_id=patologia.id,
        estado=EstadoEstudio.EN_LAB_CENTRAL,
        es_pompe_urgente=True,
        ausencias=0,
    )
    session.add_all([est_1, est_2])
    session.flush()

    pres_1 = Presupuesto(
        estudio_id=est_1.id,
        emitido_por_id=u_admin.id,
        cantidad_genes=3,
        monto_total_usd=Decimal("1000.00"),
    )
    session.add(pres_1)
    session.flush()
    pago_1 = Pago(
        presupuesto_id=pres_1.id,
        tipo=TipoPago.PARTICULAR,
        estado=EstadoPago.PAGADO,
        monto_usd=Decimal("1000.00"),
        anulado=False,
    )
    session.add(pago_1)

    turno_vencido = Turno(
        centro_id=centro.id,
        paciente_id=pac_1.id,
        estudio_id=est_1.id,
        inicio=datetime.combine(date.today() - timedelta(days=1), time(10, 0)),
        activo=True,
        asistio=None,
    )
    turno_asistido = Turno(
        centro_id=centro.id,
        paciente_id=pac_2.id,
        estudio_id=est_2.id,
        inicio=datetime.combine(date.today() - timedelta(days=2), time(11, 0)),
        activo=True,
        asistio=True,
    )
    session.add_all([turno_vencido, turno_asistido])
    session.flush()

    muestra_2 = Muestra(
        estudio_id=est_2.id,
        turno_id=turno_asistido.id,
        tomada_en=datetime.now() - timedelta(days=2),
        llegada_lab_central=datetime.now() - timedelta(days=1),
    )
    session.add(muestra_2)
    session.commit()

    return {
        "patologia": patologia,
        "centro": centro,
        "u_admin": u_admin,
        "u_gerente": u_gerente,
        "u_admin_gen": u_admin_gen,
        "u_med_1": u_med_1,
        "u_med_2": u_med_2,
        "u_pac_1": u_pac_1,
        "u_pac_2": u_pac_2,
        "u_bio": u_bio,
        "u_trans": u_trans,
        "med_1": med_1,
        "med_2": med_2,
        "pac_1": pac_1,
        "pac_2": pac_2,
        "est_1": est_1,
        "est_2": est_2,
        "turno_vencido": turno_vencido,
        "muestra_2": muestra_2,
    }


def test_tc01_auditoria_sample_set_creacion_inclusion_y_cierre(
    app, client, session, entorno_auditoria
):
    """TC-01: SampleSet registra creacion, inclusion y cierre consultables por API."""
    lotes_ids = SampleSetService.armar_sample_set_para_muestras_recibidas(
        [entorno_auditoria["muestra_2"].id],
        usuario_id=entorno_auditoria["u_admin"].id,
        origen="usuario",
    )
    assert len(lotes_ids) == 1
    ss_id = lotes_ids[0]

    headers = _auth_header_para(app, entorno_auditoria["u_admin"])
    resp = client.get(f"/api/v1/sample-sets/{ss_id}/modificaciones", headers=headers)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    data = body["data"]
    assert data["total"] >= 4
    acciones = [item["accion"] for item in data["items"]]
    assert "creacion" in acciones
    assert "cambio_estado" in acciones
    assert "modificacion" in acciones
    # Orden cronologico descendente (id descendente en empates de timestamp)
    ids = [item["id"] for item in data["items"]]
    assert ids == sorted(ids, reverse=True)
    assert data["items"][0]["responsable"]["usuario_id"] == entorno_auditoria["u_admin"].id
    assert data["items"][0]["responsable"]["rol"] == Rol.ADMINISTRATIVO.value


def test_tc02_auditoria_paciente_enmascaramiento_historia_clinica_y_sin_secretos(
    app, client, session, entorno_auditoria
):
    """TC-02: Administrativo/Admin general ven HC redactada; Medico/Gerente ven diff completo."""
    pac_1 = entorno_auditoria["pac_1"]
    paciente_repo.actualizar_historia_clinica(
        pac_1,
        "Evolucion confidencial con detalle genetico del paciente",
        usuario_id=entorno_auditoria["u_med_1"].id,
    )

    resp_pac_aut = client.post(
        "/api/v1/pacientes/mi-perfil/medicos-autorizados",
        headers=_auth_header_para(app, entorno_auditoria["u_pac_1"]),
        json={
            "medicos_ids": [entorno_auditoria["med_2"].id],
            "motivo": "Interconsulta de seguimiento",
        },
    )
    assert resp_pac_aut.status_code == 201

    # Medico autorizado y Gerente medico ven el texto clinico completo
    for usuario in (entorno_auditoria["u_med_1"], entorno_auditoria["u_gerente"]):
        resp = client.get(
            f"/api/v1/pacientes/{pac_1.id}/modificaciones",
            headers=_auth_header_para(app, usuario),
        )
        assert resp.status_code == 200
        items = resp.get_json()["data"]["items"]
        hc_item = next(i for i in items if "historia_clinica" in i["cambios"])
        assert "Evolucion confidencial" in hc_item["cambios"]["historia_clinica"]["nuevo"]
        assert "password_hash" not in hc_item["cambios"]

    # Administrativo y Admin general ven indicacion redactada sin filtrar texto clinico
    for usuario in (entorno_auditoria["u_admin"], entorno_auditoria["u_admin_gen"]):
        resp = client.get(
            f"/api/v1/pacientes/{pac_1.id}/modificaciones",
            headers=_auth_header_para(app, usuario),
        )
        assert resp.status_code == 200
        items = resp.get_json()["data"]["items"]
        hc_item = next(i for i in items if "historia_clinica" in i["cambios"])
        assert hc_item["cambios"]["historia_clinica"] == {
            "anterior": "[HISTORIA CLÍNICA ACTUALIZADA]",
            "nuevo": "[HISTORIA CLÍNICA ACTUALIZADA]",
        }


def test_tc03_auditoria_estudio_flujos_humanos_y_cron_sistema(
    app, client, session, entorno_auditoria
):
    """TC-03: Registra tanto cambios manuales como eventos automaticos cron_sistema."""
    est_1 = entorno_auditoria["est_1"]
    mail_mock = MagicMock(spec=EmailClient)

    resumen = AusenciaService.procesar_turnos_vencidos(
        ahora=datetime.combine(date.today(), time(18, 5)),
        email_client=mail_mock,
    )
    assert resumen["total_procesados"] == 1

    # Luego paciente saca nuevo turno en el estudio (ahora en Creado? No, perdio pago en 5ta;
    # probemos también Toma de muestra en un nuevo estudio para verificar Esc. 02 + Esc. 09)
    headers_admin = _auth_header_para(app, entorno_auditoria["u_admin"])
    resp_est = client.get(f"/api/v1/estudios/{est_1.id}/modificaciones", headers=headers_admin)
    assert resp_est.status_code == 200
    items = resp_est.get_json()["data"]["items"]
    assert len(items) == 1
    ev = items[0]
    assert ev["origen"] == "cron_sistema"
    assert ev["responsable"] is None
    assert ev["accion"] == "cambio_estado"
    assert ev["cambios"]["ausencias"] == {"anterior": 4, "nuevo": 5}
    assert ev["cambios"]["estado"] == {
        "anterior": EstadoEstudio.TURNO_SACADO.value,
        "nuevo": EstadoEstudio.CREADO.value,
    }
    assert "pago_anulado_id" in ev["cambios"]

    # Alta de estudio (Esc. 02) + reserva turno (Esc. 07) + cancelacion (Esc. 08) + toma (Esc. 09)
    est_nuevo = estudio_repo.crear_estudio_completo(
        paciente_id=entorno_auditoria["pac_1"].id,
        paciente_usuario_id=entorno_auditoria["u_pac_1"].id,
        medico_id=entorno_auditoria["med_1"].id,
        patologia_sospechada_id=entorno_auditoria["patologia"].id,
        quiere_hallazgos_secundarios=False,
        obra_social_id=None,
        es_pompe_urgente=False,
        genes_con_origen=[],
        usuario_actual_id=entorno_auditoria["u_med_1"].id,
    )
    est_nuevo.estado = EstadoEstudio.AUTORIZADO
    session.commit()

    lunes_futuro = date.today() + timedelta(days=1)
    while lunes_futuro.weekday() >= 5 or (lunes_futuro.month, lunes_futuro.day) in {(12, 8), (12, 25), (1, 1)}:
        lunes_futuro += timedelta(days=1)

    turno_res, err_res, status_res = TurnoService.solicitar_turno(
        estudio_id=est_nuevo.id,
        centro_id=entorno_auditoria["centro"].id,
        inicio=datetime.combine(lunes_futuro, time(10, 0)),
        usuario_actual_id=entorno_auditoria["u_pac_1"].id,
        email_client=mail_mock,
    )
    assert err_res is None
    assert status_res == 201

    _, err_canc, status_canc = TurnoService.cancelar_turno(
        turno_id=turno_res["turno_id"],
        usuario_actual_id=entorno_auditoria["u_pac_1"].id,
    )
    assert err_canc is None
    assert status_canc == 200

    turno_hoy = Turno(
        centro_id=entorno_auditoria["centro"].id,
        paciente_id=entorno_auditoria["pac_1"].id,
        estudio_id=est_nuevo.id,
        inicio=datetime.combine(date.today(), time(10, 30)),
        activo=True,
        asistio=None,
    )
    est_nuevo.estado = EstadoEstudio.TURNO_SACADO
    session.add(turno_hoy)
    session.commit()

    _, err_toma, status_toma = MuestraService.registrar_toma_muestra(
        turno_id=turno_hoy.id,
        usuario_actual_id=entorno_auditoria["u_admin"].id,
    )
    assert err_toma is None
    assert status_toma == 201

    resp_nuevo = client.get(
        f"/api/v1/estudios/{est_nuevo.id}/modificaciones",
        headers=headers_admin,
    )
    assert resp_nuevo.status_code == 200
    items_nuevo = resp_nuevo.get_json()["data"]["items"]
    assert len(items_nuevo) == 4
    acciones_nuevo = [i["accion"] for i in items_nuevo]
    assert acciones_nuevo == ["cambio_estado", "cambio_estado", "cambio_estado", "creacion"]
    assert items_nuevo[0]["cambios"]["estado"] == {
        "anterior": EstadoEstudio.TURNO_SACADO.value,
        "nuevo": EstadoEstudio.LISTA_PARA_RETIRAR.value,
    }


def test_tc04_atomicidad_rollback_si_falla_auditoria(
    app, session, entorno_auditoria, monkeypatch
):
    """TC-04: Si falla AuditoriaRepo al registrar modificacion, revierte la operacion completa."""
    est_1 = entorno_auditoria["est_1"]
    turno_id = entorno_auditoria["turno_vencido"].id

    def _fallar(**kwargs):
        raise RuntimeError("Fallo simulado de auditoria")

    monkeypatch.setattr(auditoria_repo, "registrar_modificacion", _fallar)

    with pytest.raises(RuntimeError, match="Fallo simulado"):
        AusenciaService.registrar_ausencia(
            turno_id=turno_id,
            ahora=datetime.combine(date.today(), time(18, 5)),
            email_client=MagicMock(spec=EmailClient),
        )

    session.rollback()
    session.refresh(est_1)
    assert est_1.ausencias == 4
    assert est_1.estado == EstadoEstudio.TURNO_SACADO
    assert session.scalars(select(RegistroModificacion)).all() == []


def test_tc05_control_de_acceso_por_rol_y_alcance_medico(
    app, client, session, entorno_auditoria
):
    """TC-05: Valida permisos por rol en global y por entidad (incl. medico autorizado/ajeno)."""
    lotes_ids = SampleSetService.armar_sample_set_para_muestras_recibidas(
        [entorno_auditoria["muestra_2"].id],
        usuario_id=entorno_auditoria["u_admin"].id,
        origen="usuario",
    )
    ss_id = lotes_ids[0]
    pac_1 = entorno_auditoria["pac_1"]
    pac_2 = entorno_auditoria["pac_2"]
    est_1 = entorno_auditoria["est_1"]
    est_2 = entorno_auditoria["est_2"]

    auditoria_service.registrar_modificacion(
        entidad_tipo=EntidadAuditable.PACIENTE,
        entidad_id=pac_1.id,
        accion=TipoAccionAuditoria.MODIFICACION,
        usuario_id=entorno_auditoria["u_med_1"].id,
        cambios={"telefono": {"anterior": "666", "nuevo": "667"}},
    )
    auditoria_service.registrar_modificacion(
        entidad_tipo=EntidadAuditable.ESTUDIO,
        entidad_id=est_1.id,
        accion=TipoAccionAuditoria.MODIFICACION,
        usuario_id=entorno_auditoria["u_med_1"].id,
        cambios={"observacion": {"anterior": None, "nuevo": "ok"}},
    )
    session.commit()

    # Sin token -> 401
    assert client.get("/api/v1/auditoria/modificaciones").status_code == 401

    # Roles sin acceso -> 403 en global y rutas puntuales
    for u_prohibido in (
        entorno_auditoria["u_pac_1"],
        entorno_auditoria["u_bio"],
        entorno_auditoria["u_trans"],
    ):
        hdr = _auth_header_para(app, u_prohibido)
        assert client.get("/api/v1/auditoria/modificaciones", headers=hdr).status_code == 403
        assert client.get(f"/api/v1/pacientes/{pac_1.id}/modificaciones", headers=hdr).status_code == 403
        assert client.get(f"/api/v1/estudios/{est_1.id}/modificaciones", headers=hdr).status_code == 403
        assert client.get(f"/api/v1/sample-sets/{ss_id}/modificaciones", headers=hdr).status_code == 403

    # Medico 1: autorizado en pac_1 y est_1; denegado en pac_2, est_2 y sample_set
    hdr_m1 = _auth_header_para(app, entorno_auditoria["u_med_1"])
    assert client.get(f"/api/v1/pacientes/{pac_1.id}/modificaciones", headers=hdr_m1).status_code == 200
    assert client.get(f"/api/v1/estudios/{est_1.id}/modificaciones", headers=hdr_m1).status_code == 200
    assert client.get(f"/api/v1/pacientes/{pac_2.id}/modificaciones", headers=hdr_m1).status_code == 403
    assert client.get(f"/api/v1/estudios/{est_2.id}/modificaciones", headers=hdr_m1).status_code == 403
    assert client.get(f"/api/v1/sample-sets/{ss_id}/modificaciones", headers=hdr_m1).status_code == 403
    assert (
        client.get("/api/v1/auditoria/modificaciones?entidad_tipo=sample_set", headers=hdr_m1).status_code
        == 403
    )

    # Consulta global de medico 1 solo ve sus entidades (excluye est_2 y sample_set)
    resp_global_m1 = client.get("/api/v1/auditoria/modificaciones", headers=hdr_m1)
    assert resp_global_m1.status_code == 200
    items_m1 = resp_global_m1.get_json()["data"]["items"]
    assert all(i["entidad_tipo"] != "sample_set" for i in items_m1)
    assert all(
        (i["entidad_tipo"] == "paciente" and i["entidad_id"] == pac_1.id)
        or (i["entidad_tipo"] == "estudio" and i["entidad_id"] == est_1.id)
        for i in items_m1
    )

    # Admin general y Gerente medico acceden a todo
    for u_top in (entorno_auditoria["u_admin_gen"], entorno_auditoria["u_gerente"]):
        hdr_top = _auth_header_para(app, u_top)
        assert client.get("/api/v1/auditoria/modificaciones", headers=hdr_top).status_code == 200
        assert client.get(f"/api/v1/sample-sets/{ss_id}/modificaciones", headers=hdr_top).status_code == 200


def test_tc06_inmutabilidad_filtros_paginacion_y_errores(
    app, client, session, entorno_auditoria
):
    """TC-06: Solo GET permitido; filtros, paginacion, 404 y 422 funcionan correctamente."""
    hdr_admin = _auth_header_para(app, entorno_auditoria["u_admin"])
    pac_1 = entorno_auditoria["pac_1"]
    est_1 = entorno_auditoria["est_1"]

    # Inmutabilidad: sin rutas POST/PUT/PATCH/DELETE
    for ruta in (
        "/api/v1/auditoria/modificaciones",
        f"/api/v1/pacientes/{pac_1.id}/modificaciones",
        f"/api/v1/estudios/{est_1.id}/modificaciones",
        "/api/v1/sample-sets/1/modificaciones",
    ):
        assert client.post(ruta, headers=hdr_admin, json={}).status_code == 405
        assert client.put(ruta, headers=hdr_admin, json={}).status_code == 405
        assert client.patch(ruta, headers=hdr_admin, json={}).status_code == 405
        assert client.delete(ruta, headers=hdr_admin).status_code == 405

    # Entidades inexistentes -> 404
    assert client.get("/api/v1/sample-sets/99999/modificaciones", headers=hdr_admin).status_code == 404
    assert client.get("/api/v1/pacientes/99999/modificaciones", headers=hdr_admin).status_code == 404
    assert client.get("/api/v1/estudios/99999/modificaciones", headers=hdr_admin).status_code == 404

    # Filtros invalidos -> 422
    assert (
        client.get(
            "/api/v1/auditoria/modificaciones?desde=2026-12-10&hasta=2026-12-01",
            headers=hdr_admin,
        ).status_code
        == 422
    )
    assert (
        client.get("/api/v1/auditoria/modificaciones?entidad_tipo=invalida", headers=hdr_admin).status_code
        == 422
    )
    assert (
        client.get("/api/v1/auditoria/modificaciones?page_size=200", headers=hdr_admin).status_code
        == 422
    )

    # Generar 3 registros y probar paginacion y filtro por accion/origen
    for idx in range(3):
        auditoria_service.registrar_modificacion(
            entidad_tipo=EntidadAuditable.ESTUDIO,
            entidad_id=est_1.id,
            accion=TipoAccionAuditoria.MODIFICACION,
            usuario_id=entorno_auditoria["u_admin"].id,
            origen="usuario" if idx < 2 else "cron_sistema",
            cambios={"nota": {"anterior": None, "nuevo": f"n{idx}"}},
        )
    session.commit()

    resp_p1 = client.get(
        "/api/v1/auditoria/modificaciones?entidad_tipo=estudio&page=1&page_size=2",
        headers=hdr_admin,
    )
    assert resp_p1.status_code == 200
    d1 = resp_p1.get_json()["data"]
    assert d1["total"] == 3
    assert len(d1["items"]) == 2
    assert d1["page"] == 1
    assert d1["page_size"] == 2

    resp_cron = client.get(
        "/api/v1/auditoria/modificaciones?origen=cron_sistema",
        headers=hdr_admin,
    )
    assert resp_cron.status_code == 200
    assert resp_cron.get_json()["data"]["total"] == 1
