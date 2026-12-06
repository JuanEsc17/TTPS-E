"""Tests de aceptacion, seguridad API y resiliencia para Escenario 43: Seguimiento anual por VUS."""
from __future__ import annotations

import logging
import re
import zlib
from datetime import date, datetime
from unittest.mock import MagicMock

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import OperationalError
from src.clients import EmailClient
from src.clients.exceptions import ClienteServicioError
from src.core.database import db
from src.core.models import (
    Analisis,
    AnalisisGen,
    Aviso,
    CanalAviso,
    ClasificacionVariante,
    ConclusionDiagnostica,
    DatosCrudos,
    EntidadAuditable,
    EstadoEstudio,
    Estudio,
    EstudioGen,
    Gen,
    Medico,
    OrigenGen,
    Paciente,
    PacienteMedicoAutorizado,
    Patologia,
    RegistroModificacion,
    Resultado,
    Rol,
    TipoAnalisis,
    Usuario,
    Variante,
    sumar_un_anio,
)
from src.core.repos import bioinformatica_repo
from src.core.services import estudio_service, resultado_service
from src.core.services.seguridad import (
    SCOPE_ACCESO_COMPLETO,
    SCOPE_VERIFICAR_DISPOSITIVO,
    decodificar_token,
    emitir_token,
    hashear_password,
    tokens_revocados,
)

_HASH_CLAVE_TEST = hashear_password("Clave1234")


def _extraer_texto_pdf(pdf_bytes: bytes) -> str:
    """Extrae texto legible de los streams de un PDF generado por fpdf2."""
    partes: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, flags=re.DOTALL):
        crudo = match.group(1)
        try:
            descomprimido = zlib.decompress(crudo)
        except zlib.error:
            descomprimido = crudo
        texto = descomprimido.decode("latin-1", errors="ignore")
        partes.append(texto.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\"))
    return "\n".join(partes)


def _token_para(app, usuario: Usuario, *, scope: str = SCOPE_ACCESO_COMPLETO) -> str:
    return emitir_token(
        str(app.config["SECRET_KEY"]),
        usuario_id=usuario.id,
        rol=usuario.rol.value,
        scope=scope,
        ttl_segundos=3600,
    )


def _headers_para(app, usuario: Usuario, *, scope: str = SCOPE_ACCESO_COMPLETO) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token_para(app, usuario, scope=scope)}"}


@pytest.fixture
def entorno_e43(app, session, tmp_path):
    """Prepara actores de todos los roles, patologias, genes, variantes y estudio base."""
    app.config["STORAGE_DIR"] = str(tmp_path)

    u_bio = Usuario(
        email="bio.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.BIOINFORMATICO,
        nombre="Ariadna",
        apellido="Guarino",
        telefono="1144004301",
    )
    u_medico = Usuario(
        email="medico.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.MEDICO,
        nombre="Juan",
        apellido="Escudero",
        telefono="1144004302",
    )
    u_medico_autorizado = Usuario(
        email="medico.aut.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.MEDICO,
        nombre="Lucia",
        apellido="Ferreyra",
        telefono="1144004303",
    )
    u_medico_ajeno = Usuario(
        email="medico.ajeno.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.MEDICO,
        nombre="Tomas",
        apellido="Ledesma",
        telefono="1144004304",
    )
    u_gerente = Usuario(
        email="gerente.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.GERENTE_MEDICO,
        nombre="Elena",
        apellido="Vidal",
        telefono="1144004305",
    )
    u_paciente = Usuario(
        email="paciente.e43@gmail.com",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.PACIENTE,
        nombre="Sofia",
        apellido="Perez",
        telefono="1144004306",
    )
    u_paciente_otro = Usuario(
        email="paciente.otro.e43@gmail.com",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.PACIENTE,
        nombre="Lucas",
        apellido="Gomez",
        telefono="1144004307",
    )
    u_admin = Usuario(
        email="admin.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.ADMINISTRATIVO,
        nombre="Laura",
        apellido="Diaz",
        telefono="1144004308",
    )
    u_admin_general = Usuario(
        email="admingral.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.ADMIN_GENERAL,
        nombre="Marta",
        apellido="Sosa",
        telefono="1144004309",
    )
    u_transportista = Usuario(
        email="transp.e43@lab.org",
        password_hash=_HASH_CLAVE_TEST,
        rol=Rol.TRANSPORTISTA,
        nombre="Diego",
        apellido="Ruiz",
        telefono="1144004310",
    )
    session.add_all(
        [
            u_bio,
            u_medico,
            u_medico_autorizado,
            u_medico_ajeno,
            u_gerente,
            u_paciente,
            u_paciente_otro,
            u_admin,
            u_admin_general,
            u_transportista,
        ]
    )
    session.flush()

    pat_pompe = Patologia(nombre="Enfermedad de Pompe", descripcion="Glucogenosis tipo II")
    pat_fabry = Patologia(nombre="Enfermedad de Fabry", descripcion="Deficiencia alfa-gal")
    gen_gaa = Gen(simbolo="GAA", nombre="Alpha glucosidase", es_hallazgo_secundario=False)
    gen_gla = Gen(simbolo="GLA", nombre="Galactosidase alpha", es_hallazgo_secundario=False)
    session.add_all([pat_pompe, pat_fabry, gen_gaa, gen_gla])
    session.flush()

    medico = Medico(usuario_id=u_medico.id, matricula="MN-43001")
    medico_autorizado = Medico(usuario_id=u_medico_autorizado.id, matricula="MN-43002")
    medico_ajeno = Medico(usuario_id=u_medico_ajeno.id, matricula="MN-43003")
    gerente = Medico(usuario_id=u_gerente.id, matricula="MN-43004")
    session.add_all([medico, medico_autorizado, medico_ajeno, gerente])
    session.flush()

    paciente = Paciente(
        usuario_id=u_paciente.id,
        medico_id=medico.id,
        dni="43111111",
        fecha_nacimiento=date(1993, 5, 10),
        diagnostico_presuntivo_id=pat_pompe.id,
        historia_clinica="Sospecha clinica de Pompe",
        tipo_sospecha="clinica",
    )
    paciente_otro = Paciente(
        usuario_id=u_paciente_otro.id,
        medico_id=medico_ajeno.id,
        dni="43222222",
        fecha_nacimiento=date(1988, 9, 20),
        diagnostico_presuntivo_id=pat_fabry.id,
        historia_clinica="Sospecha clinica de Fabry",
        tipo_sospecha="clinica",
    )
    session.add_all([paciente, paciente_otro])
    session.flush()

    v_pat = Variante(
        gen_id=gen_gaa.id,
        notacion="c.1935C>A",
        clinvar_id="VCV000004025",
        clasificacion=ClasificacionVariante.PATOGENICA,
    )
    v_vus = Variante(
        gen_id=gen_gaa.id,
        notacion="c.1194+5G>A",
        clinvar_id="VCV000551203",
        clasificacion=ClasificacionVariante.VUS,
    )
    v_ben = Variante(
        gen_id=gen_gaa.id,
        notacion="c.2065G>A",
        clinvar_id="VCV000092611",
        clasificacion=ClasificacionVariante.BENIGNA,
    )
    v_gla_pat = Variante(
        gen_id=gen_gla.id,
        notacion="c.644A>G",
        clinvar_id="VCV000010730",
        clasificacion=ClasificacionVariante.PATOGENICA,
    )
    session.add_all([v_pat, v_vus, v_ben, v_gla_pat])
    session.commit()

    return {
        "u_bio": u_bio,
        "u_medico": u_medico,
        "u_medico_autorizado": u_medico_autorizado,
        "u_medico_ajeno": u_medico_ajeno,
        "u_gerente": u_gerente,
        "u_paciente": u_paciente,
        "u_paciente_otro": u_paciente_otro,
        "u_admin": u_admin,
        "u_admin_general": u_admin_general,
        "u_transportista": u_transportista,
        "medico": medico,
        "medico_autorizado": medico_autorizado,
        "medico_ajeno": medico_ajeno,
        "gerente": gerente,
        "paciente": paciente,
        "paciente_otro": paciente_otro,
        "pat_pompe": pat_pompe,
        "pat_fabry": pat_fabry,
        "gen_gaa": gen_gaa,
        "gen_gla": gen_gla,
        "v_pat": v_pat,
        "v_vus": v_vus,
        "v_ben": v_ben,
        "v_gla_pat": v_gla_pat,
        "tmp_path": tmp_path,
    }


