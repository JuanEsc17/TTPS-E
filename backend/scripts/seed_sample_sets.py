"""Script idempotente para limpiar los SampleSets de remuestreo y poblar 4 lotes realistas (E12/E13)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select, update
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    CentroExtraccion,
    EntidadAuditable,
    EstadoEstudio,
    EstadoSampleSet,
    Estudio,
    Medico,
    Muestra,
    Paciente,
    Patologia,
    RegistroModificacion,
    Rol,
    SampleSet,
    Turno,
    Usuario,
)
from src.core.services import almacenamiento_service
from src.core.services.sample_set_service import SampleSetService
from src.core.services.seguridad import hashear_password

PASSWORD_DEFAULT = "Clave1234"
EMAIL_PREFIJO_SEED = "seed.ss."

NOMBRES_DEMO = [
    ("Mateo", "Gomez"),
    ("Lucia", "Fernandez"),
    ("Tomas", "Benitez"),
    ("Camila", "Rojas"),
    ("Sofia", "Pereyra"),
    ("Julian", "Acosta"),
    ("Valentina", "Molina"),
    ("Santiago", "Herrera"),
    ("Martina", "Castro"),
    ("Bautista", "Diaz"),
    ("Emilia", "Navarro"),
    ("Joaquin", "Silva"),
    ("Catalina", "Morales"),
    ("Nicolas", "Suarez"),
    ("Renata", "Vega"),
    ("Facundo", "Ortega"),
    ("Abril", "Ramos"),
    ("Santino", "Medina"),
    ("Delfina", "Flores"),
    ("Ignacio", "Ruiz"),
    ("Alma", "Cabrera"),
    ("Bruno", "Paz"),
    ("Lara", "Campos"),
    ("Thiago", "Ibarra"),
    ("Isabella", "Reyes"),
    ("Franco", "Mendez"),
    ("Bianca", "Vargas"),
]


def _ahora_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _asegurar_patologia(nombre: str, descripcion: str) -> Patologia:
    pat = db.session.scalar(select(Patologia).where(Patologia.nombre == nombre))
    if pat is None:
        pat = Patologia(nombre=nombre, descripcion=descripcion)
        db.session.add(pat)
        db.session.flush()
    return pat


def _asegurar_centro() -> CentroExtraccion:
    centro = db.session.scalar(select(CentroExtraccion).order_by(CentroExtraccion.id.asc()))
    if centro is None:
        centro = CentroExtraccion(
            nombre="Laboratorio Central La Plata",
            direccion="Calle 50 Nro 1200, La Plata",
            provincia="Buenos Aires",
            latitud=-34.9215,
            longitud=-57.9384,
        )
        db.session.add(centro)
        db.session.flush()
    return centro


def _asegurar_medico() -> Medico:
    medico = db.session.scalar(select(Medico).order_by(Medico.id.asc()))
    if medico is None:
        raise RuntimeError(
            "No hay medicos en la BD. Ejecuta primero: poetry run python scripts/seed_roles.py"
        )
    return medico


def _asegurar_admin_id() -> int | None:
    return db.session.scalar(
        select(Usuario.id).where(Usuario.rol == Rol.ADMINISTRATIVO).order_by(Usuario.id.asc())
    )


def _limpiar_sample_sets_previos() -> list[int]:
    """Elimina lotes incompletos heredados de remuestreo y registros previos de este seed."""
    eliminados: list[int] = []
    lotes_a_borrar: dict[int, SampleSet] = {}

    # 1) Los 2 SampleSets heredados de seed_remuestreo (con 2/3 muestras en viaje a Corea)
    for ss in db.session.scalars(
        select(SampleSet).where(
            SampleSet.retiro_fedex_pedido_id.in_(("FEDEX-SEED-901", "FEDEX-SEED-902"))
        )
    ).all():
        lotes_a_borrar[ss.id] = ss

    # 2) Cualquier SampleSet asociado a pacientes de este mismo seed (idempotencia)
    usuarios_seed = db.session.scalars(
        select(Usuario).where(Usuario.email.like(f"{EMAIL_PREFIJO_SEED}%@exoma.test"))
    ).all()
    u_seed_ids = [u.id for u in usuarios_seed]
    est_seed_ids: list[int] = []
    if u_seed_ids:
        pac_ids = list(
            db.session.scalars(select(Paciente.id).where(Paciente.usuario_id.in_(u_seed_ids))).all()
        )
        if pac_ids:
            est_seed_ids = list(
                db.session.scalars(
                    select(Estudio.id).where(Estudio.paciente_id.in_(pac_ids))
                ).all()
            )
            if est_seed_ids:
                ss_ids = list(
                    db.session.scalars(
                        select(Muestra.sample_set_id).where(
                            Muestra.estudio_id.in_(est_seed_ids),
                            Muestra.sample_set_id.is_not(None),
                        )
                    ).all()
                )
                for ss_id in set(ss_ids):
                    ss = db.session.get(SampleSet, ss_id)
                    if ss is not None:
                        lotes_a_borrar[ss.id] = ss

    for ss_id, ss in lotes_a_borrar.items():
        if ss.csv_path:
            SampleSetService.limpiar_archivos_silencioso([ss.csv_path])
        db.session.execute(
            update(Muestra).where(Muestra.sample_set_id == ss_id).values(sample_set_id=None)
        )
        db.session.execute(
            delete(RegistroModificacion).where(
                RegistroModificacion.entidad_tipo == EntidadAuditable.SAMPLE_SET,
                RegistroModificacion.entidad_id == ss_id,
            )
        )
        db.session.delete(ss)
        eliminados.append(ss_id)

    if est_seed_ids:
        db.session.execute(
            delete(RegistroModificacion).where(
                RegistroModificacion.entidad_tipo == EntidadAuditable.ESTUDIO,
                RegistroModificacion.entidad_id.in_(est_seed_ids),
            )
        )
        db.session.execute(delete(Muestra).where(Muestra.estudio_id.in_(est_seed_ids)))
        db.session.execute(delete(Turno).where(Turno.estudio_id.in_(est_seed_ids)))
        db.session.execute(delete(Estudio).where(Estudio.id.in_(est_seed_ids)))

    db.session.flush()
    return eliminados


def _crear_muestra_paciente(
    *,
    indice: int,
    medico: Medico,
    centro: CentroExtraccion,
    patologia: Patologia,
    estado_estudio: EstadoEstudio,
    es_pompe_urgente: bool,
    sample_set: SampleSet,
    marca_tiempo: datetime,
    pwd_hash: str,
) -> None:
    nombre, apellido = NOMBRES_DEMO[(indice - 1) % len(NOMBRES_DEMO)]
    email = f"{EMAIL_PREFIJO_SEED}{indice:02d}@exoma.test"
    dni = f"59100{indice:03d}"
    fecha_nac = (
        date.today() - timedelta(days=55)
        if es_pompe_urgente
        else date(1990 + (indice % 10), ((indice - 1) % 12) + 1, ((indice - 1) % 27) + 1)
    )

    u_pac = db.session.scalar(select(Usuario).where(Usuario.email == email))
    if u_pac is None:
        u_pac = Usuario(
            email=email,
            password_hash=pwd_hash,
            rol=Rol.PACIENTE,
            nombre=nombre,
            apellido=apellido,
            telefono=f"221600{indice:04d}",
            debe_cambiar_password=False,
        )
        db.session.add(u_pac)
        db.session.flush()
    else:
        u_pac.nombre = nombre
        u_pac.apellido = apellido

    paciente = db.session.scalar(select(Paciente).where(Paciente.usuario_id == u_pac.id))
    if paciente is None:
        dni_final = (
            dni
            if db.session.scalar(select(Paciente.id).where(Paciente.dni == dni)) is None
            else f"99{u_pac.id:06d}"
        )
        paciente = Paciente(
            usuario_id=u_pac.id,
            medico_id=medico.id,
            dni=dni_final,
            fecha_nacimiento=fecha_nac,
            diagnostico_presuntivo_id=patologia.id,
            historia_clinica=f"HC-SS-{indice:02d}",
            tipo_sospecha="clinica",
        )
        db.session.add(paciente)
        db.session.flush()
    else:
        paciente.fecha_nacimiento = fecha_nac
        paciente.diagnostico_presuntivo_id = patologia.id

    estudio = Estudio(
        paciente_id=paciente.id,
        medico_id=medico.id,
        patologia_sospechada_id=patologia.id,
        estado=estado_estudio,
        es_pompe_urgente=es_pompe_urgente,
        ausencias=0,
    )
    db.session.add(estudio)
    db.session.flush()

    turno = Turno(
        centro_id=centro.id,
        paciente_id=paciente.id,
        estudio_id=estudio.id,
        inicio=marca_tiempo - timedelta(days=1),
        activo=False,
        asistio=True,
    )
    db.session.add(turno)
    db.session.flush()

    muestra = Muestra(
        estudio_id=estudio.id,
        turno_id=turno.id,
        sample_set_id=sample_set.id,
        tomada_en=marca_tiempo - timedelta(days=1),
        llegada_lab_central=marca_tiempo,
    )
    db.session.add(muestra)
    sample_set.muestras.append(muestra)
    db.session.flush()


def cargar_sample_sets_demo() -> dict[str, object]:
    app = create_app()
    with app.app_context():
        create_tables()
        ahora = _ahora_naive()
        eliminados = _limpiar_sample_sets_previos()

        medico = _asegurar_medico()
        centro = _asegurar_centro()
        admin_id = _asegurar_admin_id()
        pat_fabry = _asegurar_patologia(
            "Enfermedad de Fabry",
            "Patologia lisosomal de almacenamiento.",
        )
        pat_pompe = _asegurar_patologia(
            "Enfermedad de Pompe",
            "Glucogenosis tipo II por deficit de GAA.",
        )
        pwd_hash = hashear_password(PASSWORD_DEFAULT)

        idx = 1

        # 1) SampleSet en viaje a Corea completo (10/10)
        ss_viaje = SampleSet(
            estado=EstadoSampleSet.EN_VIAJE_COREA,
            es_pompe_urgente=False,
            cerrado_en=ahora - timedelta(days=2),
            retiro_fedex_fecha=ahora - timedelta(days=1),
            retiro_fedex_lugar="Laboratorio Central - Calle 50 Nro 1200, La Plata",
            retiro_fedex_pedido_id="FDX-SEED-COREA-10",
            retiro_fedex_url="https://blcecvxqrkvotawkunxk.supabase.co/functions/v1/fedex/retiros/FDX-SEED-COREA-10",
        )
        db.session.add(ss_viaje)
        db.session.flush()
        for _ in range(10):
            _crear_muestra_paciente(
                indice=idx,
                medico=medico,
                centro=centro,
                patologia=pat_fabry,
                estado_estudio=EstadoEstudio.EN_VIAJE_COREA,
                es_pompe_urgente=False,
                sample_set=ss_viaje,
                marca_tiempo=ahora - timedelta(days=2),
                pwd_hash=pwd_hash,
            )
            idx += 1
        ruta_csv_viaje = SampleSetService.ruta_csv_sample_set(ss_viaje.id)
        almacenamiento_service.guardar_bytes(
            ruta_csv_viaje,
            SampleSetService._construir_csv_bytes(ss_viaje),
            content_type="text/csv; charset=utf-8",
        )
        ss_viaje.csv_path = ruta_csv_viaje

        # 2) SampleSet cerrado por completar 10/10 muestras (listo para programar FedEx)
        ss_cerrado_10 = SampleSet(
            estado=EstadoSampleSet.CERRADO,
            es_pompe_urgente=False,
            cerrado_en=ahora - timedelta(hours=3),
        )
        db.session.add(ss_cerrado_10)
        db.session.flush()
        for _ in range(10):
            _crear_muestra_paciente(
                indice=idx,
                medico=medico,
                centro=centro,
                patologia=pat_fabry,
                estado_estudio=EstadoEstudio.EN_ESPERA_RETIRO,
                es_pompe_urgente=False,
                sample_set=ss_cerrado_10,
                marca_tiempo=ahora - timedelta(hours=3),
                pwd_hash=pwd_hash,
            )
            idx += 1
        SampleSetService.generar_csv_sample_set_en_tx(
            ss_cerrado_10,
            usuario_id=admin_id,
            origen="sistema",
        )

        # 3) SampleSet cerrado por Pompe urgente (3/10 muestras, listo para programar FedEx)
        ss_cerrado_pompe = SampleSet(
            estado=EstadoSampleSet.CERRADO,
            es_pompe_urgente=True,
            cerrado_en=ahora - timedelta(hours=1),
        )
        db.session.add(ss_cerrado_pompe)
        db.session.flush()
        for n in range(3):
            es_pompe = n == 2
            _crear_muestra_paciente(
                indice=idx,
                medico=medico,
                centro=centro,
                patologia=pat_pompe if es_pompe else pat_fabry,
                estado_estudio=EstadoEstudio.EN_ESPERA_RETIRO,
                es_pompe_urgente=es_pompe,
                sample_set=ss_cerrado_pompe,
                marca_tiempo=ahora - timedelta(hours=1),
                pwd_hash=pwd_hash,
            )
            idx += 1
        SampleSetService.generar_csv_sample_set_en_tx(
            ss_cerrado_pompe,
            usuario_id=admin_id,
            origen="sistema",
        )

        # 4) Unico SampleSet abierto (4/10 muestras)
        ss_abierto = SampleSet(
            estado=EstadoSampleSet.ABIERTO,
            es_pompe_urgente=False,
        )
        db.session.add(ss_abierto)
        db.session.flush()
        for _ in range(4):
            _crear_muestra_paciente(
                indice=idx,
                medico=medico,
                centro=centro,
                patologia=pat_fabry,
                estado_estudio=EstadoEstudio.EN_LAB_CENTRAL,
                es_pompe_urgente=False,
                sample_set=ss_abierto,
                marca_tiempo=ahora - timedelta(minutes=20),
                pwd_hash=pwd_hash,
            )
            idx += 1

        db.session.commit()
        return {
            "eliminados_ids": eliminados,
            "creados": [
                (ss_viaje.id, ss_viaje.estado.value, len(ss_viaje.muestras), ss_viaje.es_pompe_urgente),
                (
                    ss_cerrado_10.id,
                    ss_cerrado_10.estado.value,
                    len(ss_cerrado_10.muestras),
                    ss_cerrado_10.es_pompe_urgente,
                ),
                (
                    ss_cerrado_pompe.id,
                    ss_cerrado_pompe.estado.value,
                    len(ss_cerrado_pompe.muestras),
                    ss_cerrado_pompe.es_pompe_urgente,
                ),
                (
                    ss_abierto.id,
                    ss_abierto.estado.value,
                    len(ss_abierto.muestras),
                    ss_abierto.es_pompe_urgente,
                ),
            ],
        }


if __name__ == "__main__":
    res = cargar_sample_sets_demo()
    print(f"SampleSets eliminados: {res['eliminados_ids']}")
    print("SampleSets creados:")
    for ss_id, estado, cant, pompe in res["creados"]:
        print(f" - SampleSet #{ss_id}: estado={estado} | muestras={cant}/10 | pompe_urgente={pompe}")
