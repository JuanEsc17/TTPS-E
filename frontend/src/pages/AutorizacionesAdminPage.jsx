import { useCallback, useEffect, useMemo, useState } from "react";
import {
    descargarPdfDemandaRequest,
    listarPendientesAutorizacionRequest,
    registrarAutorizacionRequest,
} from "../api/autorizaciones";

const MENSAJES_ERROR = {
    ESTADO_ESTUDIO_INVALIDO:
        "El estudio ya no está en Pendiente de autorización (otro administrativo pudo haberlo resuelto). Actualizamos la lista.",
    ESTUDIO_NO_ENCONTRADO: "El estudio ya no existe. Actualizamos la lista.",
    DATOS_AUTORIZACION_INVALIDOS:
        "Datos inválidos: falta presupuesto u obra social, el porcentaje está fuera de rango o la demanda no corresponde a la autorización pendiente.",
    DEMANDA_NO_ENCONTRADA: "El PDF de la demanda no está disponible.",
    CUPON_NO_VIGENTE: "El cupón no existe, pertenece a otro paciente o no está vigente.",
    CUPONES_API_UNAVAILABLE: "El servicio de cupones no responde. No se registró nada; podés reintentar.",
    DB_ERROR: "Hubo un problema temporal al guardar. No se registró nada; podés reintentar.",
    OBRAS_SOCIALES_API_UNAVAILABLE: "La obra social no responde. No se registró nada; podés reintentar.",
    RESULTADO_DISTINTO_EN_OBRA_SOCIAL:
        "La obra social ya tiene esta solicitud resuelta con otro resultado. Revisá antes de reintentar.",
};

const CODIGOS_QUE_RECARGAN = new Set(["ESTADO_ESTUDIO_INVALIDO", "ESTUDIO_NO_ENCONTRADO"]);

const INPUT =
    "w-full rounded-xl border bg-slate-50/50 px-3 py-2 text-xs text-slate-900 focus:bg-white focus:outline-none focus:ring-2";
const INPUT_OK = "border-slate-200 focus:border-[#0B4F8A] focus:ring-[#0B4F8A]/15";
const INPUT_ERROR = "border-red-300 focus:border-red-500 focus:ring-red-500/15";

const OPCIONES_RESULTADO = [
    {
        valor: "autorizada",
        titulo: "Autorizada",
        detalle:
            "Se informa a la obra social; pasa a Autorizado y se descuenta su cobertura. Si cubre el 100%, el paciente ya puede sacar turno; si queda saldo pendiente, deberá pagarlo desde el portal.",
        clase: "border-emerald-500 bg-emerald-50",
    },
    {
        valor: "rechazada",
        titulo: "Rechazada",
        detalle: "Se informa el rechazo a la obra social con el motivo. El paciente podrá presentar una demanda judicial para pedir la reautorización.",
        clase: "border-red-400 bg-red-50",
    },
];

function soloDigitos(valor) {
    return String(valor || "").replace(/\D/g, "");
}

function formatearFecha(iso) {
    if (!iso) return "-";
    const fecha = new Date(iso);
    if (Number.isNaN(fecha.getTime())) return iso;
    return fecha.toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit", year: "numeric" });
}

function formularioInicial(estudio) {
    return {
        estudioId: estudio?.estudio_id ?? null,
        resultado: "autorizada",
        motivoRechazo: "",
        codigoCupon: "",
        porcentajeCobertura: estudio?.obra_social?.porcentaje_cobertura ?? "",
    };
}

