"""Seed de demo del flujo economico (Escenarios 03, 04, 05, 06, 22, 29, 30, 31 y 39).

Parte del seed de demo (`seed_demo_flujo_completo.py`): reconstruye la BD limpia con 1 usuario
por rol y los 2 pacientes de la demo, y encima carga 4 pacientes para mostrar el flujo economico:

  1) paciente.particular@lab.com  Estudio Creado SIN presupuesto, 6 genes (USD 530), sin obra social.
     -> Esc 03 presupuesto -> Esc 29/30 cupon (gerente -> medico -> paciente) -> Esc 06 pago.
  2) paciente.obrasocial@lab.com  Estudio Creado SIN presupuesto, 5 genes (USD 500).
     -> Esc 03 presupuesto -> Esc 04 el paciente elige obra social -> el administrativo rechaza
     -> Esc 05 el paciente carga la demanda -> el administrativo reautoriza -> Autorizado.
  3) paciente.cuotas@lab.com      Plan de 6 cuotas en curso: 2 pagadas, 1 vencida, 3 pendientes (Esc 39).
  4) paciente.anulado@lab.com     Plan anulado por 5 ausencias: 1 pagada y 2 impagas que no suman deuda
     (Esc 39, TC-08).
  Los Escenarios 22 y 31 (alta de administrativo y de gerente medico) solo necesitan admin@lab.com.

Los estudios 1 y 2 quedan en el punto de partida: todo lo demas se hace en vivo desde la UI, contra
las APIs reales (CUPONES_API_KEY, OBRA_SOCIAL_API_KEY y MercadoPago en el .env).

Uso (desde backend/):
    poetry run python scripts/seed_demo_flujo_economico.py
"""
from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from seed_demo_flujo_completo import PASSWORD_DEMO, reconstruir_bd_demo_limpia
from sqlalchemy import func, select, text
from src import create_app
from src.core.database import db
from src.core.models import (
    Cuota,
    DispositivoConocido,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    Estudio,
    EstudioGen,
    Gen,
    Medico,
    MedioPago,
    OrigenGen,
    Paciente,
    PacienteMedicoAutorizado,
    PacienteSintoma,
    Pago,
    Patologia,
    PatologiaGen,
    PatologiaSintoma,
    Presupuesto,
    Rol,
    TipoPago,
    Usuario,
)
from src.core.services.economia_service import _armar_plan_cuotas
from src.core.services.seguridad import hashear_password

EMAIL_MEDICO = "medico@lab.com"
EMAIL_ADMINISTRATIVO = "administrativo@lab.com"

# Orden de los genes que se le asignan a cada estudio (los de hallazgo secundario van al final).
ORDEN_GENES = ("GAA", "GLA", "GBA1", "SMPD1", "IDUA", "CFTR", "TP53", "BRCA1", "BRCA2")

# Cada paciente arranca el flujo en un punto distinto.
#   plan = None             -> estudio Creado sin presupuesto (se emite en vivo, Esc 03)
#   plan = "en_curso"       -> presupuesto + plan de 6 cuotas: 2 pagadas, 1 vencida, 3 pendientes
#   plan = "anulado"        -> presupuesto + plan de 3 cuotas anulado por 5 ausencias, 1 pagada
PACIENTES_FLUJO: list[dict] = [
    {
        "email": "paciente.particular@lab.com", "nombre": "Lucia", "apellido": "Benitez",
        "telefono": "2215100011", "dni": "40100201", "fecha_nacimiento": date(1987, 9, 3),
        "patologia": "Enfermedad de Gaucher", "genes": 6, "plan": None,
        "historia_clinica": "Paciente adulta con hepatoesplenomegalia y trombocitopenia leve en seguimiento.",
        "etiqueta": "Particular: Esc 03 -> 29/30 -> 06",
    },
    {
        "email": "paciente.obrasocial@lab.com", "nombre": "Tomas", "apellido": "Herrera",
        "telefono": "2215100012", "dni": "40100202", "fecha_nacimiento": date(1991, 2, 17),
        "patologia": "ASMD (Deficiencia de esfingomielinasa ácida)", "genes": 5, "plan": None,
        "historia_clinica": "Paciente con esplenomegalia marcada y compromiso pulmonar intersticial.",
        "etiqueta": "Obra social: Esc 03 -> 04 (rechazo) -> 05 (demanda) -> reautorizado",
    },
    {
        "email": "paciente.cuotas@lab.com", "nombre": "Sofia", "apellido": "Navarro",
        "telefono": "2215100013", "dni": "40100203", "fecha_nacimiento": date(1985, 11, 22),
        "patologia": "Enfermedad de Fabry", "genes": 8, "plan": "en_curso",
        "historia_clinica": "Paciente con acroparestesias y antecedente familiar de Fabry.",
        "etiqueta": "Esc 39: plan de 6 cuotas con una vencida",
    },
    {
        "email": "paciente.anulado@lab.com", "nombre": "Ramiro", "apellido": "Quiroga",
        "telefono": "2215100014", "dni": "40100204", "fecha_nacimiento": date(1979, 4, 8),
        "patologia": "Enfermedad de Fabry", "genes": 5, "plan": "anulado",
        "historia_clinica": "Paciente con hipohidrosis; falto 5 veces al turno de extraccion.",
        "etiqueta": "Esc 39 TC-08: plan anulado, lo impago no suma deuda",
    },
]


