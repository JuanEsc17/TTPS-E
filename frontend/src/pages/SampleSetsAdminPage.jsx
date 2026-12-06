import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
    descargarCsvSampleSetRequest,
    listarSampleSetsRequest,
    obtenerSampleSetRequest,
    programarRetiroFedexRequest,
    sincronizarFedexRequest,
} from "../api/sampleSets";

const FILTROS_ESTADO = [
    { value: "", label: "Todos" },
    { value: "abierto", label: "Abiertos" },
    { value: "cerrado", label: "Cerrados · Autorizados" },
    { value: "en_viaje_a_corea", label: "En viaje a Corea" },
];

const ETIQUETA_ESTADO = {
    abierto: "Abierto (en armado)",
    cerrado: "Cerrado · Autorizado para FedEx",
    en_viaje_a_corea: "En viaje a Corea",
};

const ESTILO_ESTADO = {
    abierto: "border-cyan-200 bg-cyan-50 text-[#0B4F8A]",
    cerrado: "border-emerald-200 bg-emerald-50 text-emerald-800",
    en_viaje_a_corea: "border-indigo-200 bg-indigo-50 text-indigo-800",
};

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

const LUGAR_RETIRO_DEFAULT = "Laboratorio Central - Calle 50 Nro 1200, La Plata";

function siguienteDiaHabilInput() {
    const fecha = new Date();
    fecha.setDate(fecha.getDate() + 1);
    while (fecha.getDay() === 0 || fecha.getDay() === 6) {
        fecha.setDate(fecha.getDate() + 1);
    }
    const pad = (n) => String(n).padStart(2, "0");
    return `${fecha.getFullYear()}-${pad(fecha.getMonth() + 1)}-${pad(fecha.getDate())}T14:00`;
}

function seleccionarIdInicial(lista, buscado) {
    if (!Array.isArray(lista) || lista.length === 0) return null;
    if (buscado && lista.some((s) => s.id === buscado)) return buscado;
    return lista[0].id;
}

