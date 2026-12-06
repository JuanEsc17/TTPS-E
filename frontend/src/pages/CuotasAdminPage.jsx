import { useEffect, useState } from "react";
import { listarCuotasAdminRequest } from "../api/pagos";

const LIMITE = 20;

const FILTROS_INICIALES = { dni: "", estudio_id: "", estado: "", fecha_desde: "", fecha_hasta: "" };

const ESTADOS = [
    { valor: "", texto: "Todos" },
    { valor: "pendiente", texto: "Pendiente" },
    { valor: "vencida", texto: "Vencida" },
    { valor: "pagada", texto: "Pagada" },
    { valor: "rechazada", texto: "Rechazada" },
    { valor: "anulada", texto: "Anulada" },
];

const ESTILO_ESTADO = {
    pendiente: "border-amber-200 bg-amber-50 text-amber-800",
    vencida: "border-red-200 bg-red-50 text-red-700",
    pagada: "border-emerald-200 bg-emerald-50 text-emerald-700",
    rechazada: "border-red-200 bg-red-50 text-red-700",
    anulada: "border-slate-200 bg-slate-50 text-slate-500",
};

const MENSAJES_ERROR = {
    BASE_DATOS_NO_DISPONIBLE: "No pudimos consultar las cuotas en este momento. Podés reintentar.",
    FORBIDDEN_ROLE: "Solo el Personal Administrativo puede consultar las cuotas de los pacientes.",
};

const INPUT =
    "w-full rounded-xl border border-slate-200 bg-slate-50/50 px-3 py-2 text-xs text-slate-900 focus:border-[#0B4F8A] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#0B4F8A]/15";

function soloDigitos(valor) {
    return String(valor || "").replace(/\D/g, "");
}

