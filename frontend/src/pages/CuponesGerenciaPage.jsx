import { useState } from "react";

import { crearCuponesRequest } from "../api/cupones";

const CANTIDAD_MAXIMA = 20;

// Qué campo se marca en rojo según el código de error del backend
const CAMPO_POR_CODIGO = {
    DESCUENTO_INVALIDO: "cup-descuento",
    CANTIDAD_INVALIDA: "cup-cantidad",
};

// Mensajes más claros que los del backend para los errores de la API externa
const MENSAJES_POR_CODIGO = {
    GRUPO_CON_OTRO_GERENTE: "La API de cupones ya tiene registrado otro gerente médico para este grupo.",
    PERFIL_GERENTE_INCOMPLETO: "Tu usuario no tiene perfil médico asociado. Contactá al administrador.",
    CUPONES_API_NO_DISPONIBLE: "El servicio de cupones no está disponible en este momento.",
    CUPONES_API_CONFIGURACION: "El servicio de cupones no está bien configurado. Contactá al administrador.",
    CUPONES_API_RECHAZO: "El servicio de cupones rechazó la solicitud.",
    CUPONES_API_RESPUESTA_INVALIDA: "El servicio de cupones devolvió una respuesta inesperada.",
    CODIGO_CUPON_DUPLICADO: "No se pudo registrar el cupón: el código ya existía.",
};

function formatearFecha(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleDateString("es-AR", {
        day: "2-digit", month: "2-digit", year: "numeric",
    });
}

