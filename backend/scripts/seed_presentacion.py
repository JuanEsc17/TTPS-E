"""Seed complementario para la presentacion de escenarios (E7, E8, E9, E10, E11, E12, E13, E14, E32, E33, E42).

Se ejecuta DESPUES de `seed_demo_flujo_completo.py` (o con `--reset` para reconstruir todo junto).

Carga de forma coherente con todo el flujo previo (presupuestos, pagos, cuotas,
autorizaciones, turnos, muestras, avisos y registro de modificaciones):
  1. Paciente nuevo `danicalivilla@gmail.com` (clave Clave1234, 2FA precargado, lactante < 4 meses):
     - Estudio 1 (Fabry): Autorizado por OSDE (saldo pagado), listo para sacar turno normal (E7)
       y confirmar toma de muestra en Plaza Italia (E9).
     - Estudio 2 (Gaucher): Turno sacado con `ausencias = 2` (< 5), 2 turnos historicos ausentes,
       sin turno activo -> habilitado para reagendar sin volver a pagar (E7) o cancelar (E8).
     - Estudio 3 (ASMD): Turno sacado con `ausencias = 4`, 4 turnos historicos ausentes + 1 turno
       activo vencido del ultimo dia habil previo -> listo para correr `procesar-ausencias` (E33).
     - Estudio 4 (Pompe): `es_pompe_urgente = True`, flujo completo hasta `Lista para retirar`
       en Centro Extraccion Plaza Italia (E14 / E11 / E32).
  2. Otros 2 centros para la Orden del Dia del transportista (3 centros en total, E11):
     - Centro Medico City Bell: 1 estudio Fabry (`paciente.fabry@lab.com`) en `Lista para retirar`.
     - Centro Diagnostico Ensenada: 1 estudio Gaucher (`paciente.gaucher@lab.com`) en `Lista para retirar`.
  3. SampleSet #1 pre-cargado en estado `en_viaje_a_corea` (10 muestras historicas, incluida 1 de
     `danicalivilla@gmail.com`): listo para demostrar Remuestreo requerido (E10) sin depender
     del horario de FedEx.
  4. SampleSet #2 pre-cargado en estado `abierto` con 9 muestras en `En laboratorio central`:
     - Al llegar el transportista al Lab Central, la primera muestra normal completa 10/10 y cierra
       SampleSet #2 por cantidad; la segunda normal + la Pompe urgente abren y cierran SampleSet #3
       por Pompe urgente (E12 + E14), listos ambos para CSV y FedEx (E13).

Uso (desde backend/):
    poetry run python scripts/seed_demo_flujo_completo.py
    poetry run python scripts/seed_presentacion.py
O en un solo paso:
    poetry run python scripts/seed_presentacion.py --reset
"""
from __future__ import annotations

import argparse
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from src import create_app
from src.core.database import db
from src.core.models import (
    Autorizacion,
    Aviso,
    CanalAviso,
    CentroExtraccion,
    Cuota,
    DispositivoConocido,
    EntidadAuditable,
    EstadoCuota,
    EstadoEstudio,
    EstadoPago,
    EstadoSampleSet,
    Estudio,
    EstudioGen,
    Gen,
    Medico,
    MedioPago,
    Muestra,
    ObraSocial,
    OrdenDelDia,
    OrdenDelDiaParada,
    OrigenGen,
    Paciente,
    PacienteMedicoAutorizado,
    PacienteSintoma,
    Pago,
    Patologia,
    Presupuesto,
    RegistroModificacion,
    ResultadoAutorizacion,
    Rol,
    SampleSet,
    Sintoma,
    TipoAccionAuditoria,
    TipoPago,
    Transportista,
    Turno,
    Usuario,
)
from src.core.services import almacenamiento_service
from src.core.services.sample_set_service import SampleSetService
from src.core.services.seguridad import hashear_password, sha256_hex

try:
    from scripts.seed_demo_flujo_completo import (
        DISPOSITIVOS_BASE,
        PASSWORD_DEMO,
        reconstruir_bd_demo_limpia,
    )
except ModuleNotFoundError:
    from seed_demo_flujo_completo import (
        DISPOSITIVOS_BASE,
        PASSWORD_DEMO,
        reconstruir_bd_demo_limpia,
    )

EMAIL_PACIENTE_DEMO = "danicalivilla@gmail.com"
EMAIL_PACIENTE_RELLENO = "paciente.gaucher@lab.com"

_FERIADOS_AR = {
    (1, 1),
    (3, 24),
    (4, 2),
    (5, 1),
    (5, 25),
    (6, 20),
    (7, 9),
    (12, 25),
}


def _es_dia_habil(fecha: date) -> bool:
    return fecha.weekday() < 5 and (fecha.month, fecha.day) not in _FERIADOS_AR


def _ultimos_dias_habiles(cantidad: int, *, antes_de: date) -> list[date]:
    """Retorna `cantidad` dias habiles estrictamente anteriores a `antes_de`, ordenados ascendente."""
    dias: list[date] = []
    cursor = antes_de - timedelta(days=1)
    while len(dias) < cantidad:
        if _es_dia_habil(cursor):
            dias.append(cursor)
        cursor -= timedelta(days=1)
    dias.reverse()
    return dias


def _auditar_entidad(
    *,
    entidad_tipo: EntidadAuditable,
    entidad_id: int,
    accion: TipoAccionAuditoria,
    usuario_id: int | None,
    origen: str,
    cambios: dict,
    motivo: str,
    fecha: datetime,
) -> None:
    db.session.add(
        RegistroModificacion(
            entidad_tipo=entidad_tipo,
            entidad_id=entidad_id,
            accion=accion,
            usuario_id=usuario_id,
            origen=origen,
            cambios=cambios,
            motivo=motivo,
            ip_origen="127.0.0.1" if origen == "usuario" else None,
            fecha=fecha,
        )
    )


def _auditar_estudio(
    *,
    estudio_id: int,
    accion: TipoAccionAuditoria,
    usuario_id: int | None,
    origen: str,
    cambios: dict,
    motivo: str,
    fecha: datetime,
) -> None:
    _auditar_entidad(
        entidad_tipo=EntidadAuditable.ESTUDIO,
        entidad_id=estudio_id,
        accion=accion,
        usuario_id=usuario_id,
        origen=origen,
        cambios=cambios,
        motivo=motivo,
        fecha=fecha,
    )