def _crear_estudio_en_analisis(
    session,
    entorno,
    *,
    paciente: Paciente | None = None,
    medico: Medico | None = None,
    patologia: Patologia | None = None,
    gen: Gen | None = None,
) -> tuple[Estudio, Analisis]:
    pac = paciente or entorno["paciente"]
    med = medico or entorno["medico"]
    pat = patologia or entorno["pat_pompe"]
    gen_obj = gen or entorno["gen_gaa"]

    estudio = Estudio(
        paciente_id=pac.id,
        medico_id=med.id,
        patologia_sospechada_id=pat.id,
        estado=EstadoEstudio.EN_ANALISIS_BIOINFORMATICO,
    )
    session.add(estudio)
    session.flush()
    session.add(EstudioGen(estudio_id=estudio.id, gen_id=gen_obj.id, origen=OrigenGen.PATOLOGIA))

    dc_rel = f"storage/datos_crudos/estudio_{estudio.id}.txt"
    dc_fisico = entorno["tmp_path"] / "datos_crudos" / f"estudio_{estudio.id}.txt"
    dc_fisico.parent.mkdir(parents=True, exist_ok=True)
    dc_fisico.write_text("ATCGATCGATCG\n", encoding="utf-8")
    session.add(
        DatosCrudos(
            estudio_id=estudio.id,
            cargado_por_id=entorno["u_admin"].id,
            archivo_path=dc_rel,
        )
    )

    analisis = Analisis(
        estudio_id=estudio.id,
        tipo=TipoAnalisis.INICIAL,
        bioinformatico_id=entorno["u_bio"].id,
    )
    session.add(analisis)
    session.flush()
    session.add(AnalisisGen(analisis_id=analisis.id, gen_id=gen_obj.id))
    session.commit()
    return estudio, analisis


def _crear_estudio_vus_cargado(
    session,
    entorno,
    *,
    paciente: Paciente | None = None,
    medico: Medico | None = None,
    patologia: Patologia | None = None,
    fecha_resultado: datetime = datetime(2026, 11, 17, 14, 0, 0),
    fecha_reevaluacion: date = date(2027, 11, 17),
    estado: EstadoEstudio = EstadoEstudio.RESULTADO_CARGADO,
    estudio_id_forzado: int | None = None,
) -> tuple[Estudio, Analisis, Resultado]:
    pac = paciente or entorno["paciente"]
    med = medico or entorno["medico"]
    pat = patologia or entorno["pat_pompe"]

    kwargs_est = {
        "paciente_id": pac.id,
        "medico_id": med.id,
        "patologia_sospechada_id": pat.id,
        "estado": estado,
        "fecha_reevaluacion_vus": fecha_reevaluacion,
        "created_at": fecha_resultado,
        "updated_at": fecha_resultado,
    }
    if estudio_id_forzado is not None:
        kwargs_est["id"] = estudio_id_forzado

    estudio = Estudio(**kwargs_est)
    session.add(estudio)
    session.flush()

    analisis = Analisis(
        estudio_id=estudio.id,
        tipo=TipoAnalisis.INICIAL,
        bioinformatico_id=entorno["u_bio"].id,
        created_at=fecha_resultado,
    )
    session.add(analisis)
    session.flush()

    resultado = Resultado(
        analisis_id=analisis.id,
        positivo=False,
        diagnostico=ConclusionDiagnostica.VUS,
        fecha_proximo_estudio=fecha_reevaluacion,
        pdf_path=f"storage/resultados/resultado_analisis_{analisis.id}.pdf",
        generado_en=fecha_resultado,
    )
    session.add(resultado)
    session.commit()
    return estudio, analisis, resultado


