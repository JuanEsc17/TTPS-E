"""Cliente HTTP para la API de MercadoPago (Checkout Pro y Webhooks, Escenario 38)."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import httpx

from ._base import ejecutar_peticion
from .exceptions import ClienteServicioError, ClienteValidacionError

BASE_URL_DEFAULT = "https://api.mercadopago.com"
_CENTAVO = Decimal("0.01")
_PAYMENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class MercadoPagoClient:
    """Cliente REST (httpx) para Checkout Pro, consulta de pagos y firma HMAC de webhooks."""

    def __init__(
        self,
        base_url: str | None = None,
        access_token: str | None = None,
        webhook_secret: str | None = None,
        timeout: float = 8.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.environ.get("MERCADOPAGO_BASE_URL") or BASE_URL_DEFAULT
        ).rstrip("/")
        self.access_token = (
            access_token
            if access_token is not None
            else os.environ.get("MERCADOPAGO_ACCESS_TOKEN", "")
        ).strip()
        self.webhook_secret = (
            webhook_secret
            if webhook_secret is not None
            else os.environ.get("MERCADOPAGO_WEBHOOK_SECRET", "")
        ).strip()
        self.timeout = timeout
        self._client = client or httpx.Client(timeout=self.timeout)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    def _peticion(self, metodo: str, ruta: str, **kwargs: Any) -> httpx.Response:
        return ejecutar_peticion(
            self._client,
            "API MercadoPago",
            metodo,
            f"{self.base_url}/{ruta.lstrip('/')}",
            headers=self._headers(),
            **kwargs,
        )

    def crear_preferencia(
        self,
        *,
        titulo: str,
        monto: Decimal | float,
        external_reference: str,
        notification_url: str,
        back_urls: Mapping[str, str],
        item_id: str | None = None,
    ) -> dict[str, str]:
        """Crea una preferencia en Checkout Pro (POST /checkout/preferences)."""
        titulo_limpio = (titulo or "").strip()
        referencia_limpia = (external_reference or "").strip()
        if not titulo_limpio or not referencia_limpia:
            raise ClienteValidacionError("titulo y external_reference son obligatorios.")
        try:
            monto_decimal = Decimal(str(monto)).quantize(_CENTAVO, rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError) as exc:
            raise ClienteValidacionError("El monto de la preferencia no es valido.") from exc
        if monto_decimal <= 0:
            raise ClienteValidacionError("El monto de la preferencia debe ser mayor a cero.")

        urls_retorno = {k: str(v).strip() for k, v in back_urls.items() if str(v).strip()}
        payload: dict[str, Any] = {
            "items": [
                {
                    "id": (item_id or referencia_limpia)[:256],
                    "title": titulo_limpio[:256],
                    "quantity": 1,
                    "currency_id": "ARS",
                    "unit_price": float(monto_decimal),
                }
            ],
            "external_reference": referencia_limpia,
            "payment_methods": {"installments": 1},
            "back_urls": urls_retorno,
        }
        if notification_url and notification_url.strip():
            notif = notification_url.strip()
            # Fuerza formato Webhook (con header x-signature) en lugar de IPN legado
            if "source_news=" not in notif:
                notif = f"{notif}{'&' if '?' in notif else '?'}source_news=webhooks"
            payload["notification_url"] = notif
        # MercadoPago rechaza auto_return si back_urls.success es http://localhost
        if urls_retorno.get("success", "").startswith("https://"):
            payload["auto_return"] = "approved"

        resp = self._peticion("POST", "/checkout/preferences", json=payload)
        datos = resp.json()
        pref_id = str(datos.get("id") or "").strip()
        init_point = str(datos.get("init_point") or datos.get("sandbox_init_point") or "").strip()
        if not pref_id or not init_point:
            raise ClienteServicioError(
                "Respuesta incompleta de API MercadoPago al crear preferencia.",
                codigo_http=resp.status_code,
                respuesta=datos,
            )
        return {"id": pref_id, "init_point": init_point}

    def obtener_pago(self, payment_id: str | int) -> dict[str, str]:
        """Consulta el estado verificado de un pago (GET /v1/payments/{payment_id})."""
        pid = str(payment_id).strip()
        if not _PAYMENT_ID_RE.fullmatch(pid):
            raise ClienteValidacionError("El payment_id de MercadoPago no es valido.")

        resp = self._peticion("GET", f"/v1/payments/{pid}")
        datos = resp.json()
        return {
            "id": str(datos.get("id") or pid),
            "status": str(datos.get("status") or ""),
            "status_detail": str(datos.get("status_detail") or ""),
            "external_reference": str(datos.get("external_reference") or ""),
        }

    def validar_firma(self, headers: Mapping[str, str], data_id: str | None) -> bool:
        """Valida HMAC-SHA256 del header x-signature usando MERCADOPAGO_WEBHOOK_SECRET."""
        if not self.webhook_secret:
            return False

        encabezados = {k.lower(): str(v) for k, v in headers.items()}
        firma_cruda = encabezados.get("x-signature", "").strip()
        if not firma_cruda:
            return False

        partes_firma: dict[str, str] = {}
        for segmento in firma_cruda.split(","):
            if "=" not in segmento:
                continue
            clave, valor = segmento.split("=", 1)
            partes_firma[clave.strip().lower()] = valor.strip()

        ts = partes_firma.get("ts", "")
        v1 = partes_firma.get("v1", "").lower()
        if not ts or not v1:
            return False

        data_id_limpio = str(data_id).strip() if data_id is not None else ""
        request_id = encabezados.get("x-request-id", "").strip()

        segmentos_manifest: list[str] = []
        if data_id_limpio:
            segmentos_manifest.append(f"id:{data_id_limpio.lower()};")
        if request_id:
            segmentos_manifest.append(f"request-id:{request_id};")
        segmentos_manifest.append(f"ts:{ts};")
        manifest = "".join(segmentos_manifest)

        esperada = hmac.new(
            self.webhook_secret.encode("utf-8"),
            manifest.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(esperada, v1)