export default function CuponesGerenciaPage({ sesion }) {
    const esGerente = sesion?.usuario?.rol === "gerente_medico";

    // Campos del formulario (los inputs siempre manejan strings)
    const [descuento, setDescuento] = useState("");
    const [cantidad, setCantidad] = useState("1");

    // Estado del envío
    const [enviando, setEnviando] = useState(false);
    const [error, setError] = useState("");
    const [codigoError, setCodigoError] = useState("");
    const [erroresCampos, setErroresCampos] = useState({});
    const [cuponesCreados, setCuponesCreados] = useState(null);
    const [codigoCopiado, setCodigoCopiado] = useState("");

    const campoConError = CAMPO_POR_CODIGO[codigoError] || null;

    if (!esGerente) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                Solo el gerente médico puede crear cupones.
            </div>
        );
    }

    // Mismas reglas que cupon_service._validar_descuento / _validar_cantidad
    function validarFormulario() {
        const errs = {};
        const d = descuento.trim().replace(",", ".");
        if (!/^\d+(\.\d{1,2})?$/.test(d) || Number(d) <= 0 || Number(d) > 100) {
            errs.descuento = "Ingresá un porcentaje mayor a 0 y hasta 100 (máximo 2 decimales).";
        }
        const c = cantidad.trim();
        if (!/^\d+$/.test(c) || Number(c) < 1 || Number(c) > CANTIDAD_MAXIMA) {
            errs.cantidad = `La cantidad debe ser un número entero entre 1 y ${CANTIDAD_MAXIMA}.`;
        }
        return errs;
    }

    async function handleSubmit(e) {
        e.preventDefault();
        setError("");
        setCodigoError("");

        const errs = validarFormulario();
        setErroresCampos(errs);
        if (Object.keys(errs).length > 0) {
            setError("Revisá los campos marcados antes de continuar.");
            return; // no se llama a la API
        }

        setEnviando(true);
        try {
            const cupones = await crearCuponesRequest({
                token: sesion.access_token,
                descuentoPorcentaje: Number(descuento.trim().replace(",", ".")),
                cantidad: Number(cantidad.trim()),
            });
            setCuponesCreados(cupones);
        } catch (err) {
            const code = err.code || "";
            setCodigoError(code);
            const mensaje = MENSAJES_POR_CODIGO[code] || err.message;
            setError(err.retryable ? `${mensaje} Podés volver a intentarlo.` : mensaje);

            const campo = CAMPO_POR_CODIGO[code];
            if (campo) document.getElementById(campo)?.focus();
        } finally {
            setEnviando(false);
        }
    }

    function reiniciarFormulario() {
        setDescuento(""); setCantidad("1");
        setError(""); setCodigoError(""); setErroresCampos({});
        setCuponesCreados(null); setCodigoCopiado("");
    }

    async function copiarCodigo(codigo) {
        try {
            await navigator.clipboard.writeText(codigo);
            setCodigoCopiado(codigo);
        } catch {
            setCodigoCopiado("");
        }
    }

    const inputBase =
        "w-full rounded-xl border bg-[#E6EFF7]/80 px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 transition focus:bg-white focus:outline-none focus:ring-2";
    const inputNormal = `${inputBase} border-slate-300/80 focus:border-[#0B4F8A] focus:ring-[#0B4F8A]/15`;
    const inputError = `${inputBase} border-red-300 focus:border-red-500 focus:ring-red-500/15`;

    function estiloCampo(id, clave) {
        if (erroresCampos[clave]) {
            return { className: inputError, "aria-invalid": "true", "aria-describedby": `${id}-error` };
        }
        if (campoConError === id) {
            return { className: inputError, "aria-invalid": "true", "aria-describedby": "cup-error" };
        }
        return { className: inputNormal };
    }

    function errorCampo(id, clave) {
        if (!erroresCampos[clave]) return null;
        return (
            <p id={`${id}-error`} className="mt-1 text-[11px] font-medium text-red-600">
                {erroresCampos[clave]}
            </p>
        );
    }

    return (
        <div className="space-y-6">
            <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                    Gerencia médica · Cupones
                </p>
                <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                    Nuevo cupón de descuento
                </h1>
                <p className="mt-1 text-sm text-slate-600">
                    Generá cupones con un porcentaje de descuento para el pago del presupuesto de un estudio.
                </p>
            </div>

            {cuponesCreados ? (
                <section className="rounded-2xl border border-emerald-200 bg-white p-6 shadow-xs">
                    <div className="flex items-start gap-3">
                        <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-sm font-semibold text-emerald-700">✓</span>
                        <div className="min-w-0 flex-1">
                            <h2 className="text-base font-semibold text-slate-900">
                                {cuponesCreados.length === 1
                                    ? "Cupón creado exitosamente"
                                    : `${cuponesCreados.length} cupones creados exitosamente`}
                            </h2>
                            <div className="mt-4 overflow-x-auto rounded-xl border border-slate-100">
                                <table className="w-full text-left text-xs text-slate-700">
                                    <thead className="bg-slate-50 text-[11px] uppercase tracking-wider text-slate-500">
                                        <tr>
                                            <th className="px-4 py-2.5">Código</th>
                                            <th className="px-4 py-2.5">Descuento</th>
                                            <th className="px-4 py-2.5">Vigente hasta</th>
                                            <th className="px-4 py-2.5"><span className="sr-only">Acciones</span></th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {cuponesCreados.map((c) => (
                                            <tr key={c.id} className="border-t border-slate-100">
                                                <td className="px-4 py-2.5 font-mono text-sm font-semibold text-slate-900">{c.codigo}</td>
                                                <td className="px-4 py-2.5">{c.descuento_porcentaje}%</td>
                                                <td className="px-4 py-2.5">{formatearFecha(c.vigente_hasta)}</td>
                                                <td className="px-4 py-2.5 text-right">
                                                    <button
                                                        type="button"
                                                        onClick={() => copiarCodigo(c.codigo)}
                                                        className="rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-[#0B4F8A] hover:bg-slate-50"
                                                    >
                                                        {codigoCopiado === c.codigo ? "Copiado ✓" : "Copiar"}
                                                    </button>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                            <p className="mt-3 text-[11px] text-slate-500">
                                Guardá los códigos: el médico tratante se los entrega al paciente para pagar el presupuesto.
                            </p>
                            <button
                                type="button"
                                onClick={reiniciarFormulario}
                                className="mt-5 inline-flex items-center justify-center rounded-xl bg-[#0B4F8A] px-5 py-2.5 text-sm font-medium text-white transition hover:bg-[#093E6D]"
                            >
                                Crear más cupones
                            </button>
                        </div>
                    </div>
                </section>
            ) : (
                <section
                    aria-label="Formulario de nuevo cupón de descuento"
                    className="max-w-2xl overflow-hidden rounded-2xl border border-white/80 bg-gradient-to-br from-white/85 via-white/75 to-[#EAF3FA]/80 shadow-lg shadow-[#0B4F8A]/10 backdrop-blur-md"
                >
                    <div className="h-1.5 w-full bg-gradient-to-r from-[#062846] via-[#0B4F8A] to-[#0891B2]" />
                    <div className="p-6">
                        {error && (
                            <div role="alert" id="cup-error" className="mb-4 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700">
                                {error}
                            </div>
                        )}

                        <form onSubmit={handleSubmit} noValidate className="space-y-4">
                            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                                <div>
                                    <label htmlFor="cup-descuento" className="mb-1.5 block text-xs font-medium text-slate-700">
                                        Porcentaje de descuento (%)
                                    </label>
                                    <input
                                        id="cup-descuento" type="text" inputMode="decimal"
                                        placeholder="Ej: 15,5"
                                        value={descuento}
                                        onChange={(e) => setDescuento(e.target.value)}
                                        {...estiloCampo("cup-descuento", "descuento")}
                                    />
                                    {errorCampo("cup-descuento", "descuento")}
                                </div>
                                <div>
                                    <label htmlFor="cup-cantidad" className="mb-1.5 block text-xs font-medium text-slate-700">
                                        Cantidad de cupones
                                    </label>
                                    <input
                                        id="cup-cantidad" type="number" min={1} max={CANTIDAD_MAXIMA} step={1}
                                        value={cantidad}
                                        onChange={(e) => setCantidad(e.target.value)}
                                        {...estiloCampo("cup-cantidad", "cantidad")}
                                    />
                                    {errorCampo("cup-cantidad", "cantidad")}
                                </div>
                            </div>

                            <p className="text-[11px] text-slate-500">
                                Los cupones vencen a los 30 días de creados. Podés crear hasta {CANTIDAD_MAXIMA} por vez.
                            </p>

                            <div className="pt-2">
                                <button
                                    type="submit"
                                    disabled={enviando}
                                    className="inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#0B4F8A] to-[#0E7490] px-5 py-2.5 text-sm font-medium text-white shadow-sm transition hover:from-[#093E6D] hover:to-[#0B5E75] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-2 disabled:opacity-50"
                                >
                                    {enviando ? "Generando cupones..." : "Crear cupones →"}
                                </button>
                            </div>
                        </form>
                    </div>
                </section>
            )}
        </div>
    );
}