# ---------------------------------------------------------------------------
# RAMA A (STEP 1): Calculo, persistencia, auditoria, PDF y resolucion posterior
# ---------------------------------------------------------------------------


def test_tc01_diagnostico_vus_calcula_un_anio_audita_loguea_y_expone_en_pdf(
    app, client, session, entorno_e43, monkeypatch, caplog
):
    """TC-01: Variantes [VUS] el 2026-11-17 -> fecha_proximo_estudio y fecha_reevaluacion_vus = 2027-11-17."""
    estudio, analisis = _crear_estudio_en_analisis(session, entorno_e43)
    monkeypatch.setattr(
        resultado_service,
        "ahora_utc_naive",
        lambda: datetime(2026, 11, 17, 11, 0, 0),
    )

    with caplog.at_level(logging.INFO):
        resp = client.post(
            f"/api/bioinformatica/estudios/{estudio.id}/analisis",
            headers=_headers_para(app, entorno_e43["u_bio"]),
            json={"variantes_ids": [entorno_e43["v_vus"].id]},
        )

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["resultado"]["diagnostico"] == ConclusionDiagnostica.VUS.value
    assert body["resultado"]["positivo"] is False
    assert body["resultado"]["fecha_proximo_estudio"] == "2027-11-17"

    session.refresh(estudio)
    assert estudio.fecha_reevaluacion_vus == date(2027, 11, 17)
    res_bd = session.get(Resultado, body["resultado"]["id"])
    assert res_bd is not None
    assert res_bd.diagnostico == ConclusionDiagnostica.VUS
    assert res_bd.positivo is False
    assert res_bd.fecha_proximo_estudio == date(2027, 11, 17)

    # Auditoria en registro_modificaciones
    auditoria = session.scalar(
        select(RegistroModificacion).where(
            RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
            RegistroModificacion.entidad_id == estudio.id,
        )
    )
    assert auditoria is not None
    assert auditoria.cambios["fecha_reevaluacion_vus"] == {
        "anterior": None,
        "nuevo": "2027-11-17",
    }
    assert "VUS" in (auditoria.motivo or "")

    # Log estructurado STEP 1
    assert (
        f"[resultado_service] STEP 1 vus_fecha_anual_guardada estudio_id={estudio.id} fecha=2027-11-17"
        in caplog.text
    )

    # PDF generado incluye recomendacion y fecha a 1 anio
    pdf_fisico = entorno_e43["tmp_path"] / "resultados" / f"resultado_analisis_{analisis.id}.pdf"
    assert pdf_fisico.is_file()
    texto_pdf = _extraer_texto_pdf(pdf_fisico.read_bytes())
    assert "VUS" in texto_pdf
    assert "17/11/2027" in texto_pdf
    assert "2027-11-17" in texto_pdf

    # Tambien visible en listado de estudios del medico
    resp_list = client.get("/api/v1/estudios", headers=_headers_para(app, entorno_e43["u_medico"]))
    assert resp_list.status_code == 200
    estudios_med = resp_list.get_json()["data"]
    assert any(
        e["estudio_id"] == estudio.id and e["fecha_reevaluacion_vus"] == "2027-11-17"
        for e in estudios_med
    )


def test_tc02_anio_bisiesto_29_febrero_calcula_28_febrero_sin_error(
    app, client, session, entorno_e43, monkeypatch
):
    """TC-02: Resultado VUS emitido el 2024-02-29 calcula 2025-02-28 sin lanzar ValueError."""
    assert sumar_un_anio(date(2024, 2, 29)) == date(2025, 2, 28)

    estudio, _ = _crear_estudio_en_analisis(session, entorno_e43)
    monkeypatch.setattr(
        resultado_service,
        "ahora_utc_naive",
        lambda: datetime(2024, 2, 29, 10, 0, 0),
    )

    resp = client.post(
        f"/api/bioinformatica/estudios/{estudio.id}/analisis",
        headers=_headers_para(app, entorno_e43["u_bio"]),
        json={"variantes_ids": [entorno_e43["v_vus"].id]},
    )
    assert resp.status_code == 200
    assert resp.get_json()["resultado"]["fecha_proximo_estudio"] == "2025-02-28"

    session.refresh(estudio)
    assert estudio.fecha_reevaluacion_vus == date(2025, 2, 28)