def _ahora_utc_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _adelantar_ids_pacientes() -> int:
    """La API de cupones admite un solo cupon por paciente_id (aunque este usado) y reset_db reinicia
    los ids: se adelanta la secuencia con un valor basado en la hora para que cada corrida use ids nuevos."""
    actual = db.session.scalar(select(func.coalesce(func.max(Paciente.id), 0)))
    nuevo = max(actual, int(time.time()) - 1_760_000_000)
    db.session.execute(
        text("SELECT setval(pg_get_serial_sequence('pacientes', 'id'), :valor)"), {"valor": nuevo}
    )
    return nuevo


def _genes_para(patologia: Patologia, cantidad: int) -> list[tuple[Gen, OrigenGen]]:
    """El gen de la patologia primero (origen patologia), despues manuales y hallazgos secundarios."""
    gen_patologia_id = db.session.scalar(
        select(PatologiaGen.gen_id).where(PatologiaGen.patologia_id == patologia.id)
    )
    genes = {g.simbolo: g for g in db.session.scalars(select(Gen)).all()}
    ordenados = sorted(
        (genes[s] for s in ORDEN_GENES if s in genes),
        key=lambda g: (g.id != gen_patologia_id, g.es_hallazgo_secundario),
    )
    seleccion: list[tuple[Gen, OrigenGen]] = []
    for gen in ordenados[:cantidad]:
        if gen.id == gen_patologia_id:
            origen = OrigenGen.PATOLOGIA
        elif gen.es_hallazgo_secundario:
            origen = OrigenGen.HALLAZGO_SECUNDARIO
        else:
            origen = OrigenGen.MANUAL
        seleccion.append((gen, origen))
    return seleccion


