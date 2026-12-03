import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { consultarSeguimientoVusRequest } from "../api/estudios";

const ROLES_PERMITIDOS = new Set([
    "paciente",
    "medico",
    "gerente_medico",
    "administrativo",
    "admin_general",
]);

const OPCIONES_PLAZO = [
    { id: "", label: "Todos" },
    { id: "vencido", label: "Corresponde reevaluación" },
    { id: "proximo_30d", label: "Próximos 30 días" },
    { id: "vigente", label: "Vigentes" },
];

const ESTILO_PLAZO = {
    vencido: {
        badge: "border-red-200 bg-red-50 text-red-700",
        borde: "border-red-200/90 bg-red-50/30 hover:border-red-300",
    },
    proximo_30d: {
        badge: "border-amber-200 bg-amber-50 text-amber-800",
        borde: "border-amber-200/90 bg-amber-50/35 hover:border-amber-300",
    },
    vigente: {
        badge: "border-cyan-200 bg-cyan-50 text-[#0B4F8A]",
        borde: "border-slate-200/90 bg-white/95 hover:border-[#0B4F8A]/40",
    },
};

function formatearFecha(isoDate) {
    if (!isoDate) return "—";
    const partes = String(isoDate).split("-");
    return partes.length === 3 ? `${partes[2]}/${partes[1]}/${partes[0]}` : isoDate;
}

function etiquetaPlazo(item) {
    if (item.estado_plazo === "vencido") {
        return "Corresponde reevaluación anual";
    }
    const dias = Number(item.dias_restantes);
    return dias === 1 ? "En 1 día" : `En ${dias} días`;
}

function subtextoPlazo(item) {
    const dias = Number(item.dias_restantes);
    if (item.estado_plazo === "vencido") {
        if (dias === 0) return "El plazo anual se cumple hoy";
        const atraso = Math.abs(dias);
        return atraso === 1 ? "Cumplido hace 1 día" : `Cumplido hace ${atraso} días`;
    }
    if (item.estado_plazo === "proximo_30d") {
        return "Recordatorio preventivo (≤ 30 días)";
    }
    return "Seguimiento anual en vigencia";
}