def test_tc03_vus_y_patogenica_simultaneas_prevalece_positivo(
    app, client, session, entorno_e43
):
    """TC-03: Si coexisten PATOGENICA y VUS prevalece POSITIVO y fecha_proximo_estudio es None."""
    estudio, _ = _crear_estudio_en_analisis(session, entorno_e43)

    resp = client.post(
        f"/api/bioinformatica/estudios/{estudio.id}/analisis",
        headers=_headers_para(app, entorno_e43["u_bio"]),
        json={"variantes_ids": [entorno_e43["v_pat"].id, entorno_e43["v_vus"].id]},
    )
    assert resp.status_code == 200
    res = resp.get_json()["resultado"]
    assert res["diagnostico"] == ConclusionDiagnostica.POSITIVO.value
    assert res["positivo"] is True
    assert res["fecha_proximo_estudio"] is None

    session.refresh(estudio)
    assert estudio.fecha_reevaluacion_vus is None

    # No debe aparecer en la agenda VUS
    resp_agenda = client.get(
        "/api/v1/estudios/seguimiento-vus",
        headers=_headers_para(app, entorno_e43["u_medico"]),
    )
    assert resp_agenda.status_code == 200
    assert resp_agenda.get_json()["data"] == {"total": 0, "items": []}


def test_step1_reanalisis_resuelve_vus_y_limpia_fecha_con_auditoria(
    app, client, session, entorno_e43, monkeypatch
):
    """STEP 1.4: Reanalisis futuro POSITIVO limpia fecha_reevaluacion_vus y lo audita."""
    estudio, _ = _crear_estudio_en_analisis(session, entorno_e43)
    monkeypatch.setattr(
        resultado_service,
        "ahora_utc_naive",
        lambda: datetime(2026, 11, 17, 10, 0, 0),
    )

    # 1) Analisis inicial -> VUS (fija 2027-11-17)
    r1 = client.post(
        f"/api/bioinformatica/estudios/{estudio.id}/analisis",
        headers=_headers_para(app, entorno_e43["u_bio"]),
        json={"variantes_ids": [entorno_e43["v_vus"].id]},
    )
    assert r1.status_code == 200
    session.refresh(estudio)
    assert estudio.fecha_reevaluacion_vus == date(2027, 11, 17)

    # 2) Reanalisis posterior en gen GLA concluye POSITIVO
    r_sol = client.post(
        f"/api/estudios/{estudio.id}/reanalisis",
        headers=_headers_para(app, entorno_e43["u_medico"]),
        json={"genes_ids": [entorno_e43["gen_gla"].id]},
    )
    assert r_sol.status_code == 201
    assert (
        client.post(
            f"/api/bioinformatica/estudios/{estudio.id}/tomar",
            headers=_headers_para(app, entorno_e43["u_bio"]),
        ).status_code
        == 200
    )
    r2 = client.post(
        f"/api/bioinformatica/estudios/{estudio.id}/analisis",
        headers=_headers_para(app, entorno_e43["u_bio"]),
        json={"variantes_ids": [entorno_e43["v_gla_pat"].id]},
    )
    assert r2.status_code == 200
    assert r2.get_json()["resultado"]["diagnostico"] == ConclusionDiagnostica.POSITIVO.value

    session.refresh(estudio)
    assert estudio.fecha_reevaluacion_vus is None

    auditorias = session.scalars(
        select(RegistroModificacion)
        .where(
            RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
            RegistroModificacion.entidad_id == estudio.id,
        )
        .order_by(RegistroModificacion.id.asc())
    ).all()
    assert auditorias[-1].cambios["fecha_reevaluacion_vus"] == {
        "anterior": "2027-11-17",
        "nuevo": None,
    }


def test_step1_rollback_total_si_falla_bd_al_guardar_vus(
    app, client, session, entorno_e43, monkeypatch
):
    """STEP 1 FAILURE(db_error): Rollback completo y limpieza de PDF si falla el commit."""
    estudio, analisis = _crear_estudio_en_analisis(session, entorno_e43)

    def _fallar_commit():
        raise OperationalError("COMMIT", {}, Exception("disk full"))

    monkeypatch.setattr(bioinformatica_repo, "guardar_cambios", _fallar_commit)

    resp = client.post(
        f"/api/bioinformatica/estudios/{estudio.id}/analisis",
        headers=_headers_para(app, entorno_e43["u_bio"]),
        json={"variantes_ids": [entorno_e43["v_vus"].id]},
    )
    assert resp.status_code == 500
    assert resp.get_json()["code"] == "DB_ERROR"

    session.expire_all()
    est_bd = session.get(Estudio, estudio.id)
    assert est_bd is not None
    assert est_bd.estado == EstadoEstudio.EN_ANALISIS_BIOINFORMATICO
    assert est_bd.fecha_reevaluacion_vus is None
    assert session.scalars(select(Resultado)).all() == []
    pdf_huerfano = entorno_e43["tmp_path"] / "resultados" / f"resultado_analisis_{analisis.id}.pdf"
    assert not pdf_huerfano.exists()


# ---------------------------------------------------------------------------
# RAMA B (STEP 2): Agenda GET /api/v1/estudios/seguimiento-vus, RBAC y filtros
# ---------------------------------------------------------------------------


def test_indice_parcial_reevaluacion_vus_existe_en_tabla_estudios(app):
    """Verifica que el indice parcial idx_estudios_reevaluacion_vus esta creado en BD."""
    with app.app_context():
        indices = inspect(db.engine).get_indexes("estudios")
        nombres = {idx["name"] for idx in indices}
        assert "idx_estudios_reevaluacion_vus" in nombres


