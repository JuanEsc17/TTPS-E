"""Script idempotente para cargar un estudio VUS proximo a vencer (Escenario 43)."""
from __future__ import annotations

import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path

from sqlalchemy import select, text
from src import create_app
from src.core.database import create_tables, db
from src.core.models import (
    Analisis,
    AnalisisGen,
    AnalisisVariante,
    ClasificacionVariante,
    ConclusionDiagnostica,
    DatosCrudos,
    EntidadAuditable,
    EstadoEstudio,
    Estudio,
    EstudioGen,
    Gen,
    OrigenGen,
    Paciente,
    Patologia,
    PatologiaGen,
    RegistroModificacion,
    Resultado,
    Rol,
    TipoAccionAuditoria,
    TipoAnalisis,
    Usuario,
    Variante,
)
from src.core.services import almacenamiento_service, estudio_service
from src.core.services.estudio_service import hoy_argentina
from src.core.services.pdf_resultado import construir_pdf_resultado

EMAIL_PACIENTE_OBJETIVO = "juanescudero074@gmail.com"
NOMBRE_PATOLOGIA_VUS = "ASMD (Deficiencia de esfingomielinasa ácida)"
SIMBOLO_GEN_VUS = "SMPD1"
NOTACION_VARIANTE_VUS = "c.-12G>A"
DIAS_HASTA_VENCIMIENTO = 5


def _restar_un_anio(fecha: date) -> date:
    try:
        return fecha.replace(year=fecha.year - 1)
    except ValueError:
        return date(fecha.year - 1, 2, 28)


def _asegurar_indice_parcial_vus() -> None:
    if db.engine.dialect.name != "postgresql":
        return
    with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(
            text(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_estudios_reevaluacion_vus "
                "ON estudios (fecha_reevaluacion_vus) "
                "WHERE fecha_reevaluacion_vus IS NOT NULL"
            )
        )
        conn.execute(text("DROP INDEX CONCURRENTLY IF EXISTS ix_estudios_fecha_reevaluacion_vus"))


def _asegurar_patologia_y_variante() -> tuple[Patologia, Gen, Variante]:
    patologia = db.session.scalar(
        select(Patologia).where(Patologia.nombre.ilike("%ASMD%"))
    )
    if patologia is None:
        patologia = Patologia(
            nombre=NOMBRE_PATOLOGIA_VUS,
            descripcion="Enfermedad lisosomal causada por deficiencia de esfingomielinasa acida (gen SMPD1).",
        )
        db.session.add(patologia)
        db.session.flush()

    gen = db.session.scalar(select(Gen).where(Gen.simbolo == SIMBOLO_GEN_VUS))
    if gen is None:
        gen = Gen(
            simbolo=SIMBOLO_GEN_VUS,
            nombre="Sphingomyelin phosphodiesterase 1",
            es_hallazgo_secundario=False,
        )
        db.session.add(gen)
        db.session.flush()

    vinculo = db.session.get(PatologiaGen, (patologia.id, gen.id))
    if vinculo is None:
        db.session.add(PatologiaGen(patologia_id=patologia.id, gen_id=gen.id))
        db.session.flush()

    variante = db.session.scalar(
        select(Variante).where(
            Variante.gen_id == gen.id,
            Variante.clasificacion == ClasificacionVariante.VUS,
        )
    )
    if variante is None:
        variante = Variante(
            gen_id=gen.id,
            notacion=NOTACION_VARIANTE_VUS,
            clinvar_id=f"{SIMBOLO_GEN_VUS}:{NOTACION_VARIANTE_VUS}",
            clasificacion=ClasificacionVariante.VUS,
        )
        db.session.add(variante)
        db.session.flush()

    return patologia, gen, variante


