import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
    listarModificacionesEntidadRequest,
    listarModificacionesRequest,
} from "../api/auditoria";
import HistorialModificaciones from "../components/HistorialModificaciones";

const ROLES_PERMITIDOS = new Set([
    "administrativo",
    "gerente_medico",
    "admin_general",
    "medico",
]);

const MAPA_ENTIDAD_RUTA = {
    "sample-sets": "sample_set",
    pacientes: "paciente",
    estudios: "estudio",
};

const TITULO_ENTIDAD = {
    sample_set: "SampleSet",
    paciente: "Paciente",
    estudio: "Estudio",
};

const MAX_EVENTOS_POR_PAGINA = 10;

const FILTROS_VACIOS = {
    entidadTipo: "",
    entidadId: "",
    accion: "",
    desde: "",
    hasta: "",
    pageSize: MAX_EVENTOS_POR_PAGINA,
};

const TABS_ENTIDAD = [
    { value: "", label: "Todas", activoClase: "border-slate-800 bg-slate-800 text-white" },
    { value: "estudio", label: "Estudios", activoClase: "border-[#0B4F8A] bg-[#0B4F8A] text-white" },
    { value: "paciente", label: "Pacientes", activoClase: "border-emerald-700 bg-emerald-700 text-white" },
    { value: "sample_set", label: "SampleSets", activoClase: "border-indigo-700 bg-indigo-700 text-white" },
];

function soloDigitos(valor) {
    return String(valor || "").replace(/\D/g, "");
}

export default function AuditoriaPage({ sesion }) {
    const { entidadRuta, entidadId } = useParams();
    const rol = sesion?.usuario?.rol || "";

    if (!ROLES_PERMITIDOS.has(rol)) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                No tenés permisos para consultar el registro de modificaciones.
            </div>
        );
    }

    const entidadTipoRuta = entidadRuta ? MAPA_ENTIDAD_RUTA[entidadRuta] || "" : "";
    const entidadIdLimpio = entidadId ? String(entidadId).trim() : "";
    const rutaEntidadInvalida =
        Boolean(entidadRuta) && (!entidadTipoRuta || !/^[1-9]\d*$/.test(entidadIdLimpio));

    if (rutaEntidadInvalida) {
        return (
            <div className="space-y-4">
                <div className="rounded-2xl border border-red-200 bg-red-50 p-6 text-sm text-red-800">
                    La entidad o el identificador indicado en la URL de auditoría no es válido.
                </div>
                <Link
                    to="/auditoria"
                    className="inline-flex rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                >
                    ← Ir al registro general
                </Link>
            </div>
        );
    }

    const esVistaEntidad = Boolean(entidadTipoRuta && entidadIdLimpio);
    const claveRuta = esVistaEntidad ? `${entidadTipoRuta}:${entidadIdLimpio}` : "global";

    return (
        <AuditoriaContenido
            key={claveRuta}
            sesion={sesion}
            rol={rol}
            esMedico={rol === "medico"}
            entidadTipoRuta={entidadTipoRuta}
            entidadIdParam={entidadIdLimpio}
            esVistaEntidad={esVistaEntidad}
        />
    );
}