def _crear_plan_cuotas(presupuesto: Presupuesto, estudio: Estudio, tipo_plan: str) -> dict:
    """Crea el Pago particular por MercadoPago con sus cuotas, como lo deja el Esc 06."""
    hoy = date.today()
    if tipo_plan == "en_curso":
        # Plan de 6 cuotas que arranco hace ~65 dias: cuotas 1 y 2 pagadas, la 3 vencio hace unos dias.
        cantidad, inicio, pagadas, anulado, estado = 6, hoy - timedelta(days=65), 2, False, EstadoPago.PARCIAL
    else:
        # Plan de 3 cuotas: pago la 1 y despues perdio el pago por 5 ausencias (turno_repo lo anula).
        cantidad, inicio, pagadas, anulado, estado = 3, hoy - timedelta(days=20), 1, True, EstadoPago.PARCIAL

    pago = Pago(
        presupuesto_id=presupuesto.id,
        tipo=TipoPago.PARTICULAR,
        medio_pago=MedioPago.MERCADOPAGO,
        estado=estado,
        cantidad_cuotas=cantidad,
        monto_usd=presupuesto.monto_total_usd,
        descuento_cupon_usd=Decimal("0.00"),
        cobertura_obra_social_usd=Decimal("0.00"),
        anulado=anulado,
        mp_external_reference=f"seed:estudio:{estudio.id}:pago:{uuid4().hex}",
        fecha=datetime.combine(inicio, datetime.min.time()),
    )
    db.session.add(pago)
    db.session.flush()

    resumen = {"pagadas": 0, "vencidas": 0, "pendientes": 0}
    for numero, monto, vence in _armar_plan_cuotas(presupuesto.monto_total_usd, cantidad, inicio):
        if numero <= pagadas:
            estado_cuota, pagada_en = EstadoCuota.PAGADA, datetime.combine(vence, datetime.min.time())
            resumen["pagadas"] += 1
        elif vence < hoy and not anulado:
            estado_cuota, pagada_en = EstadoCuota.VENCIDA, None
            resumen["vencidas"] += 1
        else:
            # Las impagas de un plan anulado quedan pendientes (el proceso de vencimiento las excluye).
            estado_cuota, pagada_en = EstadoCuota.PENDIENTE, None
            resumen["pendientes"] += 1
        db.session.add(Cuota(
            pago_id=pago.id,
            numero_cuota=numero,
            monto_usd=monto,
            fecha_vencimiento=vence,
            estado=estado_cuota,
            pagada_en=pagada_en,
            mp_payment_id=f"seed-{uuid4().hex[:10]}" if pagada_en else None,
        ))
    return resumen


def cargar_flujo_economico() -> dict:
    base = reconstruir_bd_demo_limpia()
    app = create_app()
    ahora = _ahora_utc_naive()
    pwd_hash = hashear_password(PASSWORD_DEMO)

    with app.app_context():
        u_medico = db.session.scalar(select(Usuario).where(Usuario.email == EMAIL_MEDICO))
        medico = db.session.scalar(select(Medico).where(Medico.usuario_id == u_medico.id))
        u_admin = db.session.scalar(select(Usuario).where(Usuario.email == EMAIL_ADMINISTRATIVO))
        dispositivos = set(db.session.scalars(
            select(DispositivoConocido.identificador).where(DispositivoConocido.usuario_id == u_admin.id)
        ).all())

        primer_id = _adelantar_ids_pacientes()
        resumen: list[dict] = []

        for idx, datos in enumerate(PACIENTES_FLUJO, start=1):
            patologia = db.session.scalar(select(Patologia).where(Patologia.nombre == datos["patologia"]))

            usuario = Usuario(
                email=datos["email"], password_hash=pwd_hash, rol=Rol.PACIENTE,
                nombre=datos["nombre"], apellido=datos["apellido"], telefono=datos["telefono"],
                debe_cambiar_password=False,
            )
            db.session.add(usuario)
            db.session.flush()
            for disp_hash in sorted(dispositivos):
                db.session.add(DispositivoConocido(
                    usuario_id=usuario.id, identificador=disp_hash, ultimo_acceso=ahora))

            paciente = Paciente(
                usuario_id=usuario.id, medico_id=medico.id, dni=datos["dni"],
                fecha_nacimiento=datos["fecha_nacimiento"], diagnostico_presuntivo_id=patologia.id,
                historia_clinica=datos["historia_clinica"], tipo_sospecha="clinica",
            )
            db.session.add(paciente)
            db.session.flush()

            sintomas_ids = db.session.scalars(
                select(PatologiaSintoma.sintoma_id).where(PatologiaSintoma.patologia_id == patologia.id)
            ).all()
            for sintoma_id in sintomas_ids:
                db.session.add(PacienteSintoma(paciente_id=paciente.id, sintoma_id=sintoma_id))
            db.session.add(PacienteMedicoAutorizado(
                paciente_id=paciente.id, medico_id=medico.id,
                otorgada_por_usuario_id=u_medico.id, activa=True,
            ))

            estudio = Estudio(
                paciente_id=paciente.id, medico_id=medico.id, patologia_sospechada_id=patologia.id,
                estado=EstadoEstudio.CREADO, es_pompe_urgente=False,
                ausencias=5 if datos["plan"] == "anulado" else 0,
                created_at=ahora - timedelta(days=idx),
            )
            db.session.add(estudio)
            db.session.flush()

            genes = _genes_para(patologia, datos["genes"])
            for gen, origen in genes:
                db.session.add(EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=origen))

            cuotas = None
            if datos["plan"] is not None:
                # Mismo calculo que el Esc 03: USD 500 hasta 5 genes, +30 por gen adicional.
                monto = Decimal(500 + max(0, len(genes) - 5) * 30).quantize(Decimal("0.01"))
                presupuesto = Presupuesto(
                    estudio_id=estudio.id, emitido_por_id=u_admin.id,
                    cantidad_genes=len(genes), monto_total_usd=monto,
                )
                db.session.add(presupuesto)
                db.session.flush()
                cuotas = _crear_plan_cuotas(presupuesto, estudio, datos["plan"])

            resumen.append({
                "email": usuario.email,
                "nombre": f"{usuario.nombre} {usuario.apellido}",
                "dni": paciente.dni,
                "paciente_id": paciente.id,
                "estudio_id": estudio.id,
                "genes": len(genes),
                "cuotas": cuotas,
                "etiqueta": datos["etiqueta"],
            })

        db.session.commit()

    return {"base": base, "pacientes": resumen, "primer_id": primer_id}