export default function SeguimientoVusPage({ sesion }) {
    const token = sesion?.access_token;
    const rol = sesion?.usuario?.rol;
    const autorizado = ROLES_PERMITIDOS.has(rol);
    const esPaciente = rol === "paciente";
    const esMedico = rol === "medico" || rol === "gerente_medico";
    const esInstitucional = rol === "administrativo" || rol === "admin_general";

    const [estadoPlazo, setEstadoPlazo] = useState("");
    const [desde, setDesde] = useState("");
    const [hasta, setHasta] = useState("");
    const [recargaId, setRecargaId] = useState(0);

    const rangoInvalido = Boolean(desde && hasta && desde > hasta);
    const claveActual = `${token || ""}|${estadoPlazo}|${desde}|${hasta}|${recargaId}`;
    const [estadoCarga, setEstadoCarga] = useState({
        clave: null,
        total: 0,
        items: [],
        error: "",
    });

    useEffect(() => {
        if (!token || !autorizado || rangoInvalido) return;
        const controller = new AbortController();

        consultarSeguimientoVusRequest(token, {
            desde,
            hasta,
            estadoPlazo,
            signal: controller.signal,
        })
            .then((data) => {
                if (controller.signal.aborted) return;
                setEstadoCarga({
                    clave: claveActual,
                    total: data?.total ?? (data?.items?.length || 0),
                    items: Array.isArray(data?.items) ? data.items : [],
                    error: "",
                });
            })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setEstadoCarga({
                    clave: claveActual,
                    total: 0,
                    items: [],
                    error: err.message || "No se pudo cargar la agenda de seguimiento VUS.",
                });
            });

        return () => controller.abort();
    }, [token, autorizado, rangoInvalido, desde, hasta, estadoPlazo, claveActual]);

    const cargando = Boolean(token && autorizado && !rangoInvalido) && estadoCarga.clave !== claveActual;
    const items = useMemo(
        () => (estadoCarga.clave === claveActual ? estadoCarga.items : []),
        [estadoCarga, claveActual]
    );
    const total = estadoCarga.clave === claveActual ? estadoCarga.total : 0;
    const error = rangoInvalido
        ? "La fecha 'Desde' no puede ser posterior a la fecha 'Hasta'."
        : estadoCarga.clave === claveActual
            ? estadoCarga.error
            : "";

    const hayFiltrosActivos = Boolean(estadoPlazo || desde || hasta);

    const resumen = useMemo(() => {
        let vencidos = 0;
        let proximos = 0;
        let vigentes = 0;
        for (const item of items) {
            if (item.estado_plazo === "vencido") vencidos += 1;
            else if (item.estado_plazo === "proximo_30d") proximos += 1;
            else vigentes += 1;
        }
        return { vencidos, proximos, vigentes };
    }, [items]);

    function limpiarFiltros() {
        setEstadoPlazo("");
        setDesde("");
        setHasta("");
    }

    if (!autorizado) {
        return (
            <div role="alert" className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                No tenés permisos para consultar la agenda de seguimiento anual por diagnóstico VUS.
            </div>
        );
    }

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                        {esPaciente
                            ? "Portal del paciente · Seguimiento anual VUS"
                            : esInstitucional
                                ? "Gestión institucional · Agenda de reevaluaciones VUS"
                                : "Seguimiento clínico · Agenda anual VUS"}
                    </p>
                    <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                        {esPaciente
                            ? "Mi seguimiento anual por VUS"
                            : "Agenda de seguimiento anual VUS"}
                    </h1>
                    <p className="mt-1 text-sm text-slate-600">
                        {esPaciente
                            ? "Consultá las fechas programadas dentro de un año para realizar un nuevo estudio o reevaluación tras un diagnóstico VUS."
                            : esMedico
                                ? "Monitoreá pacientes con variantes de significado incierto (VUS) ordenados por fecha de reevaluación anual."
                                : "Visión general de todos los estudios con fecha programada de reevaluación anual por diagnóstico VUS."}
                    </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    {esMedico && (
                        <Link
                            to="/medico/estudios/nuevo"
                            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-[#0B4F8A] to-[#0E7490] px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:from-[#093E6D] hover:to-[#0B5E75] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-1"
                        >
                            + Solicitar nuevo estudio
                        </Link>
                    )}
                    <button
                        type="button"
                        onClick={() => setRecargaId((n) => n + 1)}
                        disabled={cargando}
                        className="rounded-xl border border-[#0B4F8A] bg-white px-4 py-2 text-xs font-semibold text-[#0B4F8A] transition hover:bg-[#EAF2FA] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] disabled:opacity-50"
                    >
                        {cargando ? "Actualizando..." : "Actualizar"}
                    </button>
                </div>
            </div>

            {/* Indicadores resumen */}
            <section aria-label="Resumen de plazos VUS" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-xl border border-slate-200/90 bg-white/90 p-3.5 shadow-2xs">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        En seguimiento
                    </p>
                    <p className="mt-1 text-xl font-bold text-slate-900">{total}</p>
                </div>
                <div className="rounded-xl border border-red-200/80 bg-red-50/70 p-3.5 shadow-2xs">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-red-700">
                        Reevaluación cumplida
                    </p>
                    <p className="mt-1 text-xl font-bold text-red-900">{resumen.vencidos}</p>
                </div>
                <div className="rounded-xl border border-amber-200/80 bg-amber-50/75 p-3.5 shadow-2xs">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-amber-800">
                        Próximos 30 días
                    </p>
                    <p className="mt-1 text-xl font-bold text-amber-950">{resumen.proximos}</p>
                </div>
                <div className="rounded-xl border border-cyan-200/80 bg-cyan-50/60 p-3.5 shadow-2xs">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                        Vigentes (&gt; 30 días)
                    </p>
                    <p className="mt-1 text-xl font-bold text-[#062846]">{resumen.vigentes}</p>
                </div>
            </section>

            {/* Panel principal con filtros y listado */}
            <section className="tarjeta-cristal">
                <div className="h-1.5 w-full bg-gradient-to-r from-[#062846] via-[#0B4F8A] to-[#0891B2]" />
                <div className="space-y-5 p-5 sm:p-6">
                    {/* Barra de filtros */}
                    <div className="flex flex-col gap-4 border-b border-slate-200/80 pb-4 lg:flex-row lg:items-end lg:justify-between">
                        <div>
                            <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                                Estado del plazo
                            </p>
                            <div
                                className="flex flex-wrap gap-1.5"
                                role="group"
                                aria-label="Filtrar por estado de plazo VUS"
                            >
                                {OPCIONES_PLAZO.map((op) => {
                                    const activo = estadoPlazo === op.id;
                                    return (
                                        <button
                                            key={op.id || "todos"}
                                            type="button"
                                            aria-pressed={activo}
                                            onClick={() => setEstadoPlazo(op.id)}
                                            className={`rounded-full px-3 py-1.5 text-xs font-semibold transition focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] ${
                                                activo
                                                    ? "bg-[#0B4F8A] text-white shadow-2xs"
                                                    : "border border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                                            }`}
                                        >
                                            {op.label}
                                        </button>
                                    );
                                })}
                            </div>
                        </div>

                        <div className="flex flex-wrap items-end gap-3">
                            <div>
                                <label
                                    htmlFor="filtro-vus-desde"
                                    className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
                                >
                                    Desde
                                </label>
                                <input
                                    id="filtro-vus-desde"
                                    type="date"
                                    value={desde}
                                    onChange={(e) => setDesde(e.target.value)}
                                    className="campo-clinico py-1.5 text-xs"
                                />
                            </div>
                            <div>
                                <label
                                    htmlFor="filtro-vus-hasta"
                                    className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
                                >
                                    Hasta
                                </label>
                                <input
                                    id="filtro-vus-hasta"
                                    type="date"
                                    value={hasta}
                                    onChange={(e) => setHasta(e.target.value)}
                                    className="campo-clinico py-1.5 text-xs"
                                />
                            </div>
                            {hayFiltrosActivos && (
                                <button
                                    type="button"
                                    onClick={limpiarFiltros}
                                    className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-600 transition hover:bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A]"
                                >
                                    Limpiar
                                </button>
                            )}
                        </div>
                    </div>

                    {error && (
                        <div
                            role="alert"
                            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700"
                        >
                            <span>{error}</span>
                            {!rangoInvalido && (
                                <button
                                    type="button"
                                    onClick={() => setRecargaId((n) => n + 1)}
                                    className="font-semibold underline"
                                >
                                    Reintentar
                                </button>
                            )}
                        </div>
                    )}

                    {cargando ? (
                        <div
                            role="status"
                            aria-live="polite"
                            className="flex items-center gap-2 py-8 text-xs text-slate-500"
                        >
                            <span
                                aria-hidden="true"
                                className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-[#0B4F8A] border-t-transparent"
                            />
                            Cargando agenda de seguimiento VUS...
                        </div>
                    ) : !error && items.length === 0 ? (
                        <div className="rounded-xl border border-dashed border-slate-200 bg-white/75 p-8 text-center">
                            <p className="text-sm font-semibold text-slate-800">
                                {hayFiltrosActivos
                                    ? "No hay estudios VUS que coincidan con los filtros aplicados"
                                    : esPaciente
                                        ? "No tenés seguimientos anuales por VUS pendientes"
                                        : "No hay estudios con seguimiento anual VUS programado"}
                            </p>
                            <p className="mt-1 text-xs text-slate-500">
                                Cuando un resultado concluye con diagnóstico VUS (sin variantes patogénicas), el sistema agenda automáticamente la fecha de nuevo estudio al año y la muestra aquí.
                            </p>
                            {hayFiltrosActivos && (
                                <button
                                    type="button"
                                    onClick={limpiarFiltros}
                                    className="mt-4 rounded-xl bg-[#0B4F8A] px-4 py-2 text-xs font-semibold text-white transition hover:bg-[#093E6D]"
                                >
                                    Ver todos los seguimientos
                                </button>
                            )}
                        </div>
                    ) : !error ? (
                        <ul className="space-y-3" aria-label="Estudios con seguimiento anual VUS">
                            {items.map((item) => {
                                const estilo = ESTILO_PLAZO[item.estado_plazo] || ESTILO_PLAZO.vigente;
                                return (
                                    <li
                                        key={item.estudio_id}
                                        className={`flex flex-wrap items-center justify-between gap-4 rounded-xl border p-4 shadow-2xs transition ${estilo.borde}`}
                                    >
                                        <div className="min-w-0 space-y-1.5">
                                            <div className="flex flex-wrap items-center gap-2">
                                                <span className="font-mono text-sm font-semibold text-slate-900">
                                                    Estudio #{item.estudio_id}
                                                </span>
                                                <span
                                                    className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${estilo.badge}`}
                                                >
                                                    {etiquetaPlazo(item)}
                                                </span>
                                                <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold uppercase text-amber-800">
                                                    Diagnóstico VUS
                                                </span>
                                            </div>

                                            <p className="text-xs font-medium text-slate-800">
                                                {item.patologia || "Patología no especificada"}
                                                {!esPaciente && item.paciente_nombre && (
                                                    <span className="font-normal text-slate-600">
                                                        {" "}· Paciente: <strong className="font-semibold text-slate-800">{item.paciente_nombre}</strong>
                                                    </span>
                                                )}
                                                {item.medico_nombre && (
                                                    <span className="font-normal text-slate-500">
                                                        {" "}· Médico: {item.medico_nombre}
                                                    </span>
                                                )}
                                            </p>

                                            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-600">
                                                <span>
                                                    Resultado VUS:{" "}
                                                    <strong className="font-mono font-medium text-slate-800">
                                                        {formatearFecha(item.resultado_fecha)}
                                                    </strong>
                                                </span>
                                                <span>
                                                    Reevaluación sugerida:{" "}
                                                    <strong className="font-mono font-semibold text-amber-900">
                                                        {formatearFecha(item.fecha_reevaluacion_vus)}
                                                    </strong>
                                                </span>
                                                <span className="text-slate-500">{subtextoPlazo(item)}</span>
                                            </div>
                                        </div>

                                        {!esInstitucional && (
                                            <div className="flex flex-wrap items-center gap-2">
                                                <Link
                                                    to={`/estudios/${item.estudio_id}/resultado`}
                                                    className="rounded-xl bg-[#0B4F8A] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-[#093E6D] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-1"
                                                >
                                                    Ver resultado
                                                </Link>
                                                {esMedico && (
                                                    <>
                                                        <Link
                                                            to={`/estudios/${item.estudio_id}/resultado?reanalizar=1`}
                                                            className="rounded-xl border border-cyan-600/40 bg-cyan-50/80 px-3.5 py-2 text-xs font-semibold text-[#0B4F8A] transition hover:bg-cyan-100/80 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-1"
                                                        >
                                                            Reanalizar
                                                        </Link>
                                                        <Link
                                                            to="/medico/estudios/nuevo"
                                                            className="rounded-xl border border-[#0B4F8A]/40 bg-white px-3.5 py-2 text-xs font-semibold text-[#0B4F8A] transition hover:bg-[#EAF2FA] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-1"
                                                        >
                                                            Nuevo estudio
                                                        </Link>
                                                    </>
                                                )}
                                            </div>
                                        )}
                                    </li>
                                );
                            })}
                        </ul>
                    ) : null}
                </div>
            </section>
        </div>
    );
}