function formatearUsd(valor) {
    return `USD ${Number(valor).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

// "2026-12-17" → "17/12/2026" sin pasar por Date (evita que la zona horaria lo corra un día)
function formatearFecha(iso) {
    const partes = String(iso || "").split("-");
    return partes.length === 3 ? `${partes[2]}/${partes[1]}/${partes[0]}` : "-";
}

function formatearFechaHora(iso) {
    if (!iso) return "-";
    const fecha = new Date(iso);
    return Number.isNaN(fecha.getTime())
        ? "-"
        : fecha.toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit", year: "numeric" });
}

function TarjetaResumen({ titulo, monto, detalle, clase }) {
    return (
        <div className={`rounded-2xl border bg-white p-4 shadow-xs ${clase}`}>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{titulo}</p>
            <p className="mt-1 font-mono text-xl font-semibold text-slate-900">{formatearUsd(monto)}</p>
            {detalle && <p className="mt-0.5 text-[11px] text-slate-500">{detalle}</p>}
        </div>
    );
}

export default function CuotasAdminPage({ sesion }) {
    const token = sesion?.access_token;
    const esAdmin = sesion?.usuario?.rol === "administrativo";

    const [form, setForm] = useState(FILTROS_INICIALES);
    const [filtros, setFiltros] = useState(FILTROS_INICIALES);
    const [pagina, setPagina] = useState(1);
    const [recargaId, setRecargaId] = useState(0);
    const [carga, setCarga] = useState({ clave: null, datos: null, error: null });
    const [errorForm, setErrorForm] = useState("");

    // Cada combinación de filtros + página + recarga es una "consulta"; si la carga no es de esta, está cargando
    const clave = JSON.stringify({ filtros, pagina, recargaId });

    useEffect(() => {
        if (!token || !esAdmin) return;
        const controller = new AbortController();
        listarCuotasAdminRequest({ token, filtros, pagina, limite: LIMITE, signal: controller.signal })
            .then((datos) => setCarga({ clave, datos, error: null }))
            .catch((err) => {
                if (err?.name === "AbortError") return;
                setCarga({
                    clave,
                    datos: null,
                    error: {
                        mensaje: MENSAJES_ERROR[err.code] || err.message || "No se pudieron cargar las cuotas.",
                        reintentable: err.retryable,
                    },
                });
            });
        return () => controller.abort();
    }, [token, esAdmin, filtros, pagina, clave]);

    if (!esAdmin) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                Solo el Personal Administrativo puede consultar las cuotas de los pacientes.
            </div>
        );
    }

    const cargando = carga.clave !== clave;
    const datos = carga.datos;                       // se mantiene la última respuesta mientras carga la nueva
    const error = carga.clave === clave ? carga.error : null;
    const total = datos?.paginacion.total ?? 0;
    const totalPaginas = Math.max(1, Math.ceil(total / LIMITE));

    function cambiarCampo(campo, valor) {
        setForm({ ...form, [campo]: valor });
        setErrorForm("");
    }

    function handleFiltrar(e) {
        e.preventDefault();
        if (form.fecha_desde && form.fecha_hasta && form.fecha_desde > form.fecha_hasta) {
            setErrorForm("La fecha 'desde' no puede ser posterior a la fecha 'hasta'.");
            return;
        }
        if (form.estudio_id && Number(form.estudio_id) < 1) {
            setErrorForm("El número de estudio debe ser mayor a 0.");
            return;
        }
        if (form.dni && form.dni.length < 7) {
            setErrorForm("El DNI debe tener entre 7 y 10 dígitos.");
            return;
        }
        setFiltros({ ...form });
        setPagina(1);
    }

    function handleLimpiar() {
        setForm(FILTROS_INICIALES);
        setFiltros(FILTROS_INICIALES);
        setPagina(1);
        setErrorForm("");
    }

    return (
        <div className="space-y-6">
            <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                    Personal administrativo · Caja
                </p>
                <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                    Cuotas de pacientes
                </h1>
                <p className="mt-1 text-sm text-slate-600">
                    Seguimiento de las cuotas pagadas, pendientes y vencidas de los planes con MercadoPago.
                </p>
            </div>

            <form
                onSubmit={handleFiltrar}
                noValidate
                aria-label="Filtrar cuotas de pacientes"
                className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
            >
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
                    <div>
                        <label htmlFor="cuotas-dni" className="mb-1 block text-xs font-medium text-slate-700">
                            DNI del paciente
                        </label>
                        <input
                            id="cuotas-dni"
                            type="text"
                            inputMode="numeric"
                            maxLength={10}
                            value={form.dni}
                            onChange={(e) => cambiarCampo("dni", soloDigitos(e.target.value))}
                            placeholder="DNI completo"
                            className={INPUT}
                        />
                    </div>
                                        <div>
                        <label htmlFor="cuotas-estudio" className="mb-1 block text-xs font-medium text-slate-700">
                            Estudio #
                        </label>
                        <input
                            id="cuotas-estudio"
                            type="text"
                            inputMode="numeric"
                            maxLength={9}
                            value={form.estudio_id}
                            onChange={(e) => cambiarCampo("estudio_id", soloDigitos(e.target.value))}
                            placeholder="Nº de estudio"
                            className={INPUT}
                        />
                    </div>
                    <div>
                        <label htmlFor="cuotas-estado" className="mb-1 block text-xs font-medium text-slate-700">
                            Estado
                        </label>
                        <select
                            id="cuotas-estado"
                            value={form.estado}
                            onChange={(e) => cambiarCampo("estado", e.target.value)}
                            className={INPUT}
                        >
                            {ESTADOS.map((op) => (
                                <option key={op.valor} value={op.valor}>{op.texto}</option>
                            ))}
                        </select>
                    </div>
                    <div>
                        <label htmlFor="cuotas-desde" className="mb-1 block text-xs font-medium text-slate-700">
                            Vence desde
                        </label>
                        <input
                            id="cuotas-desde"
                            type="date"
                            value={form.fecha_desde}
                            onChange={(e) => cambiarCampo("fecha_desde", e.target.value)}
                            className={INPUT}
                        />
                    </div>
                    <div>
                        <label htmlFor="cuotas-hasta" className="mb-1 block text-xs font-medium text-slate-700">
                            Vence hasta
                        </label>
                        <input
                            id="cuotas-hasta"
                            type="date"
                            value={form.fecha_hasta}
                            onChange={(e) => cambiarCampo("fecha_hasta", e.target.value)}
                            className={INPUT}
                        />
                    </div>
                    <div className="flex items-end gap-2">
                        <button
                            type="submit"
                            className="flex-1 rounded-xl bg-[#0B4F8A] px-3 py-2 text-xs font-semibold text-white transition hover:bg-[#093E6D]"
                        >
                            Filtrar
                        </button>
                        <button
                            type="button"
                            onClick={handleLimpiar}
                            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
                        >
                            Limpiar
                        </button>
                    </div>
                </div>
                {errorForm && (
                    <p role="alert" className="mt-2 text-[11px] font-medium text-red-600">{errorForm}</p>
                )}
            </form>

            {error && (
                <div
                    role="alert"
                    className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700"
                >
                    <span>{error.mensaje}</span>
                    {error.reintentable && (
                        <button
                            type="button"
                            onClick={() => setRecargaId((n) => n + 1)}
                            className="rounded-lg border border-red-300 bg-white px-3 py-1.5 font-semibold text-red-700 hover:bg-red-100"
                        >
                            Reintentar
                        </button>
                    )}
                </div>
            )}

            {datos && (
                <section aria-label="Resumen de cuotas según los filtros aplicados" className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <TarjetaResumen titulo="Cobrado" monto={datos.resumen.total_pagado_usd} clase="border-emerald-200" />
                    <TarjetaResumen titulo="Pendiente" monto={datos.resumen.total_pendiente_usd} clase="border-amber-200" />
                    <TarjetaResumen
                        titulo="Vencido"
                        monto={datos.resumen.total_vencido_usd}
                        detalle={`${datos.resumen.cantidad_cuotas_vencidas} cuota(s) vencida(s)`}
                        clase="border-red-200"
                    />
                </section>
            )}

            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex items-center justify-between">
                    <h2 className="text-sm font-semibold text-slate-900">Cuotas</h2>
                    <p role="status" aria-live="polite" className="text-[11px] text-slate-500">
                        {cargando ? "Cargando cuotas de pacientes..." : `${total} cuota(s) encontrada(s)`}
                    </p>
                </div>

                {!datos && cargando ? null : datos?.items.length === 0 ? (
                    <p className="mt-4 rounded-xl border border-dashed border-slate-200 p-5 text-center text-xs text-slate-500">
                        No hay cuotas para los filtros elegidos.
                    </p>
                ) : datos ? (
                    <div className={`mt-4 overflow-x-auto rounded-xl border border-slate-100 transition ${cargando ? "opacity-60" : ""}`}>
                        <table className="w-full text-left text-xs text-slate-700">
                            <caption className="sr-only">Cuotas de pacientes, ordenadas por vencimiento</caption>
                            <thead className="bg-slate-50 text-[11px] uppercase tracking-wider text-slate-500">
                                <tr>
                                    <th scope="col" className="px-3 py-2">Paciente</th>
                                    <th scope="col" className="px-3 py-2">Estudio</th>
                                    <th scope="col" className="px-3 py-2">Cuota</th>
                                    <th scope="col" className="px-3 py-2">Monto</th>
                                    <th scope="col" className="px-3 py-2">Vence</th>
                                    <th scope="col" className="px-3 py-2">Estado</th>
                                    <th scope="col" className="px-3 py-2">Pagada</th>
                                    <th scope="col" className="px-3 py-2">MercadoPago</th>
                                </tr>
                            </thead>
                            <tbody>
                                {datos.items.map((c) => (
                                    <tr key={c.cuota_id} className="border-t border-slate-100">
                                        <td className="px-3 py-2">
                                            <span className="font-medium text-slate-900">
                                                {c.paciente.nombre} {c.paciente.apellido}
                                            </span>
                                            <span className="block font-mono text-[11px] text-slate-500">DNI {c.paciente.dni}</span>
                                        </td>
                                        <td className="px-3 py-2 font-mono">#{c.estudio_id}</td>
                                        <td className="px-3 py-2">
                                            {c.numero_cuota} de {c.cantidad_cuotas}
                                            {c.pago_anulado && (
                                                <span className="ml-1 rounded-full border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] text-slate-500">
                                                    plan anulado
                                                </span>
                                            )}
                                        </td>
                                        <td className="px-3 py-2 font-mono">{formatearUsd(c.monto_usd)}</td>
                                        <td className="px-3 py-2">{formatearFecha(c.fecha_vencimiento)}</td>
                                        <td className="px-3 py-2">
                                            <span className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${ESTILO_ESTADO[c.estado] || ESTILO_ESTADO.anulada}`}>
                                                {c.estado}
                                            </span>
                                        </td>
                                        <td className="px-3 py-2">{formatearFechaHora(c.pagada_en)}</td>
                                        <td className="px-3 py-2 font-mono text-[11px] text-slate-500">
                                            {c.mp_payment_id
                                                ? `Pago ${c.mp_payment_id}`
                                                : c.mp_preference_id
                                                    ? `Pref. ${c.mp_preference_id}`
                                                    : "—"}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                ) : null}

                {datos && total > LIMITE && (
                    <nav aria-label="Paginación de cuotas" className="mt-4 flex items-center justify-between text-xs">
                        <button
                            type="button"
                            onClick={() => setPagina((p) => p - 1)}
                            disabled={pagina <= 1 || cargando}
                            className="rounded-lg border border-slate-200 px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                        >
                            ← Anterior
                        </button>
                        <span className="text-slate-600">Página {pagina} de {totalPaginas}</span>
                        <button
                            type="button"
                            onClick={() => setPagina((p) => p + 1)}
                            disabled={pagina >= totalPaginas || cargando}
                            className="rounded-lg border border-slate-200 px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                        >
                            Siguiente →
                        </button>
                    </nav>
                )}
            </section>
        </div>
    );
}