def _crear_estudio_con_presupuesto(
    *,
    paciente: Paciente,
    medico: Medico,
    patologia: Patologia,
    gen: Gen,
    admin_uid: int,
    estado_final: EstadoEstudio,
    obra_social: ObraSocial | None = None,
    es_pompe_urgente: bool = False,
    ausencias: int = 0,
    creado_en: datetime,
) -> tuple[Estudio, Presupuesto]:
    estudio = Estudio(
        paciente_id=paciente.id,
        medico_id=medico.id,
        patologia_sospechada_id=patologia.id,
        estado=estado_final,
        quiere_hallazgos_secundarios=False,
        obra_social_id=obra_social.id if obra_social else None,
        es_pompe_urgente=es_pompe_urgente,
        ausencias=ausencias,
    )
    estudio.created_at = creado_en
    estudio.updated_at = creado_en
    db.session.add(estudio)
    db.session.flush()

    db.session.add(
        EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=OrigenGen.PATOLOGIA)
    )

    presupuesto = Presupuesto(
        estudio_id=estudio.id,
        emitido_por_id=admin_uid,
        cantidad_genes=1,
        monto_total_usd=Decimal("500.00"),
    )
    presupuesto.created_at = creado_en + timedelta(minutes=5)
    presupuesto.updated_at = creado_en + timedelta(minutes=5)
    db.session.add(presupuesto)
    db.session.flush()

    _auditar_estudio(
        estudio_id=estudio.id,
        accion=TipoAccionAuditoria.CREACION,
        usuario_id=medico.usuario_id,
        origen="usuario",
        cambios={"estado": {"anterior": None, "nuevo": EstadoEstudio.CREADO.value}},
        motivo=f"Alta de estudio para {patologia.nombre}",
        fecha=creado_en,
    )
    return estudio, presupuesto


def _registrar_pago_pagado(
    *,
    estudio: Estudio,
    presupuesto: Presupuesto,
    obra_social: ObraSocial | None,
    fecha_pago: datetime,
) -> Pago:
    if obra_social is not None:
        cobertura = (Decimal("500.00") * obra_social.porcentaje_cobertura / Decimal(100)).quantize(
            Decimal("0.01")
        )
        monto_neto = (Decimal("500.00") - cobertura).quantize(Decimal("0.01"))
        tipo_pago = TipoPago.OBRA_SOCIAL
        medio_pago = MedioPago.MERCADOPAGO if monto_neto > 0 else MedioPago.OBRA_SOCIAL
    else:
        cobertura = Decimal("0.00")
        monto_neto = Decimal("500.00")
        tipo_pago = TipoPago.PARTICULAR
        medio_pago = MedioPago.MERCADOPAGO

    pago = Pago(
        presupuesto_id=presupuesto.id,
        tipo=tipo_pago,
        medio_pago=medio_pago,
        estado=EstadoPago.PAGADO,
        cantidad_cuotas=1,
        monto_usd=monto_neto,
        descuento_cupon_usd=Decimal("0.00"),
        cobertura_obra_social_usd=cobertura,
        mp_external_reference=f"seed:pres:{estudio.id}:{uuid.uuid4().hex[:10]}",
        anulado=False,
        fecha=fecha_pago,
    )
    db.session.add(pago)
    db.session.flush()

    cuota = Cuota(
        pago_id=pago.id,
        numero_cuota=1,
        monto_usd=monto_neto,
        fecha_vencimiento=fecha_pago.date(),
        estado=EstadoCuota.PAGADA,
        mp_status_detail="accredited" if medio_pago == MedioPago.MERCADOPAGO else None,
        pagada_en=fecha_pago + timedelta(minutes=2),
    )
    cuota.created_at = fecha_pago
    cuota.updated_at = fecha_pago + timedelta(minutes=2)
    db.session.add(cuota)
    return pago


def _crear_flujo_hasta_autorizado_o_pagado(
    *,
    estudio: Estudio,
    presupuesto: Presupuesto,
    paciente_uid: int,
    admin_uid: int,
    obra_social: ObraSocial | None,
    fecha_base: datetime,
) -> Pago:
    db.session.add(
        Aviso(
            usuario_id=paciente_uid,
            mensaje=f"El presupuesto de su Estudio #{estudio.id} ya está disponible: USD 500.00.",
            leido=True,
            canal=CanalAviso.APP,
            enviado=True,
            enviado_en=fecha_base + timedelta(minutes=5),
            created_at=fecha_base + timedelta(minutes=5),
        )
    )

    if obra_social is not None:
        _auditar_estudio(
            estudio_id=estudio.id,
            accion=TipoAccionAuditoria.CAMBIO_ESTADO,
            usuario_id=paciente_uid,
            origen="usuario",
            cambios={
                "estado": {
                    "anterior": EstadoEstudio.CREADO.value,
                    "nuevo": EstadoEstudio.PENDIENTE_AUTORIZACION.value,
                },
                "obra_social_id": {"anterior": None, "nuevo": obra_social.id},
            },
            motivo=f"Tramite de autorizacion por obra social ({obra_social.nombre})",
            fecha=fecha_base + timedelta(minutes=15),
        )
        db.session.add(
            Autorizacion(
                estudio_id=estudio.id,
                resultado=ResultadoAutorizacion.AUTORIZADA,
                registrada_por_id=admin_uid,
                solicitud_externa_id=str(uuid.uuid4()),
                fecha=fecha_base + timedelta(minutes=30),
            )
        )
        _auditar_estudio(
            estudio_id=estudio.id,
            accion=TipoAccionAuditoria.CAMBIO_ESTADO,
            usuario_id=admin_uid,
            origen="usuario",
            cambios={
                "estado": {
                    "anterior": EstadoEstudio.PENDIENTE_AUTORIZACION.value,
                    "nuevo": EstadoEstudio.AUTORIZADO.value,
                }
            },
            motivo=f"Autorizacion aprobada por {obra_social.nombre}",
            fecha=fecha_base + timedelta(minutes=30),
        )

    pago = _registrar_pago_pagado(
        estudio=estudio,
        presupuesto=presupuesto,
        obra_social=obra_social,
        fecha_pago=fecha_base + timedelta(minutes=40),
    )

    db.session.add(
        Aviso(
            usuario_id=paciente_uid,
            mensaje=(
                f"Se confirmó el pago de su Estudio #{estudio.id}. "
                "Ya puede sacar turno de extracción."
            ),
            leido=False,
            canal=CanalAviso.APP,
            enviado=True,
            enviado_en=fecha_base + timedelta(minutes=42),
            created_at=fecha_base + timedelta(minutes=42),
        )
    )
    return pago


