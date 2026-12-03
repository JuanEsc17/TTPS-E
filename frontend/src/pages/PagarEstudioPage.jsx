import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { iniciarPagoRequest, obtenerResumenPagoRequest, pagarCuotaRequest } from "../api/pagos";
import { listarMisCuponesRequest } from "../api/cupones";

const OPCIONES_CUOTAS_SUGERIDAS = [1, 3, 6, 12];
const ESTADOS_CONFIRMADOS = ["pagado", "parcial"];
const ESTADOS_CUOTA_PAGABLES = ["pendiente", "vencida", "rechazada"];

// Mensajes más claros que los del backend para los errores que el paciente puede resolver reintentando
const MENSAJES_POR_CODIGO = {
    MERCADOPAGO_UNAVAILABLE: "MercadoPago no está disponible en este momento. Intentá de nuevo en unos minutos.",
    CUPONES_API_UNAVAILABLE: "No pudimos validar el cupón porque el servicio de cupones no responde. Intentá de nuevo en unos minutos.",
    DB_ERROR: "Hubo un problema temporal al registrar el pago. Intentá de nuevo.",
    ESTADO_ESTUDIO_INVALIDO: "Este estudio ya no admite pagos.",
    PAGO_YA_REGISTRADO: "Este estudio ya tiene un pago registrado.",
    CUOTA_NO_PAGABLE: "Esta cuota ya no está disponible para pagarse.",
};

const ESTADO_CUOTA = {
    pendiente: { texto: "Pendiente", clase: "border-amber-200 bg-amber-50 text-amber-800" },
    pagada: { texto: "Pagada", clase: "border-emerald-200 bg-emerald-50 text-emerald-700" },
    vencida: { texto: "Vencida", clase: "border-red-200 bg-red-50 text-red-700" },
    rechazada: { texto: "Rechazada", clase: "border-red-200 bg-red-50 text-red-700" },
    anulada: { texto: "Anulada", clase: "border-slate-200 bg-slate-50 text-slate-500" },
};

const BOTON_PRIMARIO =
    "inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#0B4F8A] to-[#0E7490] px-5 py-2.5 text-sm font-medium text-white shadow-sm transition hover:from-[#093E6D] hover:to-[#0B5E75] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-2 disabled:opacity-50";
const BOTON_SECUNDARIO =
    "inline-flex items-center justify-center rounded-xl border border-[#0B4F8A] bg-white px-5 py-2.5 text-sm font-medium text-[#0B4F8A] transition hover:bg-[#EAF2FA] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-2";
const INPUT_BASE =
    "w-full rounded-xl border bg-[#E6EFF7]/80 px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 transition focus:bg-white focus:outline-none focus:ring-2";

