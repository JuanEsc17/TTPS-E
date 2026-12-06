import { useState } from "react";
import { Link } from "react-router-dom";

const ESTILOS_ACCION = {
    creacion: {
        label: "Creación",
        badge: "border-emerald-200 bg-emerald-50 text-emerald-800",
        punto: "bg-emerald-500 ring-4 ring-emerald-100",
    },
    cambio_estado: {
        label: "Cambio de estado",
        badge: "border-sky-200 bg-sky-50 text-[#0B4F8A]",
        punto: "bg-[#0891B2] ring-4 ring-cyan-100",
    },
    modificacion: {
        label: "Edición",
        badge: "border-amber-200 bg-amber-50 text-amber-900",
        punto: "bg-amber-500 ring-4 ring-amber-100",
    },
};

const TEMA_ENTIDAD = {
    estudio: {
        etiqueta: "Estudio",
        ruta: "estudios",
        bordeCard: "border-sky-200/90 border-l-4 border-l-[#0B4F8A]",
        cabecera: "bg-gradient-to-r from-sky-50/90 to-cyan-50/40 border-b border-sky-100",
        pillEntidad: "bg-[#0B4F8A] text-white",
        pillConteo: "bg-sky-100 text-[#0B4F8A]",
        linkDetalle: "text-[#0B4F8A] hover:text-[#083B68]",
    },
    paciente: {
        etiqueta: "Paciente",
        ruta: "pacientes",
        bordeCard: "border-emerald-200/90 border-l-4 border-l-emerald-600",
        cabecera: "bg-gradient-to-r from-emerald-50/90 to-teal-50/40 border-b border-emerald-100",
        pillEntidad: "bg-emerald-700 text-white",
        pillConteo: "bg-emerald-100 text-emerald-800",
        linkDetalle: "text-emerald-700 hover:text-emerald-900",
    },
    sample_set: {
        etiqueta: "SampleSet",
        ruta: "sample-sets",
        bordeCard: "border-indigo-200/90 border-l-4 border-l-indigo-600",
        cabecera: "bg-gradient-to-r from-indigo-50/90 to-violet-50/40 border-b border-indigo-100",
        pillEntidad: "bg-indigo-700 text-white",
        pillConteo: "bg-indigo-100 text-indigo-800",
        linkDetalle: "text-indigo-700 hover:text-indigo-900",
    },
};

const TEMA_ENTIDAD_DEFAULT = {
    etiqueta: "Registro",
    ruta: "",
    bordeCard: "border-slate-200 border-l-4 border-l-slate-500",
    cabecera: "bg-slate-50 border-b border-slate-200",
    pillEntidad: "bg-slate-700 text-white",
    pillConteo: "bg-slate-200 text-slate-700",
    linkDetalle: "text-slate-700 hover:text-slate-900",
};

const ETIQUETAS_ORIGEN = {
    usuario: "Usuario",
    cron_sistema: "Proceso automático (cron)",
    webhook_mercadopago: "Webhook MercadoPago",
    webhook_corea: "Webhook Corea",
    cupon_100: "Cupón 100%",
    sistema: "Sistema",
};

const ETIQUETAS_CAMPO = {
    estado: "Estado",
    historia_clinica: "Historia clínica",
    familiares: "Familiares",
    familiograma_pdf_path: "Familiograma PDF",
    medicos_autorizados_ids: "Médicos autorizados",
    medico_id: "Médico asignado",
    dni: "DNI",
    patologia_id: "Patología",
    obra_social_id: "Obra social",
    es_pompe_urgente: "Pompe urgente",
    quiere_hallazgos_secundarios: "Hallazgos secundarios",
    genes: "Genes",
    ausencias: "Ausencias",
    pago_anulado_id: "Pago anulado",
    csv_path: "Archivo CSV",
    retiro_fedex_fecha: "Fecha de retiro FedEx",
    retiro_fedex_lugar: "Lugar de retiro FedEx",
    retiro_fedex_pedido_id: "Pedido FedEx",
    retiro_fedex_url: "Seguimiento FedEx",
    motivo_descarte: "Motivo de descarte",
    muestra_descartada_id: "Muestra descartada",
    datos_crudos_path: "Archivo datos crudos",
    informe_pdf_path: "Informe PDF",
    observacion: "Observación",
};

