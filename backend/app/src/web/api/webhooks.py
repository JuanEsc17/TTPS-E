"""Blueprint de webhooks externos (MercadoPago, Escenario 38)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, jsonify, request
from src.core.services.economia_service import EconomiaService

webhooks_bp = Blueprint("webhooks", __name__, url_prefix="/api/v1/webhooks")


@webhooks_bp.post("/mercadopago")
def webhook_mercadopago() -> tuple[Any, int]:
    """Recibe notificaciones asincronas de MercadoPago autenticadas por firma HMAC."""
    EconomiaService.procesar_webhook_mercadopago(
        headers=request.headers,
        payload=request.get_json(silent=True),
        query_params=request.args,
    )
    return jsonify({"ok": True}), 200