function formatearUsd(valor) {
    return `USD ${Number(valor).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function formatearFecha(iso) {
    const partes = String(iso || "").split("-");
    return partes.length === 3 ? `${partes[2]}/${partes[1]}/${partes[0]}` : iso;
}

function Tarjeta({ children, tono = "slate" }) {
    const borde = { slate: "border-slate-200", emerald: "border-emerald-200", amber: "border-amber-200" }[tono];
    return <section className={`rounded-2xl border ${borde} bg-white p-6 shadow-xs`}>{children}</section>;
}

function TablaCuotas({ cuotas, permitirPagar = false, pagandoCuotaId = null, onPagarCuota = null }) {
    return (
        <div className="mt-4 overflow-x-auto rounded-xl border border-slate-100">
            <table className="w-full text-left text-xs text-slate-700">
                <caption className="sr-only">Cronograma de cuotas</caption>
                <thead className="bg-slate-50 text-[11px] uppercase tracking-wider text-slate-500">
                    <tr>
                        <th scope="col" className="px-3 py-2">Cuota</th>
                        <th scope="col" className="px-3 py-2">Monto</th>
                        <th scope="col" className="px-3 py-2">Vence</th>
                        <th scope="col" className="px-3 py-2">Estado</th>
                        {permitirPagar && <th scope="col" className="px-3 py-2 text-right">Acción</th>}
                    </tr>
                </thead>
                <tbody>
                    {cuotas.map((c) => {
                        const estado = ESTADO_CUOTA[c.estado] || ESTADO_CUOTA.pendiente;
                        const pagable =
                            permitirPagar &&
                            c.numero_cuota >= 2 &&
                            ESTADOS_CUOTA_PAGABLES.includes(c.estado);
                        const procesandoEsta = pagandoCuotaId === c.cuota_id;
                        return (
                            <tr key={c.cuota_id} className="border-t border-slate-100">
                                <td className="px-3 py-2 font-medium">#{c.numero_cuota}</td>
                                <td className="px-3 py-2 font-mono">{formatearUsd(c.monto_usd)}</td>
                                <td className="px-3 py-2">{formatearFecha(c.fecha_vencimiento)}</td>
                                <td className="px-3 py-2">
                                    <span className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${estado.clase}`}>
                                        {estado.texto}
                                    </span>
                                </td>
                                {permitirPagar && (
                                    <td className="px-3 py-2 text-right">
                                        {pagable ? (
                                            <button
                                                type="button"
                                                disabled={pagandoCuotaId !== null}
                                                onClick={() => onPagarCuota?.(c.cuota_id)}
                                                className="inline-flex items-center justify-center rounded-lg bg-[#0B4F8A] px-3 py-1.5 text-[11px] font-semibold text-white transition hover:bg-[#093E6D] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-1 disabled:opacity-50"
                                            >
                                                {procesandoEsta
                                                    ? "Generando enlace…"
                                                    : c.estado === "rechazada"
                                                        ? "Reintentar pago"
                                                        : "Pagar cuota"}
                                            </button>
                                        ) : (
                                            <span className="text-[11px] text-slate-400">—</span>
                                        )}
                                    </td>
                                )}
                            </tr>
                        );
                    })}
                </tbody>
            </table>
        </div>
    );
}
// Solo se redirige al checkout de MercadoPago o a una ruta propia (el fake de dev_pagos.py)
function urlSegura(url) {
    if (typeof url !== "string") return null;
    if (url.startsWith("/") && !url.startsWith("//")) return url;
    try {
        const { protocol, hostname } = new URL(url);
        const esMercadoPago = /(^|\.)mercadopago\.com(\.[a-z]{2})?$/.test(hostname);
        return protocol === "https:" && esMercadoPago ? url : null;
    } catch {
        return null;
    }
}

// Las cuotas sugeridas que entran en el máximo, más el máximo mismo si no es una de ellas
function opcionesCuotas(maximo) {
    const opciones = OPCIONES_CUOTAS_SUGERIDAS.filter((n) => n <= maximo);
    if (maximo >= 1 && !opciones.includes(maximo)) opciones.push(maximo);
    return opciones;
}

