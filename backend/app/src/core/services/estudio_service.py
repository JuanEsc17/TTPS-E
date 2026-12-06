"""Logica de negocio para estudios de exoma, vinculos familiares y seguimiento anual VUS."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from src.clients import EmailClient
from src.clients.apigen_client import ApigenClient
from src.clients.exceptions import ClienteError
from src.core.models import (
    Analisis,
    Aviso,
    CanalAviso,
    ConclusionDiagnostica,
    EstadoEstudio,
    Estudio,
    OrigenGen,
    Resultado,
    Rol,
    Usuario,
)
from src.core.repos import (
    bioinformatica_repo,
    clinica_repo,
    estudio_repo,
    paciente_repo,
)
from src.core.services import resultado_service
from src.core.services.excepciones import ErrorDominio
from src.core.services.formato_correo import asunto_correo, formatear_correo

logger = logging.getLogger(__name__)
_TZ_ART = timezone(timedelta(hours=-3))
DIAS_PREAVISO_VUS = 30
_ESTADOS_PLAZO_VUS = frozenset({"proximo_30d", "vencido", "vigente"})
_ROLES_AGENDA_VUS = frozenset(
    {
        Rol.PACIENTE,
        Rol.MEDICO,
        Rol.GERENTE_MEDICO,
        Rol.ADMINISTRATIVO,
        Rol.ADMIN_GENERAL,
    }
)
_MARCADOR_PREAVISO_30D = "se cumple 1 año del resultado VUS"
_MARCADOR_CUMPLIMIENTO_ANUAL = "Se cumplió 1 año desde su diagnóstico VUS"


def hoy_argentina() -> date:
    """Devuelve la fecha calendario actual en zona horaria de Argentina (ART, UTC-3)."""
    return datetime.now(_TZ_ART).date()


def _es_pompe_urgente(patologia_nombre: str, fecha_nacimiento: date) -> bool:
    """Retorna True si la patologia corresponde a Pompe y el paciente tiene menos de 4 meses."""
    if "pompe" not in (patologia_nombre or "").strip().lower():
        return False
    hoy = date.today()
    meses = (hoy.year - fecha_nacimiento.year) * 12 + (hoy.month - fecha_nacimiento.month)
    if hoy.day < fecha_nacimiento.day:
        meses -= 1
    return meses < 4


def listar_obras_sociales() -> list[dict]:
    """Retorna el catalogo de obras sociales disponibles."""
    return [
        {
            "id": os_item.id,
            "nombre": os_item.nombre,
            "porcentaje_cobertura": float(os_item.porcentaje_cobertura),
        }
        for os_item in estudio_repo.listar_obras_sociales()
    ]


def listar_estudios_medico(usuario_actual_id: int) -> list[dict]:
    """Lista los estudios solicitados por el medico autenticado."""
    medico = paciente_repo.buscar_medico_por_usuario_id(usuario_actual_id)
    if medico is None:
        raise ErrorDominio(
            "Solo un medico tratante o gerente medico puede consultar estudios.",
            codigo="FORBIDDEN_ROLE",
            http_status=403,
        )

    estudios = estudio_repo.listar_estudios_por_medico(medico.id)
    return [
        {
            "estudio_id": est.id,
            "paciente_id": est.paciente_id,
            "paciente_nombre": f"{est.paciente.usuario.nombre} {est.paciente.usuario.apellido}",
            "paciente_dni": est.paciente.dni,
            "patologia_nombre": est.patologia_sospechada.nombre,
            "estado": est.estado.value,
            "es_pompe_urgente": est.es_pompe_urgente,
            "quiere_hallazgos_secundarios": est.quiere_hallazgos_secundarios,
            "fecha_reevaluacion_vus": (
                est.fecha_reevaluacion_vus.isoformat() if est.fecha_reevaluacion_vus else None
            ),
            "obra_social_nombre": est.obra_social.nombre if est.obra_social else "Particular",
            "cantidad_genes_total": len(est.genes),
            "genes": [
                {"simbolo": eg.gen.simbolo, "origen": eg.origen.value}
                for eg in est.genes
            ],
        }
        for est in estudios
    ]


def obtener_genes_para_estudio(
    *,
    patologia_id: int,
    incluir_secundarios: bool = False,
    apigen_client: ApigenClient | None = None,
) -> dict:
    """Obtiene los genes de una patologia y opcionalmente los hallazgos secundarios."""
    patologia = clinica_repo.buscar_patologia_por_id(patologia_id)
    if patologia is None:
        raise ErrorDominio(
            "La patologia indicada no existe.",
            codigo="RECURSO_NO_ENCONTRADO",
            http_status=404,
        )

    cliente = apigen_client or ApigenClient(timeout=8.0)

    # 1. Genes de la patologia (Apigen con fallback local)
    genes_patologia: list[dict] = []
    try:
        simbolos = cliente.obtener_genes_por_patologia(patologia.nombre)
        genes_patologia = [{"simbolo": str(s).strip().upper(), "nombre": None} for s in simbolos if str(s).strip()]
    except ClienteError:
        genes_patologia = [
            {"simbolo": g.simbolo.upper(), "nombre": g.nombre}
            for g in patologia.genes
        ]

    # 2. Genes de hallazgos secundarios (si se solicitan)
    hallazgos_secundarios: list[dict] = []
    if incluir_secundarios:
        try:
            crudos = cliente.obtener_genes_hallazgos_secundarios()
            hallazgos_secundarios = [
                {
                    "simbolo": str(item.get("gen", "")).strip().upper(),
                    "nombre": item.get("condicion"),
                }
                for item in crudos
                if str(item.get("gen", "")).strip()
            ]
        except ClienteError:
            hallazgos_secundarios = [
                {"simbolo": g.simbolo.upper(), "nombre": g.nombre}
                for g in estudio_repo.listar_genes_hallazgos_secundarios()
            ]

    return {
        "patologia_id": patologia.id,
        "patologia_nombre": patologia.nombre,
        "genes_patologia": genes_patologia,
        "hallazgos_secundarios": hallazgos_secundarios,
    }


def buscar_genes_manuales(
    *,
    q: str,
    apigen_client: ApigenClient | None = None,
) -> list[dict]:
    """Busca simbolos de genes para agregado manual (minimo 2 caracteres)."""
    texto = (q or "").strip().upper()
    if len(texto) < 2:
        raise ErrorDominio(
            "Debe ingresar al menos 2 caracteres para buscar genes.",
            codigo="PREFIJO_GEN_CORTO",
            http_status=422,
        )

    cliente = apigen_client or ApigenClient(timeout=6.0)
    try:
        res = cliente.buscar_genes(texto, limite=20)
        return [
            {"simbolo": str(item["simbolo"]).strip().upper()}
            for item in res
            if item.get("simbolo")
        ]
    except ClienteError:
        locales = estudio_repo.buscar_genes_por_prefijo(texto, limite=20)
        return [{"simbolo": g.simbolo} for g in locales]


def dar_de_alta_estudio(
    *,
    usuario_actual_id: int,
    datos: dict,
    apigen_client: ApigenClient | None = None,
) -> dict:
    """Da de alta un Estudio en estado Creado asociando genes y hallazgos secundarios (E2)."""
    medico = paciente_repo.buscar_medico_por_usuario_id(usuario_actual_id)
    if medico is None:
        raise ErrorDominio(
            "Solo un medico tratante o gerente medico puede dar de alta estudios.",
            codigo="FORBIDDEN_ROLE",
            http_status=403,
        )

    paciente = paciente_repo.buscar_paciente_por_id(datos["paciente_id"])
    if paciente is None:
        raise ErrorDominio(
            "El paciente indicado no existe.",
            codigo="RECURSO_NO_ENCONTRADO",
            http_status=404,
        )

    patologia = clinica_repo.buscar_patologia_por_id(datos["patologia_sospechada_id"])
    if patologia is None:
        raise ErrorDominio(
            "La patologia sospechada no existe.",
            codigo="RECURSO_NO_ENCONTRADO",
            http_status=404,
        )

    obra_social_id = datos.get("obra_social_id")
    if obra_social_id is not None and estudio_repo.buscar_obra_social_por_id(obra_social_id) is None:
        raise ErrorDominio(
            "La obra social indicada no existe.",
            codigo="RECURSO_NO_ENCONTRADO",
            http_status=404,
        )

    quiere_secundarios = bool(datos.get("quiere_hallazgos_secundarios", False))
    genes_pat_input = [
        str(s).strip().upper()
        for s in (datos.get("genes_patologia_simbolos") or [])
        if str(s).strip()
    ]
    genes_man_input = [
        str(s).strip().upper()
        for s in (datos.get("genes_manuales_simbolos") or [])
        if str(s).strip()
    ]

    # Si no enviaron genes de patologia explicitamente ni manuales, consulta los de la patologia
    catalogo = obtener_genes_para_estudio(
        patologia_id=patologia.id,
        incluir_secundarios=quiere_secundarios,
        apigen_client=apigen_client,
    )
    if not genes_pat_input and not genes_man_input:
        genes_pat_input = [g["simbolo"] for g in catalogo["genes_patologia"]]

    # Clasifica origen evitando duplicados (prioridad: PATOLOGIA > MANUAL > HALLAZGO_SECUNDARIO)
    origen_por_simbolo: dict[str, OrigenGen] = {}
    info_upsert: list[dict] = []

    for sim in genes_pat_input:
        if sim not in origen_por_simbolo:
            origen_por_simbolo[sim] = OrigenGen.PATOLOGIA
            info_upsert.append({"simbolo": sim, "es_hallazgo_secundario": False})

    for sim in genes_man_input:
        if sim not in origen_por_simbolo:
            origen_por_simbolo[sim] = OrigenGen.MANUAL
            info_upsert.append({"simbolo": sim, "es_hallazgo_secundario": False})

    if quiere_secundarios:
        for item in catalogo["hallazgos_secundarios"]:
            sim = item["simbolo"]
            if sim not in origen_por_simbolo:
                origen_por_simbolo[sim] = OrigenGen.HALLAZGO_SECUNDARIO
                info_upsert.append(
                    {
                        "simbolo": sim,
                        "nombre": item.get("nombre"),
                        "es_hallazgo_secundario": True,
                    }
                )

    if not origen_por_simbolo:
        raise ErrorDominio(
            "Debe seleccionar al menos un gen para analizar en el estudio.",
            codigo="LISTA_GENES_VACIA",
            http_status=422,
        )

    mapa_genes = estudio_repo.upsert_genes(info_upsert)
    genes_con_origen = [
        (mapa_genes[sim], origen)
        for sim, origen in origen_por_simbolo.items()
        if sim in mapa_genes
    ]

    pompe_urgente = _es_pompe_urgente(patologia.nombre, paciente.fecha_nacimiento)

    estudio = estudio_repo.crear_estudio_completo(
        paciente_id=paciente.id,
        paciente_usuario_id=paciente.usuario_id,
        medico_id=medico.id,
        patologia_sospechada_id=patologia.id,
        quiere_hallazgos_secundarios=quiere_secundarios,
        obra_social_id=obra_social_id,
        es_pompe_urgente=pompe_urgente,
        genes_con_origen=genes_con_origen,
        usuario_actual_id=usuario_actual_id,
    )

    sincronizar_vinculos_familiares_por_paciente(
        paciente.id,
        usuario_actor_id=usuario_actual_id,
    )

    return {
        "estudio_id": estudio.id,
        "paciente_id": estudio.paciente_id,
        "medico_id": estudio.medico_id,
        "patologia_sospechada_id": estudio.patologia_sospechada_id,
        "estado": estudio.estado.value,
        "quiere_hallazgos_secundarios": estudio.quiere_hallazgos_secundarios,
        "obra_social_id": estudio.obra_social_id,
        "es_pompe_urgente": estudio.es_pompe_urgente,
        "cantidad_genes_total": len(genes_con_origen),
        "genes": [
            {"simbolo": gen.simbolo, "origen": origen.value}
            for gen, origen in genes_con_origen
        ],
    }

def sincronizar_vinculos_familiares_por_paciente(
    paciente_id: int,
    *,
    usuario_actor_id: int | None = None,
) -> int:
    """Detecta familiares vinculados por DNI y materializa vinculos bidireccionales entre estudios."""
    paciente = paciente_repo.buscar_paciente_por_id(paciente_id)
    if paciente is None:
        return 0

    coincidencias = estudio_repo.buscar_coincidencias_familiares(paciente)
    creados = 0
    for familiar, pac_duenio_id, pac_fam_id in coincidencias:
        estudios_duenio = estudio_repo.listar_estudios_de_paciente(pac_duenio_id)
        estudios_fam = estudio_repo.listar_estudios_de_paciente(pac_fam_id)
        if not estudios_duenio or not estudios_fam:
            continue

        par_a_b = familiar.parentesco
        par_b_a = f"Familiar vinculado ({familiar.parentesco})"
        for e_orig in estudios_duenio:
            for e_rel in estudios_fam:
                if estudio_repo.crear_vinculo_bidireccional_si_no_existe(
                    estudio_a=e_orig,
                    estudio_b=e_rel,
                    familiar=familiar,
                    parentesco_a_b=par_a_b,
                    parentesco_b_a=par_b_a,
                    usuario_actor_id=usuario_actor_id,
                ):
                    creados += 1

    if creados > 0 or coincidencias:
        paciente_repo.guardar_cambios()
    return creados


def _verificar_acceso_medico_estudio(usuario_actual_id: int, estudio_id: int):
    medico = paciente_repo.buscar_medico_por_usuario_id(usuario_actual_id)
    if medico is None:
        raise ErrorDominio(
            "Solo un medico tratante o gerente medico puede consultar estudios vinculados.",
            codigo="FORBIDDEN_ROLE",
            http_status=403,
        )

    estudio = estudio_repo.buscar_estudio_por_id(estudio_id)
    if estudio is None:
        raise ErrorDominio(
            "El estudio indicado no existe.",
            codigo="RECURSO_NO_ENCONTRADO",
            http_status=404,
        )

    autorizado = (
        estudio.medico_id == medico.id
        or paciente_repo.medico_esta_autorizado_historia_clinica(estudio.paciente, medico.id)
    )
    if not autorizado:
        raise ErrorDominio(
            "No tiene permiso para consultar este estudio.",
            codigo="FORBIDDEN_ESTUDIO",
            http_status=403,
        )
    return estudio


def listar_estudios_familiares_vinculados(
    *,
    usuario_actual_id: int,
    estudio_id: int,
) -> list[dict]:
    """Lista los estudios de familiares vinculados al estudio origen (E41)."""
    _verificar_acceso_medico_estudio(usuario_actual_id, estudio_id)
    vinculos = estudio_repo.listar_vinculos_estudio(estudio_id)
    return [
        {
            "estudio_relacionado_id": v.estudio_relacionado_id,
            "parentesco": v.parentesco,
            "paciente_nombre": (
                f"{v.estudio_relacionado.paciente.usuario.nombre} "
                f"{v.estudio_relacionado.paciente.usuario.apellido}"
            ),
            "patologia_nombre": v.estudio_relacionado.patologia_sospechada.nombre,
            "estado": v.estudio_relacionado.estado.value,
            "tiene_resultado": any(a.resultado is not None for a in v.estudio_relacionado.analisis),
        }
        for v in vinculos
    ]


def consultar_estudio_familiar_vinculado(
    *,
    usuario_actual_id: int,
    estudio_id: int,
    estudio_relacionado_id: int,
) -> dict:
    """Devuelve detalle genetico y resultado de un estudio familiar vinculado (sin datos de pago)."""
    _verificar_acceso_medico_estudio(usuario_actual_id, estudio_id)
    vinculo = estudio_repo.buscar_vinculo_estudio(estudio_id, estudio_relacionado_id)
    if vinculo is None:
        raise ErrorDominio(
            "No existe un vinculo familiar autorizado hacia el estudio solicitado.",
            codigo="VINCULO_FAMILIAR_NO_ENCONTRADO",
            http_status=404,
        )

    rel = estudio_repo.buscar_estudio_por_id(estudio_relacionado_id)
    if rel is None:
        raise ErrorDominio(
            "El estudio vinculado no existe.",
            codigo="RECURSO_NO_ENCONTRADO",
            http_status=404,
        )

    resultados = [
        {
            "analisis_id": a.id,
            "tipo": a.tipo.value,
            "positivo": a.resultado.positivo,
        }
        for a in rel.analisis
        if a.resultado is not None
    ]

    return {
        "estudio_id": rel.id,
        "parentesco": vinculo.parentesco,
        "paciente_nombre": f"{rel.paciente.usuario.nombre} {rel.paciente.usuario.apellido}",
        "patologia_nombre": rel.patologia_sospechada.nombre,
        "estado": rel.estado.value,
        "es_pompe_urgente": rel.es_pompe_urgente,
        "genes": [{"simbolo": eg.gen.simbolo, "origen": eg.origen.value} for eg in rel.genes],
        "resultados": resultados,
    }


def _clasificar_plazo_vus(dias_restantes: int) -> str:
    if dias_restantes <= 0:
        return "vencido"
    if dias_restantes <= DIAS_PREAVISO_VUS:
        return "proximo_30d"
    return "vigente"


def _ultimo_resultado_vus(estudio: Estudio) -> tuple[Analisis | None, Resultado | None]:
    completados = [a for a in estudio.analisis if a.resultado is not None]
    for analisis in reversed(completados):
        assert analisis.resultado is not None
        if analisis.resultado.diagnostico == ConclusionDiagnostica.VUS:
            return analisis, analisis.resultado
    if completados:
        ultimo = completados[-1]
        return ultimo, ultimo.resultado
    return None, None


def consultar_seguimiento_vus(
    *,
    usuario: Usuario,
    desde: date | None = None,
    hasta: date | None = None,
    estado_plazo: str | None = None,
    fecha_actual: date | None = None,
) -> dict[str, Any]:
    """STEP 2 (Escenario 43): Consulta la agenda de estudios con seguimiento anual VUS segun rol."""
    if usuario.rol not in _ROLES_AGENDA_VUS:
        raise ErrorDominio(
            "No tiene permisos para consultar la agenda de seguimiento VUS.",
            codigo="ROL_NO_AUTORIZADO",
            http_status=403,
        )

    plazo_norm = estado_plazo.strip().lower() if isinstance(estado_plazo, str) and estado_plazo.strip() else None
    if plazo_norm is not None and plazo_norm not in _ESTADOS_PLAZO_VUS:
        raise ErrorDominio(
            "El filtro estado_plazo debe ser uno de: proximo_30d, vencido o vigente.",
            codigo="DATOS_INVALIDOS",
            http_status=400,
        )

    if desde is not None and hasta is not None and desde > hasta:
        raise ErrorDominio(
            "La fecha 'desde' no puede ser posterior a la fecha 'hasta'.",
            codigo="DATOS_INVALIDOS",
            http_status=400,
        )

    paciente_id: int | None = None
    medico_id: int | None = None
    if usuario.rol == Rol.PACIENTE:
        paciente = paciente_repo.buscar_paciente_por_usuario_id(usuario.id)
        if paciente is None:
            raise ErrorDominio(
                "El usuario autenticado no posee un perfil de paciente activo.",
                codigo="FORBIDDEN_ROLE",
                http_status=403,
            )
        paciente_id = paciente.id
    elif usuario.rol in (Rol.MEDICO, Rol.GERENTE_MEDICO):
        medico = paciente_repo.buscar_medico_por_usuario_id(usuario.id)
        if medico is None:
            raise ErrorDominio(
                "El usuario autenticado no posee un perfil de medico activo.",
                codigo="FORBIDDEN_ROLE",
                http_status=403,
            )
        medico_id = medico.id

    hoy = fecha_actual or hoy_argentina()
    fecha_min_exclusiva: date | None = None
    fecha_max_inclusiva: date | None = None
    if plazo_norm == "vencido":
        fecha_max_inclusiva = hoy
    elif plazo_norm == "proximo_30d":
        fecha_min_exclusiva = hoy
        fecha_max_inclusiva = hoy + timedelta(days=DIAS_PREAVISO_VUS)
    elif plazo_norm == "vigente":
        fecha_min_exclusiva = hoy + timedelta(days=DIAS_PREAVISO_VUS)

    estudios = estudio_repo.listar_estudios_seguimiento_vus(
        paciente_id=paciente_id,
        medico_id=medico_id,
        desde=desde,
        hasta=hasta,
        fecha_min_exclusiva=fecha_min_exclusiva,
        fecha_max_inclusiva=fecha_max_inclusiva,
    )

    items: list[dict[str, Any]] = []
    for est in estudios:
        if est.fecha_reevaluacion_vus is None:
            continue
        pac_u = est.paciente.usuario if est.paciente else None
        med_u = est.medico.usuario if est.medico else None
        _, res_vus = _ultimo_resultado_vus(est)
        dias_restantes = (est.fecha_reevaluacion_vus - hoy).days
        items.append(
            {
                "estudio_id": est.id,
                "paciente_nombre": f"{pac_u.nombre} {pac_u.apellido}".strip() if pac_u else "",
                "medico_nombre": f"{med_u.nombre} {med_u.apellido}".strip() if med_u else "",
                "patologia": est.patologia_sospechada.nombre if est.patologia_sospechada else "",
                "resultado_fecha": (
                    res_vus.generado_en.date().isoformat()
                    if (res_vus is not None and res_vus.generado_en is not None)
                    else None
                ),
                "fecha_reevaluacion_vus": est.fecha_reevaluacion_vus.isoformat(),
                "dias_restantes": dias_restantes,
                "estado_plazo": _clasificar_plazo_vus(dias_restantes),
            }
        )

    logger.info(
        "[estudio_service] STEP 2 agenda_vus_consultada rol=%s total=%s",
        usuario.rol.value,
        len(items),
    )
    return {"total": len(items), "items": items}


def _construir_mensaje_recordatorio_vus(
    estudio: Estudio,
    fecha_reevaluacion: date,
    hoy: date,
) -> tuple[str, str, str, str, str]:
    """Retorna (hito, marcador, texto_aviso, asunto_mail, cuerpo_mail) para el hito vigente."""
    fecha_iso = fecha_reevaluacion.isoformat()
    fecha_ar = fecha_reevaluacion.strftime("%d/%m/%Y")
    patologia_nombre = estudio.patologia_sospechada.nombre if estudio.patologia_sospechada else "No especificada"

    if hoy >= fecha_reevaluacion:
        hito = "cumplimiento_anual"
        marcador = _MARCADOR_CUMPLIMIENTO_ANUAL
        texto_aviso = (
            f"Se cumplió 1 año desde su diagnóstico VUS (Estudio #{estudio.id}, reevaluación {fecha_iso}). "
            "Ya corresponde realizar el nuevo estudio de reevaluación."
        )
        asunto = asunto_correo(f"Reevaluación anual VUS cumplida · Estudio #{estudio.id}")
        cuerpo = formatear_correo(
            titulo="Cumplimiento de seguimiento anual VUS",
            introduccion=(
                f"Se cumplió 1 año desde el diagnóstico VUS correspondiente al Estudio #{estudio.id}. "
                "Ya corresponde coordinar un nuevo estudio o solicitar el reanálisis bioinformático."
            ),
            destacado=[
                f"Estudio: #{estudio.id} · Patología: {patologia_nombre}",
                f"Fecha programada de reevaluación: {fecha_ar} ({fecha_iso})",
            ],
            secciones=[
                (
                    "Próximos pasos recomendados",
                    [
                        "Evaluar en consulta médica la indicación de un nuevo estudio de exoma o reanálisis sobre los datos crudos existentes.",
                        "Verificar si las variantes VUS detectadas fueron reclasificadas en las bases clínicas actualizadas.",
                    ],
                )
            ],
            cierre="Ante cualquier consulta, comunicate con tu médico tratante.",
        )
        return hito, marcador, texto_aviso, asunto, cuerpo

    hito = "preaviso_30d"
    marcador = _MARCADOR_PREAVISO_30D
    texto_aviso = (
        f"Recordatorio: el {fecha_iso} se cumple 1 año del resultado VUS de su estudio #{estudio.id}. "
        "Corresponde coordinar nuevo estudio / reevaluación."
    )
    asunto = asunto_correo(f"Recordatorio de seguimiento anual VUS · Estudio #{estudio.id}")
    cuerpo = formatear_correo(
        titulo="Recordatorio preventivo de seguimiento VUS",
        introduccion=(
            f"El {fecha_ar} ({fecha_iso}) se cumple 1 año del resultado VUS del Estudio #{estudio.id}. "
            "Te avisamos con anticipación para coordinar la consulta médica y planificar el nuevo estudio o reanálisis."
        ),
        destacado=[
            f"Estudio: #{estudio.id} · Patología: {patologia_nombre}",
            f"Fecha sugerida de nuevo estudio / reevaluación: {fecha_ar} ({fecha_iso})",
        ],
        secciones=[
            (
                "Cómo continuar",
                [
                    "Coordiná una consulta con el médico tratante para definir un nuevo estudio o un reanálisis.",
                    "Podés consultar el informe original y la fecha pautada desde el portal.",
                ],
            )
        ],
        cierre="Este es un recordatorio automático previo al cumplimiento anual.",
    )
    return hito, marcador, texto_aviso, asunto, cuerpo


def _destinatarios_recordatorio_vus(
    estudio: Estudio,
    analisis_vus: Analisis | None,
) -> list[tuple[int, str]]:
    destinatarios: list[tuple[int, str]] = []
    vistos: set[int] = set()

    candidatos: list[tuple[int, str]] = []
    if estudio.paciente is not None and estudio.paciente.usuario is not None:
        candidatos.append((estudio.paciente.usuario_id, estudio.paciente.usuario.email or ""))
    if estudio.medico is not None and estudio.medico.usuario is not None:
        candidatos.append((estudio.medico.usuario_id, estudio.medico.usuario.email or ""))
    if (
        analisis_vus is not None
        and analisis_vus.solicitado_por_id is not None
        and analisis_vus.solicitado_por_id != estudio.medico_id
    ):
        medico_sol = bioinformatica_repo.buscar_medico_por_id(analisis_vus.solicitado_por_id)
        if medico_sol is not None and medico_sol.usuario is not None:
            candidatos.append((medico_sol.usuario_id, medico_sol.usuario.email or ""))

    for uid, email in candidatos:
        if uid in vistos:
            continue
        vistos.add(uid)
        destinatarios.append((uid, email.strip()))
    return destinatarios


def procesar_recordatorios_vus(
    *,
    fecha_actual: date | None = None,
    email_client: EmailClient | None = None,
) -> dict[str, Any]:
    """STEP 3 (Escenario 43): Cron diario de recordatorios preventivos (30d) y anuales por VUS."""
    hoy = fecha_actual or hoy_argentina()
    fecha_limite = hoy + timedelta(days=DIAS_PREAVISO_VUS)
    estudios_ids = estudio_repo.listar_ids_estudios_vus_elegibles(fecha_limite)
    cliente_email = resultado_service.resolver_email_client(email_client, cliente_cls=EmailClient)

    procesados = 0
    omitidos = 0
    preaviso_30d = 0
    cumplimiento_anual = 0
    avisos_emitidos = 0
    correos_enviados = 0
    correos_reintentados = 0
    errores: list[dict[str, Any]] = []

    for estudio_id in estudios_ids:
        avisos_mail_pendientes: list[Aviso] = []
        destinatarios_mail: list[str] = []
        era_reintento_mail = False
        hito = ""
        fecha_iso = ""
        asunto_mail = ""
        cuerpo_mail = ""

        try:
            estudio = estudio_repo.buscar_estudio_vus_para_recordatorio(estudio_id, bloquear=True)
            if (
                estudio is None
                or estudio.estado != EstadoEstudio.RESULTADO_CARGADO
                or estudio.fecha_reevaluacion_vus is None
                or estudio.fecha_reevaluacion_vus > fecha_limite
            ):
                bioinformatica_repo.deshacer_cambios()
                omitidos += 1
                continue

            # Suprime si hay reanalisis en curso o si el ultimo resultado ya fue definitivo
            if any(a.resultado is None for a in estudio.analisis):
                bioinformatica_repo.deshacer_cambios()
                omitidos += 1
                continue

            completados = [a for a in estudio.analisis if a.resultado is not None]
            if completados and completados[-1].resultado is not None and (
                completados[-1].resultado.diagnostico
                in (ConclusionDiagnostica.POSITIVO, ConclusionDiagnostica.NEGATIVO)
            ):
                bioinformatica_repo.deshacer_cambios()
                omitidos += 1
                continue

            analisis_vus, res_vus = _ultimo_resultado_vus(estudio)
            referencia_dt = (
                res_vus.generado_en
                if (res_vus is not None and res_vus.generado_en is not None)
                else estudio.created_at
            ) or resultado_service.ahora_utc_naive()

            if estudio_repo.existe_estudio_posterior_misma_patologia(
                estudio_id=estudio.id,
                paciente_id=estudio.paciente_id,
                patologia_id=estudio.patologia_sospechada_id,
                referencia_dt=referencia_dt,
            ):
                bioinformatica_repo.deshacer_cambios()
                omitidos += 1
                continue

            procesados += 1
            fecha_reev = estudio.fecha_reevaluacion_vus
            fecha_iso = fecha_reev.isoformat()
            hito, marcador, texto_aviso, asunto_mail, cuerpo_mail = (
                _construir_mensaje_recordatorio_vus(estudio, fecha_reev, hoy)
            )
            destinatarios = _destinatarios_recordatorio_vus(estudio, analisis_vus)
            usuarios_ids = [uid for uid, _ in destinatarios]

            existentes = estudio_repo.listar_avisos_recordatorio_vus(
                estudio_id=estudio.id,
                marcador_hito=marcador,
                fecha_iso=fecha_iso,
                usuarios_ids=usuarios_ids,
            )
            por_usuario_canal: dict[tuple[int, CanalAviso], Aviso] = {
                (a.usuario_id, a.canal): a for a in existentes
            }

            ahora = resultado_service.ahora_utc_naive()
            nuevos_creados = 0
            for uid, email in destinatarios:
                if (uid, CanalAviso.APP) not in por_usuario_canal:
                    bioinformatica_repo.crear_aviso(
                        usuario_id=uid,
                        mensaje=texto_aviso,
                        canal=CanalAviso.APP,
                        enviado=True,
                        enviado_en=ahora,
                    )
                    nuevos_creados += 1

                aviso_mail = por_usuario_canal.get((uid, CanalAviso.MAIL))
                if aviso_mail is None:
                    aviso_mail = bioinformatica_repo.crear_aviso(
                        usuario_id=uid,
                        mensaje=texto_aviso,
                        canal=CanalAviso.MAIL,
                        enviado=False,
                    )
                    nuevos_creados += 1
                    avisos_mail_pendientes.append(aviso_mail)
                    if email and email not in destinatarios_mail:
                        destinatarios_mail.append(email)
                elif not aviso_mail.enviado:
                    avisos_mail_pendientes.append(aviso_mail)
                    era_reintento_mail = True
                    if email and email not in destinatarios_mail:
                        destinatarios_mail.append(email)

            if nuevos_creados > 0:
                bioinformatica_repo.guardar_cambios()
                avisos_emitidos += nuevos_creados
                if hito == "cumplimiento_anual":
                    cumplimiento_anual += 1
                else:
                    preaviso_30d += 1
            else:
                # Libera el bloqueo de lectura antes de eventuales reintentos SMTP
                bioinformatica_repo.guardar_cambios()
        except SQLAlchemyError as exc:
            bioinformatica_repo.deshacer_cambios()
            logger.error(
                "[cron_vus] error_bd_recordatorio estudio_id=%s err=%s",
                estudio_id,
                exc,
            )
            errores.append({"estudio_id": estudio_id, "error": "DB_ERROR"})
            continue

        if avisos_mail_pendientes and destinatarios_mail and cliente_email is not None:
            enviado = resultado_service.enviar_email_resiliente(
                cliente_email,
                asunto=asunto_mail,
                mensaje=cuerpo_mail,
                destinatarios=destinatarios_mail,
                referencia=f"VUS-{hito.upper()}-ESTUDIO-{estudio_id}",
                idempotency_key=f"vus-{hito}-estudio-{estudio_id}-{fecha_iso}",
            )
            if enviado:
                try:
                    bioinformatica_repo.marcar_avisos_enviados(
                        avisos_mail_pendientes,
                        resultado_service.ahora_utc_naive(),
                    )
                    bioinformatica_repo.guardar_cambios()
                    if era_reintento_mail:
                        correos_reintentados += 1
                    else:
                        correos_enviados += 1
                except SQLAlchemyError as exc:
                    bioinformatica_repo.deshacer_cambios()
                    logger.warning(
                        "[cron_vus] error_marcar_avisos_enviados estudio_id=%s err=%s",
                        estudio_id,
                        exc,
                    )
                    errores.append({"estudio_id": estudio_id, "hito": hito, "error": "DB_ERROR_MAIL_FLAG"})
            else:
                errores.append({"estudio_id": estudio_id, "hito": hito, "error": "SMTP_ERROR"})

    logger.info(
        "[cron_vus] STEP 3 recordatorios_vus procesados=%s avisos_emitidos=%s",
        procesados,
        avisos_emitidos,
    )
    return {
        "fecha_actual": hoy.isoformat(),
        "procesados": procesados,
        "omitidos": omitidos,
        "preaviso_30d": preaviso_30d,
        "cumplimiento_anual": cumplimiento_anual,
        "avisos_emitidos": avisos_emitidos,
        "correos_enviados": correos_enviados,
        "correos_reintentados": correos_reintentados,
        "errores": errores,
    }