export default function SampleSetsAdminPage({ sesion }) {
    const token = sesion?.access_token;
    const esAdmin = sesion?.usuario?.rol === "administrativo";
    const [searchParams, setSearchParams] = useSearchParams();

    const sampleSetSolicitadoId = useMemo(() => {
        const raw = searchParams.get("sampleSetId");
        const num = Number(raw);
        return Number.isInteger(num) && num > 0 ? num : null;
    }, [searchParams]);

    const [filtroEstado, setFiltroEstado] = useState("");
    const [recargaId, setRecargaId] = useState(0);
    const claveCarga = `${token || ""}:${filtroEstado}:${recargaId}`;

    const [estadoCarga, setEstadoCarga] = useState({
        clave: null,
        token: null,
        items: [],
        error: "",
    });
    const [seleccionadoId, setSeleccionadoId] = useState(sampleSetSolicitadoId);
    const [detalleRemoto, setDetalleRemoto] = useState(null);
    const [errorDetalle, setErrorDetalle] = useState("");
    const [descargandoCsvId, setDescargandoCsvId] = useState(null);
    const [fechaRetiroFedex, setFechaRetiroFedex] = useState(siguienteDiaHabilInput);
    const [lugarRetiroFedex, setLugarRetiroFedex] = useState(LUGAR_RETIRO_DEFAULT);
    const [programandoFedexId, setProgramandoFedexId] = useState(null);
    const [sincronizandoFedexId, setSincronizandoFedexId] = useState(null);
    const [mensajeFedex, setMensajeFedex] = useState("");
    const autoSyncFedexRef = useRef(new Set());

    useEffect(() => {
        if (!token || !esAdmin) return;
        const controller = new AbortController();

        listarSampleSetsRequest(token, {
            estado: filtroEstado,
            signal: controller.signal,
        })
            .then((lista) => {
                if (controller.signal.aborted) return;
                setEstadoCarga({
                    clave: claveCarga,
                    token,
                    items: Array.isArray(lista) ? lista : [],
                    error: "",
                });
                setSeleccionadoId((prev) => {
                    const objetivo = sampleSetSolicitadoId || prev;
                    return seleccionarIdInicial(lista, objetivo);
                });
            })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setEstadoCarga((prev) => ({
                    clave: claveCarga,
                    token,
                    items: prev.token === token ? prev.items : [],
                    error: err?.message || "No se pudieron cargar los sample-sets.",
                }));
            });

        return () => controller.abort();
    }, [token, esAdmin, filtroEstado, claveCarga, sampleSetSolicitadoId]);

    const sampleSets = useMemo(
        () => (estadoCarga.token === token ? estadoCarga.items : []),
        [estadoCarga, token]
    );
    const cargando = Boolean(token && esAdmin) && estadoCarga.clave !== claveCarga;
    const error = estadoCarga.token === token ? estadoCarga.error : "";

    const idActivo = useMemo(() => {
        if (sampleSetSolicitadoId && sampleSets.some((s) => s.id === sampleSetSolicitadoId)) {
            return sampleSetSolicitadoId;
        }
        if (seleccionadoId && sampleSets.some((s) => s.id === seleccionadoId)) {
            return seleccionadoId;
        }
        return sampleSets[0]?.id ?? sampleSetSolicitadoId ?? null;
    }, [sampleSets, seleccionadoId, sampleSetSolicitadoId]);

    useEffect(() => {
        if (!token || !esAdmin || !idActivo) return;
        const controller = new AbortController();

        obtenerSampleSetRequest(token, idActivo, { signal: controller.signal })
            .then((detalle) => {
                if (controller.signal.aborted) return;
                setDetalleRemoto(detalle);
                setErrorDetalle("");
            })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setErrorDetalle(err?.message || "No se pudo consultar el detalle del sample-set.");
            });

        return () => controller.abort();
    }, [token, esAdmin, idActivo, recargaId]);

    const sampleSetDetalle = useMemo(() => {
        if (detalleRemoto && detalleRemoto.id === idActivo) return detalleRemoto;
        return sampleSets.find((s) => s.id === idActivo) || null;
    }, [detalleRemoto, sampleSets, idActivo]);

    const resumen = useMemo(() => {
        let abiertos = 0;
        let cerrados = 0;
        let pompeUrgentes = 0;
        for (const ss of sampleSets) {
            if (ss.estado === "abierto") abiertos += 1;
            if (ss.estado === "cerrado") cerrados += 1;
            if (ss.es_pompe_urgente) pompeUrgentes += 1;
        }
        return { total: sampleSets.length, abiertos, cerrados, pompeUrgentes };
    }, [sampleSets]);

    function handleElegirSampleSet(id) {
        setSeleccionadoId(id);
        setErrorDetalle("");
        setMensajeFedex("");
        if (searchParams.has("sampleSetId")) {
            const next = new URLSearchParams(searchParams);
            next.delete("sampleSetId");
            setSearchParams(next, { replace: true });
        }
    }

    async function handleDescargarCsv(sampleSetId) {
        if (!token || !sampleSetId || descargandoCsvId) return;
        setDescargandoCsvId(sampleSetId);
        setErrorDetalle("");
        try {
            await descargarCsvSampleSetRequest({ token, sampleSetId });
        } catch (err) {
            setErrorDetalle(err?.message || "No se pudo descargar el CSV del sample-set.");
        } finally {
            setDescargandoCsvId(null);
        }
    }

    async function handleProgramarFedex(e) {
        e.preventDefault();
        if (!token || !sampleSetDetalle?.id || programandoFedexId) return;
        const ssId = sampleSetDetalle.id;
        setProgramandoFedexId(ssId);
        setErrorDetalle("");
        setMensajeFedex("");
        try {
            const actualizado = await programarRetiroFedexRequest({
                token,
                sampleSetId: ssId,
                fechaRetiro: fechaRetiroFedex,
                lugarRetiro: lugarRetiroFedex,
            });
            setDetalleRemoto(actualizado);
            setRecargaId((n) => n + 1);
            setMensajeFedex("Retiro programado con FedEx correctamente.");
        } catch (err) {
            setErrorDetalle(err?.message || "No se pudo programar el retiro con FedEx.");
        } finally {
            setProgramandoFedexId(null);
        }
    }

    async function handleSincronizarFedex(sampleSetId) {
        if (!token || !sampleSetId || sincronizandoFedexId) return;
        setSincronizandoFedexId(sampleSetId);
        setErrorDetalle("");
        setMensajeFedex("");
        try {
            const resp = await sincronizarFedexRequest({ token, sampleSetId });
            if (resp?.sample_set) {
                setDetalleRemoto(resp.sample_set);
            }
            if (resp?.transicion_realizada) {
                setRecargaId((n) => n + 1);
                window.dispatchEvent(new CustomEvent("avisos:actualizar"));
                setMensajeFedex(
                    "FedEx confirmó el retiro del paquete. El sample-set y sus estudios pasaron a En viaje a Corea."
                );
            } else {
                setMensajeFedex(
                    resp?.mensaje ||
                        `Estado actual en FedEx: ${resp?.retiro_fedex_estado || "PROGRAMADO"}.`
                );
            }
        } catch (err) {
            setErrorDetalle(
                err?.message || "No se pudo consultar el seguimiento en FedEx."
            );
        } finally {
            setSincronizandoFedexId(null);
        }
    }

    useEffect(() => {
        if (
            !token ||
            !esAdmin ||
            !sampleSetDetalle?.id ||
            sampleSetDetalle.estado !== "cerrado" ||
            !sampleSetDetalle.retiro_fedex_pedido_id ||
            !sampleSetDetalle.retiro_fedex_fecha
        ) {
            return;
        }
        const fechaMs = new Date(sampleSetDetalle.retiro_fedex_fecha).getTime();
        if (Number.isNaN(fechaMs) || Date.now() < fechaMs) {
            return;
        }
        const clave = `${sampleSetDetalle.id}:${sampleSetDetalle.retiro_fedex_pedido_id}`;
        if (autoSyncFedexRef.current.has(clave)) return;
        autoSyncFedexRef.current.add(clave);

        const controller = new AbortController();
        sincronizarFedexRequest({
            token,
            sampleSetId: sampleSetDetalle.id,
            signal: controller.signal,
        })
            .then((resp) => {
                if (controller.signal.aborted || !resp?.transicion_realizada) return;
                if (resp.sample_set) {
                    setDetalleRemoto(resp.sample_set);
                }
                setRecargaId((n) => n + 1);
                window.dispatchEvent(new CustomEvent("avisos:actualizar"));
                setMensajeFedex(
                    "FedEx confirmó el retiro del paquete. El sample-set y sus estudios pasaron a En viaje a Corea."
                );
            })
            .catch(() => {
                // El usuario puede consultar manualmente desde el botón
            });

        return () => controller.abort();
    }, [token, esAdmin, sampleSetDetalle]);

    if (!esAdmin) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                Esta vista es exclusiva para el personal administrativo del laboratorio central.
            </div>
        );
    }

    return (
        <div className="space-y-6">
            {/* Encabezado */}
            <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                        Laboratorio central · Armado de lotes
                    </p>
                    <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                        Sample sets de muestras
                    </h1>
                    <p className="mt-1 text-sm text-slate-600">
                        Lotes automáticos de hasta 10 muestras o cierre inmediato ante un caso{" "}
                        <strong>Pompe urgente</strong>.
                    </p>
                </div>

                <button
                    type="button"
                    onClick={() => setRecargaId((n) => n + 1)}
                    disabled={cargando}
                    className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 shadow-xs transition hover:bg-slate-50 disabled:opacity-50"
                >
                    {cargando ? "Actualizando..." : "Actualizar"}
                </button>
            </div>

            {/* Tarjetas de resumen y filtros */}
            <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex flex-wrap items-center gap-2">
                    {FILTROS_ESTADO.map((f) => {
                        const activo = filtroEstado === f.value;
                        return (
                            <button
                                key={f.value || "todos"}
                                type="button"
                                onClick={() => {
                                    setFiltroEstado(f.value);
                                    setErrorDetalle("");
                                }}
                                className={`rounded-xl border px-3.5 py-2 text-xs font-semibold transition focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] ${activo
                                    ? "border-[#0B4F8A] bg-[#0B4F8A] text-white shadow-xs"
                                    : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                                    }`}
                            >
                                {f.label}
                            </button>
                        );
                    })}
                </div>

                <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="rounded-full border border-slate-200 bg-white px-3 py-1 font-medium text-slate-700">
                        Visibles: <strong>{resumen.total}</strong>
                    </span>
                    <span className="rounded-full border border-cyan-200 bg-cyan-50 px-3 py-1 font-medium text-[#0B4F8A]">
                        Abiertos: <strong>{resumen.abiertos}</strong>
                    </span>
                    <span className="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 font-medium text-emerald-800">
                        Cerrados: <strong>{resumen.cerrados}</strong>
                    </span>
                    {resumen.pompeUrgentes > 0 && (
                        <span className="rounded-full border border-red-200 bg-red-50 px-3 py-1 font-semibold text-red-700">
                            Pompe urgente: {resumen.pompeUrgentes}
                        </span>
                    )}
                </div>
            </div>

            {(error || errorDetalle) && (
                <div
                    role="alert"
                    className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700"
                >
                    {error || errorDetalle}
                </div>
            )}

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                {/* Columna izquierda: Lista de SampleSets */}
                <aside
                    aria-label="Listado de sample-sets"
                    className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5"
                >
                    <div className="flex items-center justify-between">
                        <h2 className="text-sm font-semibold text-slate-900">Lotes registrados</h2>
                        <span className="rounded-full bg-[#EAF2FA] px-2.5 py-0.5 text-[11px] font-semibold text-[#0B4F8A]">
                            {sampleSets.length}
                        </span>
                    </div>

                    {cargando && sampleSets.length === 0 ? (
                        <p className="mt-4 text-xs text-slate-500">Cargando sample-sets...</p>
                    ) : sampleSets.length === 0 ? (
                        <p className="mt-4 rounded-xl border border-dashed border-slate-200 p-5 text-xs text-slate-500">
                            No hay sample-sets registrados para el filtro seleccionado. Se crean
                            automáticamente cuando el transportista confirma la llegada de muestras al
                            laboratorio central.
                        </p>
                    ) : (
                        <ul className="mt-4 space-y-2.5">
                            {sampleSets.map((ss) => {
                                const seleccionado = sampleSetDetalle?.id === ss.id;
                                const capacidad = ss.capacidad_maxima || 10;
                                const porcentaje = Math.min(
                                    100,
                                    Math.round(((ss.cantidad_muestras || 0) / capacidad) * 100)
                                );
                                return (
                                    <li key={ss.id}>
                                        <button
                                            type="button"
                                            onClick={() => handleElegirSampleSet(ss.id)}
                                            className={`w-full rounded-xl border p-3.5 text-left transition focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] ${seleccionado
                                                ? "border-[#0B4F8A] bg-[#EAF2FA]/60"
                                                : "border-slate-200 hover:border-slate-300 hover:bg-slate-50/70"
                                                }`}
                                        >
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <span className="text-sm font-semibold text-slate-900">
                                                    SampleSet #{ss.id}
                                                </span>
                                                <div className="flex flex-wrap items-center gap-1.5">
                                                    {ss.es_pompe_urgente && (
                                                        <span className="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-red-700">
                                                            Pompe urgente
                                                        </span>
                                                    )}
                                                    <span
                                                        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${ESTILO_ESTADO[ss.estado] ||
                                                            "border-slate-200 bg-slate-100 text-slate-700"
                                                            }`}
                                                    >
                                                        {ss.estado === "cerrado" && ss.retiro_fedex_pedido_id
                                                            ? "Cerrado · FedEx programado"
                                                            : ETIQUETA_ESTADO[ss.estado] || ss.estado}
                                                    </span>
                                                </div>
                                            </div>

                                            <div className="mt-2.5 flex items-center justify-between text-[11px] text-slate-600">
                                                <span>
                                                    <strong>{ss.cantidad_muestras}</strong> /{" "}
                                                    {capacidad} muestras
                                                </span>
                                                <span>
                                                    {ss.cerrado_en
                                                        ? `Cerrado: ${formatearFechaHora(ss.cerrado_en)}`
                                                        : "Esperando completar lote"}
                                                </span>
                                            </div>

                                            <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                                                <div
                                                    className={`h-full rounded-full transition-all ${ss.es_pompe_urgente
                                                        ? "bg-red-500"
                                                        : ss.estado === "abierto"
                                                            ? "bg-[#0891B2]"
                                                            : "bg-emerald-600"
                                                        }`}
                                                    style={{ width: `${porcentaje}%` }}
                                                />
                                            </div>
                                        </button>
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </aside>

                {/* Columna derecha: Detalle del SampleSet */}
                <section
                    aria-label="Detalle del sample-set seleccionado"
                    className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs lg:col-span-7"
                >
                    {!sampleSetDetalle ? (
                        <div className="rounded-xl border border-dashed border-slate-200 p-8 text-center text-xs text-slate-500">
                            Seleccioná un sample-set de la lista para ver sus muestras, estudios y
                            estado de cierre.
                        </div>
                    ) : (
                        <div className="space-y-5">
                            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
                                <div>
                                    <div className="flex flex-wrap items-center gap-2">
                                        <h2 className="font-titulo text-xl font-semibold text-slate-900">
                                            SampleSet #{sampleSetDetalle.id}
                                        </h2>
                                        {sampleSetDetalle.es_pompe_urgente && (
                                            <span className="rounded-full border border-red-200 bg-red-50 px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wide text-red-700">
                                                Pompe urgente
                                            </span>
                                        )}
                                    </div>
                                    <p className="mt-1 text-xs text-slate-500">
                                        {sampleSetDetalle.estado === "abierto"
                                            ? "Lote abierto: sigue incorporando muestras que ingresen al laboratorio central hasta llegar a 10 (o ante un Pompe urgente)."
                                            : "Lote sellado e inmutable: no admite agregar ni quitar muestras."}
                                    </p>
                                </div>
                                <div className="flex flex-wrap items-center gap-2">
                                    <Link
                                        to={`/auditoria/sample-sets/${sampleSetDetalle.id}`}
                                        className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-50 hover:text-[#0B4F8A]"
                                    >
                                        Auditoría
                                    </Link>
                                    <span
                                        className={`rounded-full border px-3 py-1 text-xs font-semibold ${ESTILO_ESTADO[sampleSetDetalle.estado] ||
                                            "border-slate-200 bg-slate-100 text-slate-700"
                                            }`}
                                    >
                                        {ETIQUETA_ESTADO[sampleSetDetalle.estado] ||
                                            sampleSetDetalle.estado}
                                    </span>
                                </div>
                            </div>

                            {sampleSetDetalle.es_pompe_urgente && (
                                <div className="rounded-xl border border-red-200 bg-red-50/70 px-4 py-3 text-xs text-red-900">
                                    <strong>Cierre prioritario por Pompe urgente:</strong> este lote
                                    incluye un paciente menor de 4 meses con sospecha de Pompe y se
                                    cerró automáticamente sin esperar a completar las 10 muestras.
                                </div>
                            )}

                            <dl className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200/80 bg-[#F8FAFC] p-4 text-xs sm:grid-cols-3">
                                <div>
                                    <dt className="text-[11px] font-medium text-slate-500">
                                        Cantidad de muestras
                                    </dt>
                                    <dd className="mt-0.5 text-sm font-semibold text-slate-900">
                                        {sampleSetDetalle.cantidad_muestras} /{" "}
                                        {sampleSetDetalle.capacidad_maxima || 10}
                                    </dd>
                                </div>
                                <div>
                                    <dt className="text-[11px] font-medium text-slate-500">
                                        Fecha de cierre
                                    </dt>
                                    <dd className="mt-0.5 font-semibold text-slate-900">
                                        {formatearFechaHora(sampleSetDetalle.cerrado_en)}
                                    </dd>
                                </div>
                                <div>
                                    <dt className="text-[11px] font-medium text-slate-500">
                                        Inmutabilidad
                                    </dt>
                                    <dd className="mt-0.5 font-semibold text-slate-900">
                                        {sampleSetDetalle.estado === "abierto"
                                            ? "En formación"
                                            : "Sellado"}
                                    </dd>
                                </div>
                            </dl>

                            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs">
                                <div>
                                    <p className="font-semibold text-slate-900">
                                        Archivo CSV de exportación (Escenario 13)
                                    </p>
                                    <p className="mt-0.5 text-[11px] text-slate-500">
                                        {sampleSetDetalle.csv_path
                                            ? `Generado automáticamente (${sampleSetDetalle.cantidad_muestras} paciente${sampleSetDetalle.cantidad_muestras === 1 ? "" : "s"}).`
                                            : "Se genera automáticamente cuando el lote se cierra (al llegar a 10 muestras o por Pompe urgente)."}
                                    </p>
                                </div>
                                {sampleSetDetalle.csv_path ? (
                                    <button
                                        type="button"
                                        onClick={() => handleDescargarCsv(sampleSetDetalle.id)}
                                        disabled={descargandoCsvId === sampleSetDetalle.id}
                                        className="inline-flex items-center gap-1.5 rounded-lg bg-[#0B4F8A] px-3.5 py-2 text-[11px] font-semibold text-white transition hover:bg-[#093E6D] disabled:opacity-60"
                                    >
                                        {descargandoCsvId === sampleSetDetalle.id
                                            ? "Descargando..."
                                            : "Descargar CSV"}
                                    </button>
                                ) : (
                                    <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-500">
                                        Pendiente de cierre
                                    </span>
                                )}
                            </div>

                            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs">
                                <div>
                                    <p className="font-semibold text-slate-900">
                                        Autorización para envío a Corea (FedEx)
                                    </p>
                                    <p className="mt-0.5 text-[11px] text-slate-500">
                                        {sampleSetDetalle.estado === "abierto"
                                            ? "Se habilita automáticamente al cerrar el lote junto con el CSV."
                                            : sampleSetDetalle.autorizado_para_envio
                                              ? "Autorizado directamente tras generar el CSV (integración con Ministerio de Salud omitida temporalmente)."
                                              : "Pendiente de generación del CSV del lote."}
                                    </p>
                                </div>
                                {sampleSetDetalle.estado === "abierto" ? (
                                    <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-500">
                                        Pendiente de cierre
                                    </span>
                                ) : sampleSetDetalle.habilitado_fedex ? (
                                    <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-800">
                                        Autorizado · Listo para FedEx
                                    </span>
                                ) : sampleSetDetalle.retiro_fedex_pedido_id ? (
                                    <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-800">
                                        Retiro FedEx programado
                                    </span>
                                ) : (
                                    <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-600">
                                        {sampleSetDetalle.autorizado_para_envio
                                            ? "Autorizado"
                                            : "Pendiente"}
                                    </span>
                                )}
                            </div>

                            {mensajeFedex && (
                                <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-900">
                                    {mensajeFedex}
                                </div>
                            )}

                            {sampleSetDetalle.retiro_fedex_pedido_id ? (
                                <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-4 text-xs">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <p className="font-semibold text-indigo-950">
                                            Retiro internacional con FedEx
                                        </p>
                                        <span className="rounded-full border border-indigo-200 bg-white px-2.5 py-0.5 text-[11px] font-semibold text-indigo-800">
                                            {sampleSetDetalle.estado === "en_viaje_a_corea"
                                                ? "Retirado · En viaje a Corea"
                                                : "Programado"}
                                        </span>
                                    </div>
                                    <dl className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                                        <div>
                                            <dt className="text-[11px] font-medium text-slate-500">
                                                Fecha y hora programada
                                            </dt>
                                            <dd className="mt-0.5 font-semibold text-slate-900">
                                                {formatearFechaHora(sampleSetDetalle.retiro_fedex_fecha)}
                                            </dd>
                                        </div>
                                        <div>
                                            <dt className="text-[11px] font-medium text-slate-500">
                                                Lugar de retiro
                                            </dt>
                                            <dd className="mt-0.5 font-semibold text-slate-900">
                                                {sampleSetDetalle.retiro_fedex_lugar || "-"}
                                            </dd>
                                        </div>
                                    </dl>
                                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-indigo-200/70 pt-3">
                                        <span className="text-[11px] text-slate-600">
                                            {sampleSetDetalle.estado === "en_viaje_a_corea"
                                                ? "Retirado por FedEx · El lote y sus estudios están En viaje a Corea."
                                                : "Cuando FedEx informe RETIRADO, el lote y sus estudios pasarán a En viaje a Corea."}
                                        </span>
                                        {sampleSetDetalle.estado === "cerrado" && (
                                            <button
                                                type="button"
                                                onClick={() =>
                                                    handleSincronizarFedex(sampleSetDetalle.id)
                                                }
                                                disabled={
                                                    sincronizandoFedexId === sampleSetDetalle.id
                                                }
                                                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-700 px-3.5 py-2 text-[11px] font-semibold text-white transition hover:bg-indigo-800 disabled:opacity-60"
                                            >
                                                {sincronizandoFedexId === sampleSetDetalle.id
                                                    ? "Consultando FedEx..."
                                                    : "Consultar estado en FedEx"}
                                            </button>
                                        )}
                                    </div>
                                </div>
                            ) : sampleSetDetalle.habilitado_fedex ? (
                                <form
                                    onSubmit={handleProgramarFedex}
                                    className="space-y-3 rounded-xl border border-slate-200 bg-[#F8FAFC] p-4 text-xs"
                                >
                                    <div>
                                        <h3 className="font-semibold text-slate-900">
                                            Programar retiro con FedEx
                                        </h3>
                                        <p className="mt-0.5 text-[11px] text-slate-500">
                                            Días hábiles (lunes a viernes) entre las 09:00 y las 18:00 hs.
                                        </p>
                                    </div>
                                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                                        <label className="block">
                                            <span className="text-[11px] font-semibold text-slate-700">
                                                Fecha y hora de retiro
                                            </span>
                                            <input
                                                type="datetime-local"
                                                required
                                                value={fechaRetiroFedex}
                                                onChange={(e) => setFechaRetiroFedex(e.target.value)}
                                                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-[#0B4F8A] focus:outline-none"
                                            />
                                        </label>
                                        <label className="block">
                                            <span className="text-[11px] font-semibold text-slate-700">
                                                Lugar de retiro
                                            </span>
                                            <input
                                                type="text"
                                                required
                                                maxLength={255}
                                                value={lugarRetiroFedex}
                                                onChange={(e) => setLugarRetiroFedex(e.target.value)}
                                                placeholder={LUGAR_RETIRO_DEFAULT}
                                                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-[#0B4F8A] focus:outline-none"
                                            />
                                        </label>
                                    </div>
                                    <div className="flex justify-end">
                                        <button
                                            type="submit"
                                            disabled={programandoFedexId === sampleSetDetalle.id}
                                            className="inline-flex items-center gap-1.5 rounded-lg bg-[#0B4F8A] px-4 py-2 text-[11px] font-semibold text-white transition hover:bg-[#093E6D] disabled:opacity-60"
                                        >
                                            {programandoFedexId === sampleSetDetalle.id
                                                ? "Programando retiro..."
                                                : "Programar retiro con FedEx"}
                                        </button>
                                    </div>
                                </form>
                            ) : null}

                            <div>
                                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                                    Muestras incluidas en este lote (
                                    {sampleSetDetalle.muestras?.length || 0})
                                </h3>

                                {!sampleSetDetalle.muestras ||
                                    sampleSetDetalle.muestras.length === 0 ? (
                                    <p className="mt-3 rounded-xl border border-dashed border-slate-200 p-4 text-xs text-slate-500">
                                        Este sample-set aún no tiene muestras detalladas.
                                    </p>
                                ) : (
                                    <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200">
                                        <table className="w-full border-collapse text-left text-xs">
                                            <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                                                <tr>
                                                    <th className="px-3.5 py-2.5">Muestra / Estudio</th>
                                                    <th className="px-3.5 py-2.5">Paciente</th>
                                                    <th className="px-3.5 py-2.5">Patología</th>
                                                    <th className="px-3.5 py-2.5">Llegada lab</th>
                                                    <th className="px-3.5 py-2.5">Estado</th>
                                                </tr>
                                            </thead>
                                            <tbody className="divide-y divide-slate-100">
                                                {sampleSetDetalle.muestras.map((m) => (
                                                    <tr
                                                        key={m.muestra_id}
                                                        className={
                                                            m.es_pompe_urgente ? "bg-red-50/40" : ""
                                                        }
                                                    >
                                                        <td className="px-3.5 py-2.5 font-medium text-slate-900">
                                                            <div>Muestra #{m.muestra_id}</div>
                                                            <div className="text-[11px] text-slate-500">
                                                                Estudio #{m.estudio_id}
                                                            </div>
                                                        </td>
                                                        <td className="px-3.5 py-2.5">
                                                            <div className="font-medium text-slate-900">
                                                                {m.paciente_nombre || "-"}
                                                            </div>
                                                            <div className="font-mono text-[11px] text-slate-500">
                                                                DNI {m.paciente_dni || "-"}
                                                            </div>
                                                        </td>
                                                        <td className="px-3.5 py-2.5">
                                                            <div className="flex flex-wrap items-center gap-1.5">
                                                                <span className="text-slate-800">
                                                                    {m.patologia || "-"}
                                                                </span>
                                                                {m.es_pompe_urgente && (
                                                                    <span className="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] font-bold uppercase text-red-700">
                                                                        Urgente
                                                                    </span>
                                                                )}
                                                            </div>
                                                        </td>
                                                        <td className="px-3.5 py-2.5 text-[11px] text-slate-600">
                                                            {formatearFechaHora(
                                                                m.llegada_lab_central
                                                            )}
                                                        </td>
                                                        <td className="px-3.5 py-2.5">
                                                            <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                                                                {m.estado_estudio || "-"}
                                                            </span>
                                                        </td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>
                                )}
                            </div>
                        </div>
                    )}
                </section>
            </div>
        </div>
    );
}