def _crear_estudio_con_muestra_en_centro(
    *,
    paciente: Paciente,
    medico: Medico,
    patologia: Patologia,
    gen: Gen,
    admin_uid: int,
    centro: CentroExtraccion,
    obra_social: ObraSocial | None,
    es_pompe_urgente: bool,
    estado_final: EstadoEstudio,
    inicio_turno: datetime,
    tomada_en: datetime,
    llegada_lab_central: datetime | None,
    sample_set: SampleSet | None = None,
    transportista_uid: int | None = None,
    cerrado_ss_en: datetime | None = None,
    enviado_corea_en: datetime | None = None,
) -> tuple[Estudio, Muestra]:
    creado_en = inicio_turno - timedelta(days=2)
    estudio, presupuesto = _crear_estudio_con_presupuesto(
        paciente=paciente,
        medico=medico,
        patologia=patologia,
        gen=gen,
        admin_uid=admin_uid,
        estado_final=estado_final,
        obra_social=obra_social,
        es_pompe_urgente=es_pompe_urgente,
        ausencias=0,
        creado_en=creado_en,
    )
    estado_pre_turno = (
        EstadoEstudio.AUTORIZADO if obra_social is not None else EstadoEstudio.CREADO
    )
    _crear_flujo_hasta_autorizado_o_pagado(
        estudio=estudio,
        presupuesto=presupuesto,
        paciente_uid=paciente.usuario_id,
        admin_uid=admin_uid,
        obra_social=obra_social,
        fecha_base=creado_en,
    )

    turno = Turno(
        centro_id=centro.id,
        paciente_id=paciente.id,
        estudio_id=estudio.id,
        inicio=inicio_turno,
        activo=True,
        asistio=True,
    )
    db.session.add(turno)
    db.session.flush()

    _auditar_estudio(
        estudio_id=estudio.id,
        accion=TipoAccionAuditoria.CAMBIO_ESTADO,
        usuario_id=paciente.usuario_id,
        origen="usuario",
        cambios={
            "estado": {"anterior": estado_pre_turno.value, "nuevo": EstadoEstudio.TURNO_SACADO.value},
            "turno_id": {"anterior": None, "nuevo": turno.id},
        },
        motivo=f"Reserva de turno de extraccion #{turno.id} en {centro.nombre}",
        fecha=creado_en + timedelta(hours=1),
    )

    muestra = Muestra(
        estudio_id=estudio.id,
        turno_id=turno.id,
        sample_set_id=sample_set.id if sample_set else None,
        tomada_en=tomada_en,
        llegada_lab_central=llegada_lab_central,
    )
    muestra.created_at = tomada_en
    muestra.updated_at = llegada_lab_central or tomada_en
    db.session.add(muestra)
    db.session.flush()

    _auditar_estudio(
        estudio_id=estudio.id,
        accion=TipoAccionAuditoria.CAMBIO_ESTADO,
        usuario_id=admin_uid,
        origen="usuario",
        cambios={
            "estado": {
                "anterior": EstadoEstudio.TURNO_SACADO.value,
                "nuevo": EstadoEstudio.LISTA_PARA_RETIRAR.value,
            },
            "muestra_id": {"anterior": None, "nuevo": muestra.id},
        },
        motivo=f"Registro de toma de muestra #{muestra.id} (Turno #{turno.id})",
        fecha=tomada_en,
    )

    if estado_final == EstadoEstudio.LISTA_PARA_RETIRAR:
        db.session.add(
            Aviso(
                usuario_id=paciente.usuario_id,
                mensaje=(
                    f"La muestra del estudio #{estudio.id} fue tomada en {centro.nombre} "
                    "y se encuentra Lista para retirar."
                ),
                leido=False,
                canal=CanalAviso.APP,
                enviado=True,
                enviado_en=tomada_en,
                created_at=tomada_en,
            )
        )
    elif estado_final in (EstadoEstudio.EN_LAB_CENTRAL, EstadoEstudio.EN_VIAJE_COREA):
        retiro_en = tomada_en + timedelta(hours=2)
        llegada_dt = llegada_lab_central or (retiro_en + timedelta(hours=1))
        _auditar_estudio(
            estudio_id=estudio.id,
            accion=TipoAccionAuditoria.CAMBIO_ESTADO,
            usuario_id=transportista_uid,
            origen="usuario",
            cambios={
                "estado": {
                    "anterior": EstadoEstudio.LISTA_PARA_RETIRAR.value,
                    "nuevo": EstadoEstudio.EN_CAMINO_LAB_CENTRAL.value,
                },
                "muestra_id": {"anterior": muestra.id, "nuevo": muestra.id},
            },
            motivo=f"Recogida de muestra #{muestra.id} por transportista",
            fecha=retiro_en,
        )
        _auditar_estudio(
            estudio_id=estudio.id,
            accion=TipoAccionAuditoria.CAMBIO_ESTADO,
            usuario_id=transportista_uid,
            origen="usuario",
            cambios={
                "estado": {
                    "anterior": EstadoEstudio.EN_CAMINO_LAB_CENTRAL.value,
                    "nuevo": EstadoEstudio.EN_LAB_CENTRAL.value,
                }
            },
            motivo=f"Llegada de muestra #{muestra.id} al laboratorio central",
            fecha=llegada_dt,
        )
        if estado_final == EstadoEstudio.EN_VIAJE_COREA:
            cierre_dt = cerrado_ss_en or (llegada_dt + timedelta(hours=1))
            envio_dt = enviado_corea_en or (cierre_dt + timedelta(days=1))
            ss_label = f"SampleSet #{sample_set.id}" if sample_set else "SampleSet"
            _auditar_estudio(
                estudio_id=estudio.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                usuario_id=transportista_uid,
                origen="usuario",
                cambios={
                    "estado": {
                        "anterior": EstadoEstudio.EN_LAB_CENTRAL.value,
                        "nuevo": EstadoEstudio.EN_ESPERA_RETIRO.value,
                    },
                    "sample_set_id": {
                        "anterior": None,
                        "nuevo": sample_set.id if sample_set else None,
                    },
                },
                motivo=f"{ss_label} cerrado para retiro hacia Corea",
                fecha=cierre_dt,
            )
            _auditar_estudio(
                estudio_id=estudio.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                usuario_id=admin_uid,
                origen="usuario",
                cambios={
                    "estado": {
                        "anterior": EstadoEstudio.EN_ESPERA_RETIRO.value,
                        "nuevo": EstadoEstudio.EN_VIAJE_COREA.value,
                    }
                },
                motivo=f"{ss_label} retirado por FedEx rumbo a Corea",
                fecha=envio_dt,
            )

    return estudio, muestra