def test_tc05_visibilidad_agenda_vus_por_rol_y_autorizacion(
    app, client, session, entorno_e43, monkeypatch, caplog
):
    """TC-05: Visibilidad estricta por rol (medico derivante, autorizado, revocado, ajeno, paciente, admins)."""
    monkeypatch.setattr(estudio_service, "hoy_argentina", lambda: date(2027, 11, 1))

    est_p1, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        paciente=entorno_e43["paciente"],
        medico=entorno_e43["medico"],
        patologia=entorno_e43["pat_pompe"],
        fecha_resultado=datetime(2026, 11, 17, 9, 0, 0),
        fecha_reevaluacion=date(2027, 11, 17),  # +16 dias -> proximo_30d
    )
    est_p2, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        paciente=entorno_e43["paciente_otro"],
        medico=entorno_e43["medico_ajeno"],
        patologia=entorno_e43["pat_fabry"],
        fecha_resultado=datetime(2026, 10, 1, 9, 0, 0),
        fecha_reevaluacion=date(2027, 10, 1),  # -31 dias -> vencido
    )
    # Estudio no-VUS (fecha_reevaluacion_vus=None) nunca debe aparecer
    session.add(
        Estudio(
            paciente_id=entorno_e43["paciente"].id,
            medico_id=entorno_e43["medico"].id,
            patologia_sospechada_id=entorno_e43["pat_pompe"].id,
            estado=EstadoEstudio.RESULTADO_CARGADO,
            fecha_reevaluacion_vus=None,
        )
    )
    # Autorizar medico_autorizado sobre paciente 1
    autorizacion = PacienteMedicoAutorizado(
        paciente_id=entorno_e43["paciente"].id,
        medico_id=entorno_e43["medico_autorizado"].id,
        otorgada_por_usuario_id=entorno_e43["u_paciente"].id,
        activa=True,
    )
    session.add(autorizacion)
    session.commit()

    # 1) Medico derivante ve solo su estudio con contrato completo y headers de privacidad
    with caplog.at_level(logging.INFO):
        r_med = client.get(
            "/api/v1/estudios/seguimiento-vus",
            headers=_headers_para(app, entorno_e43["u_medico"]),
        )
    assert r_med.status_code == 200
    assert r_med.headers.get("Cache-Control") == "private, no-store"
    assert r_med.headers.get("X-Content-Type-Options") == "nosniff"
    data_med = r_med.get_json()["data"]
    assert data_med["total"] == 1
    assert data_med["items"][0] == {
        "estudio_id": est_p1.id,
        "paciente_nombre": "Sofia Perez",
        "medico_nombre": "Juan Escudero",
        "patologia": "Enfermedad de Pompe",
        "resultado_fecha": "2026-11-17",
        "fecha_reevaluacion_vus": "2027-11-17",
        "dias_restantes": 16,
        "estado_plazo": "proximo_30d",
    }
    assert "[estudio_service] STEP 2 agenda_vus_consultada rol=medico total=1" in caplog.text

    # 2) Medico autorizado en pacientes_medicos_autorizados ve el estudio de paciente 1
    r_aut = client.get(
        "/api/v1/estudios/seguimiento-vus",
        headers=_headers_para(app, entorno_e43["u_medico_autorizado"]),
    )
    assert r_aut.status_code == 200
    assert [i["estudio_id"] for i in r_aut.get_json()["data"]["items"]] == [est_p1.id]

    # 3) Al revocarse la autorizacion, medico_autorizado deja de ver al paciente 1
    autorizacion.activa = False
    session.commit()
    r_rev = client.get(
        "/api/v1/estudios/seguimiento-vus",
        headers=_headers_para(app, entorno_e43["u_medico_autorizado"]),
    )
    assert r_rev.status_code == 200
    assert r_rev.get_json()["data"] == {"total": 0, "items": []}

    # 4) Gerente medico sin relacion ve lista vacia (no ve pacientes ajenos)
    r_ger = client.get(
        "/api/v1/estudios/seguimiento-vus",
        headers=_headers_para(app, entorno_e43["u_gerente"]),
    )
    assert r_ger.status_code == 200
    assert r_ger.get_json()["data"] == {"total": 0, "items": []}

    # 5) Paciente ve solo sus propios estudios VUS
    r_pac = client.get(
        "/api/v1/estudios/seguimiento-vus",
        headers=_headers_para(app, entorno_e43["u_paciente"]),
    )
    assert r_pac.status_code == 200
    assert [i["estudio_id"] for i in r_pac.get_json()["data"]["items"]] == [est_p1.id]

    # 6) Administrativo y Admin general ven todos ordenados por fecha_reevaluacion_vus ASC
    for usuario_inst in (entorno_e43["u_admin"], entorno_e43["u_admin_general"]):
        r_inst = client.get(
            "/api/v1/estudios/seguimiento-vus",
            headers=_headers_para(app, usuario_inst),
        )
        assert r_inst.status_code == 200
        data_inst = r_inst.get_json()["data"]
        assert data_inst["total"] == 2
        assert [i["estudio_id"] for i in data_inst["items"]] == [est_p2.id, est_p1.id]
        assert data_inst["items"][0]["estado_plazo"] == "vencido"
        assert data_inst["items"][0]["dias_restantes"] == -31


