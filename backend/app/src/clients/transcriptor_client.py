"""Cliente HTTP para el servicio externo de transcripcion de audio (Escenario 35).

Usa el protocolo OpenAI-compatible (/audio/transcriptions), por defecto apuntando
a Groq Whisper (whisper-large-v3-turbo) y configurable via variables de entorno.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import httpx

from src.clients._base import extraer_mensaje_error
from src.clients.exceptions import (
    ClienteAutenticacionError,
    ClienteConexionError,
    ClienteServicioError,
    ClienteTimeoutError,
    ClienteValidacionError,
)

_GROQ_TRANSCRIPTIONS_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_DEFAULT_MODEL = "whisper-large-v3-turbo"
_EXTENSION_POR_MIME = {
    "audio/webm": ".webm",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".mp4",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/ogg": ".ogg",
}


def _normalizar_nombre_archivo(filename: str, mime_base: str) -> str:
    """Asegura que la extension coincida con el MIME (Groq/OpenAI valida por sufijo)."""
    ext_esperada = _EXTENSION_POR_MIME.get(mime_base, ".webm")
    stem = Path(filename or "historia_clinica").stem or "historia_clinica"
    return f"{stem}{ext_esperada}"


class TranscriptorClient:
    """Envia grabaciones de audio a una API ASR OpenAI-compatible (Groq/OpenAI)."""

    def __init__(
        self,
        api_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 15.0,
        max_intentos: int = 2,
        backoff_segundos: float = 1.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_url = (
            api_url
            or os.environ.get("TRANSCRIPTOR_API_URL")
            or _GROQ_TRANSCRIPTIONS_URL
        ).strip()
        self.api_key = (
            api_key if api_key is not None else os.environ.get("TRANSCRIPTOR_API_KEY", "")
        ).strip()
        self.model = (
            model or os.environ.get("TRANSCRIPTOR_MODEL") or _DEFAULT_MODEL
        ).strip()
        self.timeout = timeout
        self.max_intentos = max(1, max_intentos)
        self.backoff_segundos = backoff_segundos
        self._client = client

    def _enviar_peticion(
        self,
        http_client: httpx.Client,
        *,
        audio_bytes: bytes,
        mime_base: str,
        nombre_archivo: str,
        idioma_iso: str,
    ) -> httpx.Response:
        return http_client.post(
            self.api_url,
            headers={"Authorization": f"Bearer {self.api_key}"},
            files={"file": (nombre_archivo, audio_bytes, mime_base)},
            data={
                "model": self.model,
                "language": idioma_iso,
                "response_format": "json",
            },
        )

    def transcribir(
        self,
        *,
        audio_bytes: bytes,
        content_type: str,
        filename: str = "historia_clinica.webm",
        language: str = "es-AR",
    ) -> str:
        if not self.api_key:
            raise ClienteConexionError(
                "No hay una API key de transcripcion configurada (TRANSCRIPTOR_API_KEY)."
            )

        mime_base = (content_type or "audio/webm").split(";", 1)[0].strip().lower()
        nombre_archivo = _normalizar_nombre_archivo(filename, mime_base)
        # Groq/OpenAI exigen ISO-639-1 ("es"), no locale ("es-AR").
        idioma_iso = (language or "es").split("-", 1)[0].strip().lower() or "es"

        cliente_propio = self._client is None
        http_client = self._client or httpx.Client(timeout=self.timeout)
        try:
            for intento in range(1, self.max_intentos + 1):
                ultimo_intento = intento >= self.max_intentos
                try:
                    resp = self._enviar_peticion(
                        http_client,
                        audio_bytes=audio_bytes,
                        mime_base=mime_base,
                        nombre_archivo=nombre_archivo,
                        idioma_iso=idioma_iso,
                    )
                except httpx.TimeoutException as exc:
                    if not ultimo_intento:
                        time.sleep(self.backoff_segundos)
                        continue
                    raise ClienteTimeoutError(
                        f"El transcriptor excedio el tiempo limite ({self.timeout}s)."
                    ) from exc
                except httpx.RequestError as exc:
                    if not ultimo_intento:
                        time.sleep(self.backoff_segundos)
                        continue
                    raise ClienteConexionError(
                        f"Error de conexion con el transcriptor: {exc}"
                    ) from exc

                if resp.status_code == 429 or resp.status_code >= 500:
                    if not ultimo_intento:
                        time.sleep(self.backoff_segundos)
                        continue
                    raise ClienteServicioError(
                        f"Error del servicio transcriptor ({resp.status_code}).",
                        codigo_http=resp.status_code,
                        respuesta=resp.text,
                    )

                if resp.status_code in (401, 403):
                    raise ClienteAutenticacionError(
                        f"Credenciales invalidas para el transcriptor ({resp.status_code}).",
                        codigo_http=resp.status_code,
                        respuesta=resp.text,
                    )

                if resp.status_code in (400, 413, 415, 422):
                    try:
                        detalle = extraer_mensaje_error(resp.json(), resp.text)
                    except ValueError:
                        detalle = resp.text
                    raise ClienteValidacionError(
                        f"El transcriptor no pudo procesar el audio: {detalle}",
                        codigo_http=resp.status_code,
                        respuesta=resp.text,
                    )

                if not resp.is_success:
                    raise ClienteServicioError(
                        f"Error inesperado del transcriptor ({resp.status_code}).",
                        codigo_http=resp.status_code,
                        respuesta=resp.text,
                    )

                datos = resp.json()
                return str(datos.get("text") or datos.get("texto") or "").strip()

            raise ClienteServicioError("No se pudo completar la transcripcion de audio.")
        finally:
            if cliente_propio:
                http_client.close()
