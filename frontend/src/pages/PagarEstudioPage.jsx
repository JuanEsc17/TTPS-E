import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { iniciarPagoRequest, obtenerResumenPagoRequest, pagarCuotaRequest } from "../api/pagos";
import { listarMisCuponesRequest } from "../api/cupones";
import { buscarObrasSocialesRequest, cargarDemandaRequest, seleccionarObraSocialRequest } from "../api/autorizaciones";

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
    OBRAS_SOCIALES_API_UNAVAILABLE: "El padrón de obras sociales no responde. Probá de nuevo en unos minutos.",
    OBRA_SOCIAL_NO_ENCONTRADA: "Esa obra social ya no figura en el padrón. Buscala de nuevo.",
    TEXTO_BUSQUEDA_INVALIDO: "Escribí al menos 2 caracteres.",
};

const ESTADO_CUOTA = {
    pendiente: { texto: "Pendiente", clase: "border-amber-200 bg-amber-50 text-amber-800" },
    pagada: { texto: "Pagada", clase: "border-emerald-200 bg-emerald-50 text-emerald-700" },
    vencida: { texto: "Vencida", clase: "border-red-200 bg-red-50 text-red-700" },
    rechazada: { texto: "Rechazada", clase: "border-red-200 bg-red-50 text-red-700" },
    anulada: { texto: "Anulada", clase: "border-slate-200 bg-slate-50 text-slate-500" },
};