def _crear_paciente_con_dispositivos(
    *,
    email: str,
    nombre: str,
    apellido: str,
    telefono: str,
    dni: str,
    fecha_nacimiento: date,
    medico: Medico,
    patologia: Patologia,
    historia_clinica: str,
    responsable_nombre: str | None,
    responsable_dni: str | None,
    sintomas: list[Sintoma],
    hashes_dispositivos: set[str],
    ahora: datetime,
) -> Paciente:
    usuario = Usuario(
        email=email,
        password_hash=hashear_password(PASSWORD_DEMO),
        rol=Rol.PACIENTE,
        nombre=nombre,
        apellido=apellido,
        telefono=telefono,
        debe_cambiar_password=False,
    )
    db.session.add(usuario)
    db.session.flush()

    for disp_hash in sorted(hashes_dispositivos):
        db.session.add(
            DispositivoConocido(
                usuario_id=usuario.id,
                identificador=disp_hash,
                ultimo_acceso=ahora,
            )
        )

    paciente = Paciente(
        usuario_id=usuario.id,
        medico_id=medico.id,
        dni=dni,
        fecha_nacimiento=fecha_nacimiento,
        diagnostico_presuntivo_id=patologia.id,
        historia_clinica=historia_clinica,
        tipo_sospecha="clinica",
        responsable_nombre=responsable_nombre,
        responsable_dni=responsable_dni,
    )
    db.session.add(paciente)
    db.session.flush()

    for sint in sintomas:
        db.session.add(PacienteSintoma(paciente_id=paciente.id, sintoma_id=sint.id))

    db.session.add(
        PacienteMedicoAutorizado(
            paciente_id=paciente.id,
            medico_id=medico.id,
            otorgada_por_usuario_id=medico.usuario_id,
            activa=True,
        )
    )
    return paciente