export default function PagarEstudioPage({ sesion }) {
    const token = sesion?.access_token;
    const esPaciente = sesion?.usuario?.rol === "paciente";
    const { estudioId } = useParams();

    const [recargaId, setRecargaId] = useState(0);
    const [carga, setCarga] = useState({ recargaId: -1, resumen: null, error: "" });
    const [cantidadCuotas, setCantidadCuotas] = useState(1);
    const [codigoCupon, setCodigoCupon] = useState("");
    const [enviando, setEnviando] = useState(false);
    const [errorEnvio, setErrorEnvio] = useState(null);
    const [plan, setPlan] = useState(null);
    const [pagandoCuotaId, setPagandoCuotaId] = useState(null);
    const [errorCuota, setErrorCuota] = useState("");
    const tituloPlanRef = useRef(null);

    useEffect(() => {
        if (!token || !esPaciente) return;
        const controller = new AbortController();
        obtenerResumenPagoRequest({ token, estudioId, signal: controller.signal })
            .then((resumen) => {
                if (controller.signal.aborted) return;
                setCarga({ recargaId, resumen, error: "" });
            })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setCarga({
                    recargaId,
                    resumen: null,
                    error: MENSAJES_POR_CODIGO[err.code] || err.message || "No se pudo cargar el estudio.",
                });
            });
        return () => controller.abort();
    }, [token, esPaciente, estudioId, recargaId]);
    const [misCupones, setMisCupones] = useState([]);

    useEffect(() => {
        if (!token || !esPaciente) return;
        const controller = new AbortController();
        listarMisCuponesRequest({ token, signal: controller.signal })
            .then((lista) => { if (!controller.signal.aborted) setMisCupones(lista); })
            .catch(() => {});   // es solo un atajo: si falla, el input manual sigue funcionando
        return () => controller.abort();
    }, [token, esPaciente]);
    // Al pasar al resumen del plan, el foco va al título para que el lector de pantalla lo anuncie
    useEffect(() => {
        if (plan) tituloPlanRef.current?.focus();
    }, [plan]);

    if (!esPaciente) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                Solo el paciente titular puede pagar su estudio.
            </div>
        );
    }

    const cargando = Boolean(token) && carga.recargaId !== recargaId;
    const resumen = carga.recargaId === recargaId ? carga.resumen : null;
    const errorCarga = carga.recargaId === recargaId ? carga.error : "";
    const errorCupon = errorEnvio?.code === "CUPON_INVALIDO_O_VENCIDO" ? errorEnvio.mensaje : "";
    const errorGeneral = errorEnvio && !errorCupon ? errorEnvio.mensaje : "";
    const rutaTurno = `/paciente/estudios/${estudioId}/turno`;

    async function handleSubmit(e) {
        e.preventDefault();
        if (enviando) return;
        setEnviando(true);
        setErrorEnvio(null);
        try {
            const resultado = await iniciarPagoRequest({ token, estudioId, cantidadCuotas, codigoCupon });
            setPlan(resultado);
        } catch (err) {
            setErrorEnvio({
                code: err.code,
                mensaje: MENSAJES_POR_CODIGO[err.code] || err.message,
            });
            if (err.code === "PAGO_YA_REGISTRADO") setRecargaId((id) => id + 1);
        } finally {
            setEnviando(false);
        }
    }

    function volverAlFormulario() {
        setPlan(null);
        setRecargaId((id) => id + 1);
    }

    async function handlePagarCuota(cuotaId) {
        if (pagandoCuotaId !== null) return;
        setPagandoCuotaId(cuotaId);
        setErrorCuota("");
        try {
            const resultado = await pagarCuotaRequest({ token, cuotaId });
            const checkout = urlSegura(resultado.init_point);
            if (!checkout) {
                setErrorCuota("No se recibió un enlace de pago válido de MercadoPago. Intentá de nuevo.");
                return;
            }
            window.location.assign(checkout);
        } catch (err) {
            setErrorCuota(MENSAJES_POR_CODIGO[err.code] || err.message || "No se pudo iniciar el pago de la cuota.");
            if (err.code === "CUOTA_NO_PAGABLE") setRecargaId((id) => id + 1);
        } finally {
            setPagandoCuotaId(null);
        }
    }

    function renderContenido() {
        if (cargando) {
            return <p role="status" className="text-sm text-slate-600">Cargando información del pago…</p>;
        }
        if (errorCarga) {
            return (
                <Tarjeta>
                    <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700">
                        {errorCarga}
                    </div>
                    <button type="button" onClick={() => setRecargaId((id) => id + 1)} className={`${BOTON_SECUNDARIO} mt-4`}>
                        Reintentar
                    </button>
                </Tarjeta>
            );
        }
        if (!resumen) return null;

        // Cupón 100%: el pago queda confirmado sin pasar por MercadoPago
        if (plan?.estado === "pagado") {
            return (
                <Tarjeta tono="emerald">
                    <h2 ref={tituloPlanRef} tabIndex={-1} className="text-base font-semibold text-slate-900 focus:outline-none">
                        Pago confirmado
                    </h2>
                    <p className="mt-1 text-sm text-slate-600">
                        Tu cupón cubrió el total del estudio. Ya podés sacar el turno de extracción.
                    </p>
                    <Link to={rutaTurno} className={`${BOTON_PRIMARIO} mt-4`}>Sacar turno de extracción</Link>
                </Tarjeta>
            );
        }

        // Plan creado: se muestra lo que calculó el servidor antes de ir a MercadoPago
        if (plan) {
            const checkout = urlSegura(plan.init_point);
            return (
                <Tarjeta>
                    <h2 ref={tituloPlanRef} tabIndex={-1} className="text-base font-semibold text-slate-900 focus:outline-none">
                        Revisá tu plan de pago
                    </h2>
                    <dl className="mt-3 grid grid-cols-1 gap-2 text-sm sm:grid-cols-3">
                        <div><dt className="text-xs text-slate-500">Presupuesto</dt><dd className="font-mono">{formatearUsd(plan.monto_presupuesto_usd)}</dd></div>
                        <div><dt className="text-xs text-slate-500">Descuento por cupón</dt><dd className="font-mono">{formatearUsd(plan.descuento_cupon_usd)}</dd></div>
                        <div><dt className="text-xs text-slate-500">Total a pagar</dt><dd className="font-mono font-semibold text-slate-900">{formatearUsd(plan.monto_neto_usd)}</dd></div>
                    </dl>
                    <TablaCuotas cuotas={plan.cuotas} />
                    <p className="mt-3 text-xs text-slate-500">
                        Ahora pagás la cuota #1. Cuando MercadoPago la confirme, vas a poder sacar el turno de extracción.
                    </p>
                    <div className="mt-4 flex flex-wrap gap-2">
                        {checkout ? (
                            <a href={checkout} className={BOTON_PRIMARIO}>Ir a MercadoPago</a>
                        ) : (
                            <p role="alert" className="text-sm text-red-700">No se recibió un enlace de pago válido. Intentá de nuevo.</p>
                        )}
                        <button type="button" onClick={volverAlFormulario} className={BOTON_SECUNDARIO}>
                            Cambiar opciones
                        </button>
                    </div>
                </Tarjeta>
            );
        }

        const { presupuesto, pago_vigente: pagoVigente, cuotas_maximas: cuotasMaximas } = resumen;

        if (!presupuesto) {
            return (
                <Tarjeta tono="amber">
                    <p className="text-sm text-amber-900">
                        Todavía no se emitió el presupuesto de este estudio. Te vamos a avisar cuando esté disponible.
                    </p>
                </Tarjeta>
            );
        }

        if (pagoVigente && ESTADOS_CONFIRMADOS.includes(pagoVigente.estado)) {
            const esParcial = pagoVigente.estado === "parcial";
            return (
                <Tarjeta tono="emerald">
                    <h2 className="text-base font-semibold text-slate-900">
                        {esParcial ? "Tu pago está en curso" : "Tu pago está completo"}
                    </h2>
                    <p className="mt-1 text-sm text-slate-600">
                        Total del plan: <span className="font-mono">{formatearUsd(pagoVigente.monto_neto_usd)}</span> en {pagoVigente.cantidad_cuotas} {pagoVigente.cantidad_cuotas === 1 ? "pago" : "cuotas"}.
                    </p>
                    {errorCuota && (
                        <div role="alert" className="mt-3 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700">
                            {errorCuota}
                        </div>
                    )}
                    {pagandoCuotaId !== null && (
                        <p role="status" className="mt-3 text-xs font-medium text-[#0B4F8A]">
                            Generando enlace de pago en MercadoPago…
                        </p>
                    )}
                    <TablaCuotas
                        cuotas={pagoVigente.cuotas}
                        permitirPagar={esParcial}
                        pagandoCuotaId={pagandoCuotaId}
                        onPagarCuota={handlePagarCuota}
                    />
                    {resumen.habilitado_sacar_turno && resumen.estado_estudio === "Creado" && (
                        <Link to={rutaTurno} className={`${BOTON_PRIMARIO} mt-4`}>Sacar turno de extracción</Link>
                    )}
                </Tarjeta>
            );
        }

        const opciones = opcionesCuotas(cuotasMaximas);
        return (
            <Tarjeta>
                <p className="text-sm text-slate-600">Monto del presupuesto</p>
                <p className="font-mono text-2xl font-semibold text-slate-900">{formatearUsd(presupuesto.monto_total_usd)}</p>

                {pagoVigente?.estado === "pendiente" && (
                    <p className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
                        Tenés un pago iniciado que no se completó. Si continuás, se reemplaza por el nuevo.
                    </p>
                )}

                <form onSubmit={handleSubmit} noValidate className="mt-5 space-y-5">
                    {errorGeneral && (
                        <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700">
                            {errorGeneral}
                        </div>
                    )}

                    <fieldset>
                        <legend className="mb-2 text-xs font-medium text-slate-700">¿Cómo querés pagar?</legend>
                        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                            {opciones.map((n) => {
                                const seleccionada = cantidadCuotas === n;
                                return (
                                    <label
                                        key={n}
                                        className={`flex cursor-pointer flex-col rounded-xl border px-3 py-2.5 text-sm transition focus-within:ring-2 focus-within:ring-[#0B4F8A]/30 ${
                                            seleccionada ? "border-[#0B4F8A] bg-[#EAF2FA]" : "border-slate-300/80 bg-white hover:bg-slate-50"
                                        }`}
                                    >
                                        <span className="flex items-center gap-2">
                                            <input
                                                type="radio"
                                                name="cantidad-cuotas"
                                                value={n}
                                                checked={seleccionada}
                                                onChange={() => setCantidadCuotas(n)}
                                                className="accent-[#0B4F8A]"
                                            />
                                            <span className="font-medium text-slate-900">{n === 1 ? "1 pago" : `${n} cuotas`}</span>
                                        </span>
                                        <span className="mt-0.5 pl-5 font-mono text-[11px] text-slate-500">
                                            {n === 1 ? "" : "aprox. "}{formatearUsd(Number(presupuesto.monto_total_usd) / n)}
                                            {n === 1 ? "" : " c/u"}
                                        </span>
                                    </label>
                                );
                            })}
                        </div>
                    </fieldset>

                    <div>
                        <label htmlFor="pago-cupon" className="mb-1.5 block text-xs font-medium text-slate-700">
                            Cupón de descuento (opcional)
                        </label>
                        <input
                            id="pago-cupon"
                            type="text"
                            autoComplete="off"
                            maxLength={80}
                            value={codigoCupon}
                            onChange={(e) => {
                                setCodigoCupon(e.target.value);
                                if (errorCupon) setErrorEnvio(null);
                            }}
                            placeholder="Ej: 53399388"
                            aria-invalid={errorCupon ? "true" : undefined}
                            aria-describedby={errorCupon ? "pago-cupon-error" : "pago-cupon-ayuda"}
                            className={`${INPUT_BASE} ${errorCupon ? "border-red-300 focus:border-red-500 focus:ring-red-500/15" : "border-slate-300/80 focus:border-[#0B4F8A] focus:ring-[#0B4F8A]/15"}`}
                        />
                        {errorCupon ? (
                            <p id="pago-cupon-error" className="mt-1 text-[11px] font-medium text-red-600">{errorCupon}</p>
                        ) : (
                            <p id="pago-cupon-ayuda" className="mt-1 text-[11px] text-slate-500">
                                El descuento se aplica antes de dividir en cuotas.
                            </p>

                        )}
                                                {misCupones.length > 0 && (
                            <div className="mt-2 flex flex-wrap gap-2">
                                {misCupones.map((c) => (
                                    <button
                                        key={c.id}
                                        type="button"
                                        onClick={() => { setCodigoCupon(c.codigo); setErrorEnvio(null); }}
                                        aria-pressed={codigoCupon === c.codigo}
                                        className={`rounded-full border px-3 py-1 text-[11px] font-medium transition ${codigoCupon === c.codigo
                                            ? "border-[#0B4F8A] bg-[#0B4F8A] text-white"
                                            : "border-[#0B4F8A]/30 text-[#0B4F8A] hover:bg-[#0B4F8A]/5"}`}
                                    >
                                        Usar mi cupón del {c.descuento_porcentaje}%
                                    </button>
                                ))}
                            </div>
                        )}
                    </div>

                    <button type="submit" disabled={enviando} className={BOTON_PRIMARIO}>
                        {enviando ? "Preparando pago…" : "Continuar"}
                    </button>
                    <p role="status" className="sr-only">{enviando ? "Preparando pago en MercadoPago" : ""}</p>
                </form>
            </Tarjeta>
        );
    }

    return (
        <div className="space-y-6">
            <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                    Mis estudios · Pago
                </p>
                <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                    Pagar Estudio #{estudioId}
                </h1>
                <p className="mt-1 text-sm text-slate-600">
                    Elegí si pagás en un solo pago o en cuotas con MercadoPago.
                </p>
            </div>
            {renderContenido()}
            <Link to="/paciente/estudios" className="inline-block text-xs font-medium text-[#0B4F8A] hover:underline">
                ← Volver a mis estudios
            </Link>
        </div>
    );
}