def _generar_y_guardar_pdf(estudio: Estudio, analisis: Analisis, resultado: Resultado, variante: Variante) -> None:
    pdf = construir_pdf_resultado(
        estudio=estudio,
        analisis=analisis,
        variantes=[variante],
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


def sembrar_ejemplo_vus_proximo(
    email_paciente: str = EMAIL_PACIENTE_OBJETIVO,
    dias_restantes: int = DIAS_HASTA_VENCIMIENTO,
) -> dict:
    """Crea o actualiza un estudio VUS proximo a vencer para el paciente indicado."""
    create_tables()
    _asegurar_indice_parcial_vus()

    usuario = db.session.scalar(select(Usuario).where(Usuario.email == email_paciente))
    if usuario is None or usuario.paciente is None:
        raise RuntimeError(f"No existe un paciente registrado con email '{email_paciente}'.")

    paciente: Paciente = usuario.paciente
    bio_user = db.session.scalar(
        select(Usuario).where(Usuario.rol == Rol.BIOINFORMATICO).order_by(Usuario.id.asc())
    )
    admin_user = db.session.scalar(
        select(Usuario).where(Usuario.rol == Rol.ADMINISTRATIVO).order_by(Usuario.id.asc())
    )
    cargado_por_id = admin_user.id if admin_user else usuario.id
    bio_id = bio_user.id if bio_user else None

    patologia, gen, variante = _asegurar_patologia_y_variante()

    hoy = hoy_argentina()
    fecha_reevaluacion = hoy + timedelta(days=dias_restantes)
    fecha_emision_dt = datetime.combine(_restar_un_anio(fecha_reevaluacion), time(14, 30, 0))

    estudio = db.session.scalar(
        select(Estudio)
        .where(
            Estudio.paciente_id == paciente.id,
            Estudio.patologia_sospechada_id == patologia.id,
        )
        .order_by(Estudio.id.desc())
    )

    creado = False
    if estudio is None:
        creado = True
        estudio = Estudio(
            paciente_id=paciente.id,
            medico_id=paciente.medico_id,
            patologia_sospechada_id=patologia.id,
            estado=EstadoEstudio.RESULTADO_CARGADO,
            quiere_hallazgos_secundarios=False,
            es_pompe_urgente=False,
            ausencias=0,
            fecha_reevaluacion_vus=fecha_reevaluacion,
            created_at=fecha_emision_dt,
            updated_at=fecha_emision_dt,
        )
        db.session.add(estudio)
        db.session.flush()

        db.session.add(
            EstudioGen(estudio_id=estudio.id, gen_id=gen.id, origen=OrigenGen.PATOLOGIA)
        )

        dc_rel = f"storage/datos_crudos/estudio_{estudio.id}.txt"
        almacenamiento_service.guardar_bytes(
            dc_rel,
            b">SMPD1_EXON_DEMO\nATCGATCGATCGATCGATCGATCGATCG\n",
            content_type="text/plain; charset=utf-8",
        )
        db.session.add(
            DatosCrudos(
                estudio_id=estudio.id,
                cargado_por_id=cargado_por_id,
                archivo_path=dc_rel,
                cargado_en=fecha_emision_dt,
            )
        )

        analisis = Analisis(
            estudio_id=estudio.id,
            tipo=TipoAnalisis.INICIAL,
            bioinformatico_id=bio_id,
            created_at=fecha_emision_dt,
        )
        db.session.add(analisis)
        db.session.flush()

        db.session.add(AnalisisGen(analisis_id=analisis.id, gen_id=gen.id))
        db.session.add(AnalisisVariante(analisis_id=analisis.id, variante_id=variante.id))

        pdf_rel = f"storage/resultados/resultado_analisis_{analisis.id}.pdf"
        resultado = Resultado(
            analisis_id=analisis.id,
            positivo=False,
            diagnostico=ConclusionDiagnostica.VUS,
            fecha_proximo_estudio=fecha_reevaluacion,
            pdf_path=pdf_rel,
            generado_en=fecha_emision_dt,
        )
        db.session.add(resultado)
        db.session.flush()

        db.session.add(
            RegistroModificacion(
                entidad_tipo=EntidadAuditable.ESTUDIO,
                entidad_id=estudio.id,
                accion=TipoAccionAuditoria.CAMBIO_ESTADO,
                usuario_id=bio_id,
                origen="usuario",
                cambios={
                    "estado": {
                        "anterior": EstadoEstudio.EN_ANALISIS_BIOINFORMATICO.value,
                        "nuevo": EstadoEstudio.RESULTADO_CARGADO.value,
                    },
                    "resultado_id": {"anterior": None, "nuevo": resultado.id},
                    "diagnostico": {"anterior": None, "nuevo": ConclusionDiagnostica.VUS.value},
                    "fecha_reevaluacion_vus": {
                        "anterior": None,
                        "nuevo": fecha_reevaluacion.isoformat(),
                    },
                },
                motivo="Programación automática de nuevo estudio en 1 año por diagnóstico VUS",
                fecha=fecha_emision_dt,
            )
        )
    else:
        estudio.estado = EstadoEstudio.RESULTADO_CARGADO
        estudio.fecha_reevaluacion_vus = fecha_reevaluacion
        analisis = estudio.analisis[-1]
        resultado = analisis.resultado
        assert resultado is not None
        resultado.diagnostico = ConclusionDiagnostica.VUS
        resultado.positivo = False
        resultado.fecha_proximo_estudio = fecha_reevaluacion
        resultado.generado_en = fecha_emision_dt

    db.session.commit()
    _generar_y_guardar_pdf(estudio, analisis, resultado, variante)

    agenda = estudio_service.consultar_seguimiento_vus(usuario=usuario)
    return {
        "creado": creado,
        "estudio_id": estudio.id,
        "analisis_id": analisis.id,
        "resultado_id": resultado.id,
        "paciente_email": usuario.email,
        "medico_email": estudio.medico.usuario.email if estudio.medico and estudio.medico.usuario else None,
        "patologia": patologia.nombre,
        "gen": gen.simbolo,
        "variante_vus": variante.notacion,
        "resultado_fecha": resultado.generado_en.date().isoformat(),
        "fecha_reevaluacion_vus": fecha_reevaluacion.isoformat(),
        "dias_restantes": (fecha_reevaluacion - hoy).days,
        "agenda_paciente": agenda,
    }


def main() -> None:
    app = create_app()
    with app.app_context():
        resumen = sembrar_ejemplo_vus_proximo()
        print("OK SEED VUS:", resumen)
        if db.engine.dialect.name == "postgresql":
            plan = db.session.execute(
                text(
                    "EXPLAIN (ANALYZE, BUFFERS) "
                    "SELECT id, fecha_reevaluacion_vus FROM estudios "
                    "WHERE fecha_reevaluacion_vus IS NOT NULL "
                    "ORDER BY fecha_reevaluacion_vus ASC, id ASC"
                )
            ).scalars().all()
            print("--- EXPLAIN ANALYZE ---")
            for linea in plan:
                print(linea)


if __name__ == "__main__":
    main()