def cargar_datos_presentacion() -> dict:
    """Inserta los datos de presentacion sobre la base creada por seed_demo_flujo_completo."""
    app = create_app()
    ahora = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    hoy = date.today()
    dias_habiles = _ultimos_dias_habiles(14, antes_de=hoy)

    with app.app_context():
        ya_existe = db.session.scalar(
            select(Usuario).where(Usuario.email == EMAIL_PACIENTE_DEMO)
        )
        if ya_existe is not None:
            raise RuntimeError(
                f"Ya existe '{EMAIL_PACIENTE_DEMO}' en la base. "
                "Ejecuta primero `poetry run python scripts/seed_demo_flujo_completo.py` "
                "o corre este script con `--reset`."
            )

        admin_u = db.session.scalar(
            select(Usuario).where(Usuario.email == "administrativo@lab.com")
        )
        medico_u = db.session.scalar(select(Usuario).where(Usuario.email == "medico@lab.com"))
        transp_u = db.session.scalar(
            select(Usuario).where(Usuario.email == "transportista@lab.com")
        )
        pac_fabry_u = db.session.scalar(
            select(Usuario).where(Usuario.email == "paciente.fabry@lab.com")
        )
        if (
            not admin_u
            or not medico_u
            or not medico_u.medico
            or not transp_u
            or not transp_u.transportista
            or not pac_fabry_u
            or not pac_fabry_u.paciente
        ):
            raise RuntimeError(
                "Falta la base de `seed_demo_flujo_completo.py`. "
                "Ejecutala primero o usa `--reset`."
            )

        medico = medico_u.medico
        transportista: Transportista = transp_u.transportista
        pac_fabry = pac_fabry_u.paciente

        osde = db.session.scalar(select(ObraSocial).where(ObraSocial.nombre == "OSDE"))
        ioma = db.session.scalar(select(ObraSocial).where(ObraSocial.nombre == "IOMA"))

        centro_plaza = db.session.scalar(
            select(CentroExtraccion).where(
                CentroExtraccion.nombre == "Centro Extraccion Plaza Italia"
            )
        )
        centro_city_bell = db.session.scalar(
            select(CentroExtraccion).where(
                CentroExtraccion.nombre == "Centro Medico City Bell"
            )
        )
        centro_ensenada = db.session.scalar(
            select(CentroExtraccion).where(
                CentroExtraccion.nombre == "Centro Diagnostico Ensenada"
            )
        )
        if not centro_plaza or not centro_city_bell or not centro_ensenada:
            raise RuntimeError("No se encontraron los centros de extraccion base.")

        pat_pompe = db.session.scalar(select(Patologia).where(Patologia.nombre == "Enfermedad de Pompe"))
        pat_fabry = db.session.scalar(select(Patologia).where(Patologia.nombre == "Enfermedad de Fabry"))
        pat_gaucher = db.session.scalar(select(Patologia).where(Patologia.nombre == "Enfermedad de Gaucher"))
        pat_asmd = db.session.scalar(
            select(Patologia).where(Patologia.nombre.like("ASMD%"))
        )

        gen_gaa = db.session.scalar(select(Gen).where(Gen.simbolo == "GAA"))
        gen_gla = db.session.scalar(select(Gen).where(Gen.simbolo == "GLA"))
        gen_gba1 = db.session.scalar(select(Gen).where(Gen.simbolo == "GBA1"))
        gen_smpd1 = db.session.scalar(select(Gen).where(Gen.simbolo == "SMPD1"))
        if not all([pat_pompe, pat_fabry, pat_gaucher, pat_asmd, gen_gaa, gen_gla, gen_gba1, gen_smpd1]):
            raise RuntimeError("Faltan patologias o genes del catalogo base.")

        hashes_dispositivos = {sha256_hex(d) for d in DISPOSITIVOS_BASE}
        hashes_dispositivos.update(
            db.session.scalars(select(DispositivoConocido.identificador).distinct()).all()
        )

        sintomas_pompe = list(
            db.session.scalars(
                select(Sintoma).where(Sintoma.snomed_id.in_(["26544005", "267036007"]))
            ).all()
        )
        sintomas_gaucher = list(
            db.session.scalars(
                select(Sintoma).where(Sintoma.snomed_id.in_(["80515008", "271737000"]))
            ).all()
        )

        # ------------------------------------------------------------------
        # 1. Paciente principal de la presentacion: danicalivilla@gmail.com
        #    Lactante < 4 meses para cumplir la regla de Pompe urgente.
        # ------------------------------------------------------------------
        pac_dani = _crear_paciente_con_dispositivos(
            email=EMAIL_PACIENTE_DEMO,
            nombre="Lucia",
            apellido="Calivilla",
            telefono="2215100099",
            dni="59900201",
            fecha_nacimiento=hoy - timedelta(days=60),
            medico=medico,
            patologia=pat_pompe,
            historia_clinica=(
                "Lactante de 2 meses derivada por hipotonia muscular proximal y sospecha de Pompe; "
                "cuenta ademas con estudios complementarios solicitados."
            ),
            responsable_nombre="Daniela Calivilla",
            responsable_dni="35900201",
            sintomas=sintomas_pompe,
            hashes_dispositivos=hashes_dispositivos,
            ahora=ahora,
        )

        # Paciente adicional para el 3er centro y relleno del SampleSet #1
        pac_gaucher = _crear_paciente_con_dispositivos(
            email=EMAIL_PACIENTE_RELLENO,
            nombre="Mateo",
            apellido="Pereyra",
            telefono="2215100088",
            dni="38900202",
            fecha_nacimiento=date(1992, 4, 10),
            medico=medico,
            patologia=pat_gaucher,
            historia_clinica="Paciente adulto con hepatoesplenomegalia y trombocitopenia en estudio.",
            responsable_nombre=None,
            responsable_dni=None,
            sintomas=sintomas_gaucher,
            hashes_dispositivos=hashes_dispositivos,
            ahora=ahora,
        )

        # ------------------------------------------------------------------
        # 2. Estudio 1 (danicalivilla@gmail.com): Autorizado listo para turno normal (E7 + E9)
        # ------------------------------------------------------------------
        f_est1 = datetime.combine(dias_habiles[-3], time(10, 0))
        est1, pres1 = _crear_estudio_con_presupuesto(
            paciente=pac_dani,
            medico=medico,
            patologia=pat_fabry,
            gen=gen_gla,
            admin_uid=admin_u.id,
            estado_final=EstadoEstudio.AUTORIZADO,
            obra_social=osde,
            es_pompe_urgente=False,
            ausencias=0,
            creado_en=f_est1,
        )
        _crear_flujo_hasta_autorizado_o_pagado(
            estudio=est1,
            presupuesto=pres1,
            paciente_uid=pac_dani.usuario_id,
            admin_uid=admin_u.id,
            obra_social=osde,
            fecha_base=f_est1,
        )

        # ------------------------------------------------------------------
        # 3. Estudio 2 (danicalivilla@gmail.com): 2 ausencias previas (< 5), habilitado sin pagar (E7/E8)
        # ------------------------------------------------------------------
        f_est2 = datetime.combine(dias_habiles[-5], time(9, 30))
        est2, pres2 = _crear_estudio_con_presupuesto(
            paciente=pac_dani,
            medico=medico,
            patologia=pat_gaucher,
            gen=gen_gba1,
            admin_uid=admin_u.id,
            estado_final=EstadoEstudio.TURNO_SACADO,
            obra_social=None,
            es_pompe_urgente=False,
            ausencias=2,
            creado_en=f_est2,
        )
        _crear_flujo_hasta_autorizado_o_pagado(
            estudio=est2,
            presupuesto=pres2,
            paciente_uid=pac_dani.usuario_id,
            admin_uid=admin_u.id,
            obra_social=None,
            fecha_base=f_est2,
        )
        for idx, dia_aus in enumerate((dias_habiles[-3], dias_habiles[-2]), start=1):
            inicio_t = datetime.combine(dia_aus, time(10 + idx, 0))
            t_aus = Turno(
                centro_id=centro_plaza.id,
                paciente_id=pac_dani.id,
                estudio_id=est2.id,
                inicio=inicio_t,
                activo=False,
                asistio=False,
            )
            db.session.add(t_aus)
            db.session.flush()
            _auditar_estudio(
                estudio_id=est2.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO if idx == 1 else TipoAccionAuditoria.MODIFICACION,
                usuario_id=pac_dani.usuario_id,
                origen="usuario",
                cambios=(
                    {
                        "estado": {
                            "anterior": EstadoEstudio.CREADO.value,
                            "nuevo": EstadoEstudio.TURNO_SACADO.value,
                        },
                        "turno_id": {"anterior": None, "nuevo": t_aus.id},
                    }
                    if idx == 1
                    else {"turno_id": {"anterior": None, "nuevo": t_aus.id}}
                ),
                motivo=f"Reserva de turno de extraccion #{t_aus.id} en {centro_plaza.nombre}",
                fecha=inicio_t - timedelta(hours=2),
            )
            _auditar_estudio(
                estudio_id=est2.id,
                accion=TipoAccionAuditoria.MODIFICACION,
                usuario_id=None,
                origen="cron_sistema",
                cambios={"ausencias": {"anterior": idx - 1, "nuevo": idx}},
                motivo=f"Inasistencia automatica #{idx} al Turno #{t_aus.id}",
                fecha=datetime.combine(dia_aus, time(18, 5)),
            )

        # ------------------------------------------------------------------
        # 4. Estudio 3 (danicalivilla@gmail.com): 4 ausencias + 1 turno vencido pendiente (E33)
        # ------------------------------------------------------------------
        f_est3 = datetime.combine(dias_habiles[-7], time(9, 0))
        est3, pres3 = _crear_estudio_con_presupuesto(
            paciente=pac_dani,
            medico=medico,
            patologia=pat_asmd,
            gen=gen_smpd1,
            admin_uid=admin_u.id,
            estado_final=EstadoEstudio.TURNO_SACADO,
            obra_social=None,
            es_pompe_urgente=False,
            ausencias=4,
            creado_en=f_est3,
        )
        _crear_flujo_hasta_autorizado_o_pagado(
            estudio=est3,
            presupuesto=pres3,
            paciente_uid=pac_dani.usuario_id,
            admin_uid=admin_u.id,
            obra_social=None,
            fecha_base=f_est3,
        )
        for idx, dia_aus in enumerate(dias_habiles[-5:-1], start=1):
            inicio_t = datetime.combine(dia_aus, time(14, idx * 15 % 60))
            t_aus = Turno(
                centro_id=centro_plaza.id,
                paciente_id=pac_dani.id,
                estudio_id=est3.id,
                inicio=inicio_t,
                activo=False,
                asistio=False,
            )
            db.session.add(t_aus)
            db.session.flush()
            if idx == 1:
                _auditar_estudio(
                    estudio_id=est3.id,
                    accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                    usuario_id=pac_dani.usuario_id,
                    origen="usuario",
                    cambios={
                        "estado": {
                            "anterior": EstadoEstudio.CREADO.value,
                            "nuevo": EstadoEstudio.TURNO_SACADO.value,
                        },
                        "turno_id": {"anterior": None, "nuevo": t_aus.id},
                    },
                    motivo=f"Reserva de turno de extraccion #{t_aus.id} en {centro_plaza.nombre}",
                    fecha=inicio_t - timedelta(hours=2),
                )
            _auditar_estudio(
                estudio_id=est3.id,
                accion=TipoAccionAuditoria.MODIFICACION,
                usuario_id=None,
                origen="cron_sistema",
                cambios={"ausencias": {"anterior": idx - 1, "nuevo": idx}},
                motivo=f"Inasistencia automatica #{idx} al Turno #{t_aus.id}",
                fecha=datetime.combine(dia_aus, time(18, 5)),
            )

        # 5to turno vencido del ultimo dia habil anterior (activo=True, asistio=None)
        turno_vencido = Turno(
            centro_id=centro_plaza.id,
            paciente_id=pac_dani.id,
            estudio_id=est3.id,
            inicio=datetime.combine(dias_habiles[-1], time(10, 0)),
            activo=True,
            asistio=None,
        )
        db.session.add(turno_vencido)
        db.session.flush()
        _auditar_estudio(
            estudio_id=est3.id,
            accion=TipoAccionAuditoria.MODIFICACION,
            usuario_id=pac_dani.usuario_id,
            origen="usuario",
            cambios={"turno_id": {"anterior": None, "nuevo": turno_vencido.id}},
            motivo=f"Reserva de turno de extraccion #{turno_vencido.id} en {centro_plaza.nombre}",
            fecha=datetime.combine(dias_habiles[-2], time(16, 0)),
        )

        # ------------------------------------------------------------------
        # 5. Estudio 4 (danicalivilla@gmail.com): Pompe urgente Lista para retirar en Plaza Italia
        # ------------------------------------------------------------------
        est_pompe, muestra_pompe = _crear_estudio_con_muestra_en_centro(
            paciente=pac_dani,
            medico=medico,
            patologia=pat_pompe,
            gen=gen_gaa,
            admin_uid=admin_u.id,
            centro=centro_plaza,
            obra_social=ioma,
            es_pompe_urgente=True,
            estado_final=EstadoEstudio.LISTA_PARA_RETIRAR,
            inicio_turno=datetime.combine(dias_habiles[-1], time(11, 0)),
            tomada_en=datetime.combine(dias_habiles[-1], time(11, 12)),
            llegada_lab_central=None,
        )

        # ------------------------------------------------------------------
        # 6. Otros 2 centros con muestras normales en Lista para retirar (E11, E12)
        # ------------------------------------------------------------------
        est_city_bell, muestra_city_bell = _crear_estudio_con_muestra_en_centro(
            paciente=pac_fabry,
            medico=medico,
            patologia=pat_fabry,
            gen=gen_gla,
            admin_uid=admin_u.id,
            centro=centro_city_bell,
            obra_social=osde,
            es_pompe_urgente=False,
            estado_final=EstadoEstudio.LISTA_PARA_RETIRAR,
            inicio_turno=datetime.combine(dias_habiles[-1], time(9, 30)),
            tomada_en=datetime.combine(dias_habiles[-1], time(9, 45)),
            llegada_lab_central=None,
        )

        est_ensenada, muestra_ensenada = _crear_estudio_con_muestra_en_centro(
            paciente=pac_gaucher,
            medico=medico,
            patologia=pat_gaucher,
            gen=gen_gba1,
            admin_uid=admin_u.id,
            centro=centro_ensenada,
            obra_social=None,
            es_pompe_urgente=False,
            estado_final=EstadoEstudio.LISTA_PARA_RETIRAR,
            inicio_turno=datetime.combine(dias_habiles[-1], time(10, 30)),
            tomada_en=datetime.combine(dias_habiles[-1], time(10, 42)),
            llegada_lab_central=None,
        )

        # ------------------------------------------------------------------
        # 7. SampleSet #1 EN_VIAJE_COREA (10 muestras historicas ya despachadas)
        #    Permite demostrar Remuestreo requerido (E10) sin depender de FedEx > 18:00.
        #    La muestra 0 pertenece a danicalivilla@gmail.com (Estudio en viaje a Corea).
        # ------------------------------------------------------------------
        ordenes_historicas: dict[date, OrdenDelDia] = {}
        paradas_registradas: set[tuple[date, int]] = set()

        def _asegurar_parada_historica(dia: date, centro: CentroExtraccion) -> None:
            if dia not in ordenes_historicas:
                orden_h = OrdenDelDia(transportista_id=transportista.id, fecha=dia)
                db.session.add(orden_h)
                db.session.flush()
                ordenes_historicas[dia] = orden_h
            if (dia, centro.id) not in paradas_registradas:
                paradas_registradas.add((dia, centro.id))
                pos = sum(1 for d, _ in paradas_registradas if d == dia)
                db.session.add(
                    OrdenDelDiaParada(
                        orden_id=ordenes_historicas[dia].id,
                        centro_id=centro.id,
                        posicion=pos,
                        retirada_en=datetime.combine(dia, time(13, 0)),
                        llegada_lab_central=datetime.combine(dia, time(16, 30)),
                    )
                )

        fecha_creacion_ss_enviado = datetime.combine(dias_habiles[-12], time(13, 10))
        fecha_cierre_ss_enviado = datetime.combine(dias_habiles[-9], time(14, 0))
        fecha_fedex_ss_enviado = datetime.combine(dias_habiles[-8], time(11, 30))
        pedido_fedex_hist = "FDX-HIST-2026-0001"
        url_fedex_hist = f"https://www.fedex.com/fedextrack/?trknbr={pedido_fedex_hist}"

        sample_set_enviado = SampleSet(
            estado=EstadoSampleSet.EN_VIAJE_COREA,
            cerrado_en=fecha_cierre_ss_enviado,
            es_pompe_urgente=False,
            retiro_fedex_fecha=fecha_fedex_ss_enviado,
            retiro_fedex_lugar="Laboratorio Central - Calle 50 Nro 1200, La Plata",
            retiro_fedex_url=url_fedex_hist,
            retiro_fedex_pedido_id=pedido_fedex_hist,
        )
        db.session.add(sample_set_enviado)
        db.session.flush()

        _auditar_entidad(
            entidad_tipo=EntidadAuditable.SAMPLE_SET,
            entidad_id=sample_set_enviado.id,
            accion=TipoAccionAuditoria.CREACION,
            usuario_id=transp_u.id,
            origen="usuario",
            cambios={"estado": {"anterior": None, "nuevo": EstadoSampleSet.ABIERTO.value}},
            motivo="Creacion de nuevo sample-set abierto en laboratorio central",
            fecha=fecha_creacion_ss_enviado,
        )

        estudios_en_corea_ids: list[int] = []
        estudio_corea_dani_id: int | None = None
        for i in range(10):
            if i == 0:
                pac_iter = pac_dani
                pat_iter = pat_fabry
                gen_iter = gen_gla
                centro_iter = centro_plaza
            else:
                pac_iter = pac_fabry if i % 2 == 1 else pac_gaucher
                pat_iter = pat_fabry if i % 2 == 1 else pat_gaucher
                gen_iter = gen_gla if i % 2 == 1 else gen_gba1
                centro_iter = centro_city_bell if i % 2 == 1 else centro_ensenada

            dia_muestra = dias_habiles[-12 + (i // 3)]
            hora_slot = time(9 + (i % 4), 0)
            inicio_hist = datetime.combine(dia_muestra, hora_slot)
            toma_hist = inicio_hist + timedelta(minutes=10)
            llegada_hist = inicio_hist + timedelta(hours=4)

            _asegurar_parada_historica(dia_muestra, centro_iter)
            est_hist, muestra_hist = _crear_estudio_con_muestra_en_centro(
                paciente=pac_iter,
                medico=medico,
                patologia=pat_iter,
                gen=gen_iter,
                admin_uid=admin_u.id,
                centro=centro_iter,
                obra_social=osde if i == 0 else None,
                es_pompe_urgente=False,
                estado_final=EstadoEstudio.EN_VIAJE_COREA,
                inicio_turno=inicio_hist,
                tomada_en=toma_hist,
                llegada_lab_central=llegada_hist,
                sample_set=sample_set_enviado,
                transportista_uid=transp_u.id,
                cerrado_ss_en=fecha_cierre_ss_enviado,
                enviado_corea_en=fecha_fedex_ss_enviado,
            )
            estudios_en_corea_ids.append(est_hist.id)
            if i == 0:
                estudio_corea_dani_id = est_hist.id

            _auditar_entidad(
                entidad_tipo=EntidadAuditable.SAMPLE_SET,
                entidad_id=sample_set_enviado.id,
                accion=TipoAccionAuditoria.MODIFICACION,
                usuario_id=transp_u.id,
                origen="usuario",
                cambios={
                    "muestra_agregada_id": {"anterior": None, "nuevo": muestra_hist.id},
                    "estudio_id": {"anterior": None, "nuevo": est_hist.id},
                },
                motivo=f"Incorporacion de muestra #{muestra_hist.id} (Estudio #{est_hist.id})",
                fecha=llegada_hist,
            )

        db.session.flush()
        db.session.refresh(sample_set_enviado)
        ruta_csv_enviado = SampleSetService.ruta_csv_sample_set(sample_set_enviado.id)
        almacenamiento_service.guardar_bytes(
            ruta_csv_enviado,
            SampleSetService._construir_csv_bytes(sample_set_enviado),
            content_type="text/csv; charset=utf-8",
        )
        sample_set_enviado.csv_path = ruta_csv_enviado
        _auditar_entidad(
            entidad_tipo=EntidadAuditable.SAMPLE_SET,
            entidad_id=sample_set_enviado.id,
            accion=TipoAccionAuditoria.CAMBIO_ESTADO,
            usuario_id=transp_u.id,
            origen="usuario",
            cambios={
                "estado": {
                    "anterior": EstadoSampleSet.ABIERTO.value,
                    "nuevo": EstadoSampleSet.CERRADO.value,
                },
                "cantidad_muestras": {"anterior": None, "nuevo": 10},
                "es_pompe_urgente": {"anterior": None, "nuevo": False},
            },
            motivo="Cierre automatico de sample-set al completar 10 muestras",
            fecha=fecha_cierre_ss_enviado,
        )
        _auditar_entidad(
            entidad_tipo=EntidadAuditable.SAMPLE_SET,
            entidad_id=sample_set_enviado.id,
            accion=TipoAccionAuditoria.MODIFICACION,
            usuario_id=admin_u.id,
            origen="usuario",
            cambios={
                "retiro_fedex_pedido_id": {"anterior": None, "nuevo": pedido_fedex_hist},
                "retiro_fedex_fecha": {"anterior": None, "nuevo": fecha_fedex_ss_enviado.isoformat()},
            },
            motivo="Programacion de retiro internacional con FedEx",
            fecha=fecha_cierre_ss_enviado + timedelta(hours=1),
        )
        _auditar_entidad(
            entidad_tipo=EntidadAuditable.SAMPLE_SET,
            entidad_id=sample_set_enviado.id,
            accion=TipoAccionAuditoria.CAMBIO_ESTADO,
            usuario_id=admin_u.id,
            origen="usuario",
            cambios={
                "estado": {
                    "anterior": EstadoSampleSet.CERRADO.value,
                    "nuevo": EstadoSampleSet.EN_VIAJE_COREA.value,
                }
            },
            motivo=f"Confirmacion de retiro por FedEx (pedido {pedido_fedex_hist})",
            fecha=fecha_fedex_ss_enviado,
        )

        # ------------------------------------------------------------------
        # 8. SampleSet #2 ABIERTO con 9 muestras en En laboratorio central
        #    Incluye ordenes del dia previas y auditoria completa de cada incorporacion.
        #    Al llegar las muestras del transportista: la 1ra normal cierra este lote (10/10)
        #    y las demas + Pompe urgente abren y cierran el SampleSet #3.
        # ------------------------------------------------------------------
        sample_set_abierto = SampleSet(
            estado=EstadoSampleSet.ABIERTO,
            es_pompe_urgente=False,
        )
        db.session.add(sample_set_abierto)
        db.session.flush()

        fecha_creacion_ss2 = datetime.combine(dias_habiles[-4], time(13, 15))
        _auditar_entidad(
            entidad_tipo=EntidadAuditable.SAMPLE_SET,
            entidad_id=sample_set_abierto.id,
            accion=TipoAccionAuditoria.CREACION,
            usuario_id=transp_u.id,
            origen="usuario",
            cambios={"estado": {"anterior": None, "nuevo": EstadoSampleSet.ABIERTO.value}},
            motivo="Creacion de nuevo sample-set abierto en laboratorio central",
            fecha=fecha_creacion_ss2,
        )

        muestras_ss_abierto: list[Muestra] = []

        for i in range(9):
            pac_iter = pac_fabry if i % 2 == 0 else pac_gaucher
            pat_iter = pat_fabry if i % 2 == 0 else pat_gaucher
            gen_iter = gen_gla if i % 2 == 0 else gen_gba1
            centro_iter = centro_city_bell if i % 2 == 0 else centro_ensenada
            dia_muestra = dias_habiles[-2 - (i // 3)]
            hora_slot = time(9 + (i % 4), 15)
            inicio_hist = datetime.combine(dia_muestra, hora_slot)
            toma_hist = inicio_hist + timedelta(minutes=10)
            llegada_hist = inicio_hist + timedelta(hours=4)

            _asegurar_parada_historica(dia_muestra, centro_iter)

            est_hist, muestra_hist = _crear_estudio_con_muestra_en_centro(
                paciente=pac_iter,
                medico=medico,
                patologia=pat_iter,
                gen=gen_iter,
                admin_uid=admin_u.id,
                centro=centro_iter,
                obra_social=None,
                es_pompe_urgente=False,
                estado_final=EstadoEstudio.EN_LAB_CENTRAL,
                inicio_turno=inicio_hist,
                tomada_en=toma_hist,
                llegada_lab_central=llegada_hist,
                sample_set=sample_set_abierto,
                transportista_uid=transp_u.id,
            )
            muestras_ss_abierto.append(muestra_hist)
            _auditar_entidad(
                entidad_tipo=EntidadAuditable.SAMPLE_SET,
                entidad_id=sample_set_abierto.id,
                accion=TipoAccionAuditoria.MODIFICACION,
                usuario_id=transp_u.id,
                origen="usuario",
                cambios={
                    "muestra_agregada_id": {"anterior": None, "nuevo": muestra_hist.id},
                    "estudio_id": {"anterior": None, "nuevo": est_hist.id},
                },
                motivo=f"Incorporacion de muestra #{muestra_hist.id} (Estudio #{est_hist.id})",
                fecha=llegada_hist,
            )

        assert len(muestras_ss_abierto) == 9
        assert sample_set_abierto.estado == EstadoSampleSet.ABIERTO

        db.session.commit()

        return {
            "paciente_demo": EMAIL_PACIENTE_DEMO,
            "password": PASSWORD_DEMO,
            "estudio_turno_normal_id": est1.id,
            "estudio_dos_ausencias_id": est2.id,
            "estudio_cuatro_ausencias_id": est3.id,
            "turno_vencido_id": turno_vencido.id,
            "estudio_pompe_id": est_pompe.id,
            "muestra_pompe_id": muestra_pompe.id,
            "estudio_corea_dani_id": estudio_corea_dani_id,
            "estudios_en_corea_ids": estudios_en_corea_ids,
            "sample_set_en_viaje_id": sample_set_enviado.id,
            "estudio_city_bell_id": est_city_bell.id,
            "muestra_city_bell_id": muestra_city_bell.id,
            "estudio_ensenada_id": est_ensenada.id,
            "muestra_ensenada_id": muestra_ensenada.id,
            "sample_set_abierto_id": sample_set_abierto.id,
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Carga datos de presentacion sobre seed_demo_flujo_completo."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reconstruye primero la BD limpia con seed_demo_flujo_completo antes de cargar los datos.",
    )
    args = parser.parse_args()

    if args.reset:
        reconstruir_bd_demo_limpia()

    res = cargar_datos_presentacion()
    print("=================================================================")
    print("DATOS DE PRESENTACION CARGADOS (Clave:", res["password"], ")")
    print("=================================================================")
    print(f"Paciente principal : {res['paciente_demo']}")
    print(f" - Estudio #{res['estudio_turno_normal_id']}: Autorizado (OSDE) -> Sacar turno normal + Toma de muestra")
    print(f" - Estudio #{res['estudio_dos_ausencias_id']}: Turno sacado (ausencias=2/5) -> Reagendar / Cancelar")
    print(
        f" - Estudio #{res['estudio_cuatro_ausencias_id']}: Turno sacado (ausencias=4/5, "
        f"Turno vencido #{res['turno_vencido_id']}) -> Correr procesar-ausencias"
    )
    print(
        f" - Estudio #{res['estudio_pompe_id']}: POMPE URGENTE Lista para retirar "
        f"(Muestra #{res['muestra_pompe_id']} en Plaza Italia)"
    )
    print(
        f" - Estudio #{res['estudio_corea_dani_id']}: En viaje a Corea "
        f"(SampleSet #{res['sample_set_en_viaje_id']}) -> Listo para Remuestreo (E10)"
    )
    print("-----------------------------------------------------------------")
    print("Otros centros en la Orden del Dia (3 centros totales en Bs. As.):")
    print(f" - City Bell : Estudio #{res['estudio_city_bell_id']} / Muestra #{res['muestra_city_bell_id']} (Lista para retirar)")
    print(f" - Ensenada  : Estudio #{res['estudio_ensenada_id']} / Muestra #{res['muestra_ensenada_id']} (Lista para retirar)")
    print("-----------------------------------------------------------------")
    print(
        f"SampleSet #{res['sample_set_en_viaje_id']} EN VIAJE A COREA (10/10, "
        f"{len(res['estudios_en_corea_ids'])} estudios listos para Remuestreo E10)."
    )
    print(
        f"SampleSet #{res['sample_set_abierto_id']} ABIERTO con 9/10 muestras en Lab Central "
        "(al llegar el transportista cierra #2 por 10 y #3 por Pompe urgente)."
    )
    print("=================================================================")


if __name__ == "__main__":
    main()
