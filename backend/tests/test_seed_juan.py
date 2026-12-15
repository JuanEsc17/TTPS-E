"""Tests de verificacion e idempotencia para backend/scripts/seed_juan.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy import func, select
from src.core.database import db
from src.core.models import (
    Analisis,
    Aviso,
    ClasificacionVariante,
    DatosCrudos,
    EstadoEstudio,
    Estudio,
    Gen,
    Medico,
    Paciente,
    PacienteMedicoAutorizado,
    Patologia,
    PatologiaSintoma,
    RegistroModificacion,
    Resultado,
    Sintoma,
    Usuario,
    Variante,
)
from src.core.services import (
    almacenamiento_service,
    bioinformatica_service,
    estudio_service,
)


def _cargar_sembrar_escenarios_juan():
    ruta = Path(__file__).resolve().parents[1] / "scripts" / "seed_juan.py"
    spec = importlib.util.spec_from_file_location("seed_juan", ruta)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.sembrar_escenarios_juan


def _conteos_tablas() -> dict[str, int]:
    modelos = (
        Usuario,
        Medico,
        Paciente,
        Patologia,
        Sintoma,
        PatologiaSintoma,
        Gen,
        Variante,
        PacienteMedicoAutorizado,
        Estudio,
        DatosCrudos,
        Analisis,
        Resultado,
        Aviso,
        RegistroModificacion,
    )
    return {
        m.__tablename__: db.session.scalar(select(func.count()).select_from(m)) or 0
        for m in modelos
    }


def test_seed_juan_es_idempotente_y_cubre_escenarios(app, tmp_path: Path) -> None:
    app.config["STORAGE_DIR"] = str(tmp_path)
    app.config["USAR_STORAGE_REMOTO"] = False

    sembrar_escenarios_juan = _cargar_sembrar_escenarios_juan()
    with app.app_context():
        primera = sembrar_escenarios_juan()
        conteos_primera = _conteos_tablas()

        assert len(primera["estudios"]) == 8
        assert all(e["creado"] for e in primera["estudios"])
        assert primera["pdfs_generados"] == 4

        # Segunda ejecucion: 100% idempotente, cero filas nuevas ni PDFs regenerados
        segunda = sembrar_escenarios_juan()
        conteos_segunda = _conteos_tablas()

        assert conteos_segunda == conteos_primera
        assert all(not e["creado"] for e in segunda["estudios"])
        assert segunda["pdfs_generados"] == 0

        # E23: 4 patologias con 1 cardinal + >=2 secundarios y MPS1 libre para alta
        pats = list(db.session.scalars(select(Patologia)).all())
        assert len(pats) == 4
        assert all("Mucopolisacaridosis" not in p.nombre for p in pats)
        for p in pats:
            cardinales = [ps for ps in p.sintomas if ps.es_cardinal]
            secundarios = [ps for ps in p.sintomas if not ps.es_cardinal]
            assert len(cardinales) == 1
            assert len(secundarios) >= 2

        # E25: paciente listo para usar chatbot sin cambio de clave pendiente
        u_pac = db.session.scalar(select(Usuario).where(Usuario.email == "paciente@lab.com"))
        assert u_pac is not None and not u_pac.debe_cambiar_password

        # E15: estudio en viaje a Corea + bandeja priorizando Pompe urgente primero
        pendientes_corea = bioinformatica_service.listar_pendientes_datos_crudos()
        assert len(pendientes_corea) == 1
        assert pendientes_corea[0]["es_pompe_urgente"] is True

        u_bio = db.session.scalar(select(Usuario).where(Usuario.email == "bioinformatico@lab.com"))
        assert u_bio is not None
        bandeja = bioinformatica_service.listar_bandeja_bioinformatica(usuario_id=u_bio.id)
        pendientes_bio = bandeja["estudios"]
        assert len(pendientes_bio) == 2
        assert pendientes_bio[0]["es_pompe_urgente"] is True

        # E24 + E16: estudio ya tomado por bioinformatico@lab.com y 4 clasificaciones en variantes
        mios = [e for e in bandeja["en_curso"] if e["es_mio"]]
        assert len(mios) == 1
        assert mios[0]["estado"] == EstadoEstudio.EN_ANALISIS_BIOINFORMATICO.value
        clasificaciones = set(db.session.scalars(select(Variante.clasificacion)).all())
        assert clasificaciones == set(ClasificacionVariante)

        # E37 + E17: PDFs y datos crudos existen en storage
        for res in db.session.scalars(select(Resultado)).all():
            pdf_bytes = almacenamiento_service.leer_bytes(res.pdf_path)
            assert pdf_bytes is not None and pdf_bytes.startswith(b"%PDF-")

        # E43 + E40: medico@lab.com ve ambos estudios VUS (propio + Sofia autorizada)
        u_med = db.session.scalar(select(Usuario).where(Usuario.email == "medico@lab.com"))
        assert u_med is not None
        agenda_med = estudio_service.consultar_seguimiento_vus(usuario=u_med)
        assert agenda_med["total"] == 2
        plazos = {item["estado_plazo"] for item in agenda_med["items"]}
        assert plazos == {"proximo_30d", "vencido"}