def test_step2_filtros_rango_fechas_estado_plazo_y_query_vacia(
    app, client, session, entorno_e43, monkeypatch
):
    """STEP 2: Filtra por desde, hasta, estado_plazo (vencido/proximo_30d/vigente) y tolera vacios."""
    monkeypatch.setattr(estudio_service, "hoy_argentina", lambda: date(2027, 11, 1))

    e_vencido, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        fecha_resultado=datetime(2026, 11, 1, 10, 0),
        fecha_reevaluacion=date(2027, 11, 1),  # dias_restantes = 0 -> vencido (cumplido hoy)
    )
    e_proximo, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        fecha_resultado=datetime(2026, 12, 1, 10, 0),
        fecha_reevaluacion=date(2027, 12, 1),  # dias_restantes = 30 -> proximo_30d
    )
    e_vigente, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        fecha_resultado=datetime(2026, 12, 2, 10, 0),
        fecha_reevaluacion=date(2027, 12, 2),  # dias_restantes = 31 -> vigente
    )

    headers_admin = _headers_para(app, entorno_e43["u_admin"])

    # Query params vacios (como envia el frontend por defecto)
    r_vacios = client.get(
        "/api/v1/estudios/seguimiento-vus?desde=&hasta=&estado_plazo=",
        headers=headers_admin,
    )
    assert r_vacios.status_code == 200
    assert [i["estudio_id"] for i in r_vacios.get_json()["data"]["items"]] == [
        e_vencido.id,
        e_proximo.id,
        e_vigente.id,
    ]

    # Filtro estado_plazo exacto en bordes 0, 30 y 31 dias
    for plazo, esperado_id in (
        ("vencido", e_vencido.id),
        ("proximo_30d", e_proximo.id),
        ("vigente", e_vigente.id),
    ):
        r = client.get(
            f"/api/v1/estudios/seguimiento-vus?estado_plazo={plazo}",
            headers=headers_admin,
        )
        assert r.status_code == 200
        items = r.get_json()["data"]["items"]
        assert [i["estudio_id"] for i in items] == [esperado_id]
        assert items[0]["estado_plazo"] == plazo

    # Filtro rango [desde, hasta]
    r_rango = client.get(
        "/api/v1/estudios/seguimiento-vus?desde=2027-11-15&hasta=2027-12-01",
        headers=headers_admin,
    )
    assert r_rango.status_code == 200
    assert [i["estudio_id"] for i in r_rango.get_json()["data"]["items"]] == [e_proximo.id]


# ---------------------------------------------------------------------------
# RAMA C (STEP 3): Cron diario, idempotencia, supresion, SMTP y CLI
# ---------------------------------------------------------------------------


def test_tc04_recordatorios_30d_y_cumplimiento_anual_idempotentes_y_cli(
    app, client, session, entorno_e43, caplog
):
    """TC-04: Preaviso 30d y cumplimiento anual emiten 1 set de avisos sin duplicar y exponen CLI."""
    estudio, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        fecha_resultado=datetime(2026, 11, 17, 10, 0),
        fecha_reevaluacion=date(2027, 11, 17),
    )
    mock_email = MagicMock(spec=EmailClient)
    mock_email.enviar_aviso.return_value = {"id": "mail-vus-ok", "estado": "pendiente"}

    # 1) 31 dias antes -> fuera de ventana, no emite nada
    res_antes = estudio_service.procesar_recordatorios_vus(
        fecha_actual=date(2027, 10, 17),
        email_client=mock_email,
    )
    assert res_antes["procesados"] == 0
    assert res_antes["avisos_emitidos"] == 0
    assert mock_email.enviar_aviso.call_count == 0

    # 2) Hito 30 dias previos (2027-10-18) -> 1ra ejecucion emite 2 APP + 2 MAIL y 1 correo
    res_30d_1 = estudio_service.procesar_recordatorios_vus(
        fecha_actual=date(2027, 10, 18),
        email_client=mock_email,
    )
    assert res_30d_1["procesados"] == 1
    assert res_30d_1["preaviso_30d"] == 1
    assert res_30d_1["cumplimiento_anual"] == 0
    assert res_30d_1["avisos_emitidos"] == 4
    assert res_30d_1["correos_enviados"] == 1
    assert res_30d_1["errores"] == []
    assert mock_email.enviar_aviso.call_count == 1
    kwargs_30d = mock_email.enviar_aviso.call_args.kwargs
    assert set(kwargs_30d["destinatarios"]) == {
        entorno_e43["u_paciente"].email,
        entorno_e43["u_medico"].email,
    }
    assert kwargs_30d["idempotency_key"] == f"vus-preaviso_30d-estudio-{estudio.id}-2027-11-17"

    # 2da ejecucion dentro de la ventana de 30d -> idempotente (0 nuevos avisos, 0 mails)
    res_30d_2 = estudio_service.procesar_recordatorios_vus(
        fecha_actual=date(2027, 11, 5),
        email_client=mock_email,
    )
    assert res_30d_2["preaviso_30d"] == 0
    assert res_30d_2["avisos_emitidos"] == 0
    assert mock_email.enviar_aviso.call_count == 1

    # 3) Hito cumplimiento del anio (2027-11-17) -> ejecutado 2 veces, emite exactamente 1 set
    with caplog.at_level(logging.INFO):
        res_anio_1 = estudio_service.procesar_recordatorios_vus(
            fecha_actual=date(2027, 11, 17),
            email_client=mock_email,
        )
    assert res_anio_1["procesados"] == 1
    assert res_anio_1["cumplimiento_anual"] == 1
    assert res_anio_1["avisos_emitidos"] == 4
    assert res_anio_1["correos_enviados"] == 1
    assert mock_email.enviar_aviso.call_count == 2
    assert "[cron_vus] STEP 3 recordatorios_vus procesados=1 avisos_emitidos=4" in caplog.text

    res_anio_2 = estudio_service.procesar_recordatorios_vus(
        fecha_actual=date(2027, 11, 17),
        email_client=mock_email,
    )
    res_anio_3 = estudio_service.procesar_recordatorios_vus(
        fecha_actual=date(2027, 11, 25),
        email_client=mock_email,
    )
    assert res_anio_2["cumplimiento_anual"] == 0
    assert res_anio_2["avisos_emitidos"] == 0
    assert res_anio_3["avisos_emitidos"] == 0
    assert mock_email.enviar_aviso.call_count == 2

    # Total exacto en BD: 4 avisos de preaviso_30d + 4 avisos de cumplimiento_anual = 8
    avisos = session.scalars(select(Aviso)).all()
    assert len(avisos) == 8
    assert all(a.enviado is True and a.enviado_en is not None for a in avisos)

    # Los avisos APP aparecen en GET /api/avisos vinculados al estudio_id
    r_avisos = client.get("/api/avisos", headers=_headers_para(app, entorno_e43["u_paciente"]))
    assert r_avisos.status_code == 200
    avisos_app_pac = r_avisos.get_json()["avisos"]
    assert len(avisos_app_pac) == 2
    assert all(a["estudio_id"] == estudio.id for a in avisos_app_pac)

    # Comando CLI registrado en Flask
    cli_res = app.test_cli_runner().invoke(args=["procesar-recordatorios-vus"])
    assert cli_res.exit_code == 0
    assert "Estudios evaluados:" in cli_res.output