function etiquetaCampo(campo) {
    if (ETIQUETAS_CAMPO[campo]) return ETIQUETAS_CAMPO[campo];
    const limpio = String(campo || "").replace(/_/g, " ").trim();
    return limpio ? limpio.charAt(0).toUpperCase() + limpio.slice(1) : campo;
}

function formatearFechaHora(iso) {
    if (!iso) return "-";
    const fecha = new Date(iso);
    if (Number.isNaN(fecha.getTime())) return iso;
    return fecha.toLocaleString("es-AR", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
    });
}

function formatearValorCambio(valor) {
    if (valor === null || valor === undefined || valor === "") return "—";
    if (typeof valor === "boolean") return valor ? "Sí" : "No";
    if (Array.isArray(valor)) {
        if (valor.length === 0) return "Ninguno";
        return valor
            .map((item) =>
                typeof item === "object" && item !== null ? JSON.stringify(item) : String(item)
            )
            .join(", ");
    }
    if (typeof valor === "object") {
        return JSON.stringify(valor);
    }
    return String(valor);
}

function construirResumenEvento(item, entradasCambios) {
    const estadoDiff = item.cambios?.estado;
    if (estadoDiff && typeof estadoDiff === "object") {
        return {
            tipo: "transicion",
            anterior: formatearValorCambio(estadoDiff.anterior),
            nuevo: formatearValorCambio(estadoDiff.nuevo),
            texto: item.motivo || "",
        };
    }

    if (item.cambios?.historia_clinica) {
        const diffHc = item.cambios.historia_clinica;
        const txtHc = typeof diffHc === "object" ? diffHc.nuevo : diffHc;
        if (String(txtHc || "").includes("HISTORIA CLÍNICA ACTUALIZADA")) {
            return {
                tipo: "texto",
                texto: "Historia clínica actualizada (contenido clínico protegido)",
            };
        }
    }

    if (item.motivo) {
        return { tipo: "texto", texto: item.motivo };
    }

    if (entradasCambios.length > 0) {
        const nombres = entradasCambios.slice(0, 3).map(([k]) => etiquetaCampo(k));
        const sufijo =
            entradasCambios.length > 3 ? ` y ${entradasCambios.length - 3} más` : "";
        return {
            tipo: "texto",
            texto: `Campos editados: ${nombres.join(", ")}${sufijo}`,
        };
    }

    return { tipo: "texto", texto: "Evento registrado" };
}

function agruparPorEntidad(items) {
    const grupos = [];
    const indicePorClave = new Map();

    for (const item of items) {
        const clave = `${item.entidad_tipo}:${item.entidad_id}`;
        let grupo = indicePorClave.get(clave);
        if (!grupo) {
            grupo = {
                clave,
                entidadTipo: item.entidad_tipo,
                entidadId: item.entidad_id,
                ultimaFecha: item.fecha,
                eventos: [],
            };
            indicePorClave.set(clave, grupo);
            grupos.push(grupo);
        }
        grupo.eventos.push(item);
    }

    return grupos;
}