def main() -> None:
    r = cargar_flujo_economico()
    print("=================================================================")
    print(f"DEMO FLUJO ECONOMICO (base: seed de demo) - Clave de todos: {r['base']['password']}")
    print("En el navegador: localStorage.setItem('exoma_dispositivo_id', 'pc-lab')")
    print("=================================================================")
    print("Usuarios base (1 por rol):")
    for u in r["base"]["usuarios"]:
        print(f" - {u['email']:28s} | {u['rol']}")
    print("-----------------------------------------------------------------")
    print("Pacientes del flujo economico:")
    for p in r["pacientes"]:
        extra = ""
        if p["cuotas"]:
            c = p["cuotas"]
            extra = f" | cuotas: {c['pagadas']} pagadas, {c['vencidas']} vencidas, {c['pendientes']} pendientes"
        print(f" - Estudio #{p['estudio_id']} | {p['nombre']} (DNI {p['dni']}, {p['email']}) | "
              f"{p['genes']} genes{extra}\n     -> {p['etiqueta']}")
    par, os_, cuo, anu = r["pacientes"]
    print("-----------------------------------------------------------------")
    print("Guion sugerido:")
    print(" A. admin@lab.com -> alta de administrativo (Esc 22) y de gerente medico (Esc 31).")
    print(f" B. administrativo@lab.com -> Presupuestos: emitir para #{par['estudio_id']} (USD 530, 6 genes)"
          f" y #{os_['estudio_id']} (USD 500) (Esc 03).")
    print(" C. gerente@lab.com -> Cupones: crear cupon (Esc 29) y asignarlo a medico@lab.com.")
    print(f"    medico@lab.com -> asignar el cupon a {par['email']} (Esc 30).")
    print(f" D. {par['email']} -> Mis cupones -> pagar el estudio #{par['estudio_id']} con cupon"
          " y en cuotas por MercadoPago (Esc 06).")
    print(f" E. {os_['email']} -> estudio #{os_['estudio_id']}: elegir obra social (Esc 04, subflujo A).")
    print(f"    administrativo@lab.com -> Autorizaciones: RECHAZAR #{os_['estudio_id']} con motivo (Esc 04).")
    print(f"    {os_['email']} -> cargar demanda judicial en PDF (Esc 05).")
    print("    administrativo@lab.com -> ver la demanda y AUTORIZAR -> estudio Autorizado (Esc 05).")
    print(f" F. administrativo@lab.com -> Cuotas: filtrar por DNI {cuo['dni']} (vencida) y"
          f" {anu['dni']} (plan anulado, no suma deuda) (Esc 39).")
    print(f"Ids de pacientes desde {r['primer_id'] + 1} (nuevos en cada corrida, para la API de cupones).")
    print("=================================================================")


if __name__ == "__main__":
    main()
