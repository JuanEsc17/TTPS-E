"""Backend con fakes de cupones/MercadoPago/mail para probar a mano el Escenario 06.

Uso (desde backend/):
  poetry run python scripts/dev_pagos.py servir                -> backend en :5000 con fakes
  poetry run python scripts/dev_pagos.py aprobar <estudio_id>  -> simula el webhook "approved" de la cuota 1
  poetry run python scripts/dev_pagos.py rechazar <estudio_id> -> simula el webhook "rejected" de la cuota 1

Solo para desarrollo: no se importa desde la app.
"""
from __future__ import annotations

import sys
from datetime import datetime

from sqlalchemy import select
from src import create_app
from src.core.database import db
from src.core.models import Cupon, EstadoCuota, EstadoPago, Estudio
from src.core.repos.economia_repo import EconomiaRepo
from src.core.services.economia_service import EconomiaService

FRONTEND_URL = "http://localhost:5173"


class CuponesFake:
    """Toma como vigentes en la 'API' a los cupones locales no usados (los del seed)."""

    def listar_cupones(self, estado=None, medico_id=None, gerente_id=None, limit=20, offset=0):
        codigos = db.session.scalars(select(Cupon.codigo).where(Cupon.usado.is_(False))).all()
        items = [{"codigo_cupon": c} for c in codigos]
        return {"items": items[offset:offset + limit], "total": len(items), "limit": limit, "offset": offset}

    def canjear_cupon(self, paciente_id, codigo):
        print(f"[fake cupones] cupon canjeado para paciente_id={paciente_id}")
        return True


class EmailFake:
    def enviar_aviso(self, **kwargs):
        print(f"[fake mail] aviso enviado referencia={kwargs.get('referencia')}")
        return {}


def checkout_fake(cuota):
    """En lugar de MercadoPago, vuelve directo a la pantalla de retorno como si hubiera aprobado."""
    estudio_id = cuota.pago.presupuesto.estudio_id
    cuota.mp_preference_id = f"fake-pref-{cuota.id}"
    return {
        "mp_preference_id": cuota.mp_preference_id,
        "init_point": f"/paciente/estudios/{estudio_id}/pago/retorno?status=approved",
    }


def _crear_app_con_fakes():
    app = create_app()
    app.config["CUPONES_CLIENT"] = CuponesFake()
    app.config["EMAIL_CLIENT"] = EmailFake()
    EconomiaService.generar_checkout_cuota = staticmethod(checkout_fake)
    return app


def _pago_y_cuota_1(estudio_id: int):
    estudio = db.session.get(Estudio, estudio_id)
    if estudio is None or estudio.presupuesto is None:
        sys.exit(f"El estudio #{estudio_id} no existe o no tiene presupuesto.")
    pago = EconomiaRepo.obtener_pago_vigente(estudio.presupuesto.id)
    if pago is None:
        sys.exit(f"El estudio #{estudio_id} no tiene un pago vigente. Inicialo desde la pantalla.")
    cuota = next(c for c in pago.cuotas if c.numero_cuota == 1)
    if cuota.estado == EstadoCuota.PAGADA:
        sys.exit(f"La cuota 1 del pago #{pago.id} ya estaba pagada.")
    return pago, cuota


def aprobar(estudio_id: int) -> None:
    app = _crear_app_con_fakes()
    with app.app_context():
        pago, cuota = _pago_y_cuota_1(estudio_id)
        cuota.estado = EstadoCuota.PAGADA
        cuota.pagada_en = datetime.now()
        cuota.mp_payment_id = f"fake-pay-{cuota.id}"
        pago.mp_payment_id = cuota.mp_payment_id
        pago.estado = EstadoPago.PAGADO if pago.cantidad_cuotas == 1 else EstadoPago.PARCIAL
        EconomiaService.confirmar_primera_cuota(pago, cuota)
        db.session.commit()
        print(f"Pago #{pago.id} aprobado -> {pago.estado.value}. Ya puede sacar turno.")


def rechazar(estudio_id: int) -> None:
    app = _crear_app_con_fakes()
    with app.app_context():
        pago, cuota = _pago_y_cuota_1(estudio_id)
        cuota.estado = EstadoCuota.RECHAZADA
        cuota.mp_status_detail = "cc_rejected_other_reason"
        pago.estado = EstadoPago.RECHAZADO
        db.session.commit()
        print(f"Pago #{pago.id} rechazado. El paciente puede reintentar desde la pantalla.")


if __name__ == "__main__":
    comando = sys.argv[1] if len(sys.argv) > 1 else ""
    if comando == "servir":
        _crear_app_con_fakes().run(host="127.0.0.1", port=5000)
    elif comando in ("aprobar", "rechazar") and len(sys.argv) == 3 and sys.argv[2].isdigit():
        (aprobar if comando == "aprobar" else rechazar)(int(sys.argv[2]))
    else:
        sys.exit(__doc__)