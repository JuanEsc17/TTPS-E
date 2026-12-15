"""Seed unificado que combina los 5 seeds de presentacion sin colisiones ni perdida de datos.

Integra en una sola ejecucion limpia (desde cero):
  1. `seed_demo_flujo_completo.py`: configuracion base, catalogos (4 patologias, 9 genes,
     variantes, sintomas SNOMED), obras sociales, 5 centros de extraccion, 1 usuario por rol
     y 2 pacientes base (`paciente@lab.com`, `paciente.fabry@lab.com`).
  2. `seed_juan.py`: especialidades, variantes extra, sintomas SNOMED extra para alta en vivo
     de Mucopolisacaridosis 1 (E23), staff medico/bioinformatico adicional, pacientes
     (`paciente.sofia@lab.com`, `paciente.lucas@lab.com`, `paciente.bautista@lab.com`),
     autorizaciones E40 y los 8 estudios de bioinformatica/resultados/reanalisis/VUS
     con sus archivos de datos crudos y PDFs reales en storage.
  3. `seed_marian.py`: adapta sin duplicar `ASMD` (usa la existente) y dejando libre
     `Mucopolisacaridosis 1` por defecto para E23 (opcional `--con-mps1`), y agrega a
     `camila.mendoza@test.com` con su estudio previo positivo de Fabry + PDF real (E41).
  4. `seed_presentacion.py`: paciente `danicalivilla@gmail.com` y `paciente.gaucher@lab.com`
     con estudios para turnos/cancelacion (E7/E8), toma de muestra (E9), cron de ausencias
     (E33), Pompe urgente (E14), 3 centros para Orden del Dia (E11), SampleSet #1 en viaje
     a Corea para Remuestreo (E10) y SampleSet #2 abierto con 9/10 muestras (E12/E13).
  5. `seed_demo_flujo_economico.py`: 4 pacientes con ids frescos (`_adelantar_ids_pacientes`)
     para presupuesto/cupones/pago (particular y obra social), cuotas en curso y plan anulado.

Uso (desde backend/):
    poetry run python scripts/seed_demo_unificado.py
    poetry run python scripts/seed_demo_unificado.py --con-mps1
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import seed_demo_flujo_completo as seed_base
import seed_demo_flujo_economico as seed_econ
import seed_juan
import seed_marian
import seed_presentacion
from sqlalchemy import func, select
from src import create_app
from src.core.database import db
from src.core.models import (
    Analisis,
    AnalisisGen,
    ConclusionDiagnostica,
    DispositivoConocido,
    Especialidad,
    EstadoEstudio,
    Estudio,
    EstudioGen,
    Gen,
    Medico,
    ObraSocial,
    OrigenGen,
    Paciente,
    PacienteMedicoAutorizado,
    PacienteSintoma,
    Patologia,
    PatologiaGen,
    PatologiaSintoma,
    Presupuesto,
    Resultado,
    Rol,
    SampleSet,
    Sintoma,
    TipoAnalisis,
    Turno,
    Usuario,
)
from src.core.services import almacenamiento_service
from src.core.services.pdf_resultado import construir_pdf_resultado
from src.core.services.seguridad import hashear_password, sha256_hex


def _guardar_pdf_camila(
    estudio: Estudio,
    analisis: Analisis,
    resultado: Resultado,
) -> None:
    pdf = construir_pdf_resultado(
        estudio=estudio,
        analisis=analisis,
        variantes=[],
        diagnostico=resultado.diagnostico,
        fecha_proximo_estudio=resultado.fecha_proximo_estudio,
        generado_en=resultado.generado_en,
    )
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        pdf.output(str(tmp_path))
        almacenamiento_service.guardar_bytes(
            resultado.pdf_path,
            tmp_path.read_bytes(),
            content_type="application/pdf",
        )
    finally:
        tmp_path.unlink(missing_ok=True)


def _cargar_bloque_marian(*, incluir_mps1: bool) -> dict:
    """Ejecuta la parte de seed_marian sin duplicar ASMD ni bloquear E23 salvo que se pida."""
    ahora = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    hashes = {sha256_hex(d) for d in seed_marian.DISPOSITIVOS_POR_DEFECTO}
    hashes.update(db.session.scalars(select(DispositivoConocido.identificador).distinct()).all())

    esp_map = {e.nombre: e for e in db.session.scalars(select(Especialidad)).all()}

    if incluir_mps1:
        item_mps1 = next(
            p for p in seed_marian.PATOLOGIAS_CLINICAS if p["nombre"] == "Mucopolisacaridosis Tipo I"
        )
        pat_mps1 = db.session.scalar(
            select(Patologia).where(Patologia.nombre == item_mps1["nombre"])
        )
        if pat_mps1 is None:
            pat_mps1 = Patologia(nombre=item_mps1["nombre"], descripcion=item_mps1["descripcion"])
            db.session.add(pat_mps1)
            db.session.flush()
            simbolo, _ = item_mps1["gen"]
            gen_idua = db.session.scalar(select(Gen).where(Gen.simbolo == simbolo))
            if gen_idua is not None:
                db.session.add(PatologiaGen(patologia_id=pat_mps1.id, gen_id=gen_idua.id))
            for snomed_id, desc, es_cardinal in item_mps1["sintomas"]:
                sint = db.session.scalar(select(Sintoma).where(Sintoma.snomed_id == snomed_id))
                if sint is None:
                    sint = Sintoma(snomed_id=snomed_id, descripcion=desc)
                    db.session.add(sint)
                    db.session.flush()
                db.session.add(
                    PatologiaSintoma(
                        patologia_id=pat_mps1.id,
                        sintoma_id=sint.id,
                        es_cardinal=es_cardinal,
                    )
                )

    u_med = db.session.scalar(select(Usuario).where(Usuario.email == "medico@lab.com"))
    m_principal = seed_marian._asegurar_medico(
        u_med, "MN-20001", [esp_map["Genética Médica"], esp_map["Clínica Médica"]]
    )

    pat_fabry = db.session.scalar(select(Patologia).where(Patologia.nombre == "Enfermedad de Fabry"))
    gen_gla = db.session.scalar(select(Gen).where(Gen.simbolo == "GLA"))
    sint_acro = db.session.scalar(select(Sintoma).where(Sintoma.snomed_id == "225566008"))

    u_camila = seed_marian._asegurar_usuario(
        email="camila.mendoza@test.com",
        rol=Rol.PACIENTE,
        nombre="Camila",
        apellido="Mendoza",
        telefono="2215667788",
        hashes=hashes,
    )
    p_camila = seed_marian._asegurar_paciente(
        usuario=u_camila,
        medico=m_principal,
        dni="36222333",
        fecha_nacimiento=seed_marian.date(1994, 8, 20),
        patologia=pat_fabry,
        historia_clinica=(
            "Paciente de 32 años con acroparestesias distales y estudio previo "
            "positivo para Enfermedad de Fabry (gen GLA)."
        ),
        sintomas=[sint_acro] if sint_acro is not None else [],
    )
    if (
        db.session.scalar(
            select(PacienteMedicoAutorizado.id).where(
                PacienteMedicoAutorizado.paciente_id == p_camila.id,
                PacienteMedicoAutorizado.medico_id == m_principal.id,
                PacienteMedicoAutorizado.activa.is_(True),
            )
        )
        is None
    ):
        db.session.add(
            PacienteMedicoAutorizado(
                paciente_id=p_camila.id,
                medico_id=m_principal.id,
                otorgada_por_usuario_id=m_principal.usuario_id,
                activa=True,
                otorgada_en=ahora - timedelta(days=5),
            )
        )

    est_camila = db.session.scalar(
        select(Estudio).where(Estudio.paciente_id == p_camila.id).order_by(Estudio.id.asc())
    )
    pdf_pendiente: tuple[Estudio, Analisis, Resultado] | None = None
    if est_camila is None:
        est_camila = Estudio(
            paciente_id=p_camila.id,
            medico_id=m_principal.id,
            patologia_sospechada_id=pat_fabry.id,
            estado=EstadoEstudio.RESULTADO_CARGADO,
            quiere_hallazgos_secundarios=False,
            es_pompe_urgente=False,
        )
        db.session.add(est_camila)
        db.session.flush()

        db.session.add(
            EstudioGen(estudio_id=est_camila.id, gen_id=gen_gla.id, origen=OrigenGen.PATOLOGIA)
        )
        analisis = Analisis(
            estudio_id=est_camila.id,
            tipo=TipoAnalisis.INICIAL,
            bioinformatico_id=None,
            solicitado_por_id=None,
        )
        db.session.add(analisis)
        db.session.flush()
        db.session.add(AnalisisGen(analisis_id=analisis.id, gen_id=gen_gla.id))
        res_camila = Resultado(
            analisis_id=analisis.id,
            positivo=True,
            diagnostico=ConclusionDiagnostica.POSITIVO,
            pdf_path=f"storage/resultados/estudio_{est_camila.id}_e41.pdf",
        )
        db.session.add(res_camila)
        db.session.flush()
        pdf_pendiente = (est_camila, analisis, res_camila)

    db.session.commit()

    if pdf_pendiente is not None:
        _guardar_pdf_camila(*pdf_pendiente)

    return {"estudio_camila_id": est_camila.id}


def _cargar_bloque_economico() -> dict:
    """Ejecuta la carga de seed_demo_flujo_economico sin volver a resetear la BD."""
    ahora = seed_econ._ahora_utc_naive()
    pwd_hash = hashear_password(seed_base.PASSWORD_DEMO)

    u_medico = db.session.scalar(select(Usuario).where(Usuario.email == seed_econ.EMAIL_MEDICO))
    medico = db.session.scalar(select(Medico).where(Medico.usuario_id == u_medico.id))
    u_admin = db.session.scalar(
        select(Usuario).where(Usuario.email == seed_econ.EMAIL_ADMINISTRATIVO)
    )
    dispositivos = set(
        db.session.scalars(
            select(DispositivoConocido.identificador).where(
                DispositivoConocido.usuario_id == u_admin.id
            )
        ).all()
    )

    primer_id = seed_econ._adelantar_ids_pacientes()
    resumen: list[dict] = []

    for idx, datos in enumerate(seed_econ.PACIENTES_FLUJO, start=1):
        patologia = db.session.scalar(
            select(Patologia).where(Patologia.nombre == datos["patologia"])
        )

        usuario = Usuario(
            email=datos["email"],
            password_hash=pwd_hash,
            rol=Rol.PACIENTE,
            nombre=datos["nombre"],
            apellido=datos["apellido"],
            telefono=datos["telefono"],
            debe_cambiar_password=False,
        )
        db.session.add(usuario)
        db.session.flush()

        for disp_hash in sorted(dispositivos):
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
            dni=datos["dni"],
            fecha_nacimiento=datos["fecha_nacimiento"],
            diagnostico_presuntivo_id=patologia.id,
            historia_clinica=datos["historia_clinica"],
            tipo_sospecha="clinica",
        )
        db.session.add(paciente)
        db.session.flush()

        sintomas_ids = db.session.scalars(
            select(PatologiaSintoma.sintoma_id).where(PatologiaSintoma.patologia_id == patologia.id)
        ).all()
        for sintoma_id in sintomas_ids:
            db.session.add(PacienteSintoma(paciente_id=paciente.id, sintoma_id=sintoma_id))
        db.session.add(
            PacienteMedicoAutorizado(
                paciente_id=paciente.id,
                medico_id=medico.id,
                otorgada_por_usuario_id=u_medico.id,
                activa=True,
            )
        )

        estudio = Estudio(
            paciente_id=paciente.id,
            medico_id=medico.id,
            patologia_sospechada_id=patologia.id,
            estado=EstadoEstudio.CREADO,
            es_pompe_urgente=False,
            ausencias=5 if datos["plan"] == "anulado" else 0,
            created_at=ahora - timedelta(days=idx),
        )
        db.session.add(estudio)
        db.session.flush()

        genes = seed_econ._genes_para(patologia, datos["genes"])
        for gen, origen in genes:
            db.session.add(EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=origen))

        cuotas = None
        if datos["plan"] is not None:
            monto = Decimal(500 + max(0, len(genes) - 5) * 30).quantize(Decimal("0.01"))
            presupuesto = Presupuesto(
                estudio_id=estudio.id,
                emitido_por_id=u_admin.id,
                cantidad_genes=len(genes),
                monto_total_usd=monto,
            )
            db.session.add(presupuesto)
            db.session.flush()
            cuotas = seed_econ._crear_plan_cuotas(presupuesto, estudio, datos["plan"])

        resumen.append(
            {
                "email": usuario.email,
                "nombre": f"{usuario.nombre} {usuario.apellido}",
                "dni": paciente.dni,
                "paciente_id": paciente.id,
                "estudio_id": estudio.id,
                "genes": len(genes),
                "cuotas": cuotas,
                "etiqueta": datos["etiqueta"],
            }
        )

    db.session.commit()
    return {"pacientes": resumen, "primer_id": primer_id}


def cargar_demo_unificada(*, incluir_mps1: bool = False) -> dict:
    """Reconstruye la BD limpia y carga todos los seeds combinados sin conflictos."""
    res_base = seed_base.reconstruir_bd_demo_limpia()

    app = create_app()
    with app.app_context():
        res_juan = seed_juan.sembrar_escenarios_juan()
        res_marian = _cargar_bloque_marian(incluir_mps1=incluir_mps1)

    res_presentacion = seed_presentacion.cargar_datos_presentacion()

    with app.app_context():
        res_economico = _cargar_bloque_economico()
        totales = {
            "usuarios": db.session.scalar(select(func.count(Usuario.id))),
            "pacientes": db.session.scalar(select(func.count(Paciente.id))),
            "patologias": db.session.scalar(select(func.count(Patologia.id))),
            "estudios": db.session.scalar(select(func.count(Estudio.id))),
            "turnos": db.session.scalar(select(func.count(Turno.id))),
            "sample_sets": db.session.scalar(select(func.count(SampleSet.id))),
            "obras_sociales": db.session.scalar(select(func.count(ObraSocial.id))),
        }

    return {
        "password": seed_base.PASSWORD_DEMO,
        "incluir_mps1": incluir_mps1,
        "base": res_base,
        "juan": res_juan,
        "marian": res_marian,
        "presentacion": res_presentacion,
        "economico": res_economico,
        "totales": totales,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Seed unificado: demo_flujo_completo + juan + marian + presentacion + flujo_economico."
        )
    )
    parser.add_argument(
        "--con-mps1",
        action="store_true",
        help="Precarga Mucopolisacaridosis Tipo I (por defecto queda libre para probar alta E23).",
    )
    args = parser.parse_args()

    res = cargar_demo_unificada(incluir_mps1=args.con_mps1)
    t = res["totales"]
    pres = res["presentacion"]

    print("=" * 72)
    print(f"SEED UNIFICADO CARGADO SIN CONFLICTOS (clave comun: {res['password']})")
    print("En navegador: localStorage.setItem('exoma_dispositivo_id', 'pc-lab')")
    print("=" * 72)
    print(
        f"Totales BD -> Usuarios: {t['usuarios']} | Pacientes: {t['pacientes']} | "
        f"Patologias: {t['patologias']} | Estudios: {t['estudios']} | "
        f"Turnos: {t['turnos']} | SampleSets: {t['sample_sets']}"
    )
    if not res["incluir_mps1"]:
        print("Nota: Mucopolisacaridosis 1 quedo libre para probar alta en vivo (E23) y ASMD sin duplicar.")
    print("-" * 72)
    print("1. Flujo Economico (ids de paciente frescos desde", res["economico"]["primer_id"] + 1, "):")
    for p in res["economico"]["pacientes"]:
        print(f"   - Estudio #{p['estudio_id']:<3d} | {p['email']:30s} | {p['etiqueta']}")
    print("2. Presentacion (Turnos, Toma, Cron Ausencias, Transporte, SampleSets, Remuestreo):")
    print(f"   - Paciente: {pres['paciente_demo']} (Estudios #{pres['estudio_turno_normal_id']}, #{pres['estudio_dos_ausencias_id']}, #{pres['estudio_cuatro_ausencias_id']}, Pompe #{pres['estudio_pompe_id']}, Corea #{pres['estudio_corea_dani_id']})")
    print(f"   - SampleSet #{pres['sample_set_en_viaje_id']} EN_VIAJE_COREA (10/10) | SampleSet #{pres['sample_set_abierto_id']} ABIERTO (9/10)")
    print("3. Juan (Bioinformatica, Variantes, Resultados, Reanalisis, VUS, E40):")
    for est in res["juan"]["estudios"]:
        print(f"   - Estudio #{est['estudio_id']:<3d} | {est['estado']:28s} | {est['escenarios']}")
    print("4. Marian (E41 Familiar + E40):")
    print(f"   - Camila Mendoza (DNI 36222333) -> Estudio #{res['marian']['estudio_camila_id']} (RESULTADO_CARGADO + PDF)")
    print("=" * 72)


if __name__ == "__main__":
    main()