// Escenario 04: qué ve el paciente según la etapa del trámite con su obra social
const TRAMITE_OBRA_SOCIAL = {
    "Pendiente de autorizacion": {
        tono: "amber",
        titulo: "Esperando la autorización de tu obra social",
        texto: "Ya enviamos la solicitud. Te vamos a avisar por la app y por correo cuando la obra social responda.",
    },
    Rechazado: {
        tono: "amber",
        titulo: "Tu obra social rechazó el estudio",
        texto: "Podés presentar una demanda y cargar la decisión judicial favorable (PDF) para pedir la reautorización.",
        conDemanda: true,
    },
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

// Escenario 05: límite de la API de obras sociales (el backend lo vuelve a validar)
const MAX_BYTES_DEMANDA = 5 * 1024 * 1024;

const MENSAJES_DEMANDA = {
    PDF_DEMANDA_INVALIDO: "El archivo no es un PDF válido o supera los 5 MB.",
    ESTADO_ESTUDIO_INVALIDO: "El estudio ya no está Rechazado (puede que ya hayas cargado la demanda). Actualizamos la pantalla.",
    DATOS_AUTORIZACION_INVALIDOS: "Este estudio no tiene una solicitud previa en la obra social para reautorizar.",
    OBRAS_SOCIALES_API_UNAVAILABLE: "La obra social no responde. No se guardó nada; podés reintentar.",
    ERROR_ALMACENAMIENTO: "No pudimos guardar el archivo. No se guardó nada; podés reintentar.",
    DB_ERROR: "Hubo un problema temporal. No se guardó nada; podés reintentar.",
};

// Validación rápida en el navegador; la real (magic bytes %PDF-) la hace el backend
function validarPdf(archivo) {
    if (!archivo) return "Elegí el PDF con la decisión judicial.";
    const pareceraPdf = archivo.type === "application/pdf" || /\.pdf$/i.test(archivo.name);
    if (!pareceraPdf) return "El archivo tiene que ser un PDF.";
    if (archivo.size === 0) return "El archivo está vacío.";
    if (archivo.size > MAX_BYTES_DEMANDA) return "El archivo supera el máximo de 5 MB.";
    return "";
}

function FormularioDemanda({ token, estudioId, onCargada, onDesactualizado }) {
    const [archivo, setArchivo] = useState(null);
    const [enviando, setEnviando] = useState(false);
    const [error, setError] = useState("");

    function handleElegirArchivo(e) {
        const elegido = e.target.files?.[0] || null;
        setArchivo(elegido);
        setError(elegido ? validarPdf(elegido) : "");
    }

    async function handleSubmit(e) {
        e.preventDefault();
        if (enviando) return;
        const problema = validarPdf(archivo);
        if (problema) {
            setError(problema);
            return;
        }
        setEnviando(true);
        setError("");
        try {
            await cargarDemandaRequest({ token, estudioId, archivo });
            onCargada();
        } catch (err) {
            setError(MENSAJES_DEMANDA[err.code] || err.message || "No se pudo cargar la demanda.");
            if (err.code === "ESTADO_ESTUDIO_INVALIDO") onDesactualizado();
        } finally {
            setEnviando(false);
        }
    }

    return (
        <form onSubmit={handleSubmit} noValidate className="mt-5 space-y-3 border-t border-amber-100 pt-4">
            <div>
                <label htmlFor="demanda-pdf" className="mb-1.5 block text-xs font-medium text-slate-700">
                    Decisión judicial favorable (PDF, máximo 5 MB)
                </label>
                <input
                    id="demanda-pdf"
                    type="file"
                    accept="application/pdf,.pdf"
                    onChange={handleElegirArchivo}
                    disabled={enviando}
                    aria-invalid={error ? "true" : undefined}
                    aria-describedby={error ? "demanda-pdf-error" : "demanda-pdf-ayuda"}
                    className="block w-full text-xs text-slate-700 file:mr-3 file:rounded-lg file:border-0 file:bg-[#0B4F8A] file:px-3 file:py-2 file:text-xs file:font-semibold file:text-white hover:file:bg-[#093E6D]"
                />
                {error ? (
                    <p id="demanda-pdf-error" role="alert" className="mt-1 text-[11px] font-medium text-red-600">
                        {error}
                    </p>
                ) : (
                    <p id="demanda-pdf-ayuda" className="mt-1 text-[11px] text-slate-500">
                        La presentamos ante tu obra social y el estudio vuelve a Pendiente de autorización.
                    </p>
                )}
            </div>
            <button type="submit" disabled={enviando || !archivo || Boolean(error)} className={BOTON_PRIMARIO}>
                {enviando ? "Subiendo fallo judicial en PDF…" : "Cargar demanda judicial (PDF)"}
            </button>
            <p role="status" className="sr-only">{enviando ? "Subiendo fallo judicial en PDF" : ""}</p>
        </form>
    );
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
    const [modalidad, setModalidad] = useState("particular");   // "particular" | "obra_social"
    const [textoOs, setTextoOs] = useState("");
    const [busquedaOs, setBusquedaOs] = useState({ texto: "", estado: "inicial", resultados: [], mensaje: "" });
    const [obraSocialElegida, setObraSocialElegida] = useState(null);
    const [enviandoOs, setEnviandoOs] = useState(false);
    const [errorOs, setErrorOs] = useState("");
    const [avisoDemanda, setAvisoDemanda] = useState(false);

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

    // Búsqueda en la API de obras sociales: espera 300 ms sin tipear y cancela la búsqueda anterior
    useEffect(() => {
        const texto = textoOs.trim();
        if (!token || !esPaciente || obraSocialElegida || texto.length < 2) return;
        const controller = new AbortController();
        const timer = setTimeout(() => {
            setBusquedaOs({ texto, estado: "buscando", resultados: [], mensaje: "" });
            buscarObrasSocialesRequest(token, texto, controller.signal)
                .then((lista) => {
                    if (controller.signal.aborted) return;
                    setBusquedaOs({ texto, estado: "ok", resultados: Array.isArray(lista) ? lista : [], mensaje: "" });
                })
                .catch((err) => {
                    if (err?.name === "AbortError" || controller.signal.aborted) return;
                    setBusquedaOs({
                        texto,
                        estado: "error",
                        resultados: [],
                        mensaje: MENSAJES_POR_CODIGO[err.code] || err.message || "No se pudo buscar.",
                    });
                });
        }, 300);
        return () => {
            clearTimeout(timer);
            controller.abort();
        };
    }, [token, esPaciente, textoOs, obraSocialElegida]);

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
    const pagoResumen = resumen?.pago_vigente || null;
    const esAutorizado = resumen?.estado_estudio === "Autorizado";
    const cubiertoTotalOs = Boolean(
        esAutorizado &&
            (pagoResumen
                ? pagoResumen.estado === "pagado" && pagoResumen.medio_pago === "obra_social"
                : Number(resumen?.monto_a_pagar_usd || 0) === 0)
    );
    const enTramiteOs = Boolean(resumen && (TRAMITE_OBRA_SOCIAL[resumen.estado_estudio] || cubiertoTotalOs));
    const errorCarga = carga.recargaId === recargaId ? carga.error : "";
    const errorCupon = errorEnvio?.code === "CUPON_INVALIDO_O_VENCIDO" ? errorEnvio.mensaje : "";
    const errorGeneral = errorEnvio && !errorCupon ? errorEnvio.mensaje : "";
    const rutaTurno = `/paciente/estudios/${estudioId}/turno`;
    const textoOsLimpio = textoOs.trim();
    // Solo se muestran resultados que correspondan a lo que está tipeado ahora
    const busquedaVigente = busquedaOs.texto === textoOsLimpio ? busquedaOs : null;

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

    async function handleSolicitarObraSocial(e) {
        e.preventDefault();
        if (enviandoOs) return;
        if (!obraSocialElegida) {
            setErrorOs("Buscá y elegí tu obra social.");
            return;
        }
        setEnviandoOs(true);
        setErrorOs("");
        try {
            await seleccionarObraSocialRequest({ token, estudioId, obraSocialRnos: obraSocialElegida.rnos });
            setModalidad("particular");
            setRecargaId((id) => id + 1);   // el resumen vuelve en "Pendiente de autorizacion"
        } catch (err) {
            setErrorOs(MENSAJES_POR_CODIGO[err.code] || err.message || "No se pudo solicitar la autorización.");
            if (err.code === "OBRA_SOCIAL_NO_ENCONTRADA") setObraSocialElegida(null);
            if (err.code === "PAGO_YA_REGISTRADO" || err.code === "ESTADO_ESTUDIO_INVALIDO") {
                setRecargaId((id) => id + 1);
            }
        } finally {
            setEnviandoOs(false);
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

        // Cupón 100% (o cobertura OS + cupón 100%): el pago queda confirmado sin pasar por MercadoPago
        if (plan?.estado === "pagado") {
            const conCobertura = Number(plan.cobertura_obra_social_usd || 0) > 0;
            return (
                <Tarjeta tono="emerald">
                    <h2 ref={tituloPlanRef} tabIndex={-1} className="text-base font-semibold text-slate-900 focus:outline-none">
                        Pago confirmado
                    </h2>
                    <p className="mt-1 text-sm text-slate-600">
                        {conCobertura
                            ? "La cobertura de tu obra social junto con tu cupón cubrieron el total del estudio. Ya podés sacar el turno de extracción."
                            : "Tu cupón cubrió el total del estudio. Ya podés sacar el turno de extracción."}
                    </p>
                    <Link to={rutaTurno} className={`${BOTON_PRIMARIO} mt-4`}>Sacar turno de extracción</Link>
                </Tarjeta>
            );
        }

        // Plan creado: se muestra lo que calculó el servidor antes de ir a MercadoPago
        if (plan) {
            const checkout = urlSegura(plan.init_point);
            const conCobertura = Number(plan.cobertura_obra_social_usd || 0) > 0;
            return (
                <Tarjeta>
                    <h2 ref={tituloPlanRef} tabIndex={-1} className="text-base font-semibold text-slate-900 focus:outline-none">
                        Revisá tu plan de pago
                    </h2>
                    <dl className={`mt-3 grid grid-cols-1 gap-2 text-sm ${conCobertura ? "sm:grid-cols-4" : "sm:grid-cols-3"}`}>
                        <div><dt className="text-xs text-slate-500">Presupuesto</dt><dd className="font-mono">{formatearUsd(plan.monto_presupuesto_usd)}</dd></div>
                        {conCobertura && (
                            <div><dt className="text-xs text-slate-500">Cobertura obra social</dt><dd className="font-mono text-emerald-700">- {formatearUsd(plan.cobertura_obra_social_usd)}</dd></div>
                        )}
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

        const tramite = TRAMITE_OBRA_SOCIAL[resumen.estado_estudio];
        if (tramite) {
            return (
                <Tarjeta tono={tramite.tono}>
                    {avisoDemanda && resumen.estado_estudio === "Pendiente de autorizacion" && (
                        <p role="status" className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-800">
                            Demanda judicial cargada correctamente. Tu estudio volvió al estado Pendiente de autorización.
                        </p>
                    )}
                    <h2 className="text-base font-semibold text-slate-900">{tramite.titulo}</h2>
                    <p className="mt-1 text-sm text-slate-600">{tramite.texto}</p>
                    {tramite.conTurno && (
                        <Link to={rutaTurno} className={`${BOTON_PRIMARIO} mt-4`}>Sacar turno de extracción</Link>
                    )}
                    {tramite.conDemanda && (
                        <FormularioDemanda
                            token={token}
                            estudioId={estudioId}
                            onCargada={() => {
                                setAvisoDemanda(true);
                                setRecargaId((id) => id + 1);
                            }}
                            onDesactualizado={() => {
                                setAvisoDemanda(true);
                                setRecargaId((id) => id + 1);
                            }}
                        />
                    )}
                </Tarjeta>
            );
        }

        if (cubiertoTotalOs) {
            return (
                <Tarjeta tono="emerald">
                    <h2 className="text-base font-semibold text-slate-900">Tu obra social autorizó el estudio</h2>
                    <p className="mt-1 text-sm text-slate-600">
                        No tenés que pagar nada más. Ya podés sacar el turno de extracción.
                    </p>
                    {Number(resumen.cobertura_obra_social_usd || 0) > 0 && (
                        <p className="mt-2 text-xs text-slate-500">
                            Presupuesto <span className="font-mono">{formatearUsd(presupuesto.monto_total_usd)}</span> · Cobertura{" "}
                            {resumen.obra_social?.nombre ? `${resumen.obra_social.nombre} ` : "obra social "}
                            <span className="font-mono">{formatearUsd(resumen.cobertura_obra_social_usd)}</span>
                            {Number(pagoVigente?.descuento_cupon_usd || 0) > 0 && (
                                <>
                                    {" "}· Cupón <span className="font-mono">{formatearUsd(pagoVigente.descuento_cupon_usd)}</span>
                                </>
                            )}
                        </p>
                    )}
                    <Link to={rutaTurno} className={`${BOTON_PRIMARIO} mt-4`}>Sacar turno de extracción</Link>
                </Tarjeta>
            );
        }

        if (pagoVigente && ESTADOS_CONFIRMADOS.includes(pagoVigente.estado)) {
            const esParcial = pagoVigente.estado === "parcial";
            const coberturaConfirmada = Number(pagoVigente.cobertura_obra_social_usd || 0);
            const puedeSacarTurnoAhora =
                resumen.habilitado_sacar_turno &&
                (resumen.estado_estudio === "Creado" || resumen.estado_estudio === "Autorizado");
            return (
                <Tarjeta tono="emerald">
                    <h2 className="text-base font-semibold text-slate-900">
                        {esParcial ? "Tu pago está en curso" : "Tu pago está completo"}
                    </h2>
                    <p className="mt-1 text-sm text-slate-600">
                        {coberturaConfirmada > 0 && (
                            <>
                                Cobertura obra social: <span className="font-mono">{formatearUsd(coberturaConfirmada)}</span> ·{" "}
                            </>
                        )}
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
                    {puedeSacarTurnoAhora && (
                        <Link to={rutaTurno} className={`${BOTON_PRIMARIO} mt-4`}>Sacar turno de extracción</Link>
                    )}
                </Tarjeta>
            );
        }

        const esCoseguro = esAutorizado;
        const coberturaOs = Number(resumen.cobertura_obra_social_usd || 0);
        const descuentoPrevio = Number(resumen.descuento_cupon_previo_usd || 0);
        const montoBasePago = esCoseguro
            ? Number(resumen.monto_a_pagar_usd ?? presupuesto.monto_total_usd)
            : Number(presupuesto.monto_total_usd);
        const pagoMpPendiente = pagoVigente?.estado === "pendiente" && pagoVigente?.medio_pago === "mercadopago";
        const opciones = opcionesCuotas(cuotasMaximas);
        return (
            <Tarjeta>
                {esCoseguro ? (
                    <div className="space-y-4">
                        <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-3 text-xs text-emerald-950">
                            <p className="font-semibold text-emerald-900">
                                Tu obra social{resumen.obra_social?.nombre ? ` (${resumen.obra_social.nombre})` : ""} autorizó el estudio
                            </p>
                            <p className="mt-0.5 text-emerald-800">
                                La cobertura ya fue descontada del presupuesto. Elegí cómo querés pagar el saldo restante para habilitar tu turno de extracción.
                            </p>
                        </div>
                        <dl className="grid grid-cols-1 gap-2 rounded-xl border border-slate-100 bg-slate-50/70 p-3.5 text-sm sm:grid-cols-3">
                            <div>
                                <dt className="text-xs text-slate-500">Presupuesto total</dt>
                                <dd className="font-mono text-slate-700">{formatearUsd(presupuesto.monto_total_usd)}</dd>
                            </div>
                            <div>
                                <dt className="text-xs text-slate-500">
                                    Cobertura obra social{descuentoPrevio > 0 ? " + cupón" : ""}
                                </dt>
                                <dd className="font-mono text-emerald-700">
                                    - {formatearUsd(coberturaOs + descuentoPrevio)}
                                </dd>
                            </div>
                            <div>
                                <dt className="text-xs text-slate-500">Saldo a pagar</dt>
                                <dd className="font-mono text-lg font-semibold text-slate-900">{formatearUsd(montoBasePago)}</dd>
                            </div>
                        </dl>
                    </div>
                ) : (
                    <>
                        <p className="text-sm text-slate-600">Monto del presupuesto</p>
                        <p className="font-mono text-2xl font-semibold text-slate-900">{formatearUsd(presupuesto.monto_total_usd)}</p>
                    </>
                )}

                {pagoMpPendiente && (
                    <p className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
                        Tenés un pago iniciado que no se completó. Si continuás, se reemplaza por el nuevo.
                    </p>
                )}

                {!esCoseguro && (
                <fieldset className="mt-5">
                    <legend className="mb-2 text-xs font-medium text-slate-700">¿Cómo vas a financiar el estudio?</legend>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {[
                            { valor: "particular", titulo: "Particular", detalle: "Pagás con MercadoPago, en 1 pago o en cuotas." },
                            { valor: "obra_social", titulo: "Con mi obra social", detalle: "Pedimos la autorización a tu obra social." },
                        ].map((op) => {
                            const elegida = modalidad === op.valor;
                            return (
                                <label
                                    key={op.valor}
                                    className={`flex cursor-pointer flex-col rounded-xl border px-3 py-2.5 text-sm transition focus-within:ring-2 focus-within:ring-[#0B4F8A]/30 ${
                                        elegida ? "border-[#0B4F8A] bg-[#EAF2FA]" : "border-slate-300/80 bg-white hover:bg-slate-50"
                                    }`}
                                >
                                    <span className="flex items-center gap-2">
                                        <input
                                            type="radio"
                                            name="modalidad-financiacion"
                                            value={op.valor}
                                            checked={elegida}
                                            onChange={() => { setModalidad(op.valor); setErrorOs(""); }}
                                            className="accent-[#0B4F8A]"
                                        />
                                        <span className="font-medium text-slate-900">{op.titulo}</span>
                                    </span>
                                    <span className="mt-0.5 pl-5 text-[11px] text-slate-500">{op.detalle}</span>
                                </label>
                            );
                        })}
                    </div>
                </fieldset>
                )}

                {!esCoseguro && modalidad === "obra_social" ? (
                    <form onSubmit={handleSolicitarObraSocial} noValidate className="mt-5 space-y-4">
                        {errorOs && (
                            <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700">
                                {errorOs}
                            </div>
                        )}
                        <div>
                            <label htmlFor="pago-obra-social" className="mb-1.5 block text-xs font-medium text-slate-700">
                                Obra social
                            </label>
                            {obraSocialElegida ? (
                                <div className="flex items-center justify-between gap-3 rounded-xl border border-[#0B4F8A]/30 bg-[#0B4F8A]/5 px-3.5 py-2.5 text-xs text-slate-800">
                                    <span>
                                        <strong>{obraSocialElegida.nombre}</strong>
                                        {obraSocialElegida.sigla && obraSocialElegida.sigla !== obraSocialElegida.nombre
                                            ? ` (${obraSocialElegida.sigla})`
                                            : ""}
                                        {` · cubre ${obraSocialElegida.porcentaje_cobertura}%`}
                                    </span>
                                    <button
                                        type="button"
                                        onClick={() => { setObraSocialElegida(null); setErrorOs(""); }}
                                        className="font-medium text-[#0B4F8A] hover:underline"
                                    >
                                        Cambiar
                                    </button>
                                </div>
                            ) : (
                                <>
                                    <input
                                        id="pago-obra-social"
                                        type="search"
                                        autoComplete="off"
                                        maxLength={100}
                                        value={textoOs}
                                        onChange={(e) => { setTextoOs(e.target.value); setErrorOs(""); }}
                                        placeholder="Escribí el nombre, la sigla o el código RNOS"
                                        className={`${INPUT_BASE} border-slate-300/80 focus:border-[#0B4F8A] focus:ring-[#0B4F8A]/15`}
                                    />
                                    {textoOsLimpio.length >= 2 && (
                                        busquedaVigente?.estado === "error" ? (
                                            <p role="alert" className="mt-1 text-[11px] font-medium text-red-600">
                                                {busquedaVigente.mensaje}
                                            </p>
                                        ) : !busquedaVigente || busquedaVigente.estado === "buscando" ? (
                                            <p role="status" className="mt-1 text-[11px] text-slate-500">Buscando…</p>
                                        ) : busquedaVigente.resultados.length === 0 ? (
                                            <p className="mt-1 text-[11px] text-slate-500">
                                                No encontramos obras sociales con “{textoOsLimpio}”.
                                            </p>
                                        ) : (
                                            <ul className="mt-1 max-h-56 overflow-auto rounded-xl border border-slate-200 bg-white">
                                                {busquedaVigente.resultados.map((os) => (
                                                    <li key={os.rnos}>
                                                        <button
                                                            type="button"
                                                            onClick={() => { setObraSocialElegida(os); setErrorOs(""); }}
                                                            className="w-full px-3 py-2 text-left text-xs text-slate-800 hover:bg-slate-50"
                                                        >
                                                            <strong>{os.nombre}</strong>
                                                            {os.sigla && os.sigla !== os.nombre ? ` (${os.sigla})` : ""}
                                                            <span className="text-slate-500">
                                                                {` · RNOS ${os.rnos} · cubre ${os.porcentaje_cobertura}%`}
                                                            </span>
                                                        </button>
                                                    </li>
                                                ))}
                                            </ul>
                                        )
                                    )}
                                </>
                            )}
                            <p className="mt-1 text-[11px] text-slate-500">
                                El estudio queda pendiente hasta que tu obra social responda. Te avisamos por la app y por correo.
                            </p>
                        </div>
                        {pagoVigente?.estado === "pendiente" && (
                            <p className="text-[11px] text-amber-800">
                                Se va a cancelar el pago particular que dejaste iniciado.
                            </p>
                        )}
                        <button type="submit" disabled={enviandoOs || !obraSocialElegida} className={BOTON_PRIMARIO}>
                            {enviandoOs ? "Enviando solicitud…" : "Solicitar autorización"}
                        </button>
                        <p role="status" className="sr-only">{enviandoOs ? "Enviando solicitud a la obra social" : ""}</p>
                    </form>
                ) : (
        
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
                                            {n === 1 ? "" : "aprox. "}{formatearUsd(montoBasePago / n)}
                                            {n === 1 ? "" : " c/u"}
                                        </span>
                                    </label>
                                );
                            })}
                        </div>
                    </fieldset>

                    {resumen.cupon_ya_aplicado ? (
                        <p className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600">
                            Ya se aplicó un cupón de descuento en la autorización de tu obra social.
                        </p>
                    ) : (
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
                                {esCoseguro
                                    ? "Se acumula con la cobertura de tu obra social antes de dividir en cuotas."
                                    : "El descuento se aplica antes de dividir en cuotas."}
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
                    )}

                    <button type="submit" disabled={enviando} className={BOTON_PRIMARIO}>
                        {enviando ? "Preparando pago…" : "Continuar"}
                    </button>
                    <p role="status" className="sr-only">{enviando ? "Preparando pago en MercadoPago" : ""}</p>
                </form>
                )}
            </Tarjeta>
        );
    }

    return (
        <div className="space-y-6">
            <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                    Mis estudios · {enTramiteOs ? "Obra social" : "Pago"}
                </p>
                <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                    {enTramiteOs ? "Estudio" : "Pagar Estudio"} #{estudioId}
                </h1>
                <p className="mt-1 text-sm text-slate-600">
                    {enTramiteOs
                        ? "Seguí el trámite con tu obra social."
                        : "Elegí si pagás en un solo pago o en cuotas con MercadoPago."}
                </p>
            </div>
            {renderContenido()}
            <Link to="/paciente/estudios" className="inline-block text-xs font-medium text-[#0B4F8A] hover:underline">
                ← Volver a mis estudios
            </Link>
        </div>
    );
}