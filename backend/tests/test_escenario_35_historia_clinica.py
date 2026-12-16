"""Tests de aceptacion para Escenario 35: Grabar la historia clinica."""
from datetime import date
from io import BytesIO

import httpx
import pytest
from src.clients.exceptions import ClienteConexionError, ClienteTimeoutError
from src.clients.transcriptor_client import TranscriptorClient
from src.core.models import (
    Medico,
    Paciente,
    PacienteMedicoAutorizado,
    Patologia,
    Rol,
    Usuario,
)
from src.core.services import paciente_service
from src.core.services.seguridad import (
    SCOPE_ACCESO_COMPLETO,
    emitir_token,
    hashear_password,
)


def _seed_e35(app, session):
    med_user = Usuario(
        email="dr.e35@hospital.org",
        password_hash=hashear_password("Medico123!"),
        rol=Rol.MEDICO,
        nombre="Sofia",
        apellido="Castro",
        telefono="2214007788",
        debe_cambiar_password=False,
    )
    pac_user = Usuario(
        email="pac.e35@example.com",
        password_hash=hashear_password("ClaveTemp1"),
        rol=Rol.PACIENTE,
        nombre="Tomas",
        apellido="Ruiz",
        telefono="2215007788",
        debe_cambiar_password=True,
    )
    session.add_all([med_user, pac_user])
    session.flush()

    medico = Medico(usuario_id=med_user.id, matricula="MP-3500")
    pat = Patologia(nombre="Fabry", descripcion="Fabry")
    session.add_all([medico, pat])
    session.flush()

    paciente = Paciente(
        usuario_id=pac_user.id,
        medico_id=medico.id,
        dni="41222333",
        fecha_nacimiento=date(1996, 2, 20),
        diagnostico_presuntivo_id=pat.id,
        historia_clinica="Texto previo.",
        tipo_sospecha="clinica",
    )
    session.add(paciente)
    session.commit()

    token = emitir_token(
        app.config["SECRET_KEY"],
        usuario_id=med_user.id,
        rol=Rol.MEDICO.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    return token, paciente


def test_e35_audio_vacio_rechaza_422(app, client, session):
    token, _ = _seed_e35(app, session)
    resp = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token}"},
        data={"audio": (BytesIO(b""), "vacio.webm", "audio/webm")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "AUDIO_VACIO"


def test_e35_formato_no_soportado_rechaza_415(app, client, session):
    token, _ = _seed_e35(app, session)
    resp = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token}"},
        data={"audio": (BytesIO(b"%PDF-1.4"), "doc.pdf", "application/pdf")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 415
    assert resp.get_json()["code"] == "FORMATO_AUDIO_NO_SOPORTADO"


def test_e35_rol_no_autorizado_rechaza_403(app, client, session):
    _, paciente = _seed_e35(app, session)
    token_pac = emitir_token(
        app.config["SECRET_KEY"],
        usuario_id=paciente.usuario_id,
        rol=Rol.PACIENTE.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )
    resp = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token_pac}"},
        data={"audio": (BytesIO(b"fake-audio"), "nota.webm", "audio/webm")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 403


def test_e35_transcribir_para_alta_sin_paciente_id(app, client, session, monkeypatch):
    token, _ = _seed_e35(app, session)

    class _FakeTranscriptor:
        def transcribir(self, **kwargs):
            return "Paciente con acroparestesias desde la infancia."

    monkeypatch.setattr(paciente_service, "TranscriptorClient", _FakeTranscriptor)

    resp = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token}"},
        data={"audio": (BytesIO(b"fake-audio-bytes"), "nota.webm", "audio/webm")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["guardado_en_bd"] is False
    assert "acroparestesias" in data["historia_clinica"]


def test_e35_transcribir_y_guardar_en_paciente_existente(app, client, session, monkeypatch):
    token, paciente = _seed_e35(app, session)

    class _FakeTranscriptor:
        def transcribir(self, **kwargs):
            return "Historia clinica actualizada por voz."

    monkeypatch.setattr(paciente_service, "TranscriptorClient", _FakeTranscriptor)

    resp = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token}"},
        data={
            "audio": (BytesIO(b"fake-audio-bytes"), "nota.webm", "audio/webm"),
            "paciente_id": str(paciente.id),
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    assert resp.get_json()["data"]["guardado_en_bd"] is True

    session.refresh(paciente)
    assert paciente.historia_clinica == "Historia clinica actualizada por voz."


def test_e35_audio_sin_voz_rechaza_422_sin_sobrescribir(app, client, session, monkeypatch):
    token, paciente = _seed_e35(app, session)

    class _FakeSilencio:
        def transcribir(self, **kwargs):
            return "    "

    monkeypatch.setattr(paciente_service, "TranscriptorClient", _FakeSilencio)

    resp = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token}"},
        data={
            "audio": (BytesIO(b"silencio"), "nota.webm", "audio/webm"),
            "paciente_id": str(paciente.id),
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "AUDIO_SIN_VOZ_DETECTADA"
    session.refresh(paciente)
    assert paciente.historia_clinica == "Texto previo."


def test_e35_timeout_transcriptor_retorna_504(app, client, session, monkeypatch):
    token, _ = _seed_e35(app, session)

    class _FakeTimeout:
        def transcribir(self, **kwargs):
            raise ClienteTimeoutError("Timeout agotado")

    monkeypatch.setattr(paciente_service, "TranscriptorClient", _FakeTimeout)

    resp = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token}"},
        data={"audio": (BytesIO(b"audio"), "nota.webm", "audio/webm")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 504
    body = resp.get_json()
    assert body["code"] == "TRANSCRIPTOR_TIMEOUT"
    assert body["retryable"] is True


def test_e35_paciente_ajeno_rechaza_403_y_medico_autorizado_puede_editar(
    app, client, session, monkeypatch
):
    _, paciente = _seed_e35(app, session)

    otro_user = Usuario(
        email="otro.dr@hospital.org",
        password_hash=hashear_password("Medico123!"),
        rol=Rol.MEDICO,
        nombre="Marcos",
        apellido="Diaz",
        telefono="2214009999",
        debe_cambiar_password=False,
    )
    session.add(otro_user)
    session.flush()
    otro_medico = Medico(usuario_id=otro_user.id, matricula="MP-3501")
    session.add(otro_medico)
    session.commit()

    token_otro = emitir_token(
        app.config["SECRET_KEY"],
        usuario_id=otro_user.id,
        rol=Rol.MEDICO.value,
        scope=SCOPE_ACCESO_COMPLETO,
        ttl_segundos=3600,
    )

    class _FakeTranscriptor:
        def transcribir(self, **kwargs):
            return "Actualizado por interconsulta."

    monkeypatch.setattr(paciente_service, "TranscriptorClient", _FakeTranscriptor)

    # Sin autorizacion -> 403 PACIENTE_AJENO
    resp_denegado = client.post(
        "/api/v1/pacientes/historia-clinica/transcribir",
        headers={"Authorization": f"Bearer {token_otro}"},
        data={
            "audio": (BytesIO(b"audio"), "nota.webm", "audio/webm"),
            "paciente_id": str(paciente.id),
        },
        content_type="multipart/form-data",
    )
    assert resp_denegado.status_code == 403
    assert resp_denegado.get_json()["code"] == "PACIENTE_AJENO"

    # Con autorizacion vigente (Req. 2 / spec v1.1) -> 200 OK
    session.add(
        PacienteMedicoAutorizado(
            paciente_id=paciente.id,
            medico_id=otro_medico.id,
            otorgada_por_usuario_id=paciente.usuario_id,
            activa=True,
        )
    )
    session.commit()

    resp_ok = client.patch(
        f"/api/v1/pacientes/{paciente.id}/historia-clinica",
        headers={"Authorization": f"Bearer {token_otro}"},
        json={"historia_clinica": "Actualizado por interconsulta autorizada."},
    )
    assert resp_ok.status_code == 200
    session.refresh(paciente)
    assert paciente.historia_clinica == "Actualizado por interconsulta autorizada."


def test_e35_patch_historia_clinica_directa(app, client, session):
    token, paciente = _seed_e35(app, session)
    resp = client.patch(
        f"/api/v1/pacientes/{paciente.id}/historia-clinica",
        headers={"Authorization": f"Bearer {token}"},
        json={"historia_clinica": "Resumen dictado desde el navegador."},
    )
    assert resp.status_code == 200
    session.refresh(paciente)
    assert paciente.historia_clinica == "Resumen dictado desde el navegador."


def test_transcriptor_client_groq_openai_protocolo_y_reintento():
    llamadas = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        if len(llamadas) == 1:
            return httpx.Response(503, json={"error": "temporalmente saturado"})
        return httpx.Response(200, json={"text": "Paciente con cefalea cronica."})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    cli = TranscriptorClient(
        api_key="gsk_test_key",
        backoff_segundos=0.0,
        client=http_client,
    )
    texto = cli.transcribir(
        audio_bytes=b"bytes-mp4",
        content_type="audio/mp4;codecs=mp4a",
        filename="historia_clinica.webm",
        language="es-AR",
    )
    http_client.close()

    assert texto == "Paciente con cefalea cronica."
    assert len(llamadas) == 2
    req = llamadas[-1]
    assert req.headers["Authorization"] == "Bearer gsk_test_key"
    body = req.content.decode("utf-8", errors="ignore")
    assert 'name="file"; filename="historia_clinica.mp4"' in body
    assert 'name="language"\r\n\r\nes' in body
    assert "whisper-large-v3-turbo" in body


def test_transcriptor_client_timeout_agota_reintentos():
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        raise httpx.ReadTimeout("timeout", request=request)

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    cli = TranscriptorClient(
        api_key="gsk_test_key",
        max_intentos=2,
        backoff_segundos=0.0,
        client=http_client,
    )
    with pytest.raises(ClienteTimeoutError):
        cli.transcribir(audio_bytes=b"abc", content_type="audio/webm")
    http_client.close()
    assert intentos == 2


def test_transcriptor_client_sin_api_key_falla(monkeypatch):
    monkeypatch.delenv("TRANSCRIPTOR_API_KEY", raising=False)
    cli = TranscriptorClient(api_key="")
    with pytest.raises(ClienteConexionError):
        cli.transcribir(audio_bytes=b"abc", content_type="audio/webm")