export default function HistorialModificaciones({
    items,
    total,
    page,
    pageSize,
    cargando,
    esVistaPorEntidad = false,
    onCambiarPagina,
}) {
    const claveItems = items.map((i) => i.id).join(",");
    const [estadoExpandidos, setEstadoExpandidos] = useState(() => ({
        clave: "",
        ids: new Set(),
    }));
    const expandidos =
        estadoExpandidos.clave === claveItems ? estadoExpandidos.ids : new Set();

    const grupos = agruparPorEntidad(items);
    const totalPaginas = Math.max(1, Math.ceil((total || 0) / (pageSize || 10)));
    const inicio = total === 0 ? 0 : (page - 1) * pageSize + 1;
    const fin = Math.min(total || 0, page * pageSize);
    const todosExpandidos = items.length > 0 && items.every((i) => expandidos.has(i.id));

    function toggleItem(id) {
        setEstadoExpandidos((prev) => {
            const actual = prev.clave === claveItems ? prev.ids : new Set();
            const next = new Set(actual);
            if (next.has(id)) {
                next.delete(id);
            } else {
                next.add(id);
            }
            return { clave: claveItems, ids: next };
        });
    }

    function toggleTodos() {
        setEstadoExpandidos({
            clave: claveItems,
            ids: todosExpandidos ? new Set() : new Set(items.map((i) => i.id)),
        });
    }

    if (cargando && items.length === 0) {
        return (
            <div className="rounded-2xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500">
                Consultando historial de modificaciones...
            </div>
        );
    }

    if (items.length === 0) {
        return (
            <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center text-sm text-slate-500">
                No se encontraron modificaciones para los filtros seleccionados.
            </div>
        );
    }

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-slate-600">
                <span>
                    Mostrando <strong>{inicio}</strong>–<strong>{fin}</strong> de{" "}
                    <strong>{total}</strong> eventos agrupados en{" "}
                    <strong>{grupos.length}</strong>{" "}
                    {grupos.length === 1 ? "entidad" : "entidades"}
                </span>
                <div className="flex items-center gap-3">
                    <button
                        type="button"
                        onClick={toggleTodos}
                        className="font-semibold text-[#0B4F8A] hover:underline"
                    >
                        {todosExpandidos ? "Contraer detalles" : "Expandir detalles"}
                    </button>
                    <span className="text-slate-300">|</span>
                    <span>
                        Página <strong>{page}</strong> de <strong>{totalPaginas}</strong>
                    </span>
                </div>
            </div>

            <div className="space-y-5">
                {grupos.map((grupo) => {
                    const tema = TEMA_ENTIDAD[grupo.entidadTipo] || TEMA_ENTIDAD_DEFAULT;
                    const cantEventos = grupo.eventos.length;

                    return (
                        <section
                            key={grupo.clave}
                            aria-label={`${tema.etiqueta} ${grupo.entidadId}`}
                            className={`overflow-hidden rounded-2xl border bg-white shadow-xs ${tema.bordeCard}`}
                        >
                            {/* Cabecera unificada de la entidad */}
                            <header
                                className={`flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 ${tema.cabecera}`}
                            >
                                <div className="flex flex-wrap items-center gap-2.5">
                                    <span
                                        className={`inline-flex items-center rounded-lg px-2.5 py-1 text-xs font-bold tracking-wide shadow-2xs ${tema.pillEntidad}`}
                                    >
                                        {tema.etiqueta} #{grupo.entidadId}
                                    </span>

                                    <span
                                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${tema.pillConteo}`}
                                    >
                                        {cantEventos}{" "}
                                        {cantEventos === 1 ? "modificación" : "modificaciones"}
                                    </span>

                                    <span className="text-xs text-slate-500">
                                        Último movimiento:{" "}
                                        <span className="font-mono font-medium text-slate-700">
                                            {formatearFechaHora(grupo.ultimaFecha)}
                                        </span>
                                    </span>
                                </div>

                                {!esVistaPorEntidad && tema.ruta && (
                                    <Link
                                        to={`/auditoria/${tema.ruta}/${grupo.entidadId}`}
                                        className={`text-xs font-semibold transition hover:underline ${tema.linkDetalle}`}
                                    >
                                        Ver historial completo →
                                    </Link>
                                )}
                            </header>

                            {/* Línea de tiempo continua de todos los eventos de esta entidad */}
                            <div className="px-5 py-4">
                                <ol className="relative ml-2 space-y-5 border-l-2 border-slate-200 pl-6">
                                    {grupo.eventos.map((item) => {
                                        const estiloAccion = ESTILOS_ACCION[item.accion] || {
                                            label: item.accion,
                                            badge: "border-slate-200 bg-slate-100 text-slate-700",
                                            punto: "bg-slate-400 ring-4 ring-slate-100",
                                        };
                                        const entradasCambios = Object.entries(item.cambios || {});
                                        const resumen = construirResumenEvento(
                                            item,
                                            entradasCambios
                                        );
                                        const abierto = expandidos.has(item.id);
                                        const nombreResponsable = item.responsable
                                            ? item.responsable.nombre_completo
                                            : ETIQUETAS_ORIGEN[item.origen] || item.origen;

                                        return (
                                            <li key={item.id} className="relative">
                                                <span
                                                    aria-hidden="true"
                                                    className={`absolute -left-[31px] top-1.5 h-3 w-3 rounded-full ${estiloAccion.punto}`}
                                                />

                                                <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
                                                    <div className="min-w-0 flex-1 space-y-1.5">
                                                        <div className="flex flex-wrap items-center gap-2">
                                                            <span
                                                                className={`inline-flex rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${estiloAccion.badge}`}
                                                            >
                                                                {estiloAccion.label}
                                                            </span>

                                                            {resumen.tipo === "transicion" ? (
                                                                <span className="inline-flex flex-wrap items-center gap-1.5 text-xs">
                                                                    <span className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                                                                        {resumen.anterior}
                                                                    </span>
                                                                    <span
                                                                        aria-hidden="true"
                                                                        className="font-bold text-slate-400"
                                                                    >
                                                                        →
                                                                    </span>
                                                                    <span className="rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                                                                        {resumen.nuevo}
                                                                    </span>
                                                                </span>
                                                            ) : (
                                                                <span className="text-xs font-semibold text-slate-800">
                                                                    {resumen.texto}
                                                                </span>
                                                            )}
                                                        </div>

                                                        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-slate-500">
                                                            <span className="font-medium text-slate-700">
                                                                {nombreResponsable}
                                                            </span>
                                                            {item.responsable?.rol && (
                                                                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                                                                    {item.responsable.rol}
                                                                </span>
                                                            )}
                                                            {resumen.tipo === "transicion" &&
                                                                resumen.texto && (
                                                                    <>
                                                                        <span aria-hidden="true">
                                                                            ·
                                                                        </span>
                                                                        <span className="text-slate-600">
                                                                            {resumen.texto}
                                                                        </span>
                                                                    </>
                                                                )}
                                                        </div>
                                                    </div>

                                                    <div className="flex shrink-0 items-center justify-between gap-3 sm:justify-end">
                                                        <span className="font-mono text-[11px] text-slate-500">
                                                            {formatearFechaHora(item.fecha)}
                                                        </span>
                                                        <button
                                                            type="button"
                                                            onClick={() => toggleItem(item.id)}
                                                            aria-expanded={abierto}
                                                            aria-controls={`auditoria-detalle-${item.id}`}
                                                            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:border-[#0B4F8A]/40 hover:bg-slate-50 hover:text-[#0B4F8A]"
                                                        >
                                                            {abierto
                                                                ? "Ocultar"
                                                                : `Detalle${entradasCambios.length ? ` (${entradasCambios.length})` : ""}`}
                                                        </button>
                                                    </div>
                                                </div>

                                                {abierto && (
                                                    <div
                                                        id={`auditoria-detalle-${item.id}`}
                                                        className="mt-3 space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/90 p-3.5 text-xs"
                                                    >
                                                        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-600">
                                                            <span>
                                                                <strong>Evento:</strong>{" "}
                                                                <span className="font-mono">
                                                                    #{item.id}
                                                                </span>
                                                            </span>
                                                            <span>
                                                                <strong>Origen:</strong>{" "}
                                                                {ETIQUETAS_ORIGEN[item.origen] ||
                                                                    item.origen}
                                                            </span>
                                                            {item.ip_origen && (
                                                                <span>
                                                                    <strong>IP:</strong>{" "}
                                                                    <span className="font-mono">
                                                                        {item.ip_origen}
                                                                    </span>
                                                                </span>
                                                            )}
                                                        </div>

                                                        {item.motivo && (
                                                            <p className="rounded-lg border border-slate-200/80 bg-white px-3 py-1.5 text-xs text-slate-700">
                                                                <strong>Motivo:</strong>{" "}
                                                                {item.motivo}
                                                            </p>
                                                        )}

                                                        {entradasCambios.length > 0 && (
                                                            <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
                                                                <table className="w-full table-fixed text-left text-xs">
                                                                    <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                                                                        <tr>
                                                                            <th className="w-[24%] px-3 py-2">
                                                                                Campo
                                                                            </th>
                                                                            <th className="w-[38%] px-3 py-2">
                                                                                Valor anterior
                                                                            </th>
                                                                            <th className="w-[38%] px-3 py-2">
                                                                                Valor nuevo
                                                                            </th>
                                                                        </tr>
                                                                    </thead>
                                                                    <tbody className="divide-y divide-slate-100">
                                                                        {entradasCambios.map(
                                                                            ([campo, diff]) => {
                                                                                const esObjDiff =
                                                                                    diff !== null &&
                                                                                    typeof diff ===
                                                                                        "object" &&
                                                                                    ("anterior" in
                                                                                        diff ||
                                                                                        "nuevo" in
                                                                                            diff);
                                                                                const anteriorTxt =
                                                                                    esObjDiff
                                                                                        ? formatearValorCambio(
                                                                                              diff.anterior
                                                                                          )
                                                                                        : "—";
                                                                                const nuevoTxt =
                                                                                    esObjDiff
                                                                                        ? formatearValorCambio(
                                                                                              diff.nuevo
                                                                                          )
                                                                                        : formatearValorCambio(
                                                                                              diff
                                                                                          );
                                                                                const redactado =
                                                                                    campo ===
                                                                                        "historia_clinica" &&
                                                                                    (anteriorTxt.includes(
                                                                                        "HISTORIA CLÍNICA ACTUALIZADA"
                                                                                    ) ||
                                                                                        nuevoTxt.includes(
                                                                                            "HISTORIA CLÍNICA ACTUALIZADA"
                                                                                        ));

                                                                                return (
                                                                                    <tr
                                                                                        key={campo}
                                                                                        className="align-top"
                                                                                    >
                                                                                        <td className="px-3 py-2 font-medium text-slate-800">
                                                                                            {etiquetaCampo(
                                                                                                campo
                                                                                            )}
                                                                                        </td>
                                                                                        <td
                                                                                            className={`px-3 py-2 break-all ${
                                                                                                redactado
                                                                                                    ? "italic text-slate-500"
                                                                                                    : anteriorTxt ===
                                                                                                        "—"
                                                                                                      ? "text-slate-400"
                                                                                                      : "bg-rose-50/40 text-slate-700"
                                                                                            }`}
                                                                                        >
                                                                                            {
                                                                                                anteriorTxt
                                                                                            }
                                                                                        </td>
                                                                                        <td
                                                                                            className={`px-3 py-2 break-all font-medium ${
                                                                                                redactado
                                                                                                    ? "italic text-slate-600"
                                                                                                    : "bg-emerald-50/40 text-slate-900"
                                                                                            }`}
                                                                                        >
                                                                                            {
                                                                                                nuevoTxt
                                                                                            }
                                                                                        </td>
                                                                                    </tr>
                                                                                );
                                                                            }
                                                                        )}
                                                                    </tbody>
                                                                </table>
                                                            </div>
                                                        )}
                                                    </div>
                                                )}
                                            </li>
                                        );
                                    })}
                                </ol>
                            </div>
                        </section>
                    );
                })}
            </div>

            {totalPaginas > 1 && (
                <nav
                    aria-label="Paginación de modificaciones"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-slate-200 bg-white px-4 py-3"
                >
                    <button
                        type="button"
                        onClick={() => onCambiarPagina(page - 1)}
                        disabled={cargando || page <= 1}
                        className="rounded-xl border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                        ‹ Anterior
                    </button>
                    <span className="text-xs font-medium text-slate-600">
                        Página {page} de {totalPaginas}
                    </span>
                    <button
                        type="button"
                        onClick={() => onCambiarPagina(page + 1)}
                        disabled={cargando || page >= totalPaginas}
                        className="rounded-xl border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                        Siguiente ›
                    </button>
                </nav>
            )}
        </div>
    );
}