function AuditoriaContenido({
    sesion,
    rol,
    esMedico,
    entidadTipoRuta,
    entidadIdParam,
    esVistaEntidad,
}) {
    const token = sesion?.access_token;

    const [filtrosForm, setFiltrosForm] = useState(FILTROS_VACIOS);
    const [consulta, setConsulta] = useState({
        ...FILTROS_VACIOS,
        page: 1,
        recargaId: 0,
    });
    const [estadoCarga, setEstadoCarga] = useState({
        clave: "",
        items: [],
        total: 0,
        page: 1,
        pageSize: MAX_EVENTOS_POR_PAGINA,
        error: "",
    });

    const claveActual = useMemo(
        () =>
            JSON.stringify({
                token: Boolean(token),
                entidadTipoRuta,
                entidadIdParam: entidadIdParam || "",
                ...consulta,
            }),
        [token, entidadTipoRuta, entidadIdParam, consulta]
    );

    useEffect(() => {
        if (!token) return undefined;
        const controller = new AbortController();

        const promesa = esVistaEntidad
            ? listarModificacionesEntidadRequest(token, {
                  entidadTipo: entidadTipoRuta,
                  entidadId: entidadIdParam,
                  accion: consulta.accion,
                  desde: consulta.desde,
                  hasta: consulta.hasta,
                  page: consulta.page,
                  pageSize: consulta.pageSize,
                  signal: controller.signal,
              })
            : listarModificacionesRequest(token, {
                  entidadTipo: consulta.entidadTipo,
                  entidadId: consulta.entidadId,
                  accion: consulta.accion,
                  desde: consulta.desde,
                  hasta: consulta.hasta,
                  page: consulta.page,
                  pageSize: consulta.pageSize,
                  signal: controller.signal,
              });

        promesa
            .then((data) => {
                if (controller.signal.aborted) return;
                setEstadoCarga({
                    clave: claveActual,
                    items: Array.isArray(data?.items) ? data.items : [],
                    total: data?.total || 0,
                    page: data?.page || consulta.page,
                    pageSize: data?.page_size || consulta.pageSize,
                    error: "",
                });
            })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setEstadoCarga({
                    clave: claveActual,
                    items: [],
                    total: 0,
                    page: consulta.page,
                    pageSize: consulta.pageSize,
                    error: err.message || "No se pudo consultar el registro de modificaciones.",
                });
            });

        return () => controller.abort();
    }, [token, esVistaEntidad, entidadTipoRuta, entidadIdParam, consulta, claveActual]);

    const cargando = estadoCarga.clave !== claveActual;
    const error = estadoCarga.clave === claveActual ? estadoCarga.error : "";

    function handleAplicarFiltros(e) {
        e.preventDefault();
        setConsulta((prev) => ({
            ...filtrosForm,
            page: 1,
            recargaId: prev.recargaId + 1,
        }));
    }

    function handleLimpiarFiltros() {
        setFiltrosForm(FILTROS_VACIOS);
        setConsulta((prev) => ({
            ...FILTROS_VACIOS,
            page: 1,
            recargaId: prev.recargaId + 1,
        }));
    }

    function handleCambiarTabEntidad(entidadTipo) {
        setFiltrosForm((prev) => ({ ...prev, entidadTipo }));
        setConsulta((prev) => ({
            ...prev,
            entidadTipo,
            page: 1,
        }));
    }

    function handleCambiarPagina(nuevaPagina) {
        setConsulta((prev) => ({
            ...prev,
            page: Math.max(1, nuevaPagina),
        }));
    }

    const tabsVisibles = esMedico
        ? TABS_ENTIDAD.filter((t) => t.value !== "sample_set")
        : TABS_ENTIDAD;

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                        Auditoría · Trazabilidad inmutable
                    </p>
                    <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900">
                        {esVistaEntidad
                            ? `Historial de ${TITULO_ENTIDAD[entidadTipoRuta]} #${entidadIdParam}`
                            : "Registro de modificaciones"}
                    </h1>
                    <p className="mt-0.5 text-xs text-slate-600">
                        {esVistaEntidad
                            ? "Línea de tiempo compacta: abrí «Detalle» en cualquier fila para ver los campos técnicos."
                            : esMedico
                                ? "Cambios auditados de tus pacientes autorizados y tus estudios. Hacé clic en «Detalle» para inspeccionar campos."
                                : "Vista resumida por evento. Hacé clic en una entidad para ver su historial puntual o en «Detalle» para ver los cambios técnicos."}
                    </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    {esVistaEntidad && (
                        <Link
                            to="/auditoria"
                            className="rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                        >
                            ← Ver registro general
                        </Link>
                    )}
                    <button
                        type="button"
                        onClick={() =>
                            setConsulta((prev) => ({ ...prev, recargaId: prev.recargaId + 1 }))
                        }
                        disabled={cargando}
                        className="rounded-xl border border-[#0B4F8A] bg-white px-3.5 py-2 text-xs font-semibold text-[#0B4F8A] transition hover:bg-[#EAF2FA] disabled:opacity-50"
                    >
                        {cargando ? "Actualizando..." : "Actualizar"}
                    </button>
                </div>
            </div>

            {(rol === "administrativo" || rol === "admin_general") && (
                <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs text-slate-600">
                    Por confidencialidad clínica, los cambios en{" "}
                    <span className="font-semibold text-slate-800">Historia clínica</span>{" "}
                    se muestran como{" "}
                    <span className="italic font-medium text-slate-800">
                        [HISTORIA CLÍNICA ACTUALIZADA]
                    </span>
                    .
                </div>
            )}

            {!esVistaEntidad && (
                <div className="flex flex-wrap gap-2" role="tablist" aria-label="Filtrar por tipo de entidad">
                    {tabsVisibles.map((tab) => {
                        const activo = consulta.entidadTipo === tab.value;
                        return (
                            <button
                                key={tab.value || "todas"}
                                type="button"
                                role="tab"
                                aria-selected={activo}
                                onClick={() => handleCambiarTabEntidad(tab.value)}
                                className={`rounded-full border px-4 py-1.5 text-xs font-semibold transition ${
                                    activo
                                        ? `${tab.activoClase} shadow-xs`
                                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                                }`}
                            >
                                {tab.label}
                            </button>
                        );
                    })}
                </div>
            )}

            {/* Filtros compactos */}
            <form
                onSubmit={handleAplicarFiltros}
                aria-label="Filtros del registro de modificaciones"
                className="rounded-2xl border border-slate-200 bg-white p-3.5 shadow-xs"
            >
                <div className="flex flex-wrap items-end gap-2.5">
                    {!esVistaEntidad && (
                        <div className="w-28">
                            <label
                                htmlFor="auditoria-entidad-id"
                                className="mb-1 block text-[11px] font-medium text-slate-600"
                            >
                                N.º entidad
                            </label>
                            <input
                                id="auditoria-entidad-id"
                                type="text"
                                inputMode="numeric"
                                pattern="[0-9]*"
                                maxLength={10}
                                value={filtrosForm.entidadId}
                                onChange={(e) =>
                                    setFiltrosForm((prev) => ({
                                        ...prev,
                                        entidadId: soloDigitos(e.target.value),
                                    }))
                                }
                                placeholder="Ej: 15"
                                className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#0B4F8A] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#0B4F8A]/15"
                            />
                        </div>
                    )}

                    <div className="min-w-36 flex-1 sm:max-w-44">
                        <label
                            htmlFor="auditoria-accion"
                            className="mb-1 block text-[11px] font-medium text-slate-600"
                        >
                            Tipo de evento
                        </label>
                        <select
                            id="auditoria-accion"
                            value={filtrosForm.accion}
                            onChange={(e) =>
                                setFiltrosForm((prev) => ({ ...prev, accion: e.target.value }))
                            }
                            className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#0B4F8A] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#0B4F8A]/15"
                        >
                            <option value="">Todos</option>
                            <option value="cambio_estado">Cambio de estado</option>
                            <option value="modificacion">Edición de campos</option>
                            <option value="creacion">Creación</option>
                        </select>
                    </div>

                    <div className="w-36">
                        <label
                            htmlFor="auditoria-desde"
                            className="mb-1 block text-[11px] font-medium text-slate-600"
                        >
                            Desde
                        </label>
                        <input
                            id="auditoria-desde"
                            type="date"
                            value={filtrosForm.desde}
                            onChange={(e) =>
                                setFiltrosForm((prev) => ({ ...prev, desde: e.target.value }))
                            }
                            className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#0B4F8A] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#0B4F8A]/15"
                        />
                    </div>

                    <div className="w-36">
                        <label
                            htmlFor="auditoria-hasta"
                            className="mb-1 block text-[11px] font-medium text-slate-600"
                        >
                            Hasta
                        </label>
                        <input
                            id="auditoria-hasta"
                            type="date"
                            value={filtrosForm.hasta}
                            onChange={(e) =>
                                setFiltrosForm((prev) => ({ ...prev, hasta: e.target.value }))
                            }
                            className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#0B4F8A] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#0B4F8A]/15"
                        />
                    </div>

                    <div className="w-36">
                        <label
                            htmlFor="auditoria-page-size"
                            className="mb-1 block text-[11px] font-medium text-slate-600"
                        >
                            Eventos por página
                        </label>
                        <select
                            id="auditoria-page-size"
                            value={filtrosForm.pageSize}
                            onChange={(e) =>
                                setFiltrosForm((prev) => ({
                                    ...prev,
                                    pageSize: Math.min(
                                        MAX_EVENTOS_POR_PAGINA,
                                        Math.max(1, Number(e.target.value) || MAX_EVENTOS_POR_PAGINA)
                                    ),
                                }))
                            }
                            className="w-full rounded-xl border border-slate-200 bg-slate-50/50 px-2.5 py-1.5 text-xs text-slate-900 focus:border-[#0B4F8A] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#0B4F8A]/15"
                        >
                            <option value={5}>5 por página</option>
                            <option value={10}>10 por página</option>
                        </select>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                        <button
                            type="submit"
                            disabled={cargando}
                            className="rounded-xl bg-[#0B4F8A] px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-[#093E6D] disabled:opacity-50"
                        >
                            Aplicar
                        </button>
                        <button
                            type="button"
                            onClick={handleLimpiarFiltros}
                            disabled={cargando}
                            className="rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-slate-50 disabled:opacity-50"
                        >
                            Limpiar
                        </button>
                    </div>
                </div>
            </form>

            {error && (
                <div
                    role="alert"
                    className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700"
                >
                    {error}
                </div>
            )}

            <HistorialModificaciones
                items={estadoCarga.items}
                total={estadoCarga.total}
                page={estadoCarga.page}
                pageSize={estadoCarga.pageSize}
                cargando={cargando}
                esVistaPorEntidad={esVistaEntidad}
                onCambiarPagina={handleCambiarPagina}
            />
        </div>
    );
}