def test_step3_fallo_smtp_aisla_estudio_preserva_app_y_reintenta_sin_duplicar(
    session, entorno_e43, monkeypatch
):
    """STEP 3 FAILURE(smtp_error): Error SMTP no frena otros estudios, deja MAIL pendiente y reintenta."""
    monkeypatch.setattr(resultado_service.time, "sleep", lambda _s: None)

    est_1, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        paciente=entorno_e43["paciente"],
        medico=entorno_e43["medico"],
        fecha_reevaluacion=date(2027, 11, 17),
    )
    _est_2, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        paciente=entorno_e43["paciente_otro"],
        medico=entorno_e43["medico_ajeno"],
        patologia=entorno_e43["pat_fabry"],
        fecha_reevaluacion=date(2027, 11, 17),
    )

    mock_email = MagicMock(spec=EmailClient)

    def _fallar_solo_estudio_1(**kwargs):
        if kwargs.get("referencia") == f"VUS-CUMPLIMIENTO_ANUAL-ESTUDIO-{est_1.id}":
            raise ClienteServicioError("SMTP caido temporalmente", codigo_http=503)
        return {"id": "mail-ok-2", "estado": "pendiente"}

    mock_email.enviar_aviso.side_effect = _fallar_solo_estudio_1

    # Corrida 1: estudio 1 falla SMTP (3 reintentos) pero conserva APP y no detiene estudio 2
    r1 = estudio_service.procesar_recordatorios_vus(
        fecha_actual=date(2027, 11, 17),
        email_client=mock_email,
    )
    assert r1["procesados"] == 2
    assert r1["cumplimiento_anual"] == 2
    assert r1["avisos_emitidos"] == 8
    assert r1["correos_enviados"] == 1
    assert len(r1["errores"]) == 1
    assert r1["errores"][0]["estudio_id"] == est_1.id

    avisos_e1 = session.scalars(
        select(Aviso).where(Aviso.usuario_id == entorno_e43["u_paciente"].id)
    ).all()
    assert len(avisos_e1) == 2
    por_canal_e1 = {a.canal: a for a in avisos_e1}
    assert por_canal_e1[CanalAviso.APP].enviado is True
    assert por_canal_e1[CanalAviso.MAIL].enviado is False

    avisos_e2 = session.scalars(
        select(Aviso).where(Aviso.usuario_id == entorno_e43["u_paciente_otro"].id)
    ).all()
    assert len(avisos_e2) == 2
    assert all(a.enviado is True for a in avisos_e2)

    # Corrida 2: SMTP recuperado -> reintenta solo MAIL pendiente de estudio 1 sin duplicar filas
    mock_email.enviar_aviso.reset_mock()
    mock_email.enviar_aviso.side_effect = None
    mock_email.enviar_aviso.return_value = {"id": "mail-retry-ok", "estado": "pendiente"}

    r2 = estudio_service.procesar_recordatorios_vus(
        fecha_actual=date(2027, 11, 17),
        email_client=mock_email,
    )
    assert r2["avisos_emitidos"] == 0
    assert r2["correos_reintentados"] == 1
    assert r2["errores"] == []
    assert mock_email.enviar_aviso.call_count == 1
    assert len(session.scalars(select(Aviso)).all()) == 8
    assert all(a.enviado is True for a in session.scalars(select(Aviso)).all())


def test_step3_no_colisiona_idempotencia_entre_estudio_1_y_estudio_10(session, entorno_e43):
    """Asegura que el marcador 'Estudio #10' nunca bloquee el recordatorio de 'Estudio #1'."""
    est_1, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        fecha_reevaluacion=date(2027, 11, 17),
        estudio_id_forzado=1,
    )
    est_10, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        patologia=entorno_e43["pat_fabry"],
        fecha_reevaluacion=date(2027, 11, 17),
        estudio_id_forzado=10,
    )
    # Precarga aviso del Estudio #10 antes de correr el cron
    session.add(
        Aviso(
            usuario_id=entorno_e43["u_paciente"].id,
            mensaje=(
                f"Se cumplió 1 año desde su diagnóstico VUS (Estudio #{est_10.id}, reevaluación 2027-11-17). "
                "Ya corresponde realizar el nuevo estudio de reevaluación."
            ),
            canal=CanalAviso.APP,
            enviado=True,
        )
    )
    session.commit()

    res = estudio_service.procesar_recordatorios_vus(fecha_actual=date(2027, 11, 17))
    assert res["procesados"] == 2
    avisos_est_1 = [
        a
        for a in session.scalars(select(Aviso)).all()
        if f"Estudio #{est_1.id}," in a.mensaje
    ]
    assert len(avisos_est_1) == 4