export default function AutorizacionesAdminPage({ sesion }) {
    const token = sesion?.access_token;
    const esAdmin = sesion?.usuario?.rol === "administrativo";

    const [estudios, setEstudios] = useState([]);
    const [cargando, setCargando] = useState(Boolean(token && esAdmin));
    const [dniForm, setDniForm] = useState("");
    const [dniAplicado, setDniAplicado] = useState("");
    const [seleccionadoId, setSeleccionadoId] = useState(null);
    const [form, setForm] = useState(formularioInicial(null));
    const [confirmando, setConfirmando] = useState(false);
    const [enviando, setEnviando] = useState(false);
    const [error, setError] = useState(null);
    const [resultadoExito, setResultadoExito] = useState(null);
    const [descargandoPdf, setDescargandoPdf] = useState(false);

    const aplicarEstudios = useCallback((lista) => {
        const items = Array.isArray(lista) ? lista : [];
        setEstudios(items);
        setSeleccionadoId((prev) =>
            prev && items.some((e) => e.estudio_id === prev) ? prev : items[0]?.estudio_id ?? null
        );
    }, []);

    const recargarLista = useCallback(
        async (dni = dniAplicado) => {
            if (!token || !esAdmin) return;
            setCargando(true);
            try {
                const data = await listarPendientesAutorizacionRequest(token, { dni });
                aplicarEstudios(data);
            } catch (err) {
                setError({ mensaje: err.message, reintentable: false });
            } finally {
                setCargando(false);
            }
        },
        [token, esAdmin, dniAplicado, aplicarEstudios]
    );

    useEffect(() => {
        if (!token || !esAdmin) return;
        let cancelado = false;

        listarPendientesAutorizacionRequest(token)
            .then((data) => {
                if (!cancelado) aplicarEstudios(data);
            })
            .catch((err) => {
                if (!cancelado) setError({ mensaje: err.message, reintentable: false });
            })
            .finally(() => {
                if (!cancelado) setCargando(false);
            });

        return () => {
            cancelado = true;
        };
    }, [token, esAdmin, aplicarEstudios]);

    const estudioActivo = useMemo(
        () => estudios.find((e) => e.estudio_id === seleccionadoId) || null,
        [estudios, seleccionadoId]
    );

    // El formulario "pertenece" a un estudio: si cambió la selección, arranca limpio y precargado.
    const formActual = form.estudioId === seleccionadoId ? form : formularioInicial(estudioActivo);

    if (!esAdmin) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                Solo el Personal Administrativo puede registrar autorizaciones de obras sociales.
            </div>
        );
    }

    function limpiarMensajes() {
        setError(null);
        setResultadoExito(null);
    }

    function cambiarCampo(campo, valor) {
        setForm({ ...formActual, [campo]: valor });
        if (campo === "codigoCupon" && error?.code === "CUPON_NO_VIGENTE") setError(null);
    }

    function handleFiltrar(e) {
        e.preventDefault();
        limpiarMensajes();
        setDniAplicado(dniForm);
        recargarLista(dniForm);
    }

    function handleLimpiar() {
        limpiarMensajes();
        setDniForm("");
        setDniAplicado("");
        recargarLista("");
    }

    async function handleDescargarPdf() {
        if (!estudioActivo?.demanda_id || descargandoPdf) return;
        limpiarMensajes();
        setDescargandoPdf(true);
        try {
            const blob = await descargarPdfDemandaRequest({
                token,
                estudioId: estudioActivo.estudio_id,
                demandaId: estudioActivo.demanda_id,
            });
            const url = URL.createObjectURL(blob);
            const enlace = document.createElement("a");
            enlace.href = url;
            enlace.download = `demanda_estudio_${estudioActivo.estudio_id}.pdf`;
            document.body.appendChild(enlace);
            enlace.click();
            enlace.remove();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (err) {
            setError({ code: err.code, mensaje: MENSAJES_ERROR[err.code] || err.message, reintentable: false });
        } finally {
            setDescargandoPdf(false);
        }
    }

    async function handleRegistrar() {
        if (!estudioActivo) return;
        limpiarMensajes();
        setEnviando(true);
        try {
            const resp = await registrarAutorizacionRequest({
                token,
                estudioId: estudioActivo.estudio_id,
                resultado: formActual.resultado,
                motivoRechazo: formActual.motivoRechazo,
                codigoCupon: formActual.codigoCupon,
                demandaId: estudioActivo.demanda_id ?? null,
                porcentajeCobertura: formActual.porcentajeCobertura,
            });
            setResultadoExito({
                ...resp,
                paciente_nombre: estudioActivo.paciente_nombre,
                paciente_dni: estudioActivo.paciente_dni,
                obra_social_nombre: estudioActivo.obra_social?.nombre,
            });
            setConfirmando(false);
            window.dispatchEvent(new Event("avisos:actualizar"));
            await recargarLista();
        } catch (err) {
            setError({
                code: err.code,
                mensaje: MENSAJES_ERROR[err.code] || err.message,
                reintentable: err.retryable,
            });
            setConfirmando(false);
            if (CODIGOS_QUE_RECARGAN.has(err.code)) await recargarLista();
        } finally {
            setEnviando(false);
        }
    }

    const esAutorizada = formActual.resultado === "autorizada";
    const faltaMotivo = !esAutorizada && formActual.motivoRechazo.trim().length < 3;
    const errorCupon = error?.code === "CUPON_NO_VIGENTE" ? error.mensaje : "";
    const errorGeneral = error && !errorCupon ? error : null;
    const esReautorizacion = Boolean(estudioActivo?.demanda_id);
    const textoPorcentaje = String(formActual.porcentajeCobertura ?? "").trim();
    const porcentajeInvalido =
        esAutorizada &&
        esReautorizacion &&
        textoPorcentaje !== "" &&
        (!/^\d{1,3}(\.\d{1,2})?$/.test(textoPorcentaje) || Number(textoPorcentaje) > 100);

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">
                        Personal administrativo · Obras sociales
                    </p>
                    <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                        Autorizaciones de obras sociales
                    </h1>
                    <p className="mt-1 text-sm text-slate-600">
                        Estudios en <span className="font-semibold text-slate-800">Pendiente de autorización</span>.
                        Registrá lo que respondió la obra social.
                    </p>
                </div>

                <button
                    type="button"
                    onClick={() => {
                        limpiarMensajes();
                        recargarLista();
                    }}
                    disabled={cargando}
                    className="rounded-xl border border-[#0B4F8A] bg-white px-4 py-2 text-xs font-semibold text-[#0B4F8A] transition hover:bg-[#EAF2FA] disabled:opacity-50"
                >
                    {cargando ? "Actualizando..." : "Actualizar lista"}
                </button>
            </div>

            <form
                onSubmit={handleFiltrar}
                aria-label="Filtrar estudios pendientes de autorización"
                className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
            >
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div className="sm:col-span-2">
                        <label htmlFor="autorizacion-filtro-dni" className="mb-1 block text-xs font-medium text-slate-700">
                            DNI del paciente
                        </label>
                        <input
                            id="autorizacion-filtro-dni"
                            type="text"
                            inputMode="numeric"
                            pattern="[0-9]*"
                            maxLength={12}
                            value={dniForm}
                            onChange={(e) => setDniForm(soloDigitos(e.target.value))}
                            placeholder="Solo números (ej: 30111333)"
                            className={`${INPUT} ${INPUT_OK}`}
                        />
                    </div>
                    <div className="flex items-end gap-2">
                        <button
                            type="submit"
                            disabled={cargando}
                            className="flex-1 rounded-xl bg-[#0B4F8A] px-3 py-2 text-xs font-semibold text-white transition hover:bg-[#093E6D] disabled:opacity-50"
                        >
                            Filtrar
                        </button>
                        <button
                            type="button"
                            onClick={handleLimpiar}
                            disabled={cargando}
                            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
                        >
                            Limpiar
                        </button>
                    </div>
                </div>
            </form>

            {errorGeneral && (
                <div
                    role="alert"
                    className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700"
                >
                    <span>{errorGeneral.mensaje}</span>
                    {errorGeneral.reintentable && estudioActivo && (
                        <button
                            type="button"
                            onClick={handleRegistrar}
                            disabled={enviando}
                            className="rounded-lg border border-red-300 bg-white px-3 py-1.5 font-semibold text-red-700 hover:bg-red-100 disabled:opacity-50"
                        >
                            {enviando ? "Reintentando..." : "Reintentar"}
                        </button>
                    )}
                </div>
            )}

            {resultadoExito && (
                <div
                    role="status"
                    className={`rounded-2xl border px-5 py-4 text-xs ${
                        resultadoExito.resultado === "autorizada"
                            ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                            : "border-amber-200 bg-amber-50 text-amber-900"
                    }`}
                >
                    <p className="text-sm font-semibold">
                        {resultadoExito.demanda_id ? "Reautorización registrada" : "Autorización registrada"}: Estudio #
                        {resultadoExito.estudio_id} ahora en estado {resultadoExito.estado_estudio}
                    </p>
                    <p className="mt-1">
                        {resultadoExito.paciente_nombre}
                        {resultadoExito.paciente_dni ? ` · DNI ${resultadoExito.paciente_dni}` : ""}
                        {resultadoExito.obra_social_nombre ? ` · ${resultadoExito.obra_social_nombre}` : ""}
                    </p>
                    {resultadoExito.pago && (
                        <p className="mt-1 font-mono">
                            Pago #{resultadoExito.pago.pago_id} ({resultadoExito.pago.estado}) · Cobertura OS USD{" "}
                            {resultadoExito.pago.cobertura_obra_social_usd} · Descuento cupón USD{" "}
                            {resultadoExito.pago.descuento_cupon_usd} · Saldo paciente USD{" "}
                            {resultadoExito.pago.saldo_pendiente_usd ?? "0.00"}
                        </p>
                    )}
                    <p className="mt-1 text-[11px]">Se avisó al paciente por la app y por correo.</p>
                </div>
            )}

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                <aside
                    aria-label="Estudios pendientes de autorización"
                    className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-6"
                >
                    <div className="flex items-center justify-between">
                        <h2 className="text-sm font-semibold text-slate-900">Pendientes de autorización</h2>
                        <span className="rounded-full bg-[#EAF2FA] px-2.5 py-0.5 text-[11px] font-semibold text-[#0B4F8A]">
                            {estudios.length}
                        </span>
                    </div>

                    {cargando ? (
                        <p className="mt-4 text-xs text-slate-500">Consultando estudios pendientes...</p>
                    ) : estudios.length === 0 ? (
                        <p className="mt-4 rounded-xl border border-dashed border-slate-200 p-5 text-xs text-slate-500">
                            No hay estudios esperando la decisión de una obra social
                            {dniAplicado ? " para el DNI ingresado" : ""}.
                        </p>
                    ) : (
                        <ul className="mt-4 space-y-2.5">
                            {estudios.map((est) => {
                                const seleccionado = est.estudio_id === seleccionadoId;
                                return (
                                    <li key={est.estudio_id}>
                                        <button
                                            type="button"
                                            aria-pressed={seleccionado}
                                            disabled={enviando}
                                            onClick={() => {
                                                setSeleccionadoId(est.estudio_id);
                                                setConfirmando(false);
                                                limpiarMensajes();
                                            }}
                                            className={`w-full rounded-xl border p-3.5 text-left transition focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] ${
                                                seleccionado
                                                    ? "border-[#0B4F8A] bg-[#EAF2FA]/60"
                                                    : "border-slate-200 hover:border-slate-300 hover:bg-slate-50/70"
                                            }`}
                                        >
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <span className="text-sm font-semibold text-slate-900">
                                                    Estudio #{est.estudio_id}
                                                </span>
                                                <div className="flex items-center gap-1.5">
                                                    {est.demanda_id && (
                                                        <span className="rounded-full border border-violet-200 bg-violet-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-violet-700">
                                                            Reautorización
                                                        </span>
                                                    )}
                                                    {est.es_pompe_urgente && (
                                                        <span className="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-red-700">
                                                            Pompe urgente
                                                        </span>
                                                    )}
                                                    <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[10px] font-semibold text-slate-700">
                                                        {est.obra_social?.nombre || "Sin obra social"}
                                                    </span>
                                                </div>
                                            </div>
                                            <p className="mt-1.5 text-xs font-medium text-slate-800">
                                                {est.paciente_nombre} · DNI {est.paciente_dni || "-"}
                                            </p>
                                            <p className="mt-0.5 text-[11px] text-slate-500">
                                                USD {est.monto_total_usd ?? "-"} · Solicitado:{" "}
                                                {formatearFecha(est.solicitada_en)}
                                                {est.solicitud_externa_id ? ` · N° ${est.solicitud_externa_id}` : ""}
                                            </p>
                                        </button>
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </aside>

                <section
                    aria-label="Registrar resolución de la obra social"
                    className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs lg:col-span-6"
                >
                    <div className="mb-5 border-b border-slate-100 pb-3">
                        <h2 className="text-sm font-semibold text-slate-900">
                            {estudioActivo
                                ? `Resolución · Estudio #${estudioActivo.estudio_id}`
                                : "Resolución de la obra social"}
                        </h2>
                    </div>

                    {!estudioActivo ? (
                        <div className="rounded-xl border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
                            Seleccioná un estudio de la lista para registrar lo que respondió la obra social.
                        </div>
                    ) : (
                        <fieldset disabled={enviando} className="min-w-0 space-y-5 disabled:opacity-70">
                            <dl className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200/80 bg-[#F8FAFC] p-4 text-xs sm:grid-cols-2">
                                <div>
                                    <dt className="text-[11px] font-medium text-slate-500">Paciente</dt>
                                    <dd className="mt-0.5 font-semibold text-slate-900">{estudioActivo.paciente_nombre}</dd>
                                </div>
                                <div>
                                    <dt className="text-[11px] font-medium text-slate-500">DNI</dt>
                                    <dd className="mt-0.5 font-mono font-semibold text-slate-900">
                                        {estudioActivo.paciente_dni || "-"}
                                    </dd>
                                </div>
                                <div>
                                    <dt className="text-[11px] font-medium text-slate-500">Obra social</dt>
                                    <dd className="mt-0.5 font-semibold text-slate-900">
                                        {estudioActivo.obra_social
                                            ? `${estudioActivo.obra_social.nombre} (${estudioActivo.obra_social.porcentaje_cobertura}%)`
                                            : "-"}
                                    </dd>
                                </div>
                                <div>
                                    <dt className="text-[11px] font-medium text-slate-500">Presupuesto</dt>
                                    <dd className="mt-0.5 font-mono font-semibold text-slate-900">
                                        USD {estudioActivo.monto_total_usd ?? "-"}
                                    </dd>
                                </div>
                                <div className="sm:col-span-2">
                                    <dt className="text-[11px] font-medium text-slate-500">Cobertura estimada de la obra social</dt>
                                    <dd className="mt-0.5 font-mono font-semibold text-[#0B4F8A]">
                                        USD {estudioActivo.cobertura_estimada_usd ?? "-"}
                                    </dd>
                                </div>
                            </dl>
                            {esReautorizacion && (
                                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-violet-200 bg-violet-50 p-3.5 text-xs text-violet-950">
                                    <span>
                                        <strong>Reautorización por demanda judicial #{estudioActivo.demanda_id}.</strong>{" "}
                                        La obra social había rechazado el estudio y el paciente presentó un fallo favorable.
                                    </span>
                                    <button
                                        type="button"
                                        onClick={handleDescargarPdf}
                                        disabled={descargandoPdf}
                                        className="rounded-lg border border-violet-300 bg-white px-3 py-1.5 font-semibold text-violet-800 hover:bg-violet-100 disabled:opacity-50"
                                    >
                                        {descargandoPdf ? "Descargando..." : "Ver PDF de la demanda"}
                                    </button>
                                </div>
                            )}
                            <fieldset>
                                <legend className="mb-2 text-xs font-medium text-slate-700">
                                    ¿Qué respondió la obra social?
                                </legend>
                                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                                    {OPCIONES_RESULTADO.map((op) => {
                                        const elegida = formActual.resultado === op.valor;
                                        return (
                                            <label
                                                key={op.valor}
                                                className={`flex cursor-pointer flex-col rounded-xl border px-3.5 py-3 text-xs transition focus-within:ring-2 focus-within:ring-[#0B4F8A]/30 ${
                                                    elegida ? op.clase : "border-slate-200 bg-white hover:bg-slate-50"
                                                }`}
                                            >
                                                <span className="flex items-center gap-2">
                                                    <input
                                                        type="radio"
                                                        name="resultado-autorizacion"
                                                        value={op.valor}
                                                        checked={elegida}
                                                        onChange={() => {
                                                            cambiarCampo("resultado", op.valor);
                                                            setConfirmando(false);
                                                        }}
                                                        className="accent-[#0B4F8A]"
                                                    />
                                                    <span className="text-sm font-semibold text-slate-900">{op.titulo}</span>
                                                </span>
                                                <span className="mt-1 pl-5 text-[11px] text-slate-600">{op.detalle}</span>
                                            </label>
                                        );
                                    })}
                                </div>
                            </fieldset>

                            <p className="text-[11px] text-slate-500">
                                Solicitud en la obra social:{" "}
                                <span className="font-mono text-slate-700">
                                    {estudioActivo?.solicitud_externa_id || "se crea al registrar la resolución"}
                                </span>
                            </p>

                            {!esAutorizada && (
                                <div>
                                    <label htmlFor="autorizacion-motivo" className="mb-1 block text-xs font-medium text-slate-700">
                                        Motivo del rechazo (se informa a la obra social y al paciente)
                                    </label>
                                    <textarea
                                        id="autorizacion-motivo"
                                        rows={3}
                                        maxLength={500}
                                        value={formActual.motivoRechazo}
                                        onChange={(e) => cambiarCampo("motivoRechazo", e.target.value)}
                                        placeholder="Ej: Prestación no incluida en el plan del afiliado"
                                        aria-describedby="autorizacion-motivo-ayuda"
                                        className={`${INPUT} ${INPUT_OK}`}
                                    />
                                    <p id="autorizacion-motivo-ayuda" className="mt-1 text-[11px] text-slate-500">
                                        Obligatorio, entre 3 y 500 caracteres.
                                    </p>
                                </div>
                            )}

                            {esAutorizada && (
                                <div>
                                    <label htmlFor="autorizacion-cupon" className="mb-1 block text-xs font-medium text-slate-700">
                                        Cupón del paciente (opcional)
                                    </label>
                                    <input
                                        id="autorizacion-cupon"
                                        type="text"
                                        autoComplete="off"
                                        maxLength={80}
                                        value={formActual.codigoCupon}
                                        onChange={(e) => cambiarCampo("codigoCupon", e.target.value)}
                                        placeholder="Se acumula con la cobertura de la obra social"
                                        aria-invalid={errorCupon ? "true" : undefined}
                                        aria-describedby={errorCupon ? "autorizacion-cupon-error" : undefined}
                                        className={`${INPUT} ${errorCupon ? INPUT_ERROR : INPUT_OK}`}
                                    />
                                    {errorCupon && (
                                        <p id="autorizacion-cupon-error" className="mt-1 text-[11px] font-medium text-red-600">
                                            {errorCupon}
                                        </p>
                                    )}
                                </div>
                            )}
                            {esAutorizada && esReautorizacion && (
                                <div>
                                    <label htmlFor="autorizacion-porcentaje" className="mb-1 block text-xs font-medium text-slate-700">
                                        Porcentaje de cobertura fijado ante la demanda
                                    </label>
                                    <input
                                        id="autorizacion-porcentaje"
                                        type="text"
                                        inputMode="decimal"
                                        maxLength={6}
                                        value={formActual.porcentajeCobertura}
                                        onChange={(e) => cambiarCampo("porcentajeCobertura", e.target.value.replace(",", "."))}
                                        aria-invalid={porcentajeInvalido ? "true" : undefined}
                                        aria-describedby="autorizacion-porcentaje-ayuda"
                                        className={`${INPUT} ${porcentajeInvalido ? INPUT_ERROR : INPUT_OK}`}
                                    />
                                    <p
                                        id="autorizacion-porcentaje-ayuda"
                                        className={`mt-1 text-[11px] ${porcentajeInvalido ? "font-medium text-red-600" : "text-slate-500"}`}
                                    >
                                        {porcentajeInvalido
                                            ? "Tiene que ser un número entre 0 y 100 (hasta 2 decimales)."
                                            : `Por defecto, el de la obra social (${estudioActivo.obra_social?.porcentaje_cobertura ?? "-"}%). Cambialo solo si la obra social fijó otro.`}
                                    </p>
                                </div>
                            )}

                            <div className="border-t border-slate-100 pt-3">
                                {enviando ? (
                                    <p role="status" aria-live="polite" className="text-right text-xs font-medium text-slate-600">
                                        {esReautorizacion
                                            ? "Registrando resolución de la reautorización..."
                                            : "Registrando resolución de la obra social..."}
                                    </p>
                                ) : !confirmando ? (
                                    <div className="flex justify-end">
                                        <button
                                            type="button"
                                            disabled={faltaMotivo || porcentajeInvalido}
                                            onClick={() => {
                                                limpiarMensajes();
                                                setConfirmando(true);
                                            }}
                                            className="inline-flex items-center justify-center rounded-xl bg-[#0B4F8A] px-5 py-2.5 text-sm font-medium text-white transition hover:bg-[#093E6D] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
                                        >
                                            Registrar resolución
                                        </button>
                                    </div>
                                ) : (
                                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-950">
                                        <span className="font-medium">
                                            ¿Confirmás que la obra social{" "}
                                            <strong>{esAutorizada ? "AUTORIZÓ" : "RECHAZÓ"}</strong> el Estudio #
                                            {estudioActivo.estudio_id}
                                            {esReautorizacion ? " (reautorización por demanda)" : ""}? No se puede deshacer.
                                        </span>
                                        <div className="flex items-center gap-2">
                                            <button                                                type="button"
                                                onClick={() => setConfirmando(false)}
                                                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                                            >
                                                Cancelar
                                            </button>
                                            <button
                                                type="button"
                                                onClick={handleRegistrar}
                                                className="rounded-lg bg-[#0B4F8A] px-3.5 py-1.5 font-semibold text-white hover:bg-[#093E6D]"
                                            >
                                                Confirmar
                                            </button>
                                        </div>
                                    </div>
                                )}
                            </div>
                        </fieldset>
                    )}
                </section>
            </div>
        </div>
    );
}