import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { obtenerMapaSeguimientoRequest } from "../api/resultados";
import MapaSeguimientoLeaflet from "../components/MapaSeguimientoLeaflet";

const INTERVALO_POLLING_MS = 15000;

function formatearFechaHora(iso) {
    if (!iso) return "Pendiente";
    const fecha = new Date(iso);
    if (Number.isNaN(fecha.getTime())) return iso;
    return fecha.toLocaleString("es-AR", {
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    });
}

export default function MapaSeguimientoPage({ sesion }) {
    const { estudioId } = useParams();
    const token = sesion?.access_token;
    const esPaciente = sesion?.usuario?.rol === "paciente";

    const claveActual = `${estudioId || ""}:${token || ""}`;
    const [recargaId, setRecargaId] = useState(0);
    const [centrarTrigger, setCentrarTrigger] = useState(0);
    const [autoActualizar, setAutoActualizar] = useState(true);
    const [estadoCarga, setEstadoCarga] = useState({
        clave: "",
        recargaId: -1,
        mapa: null,
        error: "",
        errorCode: "",
        retryable: false,
    });

    // Carga inicial y recargas manuales
    useEffect(() => {
        if (!token || !esPaciente || !estudioId) return;
        const controller = new AbortController();

        obtenerMapaSeguimientoRequest({
            token,
            estudioId,
            signal: controller.signal,
        })
            .then((data) => {
                if (controller.signal.aborted) return;
                setEstadoCarga({
                    clave: claveActual,
                    recargaId,
                    mapa: data,
                    error: "",
                    errorCode: "",
                    retryable: false,
                });
            })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setEstadoCarga((prev) => ({
                    clave: claveActual,
                    recargaId,
                    mapa: prev.clave === claveActual ? prev.mapa : null,
                    error: err.message || "No se pudo consultar el mapa de seguimiento.",
                    errorCode: err.code || "",
                    retryable: Boolean(err.retryable),
                }));
            });

        return () => controller.abort();
    }, [token, esPaciente, estudioId, claveActual, recargaId]);

    const mapaActual = estadoCarga.clave === claveActual ? estadoCarga.mapa : null;
    const enTransito = Boolean(mapaActual?.en_transito);

    // Refresco silencioso automatico mientras la muestra siga en camino al Lab Central
    useEffect(() => {
        if (!token || !esPaciente || !estudioId || !enTransito || !autoActualizar) return undefined;

        const controller = new AbortController();
        const timer = setInterval(() => {
            obtenerMapaSeguimientoRequest({
                token,
                estudioId,
                signal: controller.signal,
            })
                .then((data) => {
                    if (controller.signal.aborted) return;
                    setEstadoCarga((prev) => ({
                        ...prev,
                        clave: claveActual,
                        mapa: data,
                        error: "",
                        errorCode: "",
                        retryable: false,
                    }));
                })
                .catch(() => {
                    // En polling silencioso conservamos el ultimo estado visible sin tapar el mapa
                });
        }, INTERVALO_POLLING_MS);

        return () => {
            clearInterval(timer);
            controller.abort();
        };
    }, [token, esPaciente, estudioId, claveActual, enTransito, autoActualizar]);

    if (!esPaciente) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                El mapa de seguimiento de muestras está disponible únicamente para pacientes.
            </div>
        );
    }

    const cargandoInicial =
        estadoCarga.clave !== claveActual ||
        (estadoCarga.recargaId !== recargaId && !mapaActual && !estadoCarga.error);
    const actualizando = estadoCarga.clave === claveActual && estadoCarga.recargaId !== recargaId;
    const error = estadoCarga.clave === claveActual ? estadoCarga.error : "";
    const errorCode = estadoCarga.clave === claveActual ? estadoCarga.errorCode : "";
    const historial = Array.isArray(mapaActual?.historial_posiciones)
        ? mapaActual.historial_posiciones
        : [];
    const etiquetaRetiroOrigen = `Retiro en ${mapaActual?.centro_extraccion?.nombre || ""}`;
    const subpuntosRuta = historial.filter(
        (p, idx) =>
            !(
                idx === 0 &&
                (p.etiqueta === etiquetaRetiroOrigen ||
                    (mapaActual?.retirada_en && p.registrada_en === mapaActual.retirada_en))
            )
    );
    const puntoRetiroOrigen = historial.find(
        (p, idx) =>
            idx === 0 &&
            (p.etiqueta === etiquetaRetiroOrigen ||
                (mapaActual?.retirada_en && p.registrada_en === mapaActual.retirada_en))
    );

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                        Escenario 32 · Trazabilidad logística
                    </p>
                    <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                        Seguimiento de muestra · Estudio #{estudioId}
                    </h1>
                    <p className="mt-1 text-sm text-slate-600">
                        Visualizá el recorrido desde el centro de extracción hasta el laboratorio central en La Plata.
                    </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    <Link
                        to="/paciente/estudios"
                        className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                    >
                        ← Volver a mis estudios
                    </Link>
                    <button
                        type="button"
                        onClick={() => setRecargaId((n) => n + 1)}
                        disabled={cargandoInicial || actualizando}
                        className="rounded-xl border border-[#0B4F8A] bg-white px-4 py-2 text-xs font-semibold text-[#0B4F8A] transition hover:bg-[#EAF2FA] disabled:opacity-50"
                    >
                        {actualizando ? "Actualizando..." : "Actualizar ubicación"}
                    </button>
                </div>
            </div>

            {cargandoInicial ? (
                <div
                    role="status"
                    aria-live="polite"
                    className="tarjeta-cristal flex items-center gap-2.5 p-8 text-sm text-slate-600"
                >
                    <span
                        aria-hidden="true"
                        className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-[#0B4F8A] border-t-transparent"
                    />
                    Cargando mapa de seguimiento...
                </div>
            ) : error && !mapaActual ? (
                <section className="tarjeta-cristal p-6 sm:p-8" role="alert">
                    <div className="flex flex-wrap items-start justify-between gap-4">
                        <div className="space-y-1.5">
                            <span
                                className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                                    errorCode === "MUESTRA_AUN_NO_EN_CAMINO"
                                        ? "border-amber-200 bg-amber-50 text-amber-800"
                                        : "border-red-200 bg-red-50 text-red-700"
                                }`}
                            >
                                {errorCode === "MUESTRA_AUN_NO_EN_CAMINO"
                                    ? "En espera de retiro"
                                    : "Seguimiento no disponible"}
                            </span>
                            <h2 className="text-base font-semibold text-slate-900">
                                {errorCode === "MUESTRA_AUN_NO_EN_CAMINO"
                                    ? "Tu muestra todavía no comenzó el viaje"
                                    : "No pudimos abrir el mapa"}
                            </h2>
                            <p className="text-sm text-slate-600">{error}</p>
                        </div>

                        <div className="flex flex-wrap gap-2">
                            {estadoCarga.retryable && (
                                <button
                                    type="button"
                                    onClick={() => setRecargaId((n) => n + 1)}
                                    className="rounded-xl bg-[#0B4F8A] px-4 py-2 text-xs font-semibold text-white transition hover:bg-[#093E6D]"
                                >
                                    Reintentar
                                </button>
                            )}
                            <Link
                                to="/paciente/estudios"
                                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                            >
                                Volver a mis estudios
                            </Link>
                        </div>
                    </div>
                </section>
            ) : mapaActual ? (
                <>
                    {/* Banner de estado */}
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200/90 bg-white px-5 py-3.5 shadow-2xs">
                        <div className="flex items-center gap-3">
                            <span
                                className={`h-3 w-3 shrink-0 rounded-full ${
                                    enTransito
                                        ? "animate-pulse bg-amber-500"
                                        : "bg-emerald-600"
                                }`}
                                aria-hidden="true"
                            />
                            <div>
                                <p className="text-sm font-semibold text-slate-900">
                                    Estado: {mapaActual.estado_estudio}
                                </p>
                                <p className="text-xs text-slate-500">
                                    Muestra #{mapaActual.muestra_id} · Origen:{" "}
                                    {mapaActual.centro_extraccion?.nombre}
                                </p>
                            </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-3">
                            {enTransito && (
                                <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-600">
                                    <input
                                        type="checkbox"
                                        checked={autoActualizar}
                                        onChange={(e) => setAutoActualizar(e.target.checked)}
                                        className="h-3.5 w-3.5 rounded border-slate-300 text-[#0B4F8A] focus:ring-[#0B4F8A]"
                                    />
                                    Auto-actualizar cada 15s
                                </label>
                            )}
                            <span
                                className={`rounded-full border px-3 py-1 text-xs font-semibold ${
                                    enTransito
                                        ? "border-cyan-200 bg-cyan-50 text-[#0B4F8A]"
                                        : "border-emerald-200 bg-emerald-50 text-emerald-700"
                                }`}
                            >
                                {enTransito ? "En camino al Lab Central" : "Entregada en Lab Central"}
                            </span>
                        </div>
                    </div>

                    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                        <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-8">
                            <div className="mb-3.5 flex flex-wrap items-center justify-between gap-3">
                                <div>
                                    <h2 className="text-sm font-semibold text-slate-900">
                                        Mapa del traslado terrestre
                                    </h2>
                                    <p className="text-xs text-slate-500">
                                        {mapaActual.posicion_actual?.registrada_en
                                            ? `Último registro: ${formatearFechaHora(
                                                  mapaActual.posicion_actual.registrada_en
                                              )}`
                                            : "Mostrando origen y destino del traslado"}
                                    </p>
                                </div>
                                <button
                                    type="button"
                                    onClick={() => setCentrarTrigger((n) => n + 1)}
                                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-50"
                                >
                                    Centrar recorrido
                                </button>
                            </div>

                            <MapaSeguimientoLeaflet
                                seguimiento={mapaActual}
                                centrarTrigger={centrarTrigger}
                            />
                        </section>

                        <div className="lg:col-span-4">
                            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                                <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-4">
                                    <div>
                                        <h2 className="text-sm font-semibold text-slate-900">
                                            Seguimiento del envío
                                        </h2>
                                        <p className="mt-0.5 text-[11px] text-slate-500">
                                            Recorrido completo de tu muestra desde la extracción hasta La Plata.
                                        </p>
                                    </div>
                                </div>

                                {mapaActual.transportista && (
                                    <div className="mt-4 flex items-center gap-3 rounded-xl border border-amber-200/80 bg-amber-50/50 px-3.5 py-2.5">
                                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-amber-200 bg-white text-amber-700">
                                            <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                                                <path d="M3 12h13l3 4v4H3v-8z" />
                                                <path d="M16 12V7H3v5" />
                                                <circle cx="7.5" cy="20" r="1.5" />
                                                <circle cx="17.5" cy="20" r="1.5" />
                                            </svg>
                                        </div>
                                        <div className="min-w-0 text-xs">
                                            <p className="font-semibold text-slate-900">
                                                Transportista: {mapaActual.transportista.nombre}
                                            </p>
                                            <p className="text-[11px] text-slate-600">
                                                {mapaActual.transportista.provincia}
                                                {mapaActual.transportista.telefono
                                                    ? ` · Tel: ${mapaActual.transportista.telefono}`
                                                    : ""}
                                            </p>
                                        </div>
                                    </div>
                                )}

                                <ol className="relative mt-5 space-y-5 text-xs" aria-label="Línea de tiempo del traslado de la muestra">
                                    {/* 1. Muestra en espera de recogida */}
                                    <li className="relative flex items-start gap-3">
                                        <span
                                            aria-hidden="true"
                                            className="absolute top-6 left-2.5 -bottom-5 w-0.5 bg-slate-200"
                                        />
                                        <span className="relative z-10 mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-slate-700 text-[10px] font-bold text-white">
                                            1
                                        </span>
                                        <div className="min-w-0 flex-1">
                                            <p className="font-semibold text-slate-900">
                                                Muestra en espera de recogida
                                            </p>
                                            <p className="text-slate-500">
                                                Extraída en {mapaActual.centro_extraccion?.nombre}
                                            </p>
                                            <p className="mt-0.5 font-mono text-[11px] text-slate-600">
                                                {mapaActual.tomada_en
                                                    ? formatearFechaHora(mapaActual.tomada_en)
                                                    : "Lista para retirar"}
                                            </p>
                                        </div>
                                    </li>

                                    {/* 2. Recogida del centro de extraccion */}
                                    <li className="relative flex items-start gap-3">
                                        <span
                                            aria-hidden="true"
                                            className="absolute top-6 left-2.5 -bottom-5 w-0.5 bg-[#0891B2]/50"
                                        />
                                        <span className="relative z-10 mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#0B4F8A] text-[10px] font-bold text-white">
                                            2
                                        </span>
                                        <div className="min-w-0 flex-1">
                                            <p className="font-semibold text-slate-900">
                                                Recogida en {mapaActual.centro_extraccion?.nombre}
                                            </p>
                                            {mapaActual.centro_extraccion?.direccion && (
                                                <p className="text-slate-500">
                                                    {mapaActual.centro_extraccion.direccion}
                                                </p>
                                            )}
                                            <p className="mt-0.5 font-mono text-[11px] text-slate-600">
                                                {formatearFechaHora(mapaActual.retirada_en)}
                                                {" · "}
                                                {Number(
                                                    puntoRetiroOrigen?.latitud ??
                                                        mapaActual.centro_extraccion?.latitud
                                                ).toFixed(4)}
                                                ,{" "}
                                                {Number(
                                                    puntoRetiroOrigen?.longitud ??
                                                        mapaActual.centro_extraccion?.longitud
                                                ).toFixed(4)}
                                            </p>
                                        </div>
                                    </li>

                                    {/* 3. Recorrido con subsecciones (paradas posteriores y GPS en ruta) */}
                                    <li className="relative flex items-start gap-3">
                                        <span
                                            aria-hidden="true"
                                            className={`absolute top-6 left-2.5 -bottom-5 w-0.5 ${
                                                enTransito ? "border-l-2 border-dashed border-amber-400 bg-transparent" : "bg-emerald-300"
                                            }`}
                                        />
                                        <span
                                            className={`relative z-10 mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold text-white ${
                                                enTransito ? "bg-amber-600" : "bg-[#0891B2]"
                                            }`}
                                        >
                                            3
                                        </span>
                                        <div className="min-w-0 flex-1">
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <p className="font-semibold text-slate-900">
                                                    {mapaActual.transportista?.nombre
                                                        ? `Traslado con ${mapaActual.transportista.nombre}`
                                                        : "Traslado en vehículo"}
                                                </p>
                                                {enTransito && (
                                                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
                                                        En curso
                                                    </span>
                                                )}
                                            </div>
                                            <p className="text-[11px] text-slate-500">
                                                Paradas del transportista y posiciones GPS en ruta ({subpuntosRuta.length})
                                            </p>

                                            {subpuntosRuta.length === 0 ? (
                                                <div className="mt-2 rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-3 py-2 text-[11px] text-slate-500">
                                                    {enTransito
                                                        ? "Camino hacia el laboratorio central sin paradas intermedias registradas aún."
                                                        : "Traslado directo hacia el laboratorio central."}
                                                </div>
                                            ) : (
                                                <ul className="mt-2.5 max-h-60 space-y-2 overflow-y-auto border-l-2 border-cyan-200 pl-3 pr-1">
                                                    {subpuntosRuta.map((p, idx) => {
                                                        const esUltimoActual =
                                                            enTransito && idx === subpuntosRuta.length - 1;
                                                        return (
                                                            <li
                                                                key={`${p.registrada_en}-${idx}`}
                                                                className={`rounded-lg border px-2.5 py-2 ${
                                                                    esUltimoActual
                                                                        ? "border-amber-200 bg-amber-50/60"
                                                                        : "border-slate-100 bg-slate-50/80"
                                                                }`}
                                                            >
                                                                <div className="flex items-start justify-between gap-2">
                                                                    <span className="font-medium text-slate-800">
                                                                        {p.etiqueta || `Punto #${idx + 1}`}
                                                                    </span>
                                                                    <span className="shrink-0 text-[10px] text-slate-500">
                                                                        {formatearFechaHora(p.registrada_en)}
                                                                    </span>
                                                                </div>
                                                                <div className="mt-0.5 flex items-center justify-between gap-2">
                                                                    <span className="font-mono text-[10px] text-slate-600">
                                                                        {Number(p.latitud).toFixed(4)},{" "}
                                                                        {Number(p.longitud).toFixed(4)}
                                                                    </span>
                                                                    {esUltimoActual && (
                                                                        <span className="rounded bg-amber-600 px-1.5 py-0.5 text-[9px] font-bold uppercase text-white">
                                                                            Actual
                                                                        </span>
                                                                    )}
                                                                </div>
                                                            </li>
                                                        );
                                                    })}
                                                </ul>
                                            )}
                                        </div>
                                    </li>

                                    {/* 4. Camino / llegada al Laboratorio Central */}
                                    <li className="relative flex items-start gap-3">
                                        <span
                                            className={`relative z-10 mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold text-white ${
                                                enTransito ? "bg-[#0B4F8A]" : "bg-emerald-600"
                                            }`}
                                        >
                                            4
                                        </span>
                                        <div className="min-w-0 flex-1">
                                            <p className="font-semibold text-slate-900">
                                                {enTransito
                                                    ? "Camino al Laboratorio Central"
                                                    : `Entregada en ${
                                                          mapaActual.laboratorio_central?.nombre ||
                                                          "Laboratorio Central"
                                                      }`}
                                            </p>
                                            <p className="text-slate-500">
                                                {mapaActual.laboratorio_central?.nombre ||
                                                    "Laboratorio Central"}{" "}
                                                · La Plata, Buenos Aires
                                            </p>
                                            <p className="mt-0.5 font-mono text-[11px] text-slate-600">
                                                {mapaActual.llegada_lab_central
                                                    ? formatearFechaHora(
                                                          mapaActual.llegada_lab_central
                                                      )
                                                    : "En tránsito hacia destino final"}
                                            </p>
                                        </div>
                                    </li>
                                </ol>
                            </section>
                        </div>
                    </div>
                </>
            ) : null}
        </div>
    );
}