def test_tc06_suprime_recordatorio_si_hay_nuevo_estudio_misma_patologia_o_reanalisis(
    session, entorno_e43
):
    """TC-06: Omite recordatorio si ya existe nuevo Estudio posterior (misma patologia) o reanalisis."""
    # Caso A: Estudio VUS con nuevo estudio posterior para la MISMA patologia -> suprime
    est_suprimido, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        paciente=entorno_e43["paciente"],
        medico=entorno_e43["medico"],
        patologia=entorno_e43["pat_pompe"],
        fecha_resultado=datetime(2026, 11, 17, 10, 0),
        fecha_reevaluacion=date(2027, 11, 17),
    )
    session.add(
        Estudio(
            paciente_id=entorno_e43["paciente"].id,
            medico_id=entorno_e43["medico"].id,
            patologia_sospechada_id=entorno_e43["pat_pompe"].id,
            estado=EstadoEstudio.CREADO,
            created_at=datetime(2027, 10, 1, 10, 0),
            updated_at=datetime(2027, 10, 1, 10, 0),
        )
    )

    # Caso B: Estudio VUS en reanalisis en curso -> suprime
    est_reanalisis, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        paciente=entorno_e43["paciente_otro"],
        medico=entorno_e43["medico_ajeno"],
        patologia=entorno_e43["pat_fabry"],
        fecha_resultado=datetime(2026, 11, 17, 10, 0),
        fecha_reevaluacion=date(2027, 11, 17),
        estado=EstadoEstudio.EN_ANALISIS_BIOINFORMATICA,
    )
    session.add(
        Analisis(
            estudio_id=est_reanalisis.id,
            tipo=TipoAnalisis.REANALISIS,
            solicitado_por_id=entorno_e43["medico_ajeno"].id,
        )
    )

    # Caso C: Estudio VUS de otra patologia (Fabry) para paciente 1 -> NO debe suprimirse
    # (el nuevo estudio creado en Caso A era de Pompe, no de Fabry)
    est_distinta_pat, _, _ = _crear_estudio_vus_cargado(
        session,
        entorno_e43,
        paciente=entorno_e43["paciente"],
        medico=entorno_e43["medico"],
        patologia=entorno_e43["pat_fabry"],
        fecha_resultado=datetime(2026, 11, 17, 10, 0),
        fecha_reevaluacion=date(2027, 11, 17),
    )
    session.commit()

    res = estudio_service.procesar_recordatorios_vus(fecha_actual=date(2027, 11, 17))
    assert res["procesados"] == 1
    assert res["omitidos"] == 1
    assert res["cumplimiento_anual"] == 1

    avisos = session.scalars(select(Aviso)).all()
    assert len(avisos) == 4
    assert all(f"Estudio #{est_distinta_pat.id}" in a.mensaje for a in avisos)
    assert all(f"Estudio #{est_suprimido.id}" not in a.mensaje for a in avisos)
    assert all(f"Estudio #{est_reanalisis.id}" not in a.mensaje for a in avisos)


# ---------------------------------------------------------------------------
# SEGURIDAD API (OWASP): AuthN, AuthZ, scopes, validacion de entrada e inyeccion
# ---------------------------------------------------------------------------


def test_seguridad_api_seguimiento_vus_autenticacion_roles_y_validacion(
    app, client, session, entorno_e43
):
    """Valida 401 sin token/revocado, 403 roles bloqueados/scope/password y 400 en filtros invalidos."""
    url = "/api/v1/estudios/seguimiento-vus"

    # 401: sin token y token invalido
    assert client.get(url).status_code == 401
    assert (
        client.get(url, headers={"Authorization": "Bearer token.falso.123"}).status_code == 401
    )

    # 401: token revocado
    tok = _token_para(app, entorno_e43["u_medico"])
    payload = decodificar_token(tok, str(app.config["SECRET_KEY"]))
    tokens_revocados.revocar(payload["jti"], payload["exp"])
    r_rev = client.get(url, headers={"Authorization": f"Bearer {tok}"})
    assert r_rev.status_code == 401
    assert r_rev.get_json()["code"] == "SESION_CERRADA_O_INVALIDA"

    # 403: roles no autorizados (Transportista y Bioinformatico)
    for usuario_bloq in (entorno_e43["u_transportista"], entorno_e43["u_bio"]):
        r_forb = client.get(url, headers=_headers_para(app, usuario_bloq))
        assert r_forb.status_code == 403
        assert r_forb.get_json()["code"] == "ROL_NO_AUTORIZADO"

    # 403: scope restringido (maquina no verificada)
    r_scope = client.get(
        url,
        headers=_headers_para(app, entorno_e43["u_paciente"], scope=SCOPE_VERIFICAR_DISPOSITIVO),
    )
    assert r_scope.status_code == 403
    assert r_scope.get_json()["code"] == "DISPOSITIVO_NO_VERIFICADO"

    # 403: usuario con cambio de contrasena inicial pendiente
    u_pac = entorno_e43["u_paciente"]
    u_pac.debe_cambiar_password = True
    session.commit()
    r_pwd = client.get(url, headers=_headers_para(app, u_pac))
    assert r_pwd.status_code == 403
    assert r_pwd.get_json()["code"] == "DEBE_CAMBIAR_PASSWORD_INICIAL"
    u_pac.debe_cambiar_password = False
    session.commit()

    # 400: filtros malformados, rango invertido e intentos de SQL injection
    headers_admin = _headers_para(app, entorno_e43["u_admin"])
    casos_invalidos = [
        "?desde=2027-02-30",
        "?hasta=no-es-fecha",
        "?desde=2027-12-01&hasta=2027-01-01",
        "?estado_plazo=desconocido",
        "?estado_plazo=' OR 1=1 --",
        "?desde=2027-01-01'; DROP TABLE estudios; --",
    ]
    for qs in casos_invalidos:
        r_bad = client.get(f"{url}{qs}", headers=headers_admin)
        assert r_bad.status_code == 400, f"Debio rechazar query invalida: {qs}"
        body_bad = r_bad.get_json()
        assert body_bad["ok"] is False
        assert body_bad["code"] == "DATOS_INVALIDOS"
