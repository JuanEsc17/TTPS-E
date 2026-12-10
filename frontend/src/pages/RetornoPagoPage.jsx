import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { obtenerResumenPagoRequest } from "../api/pagos";

const ESTADOS_CONFIRMADOS = ["pagado", "parcial"];
const MAX_CONSULTAS = 10;
const INTERVALO_MS = 3000;

const BOTON_PRIMARIO =
    "inline-flex items-center justify-center rounded-xl bg-gradient-to-r from-[#0B4F8A] to-[#0E7490] px-5 py-2.5 text-sm font-medium text-white shadow-sm transition hover:from-[#093E6D] hover:to-[#0B5E75] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-2";

export default function RetornoPagoPage({ sesion }) {
    const token = sesion?.access_token;
    const { estudioId } = useParams();
    const [params] = useSearchParams();
    const statusMp = params.get("status") || params.get("collection_status") || "";
    const cuotaIdParam = Number(params.get("cuota_id")) || null;
    const aprobado = statusMp === "approved";
    const enProceso = statusMp === "pending" || statusMp === "in_process";

    const [verificacion, setVerificacion] = useState({
        intentos: 0,
        confirmado: false,
        cuotaConfirmada: null,
        estadoEstudio: "",
        error: "",
    });
    const [reintentoId, setReintentoId] = useState(0);
    useEffect(() => {
        if (!token || !aprobado) return;
        const controller = new AbortController();
        let timer;
        let intentos = 0;

        async function consultar() {
            intentos += 1;
            try {
                const resumen = await obtenerResumenPagoRequest({ token, estudioId, signal: controller.signal });
                if (controller.signal.aborted) return;
                const cuotaObjetivo = cuotaIdParam
                    ? resumen.pago_vigente?.cuotas?.find((c) => c.cuota_id === cuotaIdParam) || null
                    : null;
                const confirmado = cuotaIdParam
                    ? cuotaObjetivo?.estado === "pagada"
                    : ESTADOS_CONFIRMADOS.includes(resumen.pago_vigente?.estado);
                setVerificacion({
                    intentos,
                    confirmado,
                    cuotaConfirmada: cuotaObjetivo,
                    estadoEstudio: resumen.estado_estudio || "",
                    error: "",
                });
                if (!confirmado && intentos < MAX_CONSULTAS) {
                    timer = setTimeout(consultar, INTERVALO_MS);
                }
            } catch (err) {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setVerificacion({
                    intentos,
                    confirmado: false,
                    cuotaConfirmada: null,
                    estadoEstudio: "",
                    error: err.message || "No pudimos verificar el pago.",
                });
            }
        }

        consultar();
        return () => {
            controller.abort();
            clearTimeout(timer);
        };
    }, [token, aprobado, estudioId, cuotaIdParam, reintentoId]);

    function verificarDeNuevo() {
        setVerificacion({ intentos: 0, confirmado: false, cuotaConfirmada: null, estadoEstudio: "", error: "" });
        setReintentoId((id) => id + 1);
    }

    const rutaTurno = `/paciente/estudios/${estudioId}/turno`;
    const rutaPago = `/paciente/estudios/${estudioId}/pago`;
    const agotado = verificacion.intentos >= MAX_CONSULTAS && !verificacion.confirmado;
    const esCuotaPosterior = Boolean(verificacion.cuotaConfirmada && verificacion.cuotaConfirmada.numero_cuota >= 2);

    let contenido;
    if (aprobado && verificacion.confirmado) {
        contenido = (
            <section className="rounded-2xl border border-emerald-200 bg-white p-6 shadow-xs">
                <h2 className="text-base font-semibold text-slate-900">
                    {esCuotaPosterior
                        ? `¡Cuota #${verificacion.cuotaConfirmada.numero_cuota} confirmada!`
                        : "¡Pago confirmado!"}
                </h2>
                <p className="mt-1 text-sm text-slate-600">
                    {esCuotaPosterior
                        ? "El pago de tu cuota quedó registrado correctamente."
                        : "Ya podés sacar el turno de extracción."}
                </p>
                <div className="mt-4 flex flex-wrap gap-3">
                    {(!esCuotaPosterior ||
                        verificacion.estadoEstudio === "Creado" ||
                        verificacion.estadoEstudio === "Autorizado") && (
                        <Link to={rutaTurno} className={BOTON_PRIMARIO}>Sacar turno de extracción</Link>
                    )}
                    {esCuotaPosterior && (
                        <Link
                            to={rutaPago}
                            className="inline-flex items-center justify-center rounded-xl border border-[#0B4F8A] bg-white px-5 py-2.5 text-sm font-medium text-[#0B4F8A] transition hover:bg-[#EAF2FA] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-2"
                        >
                            Ver plan de cuotas
                        </Link>
                    )}
                </div>
            </section>
        );
    } else if (aprobado && (verificacion.error || agotado)) {
        contenido = (
            <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                <p>
                    MercadoPago informó el pago, pero todavía no recibimos la confirmación. Puede tardar unos minutos;
                    te vamos a avisar por la app y por mail.
                </p>
                <div className="mt-3 flex flex-wrap gap-3">
                    <button
                        type="button"
                        onClick={verificarDeNuevo}
                        className="rounded-xl border border-[#0B4F8A] bg-white px-4 py-2 text-xs font-semibold text-[#0B4F8A] transition hover:bg-[#EAF2FA] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-1"
                    >
                        Verificar de nuevo
                    </button>
                    <Link to={rutaPago} className="self-center text-xs font-medium text-[#0B4F8A] hover:underline">
                        Ver estado del pago
                    </Link>
                </div>
            </section>
        );
    } else if (aprobado) {
        contenido = (
            <p role="status" className="text-sm text-slate-600">Confirmando tu pago con MercadoPago…</p>
        );
    } else if (enProceso) {
        contenido = (
            <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                Tu pago está en proceso. Cuando MercadoPago lo apruebe, te vamos a avisar y vas a poder sacar turno.
            </section>
        );
    } else if (!statusMp) {
        // Entrada directa sin datos de MercadoPago: no se afirma nada sobre el cobro
        contenido = (
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
                <p className="text-sm text-slate-600">No hay información de un pago reciente para mostrar.</p>
                <Link to={rutaPago} className={`${BOTON_PRIMARIO} mt-4`}>Ver estado del pago</Link>
            </section>
        );
    } else {
        contenido = (
            <section className="rounded-2xl border border-red-200 bg-white p-6 shadow-xs">
                <h2 className="text-base font-semibold text-slate-900">El pago no se completó</h2>
                <p className="mt-1 text-sm text-slate-600">No se realizó ningún cobro. Podés intentarlo de nuevo.</p>
                <Link to={rutaPago} className={`${BOTON_PRIMARIO} mt-4`}>Reintentar pago</Link>
            </section>
        );
    }

    return (
        <div className="space-y-6">
            <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">Mis estudios · Pago</p>
                <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">
                    Pago del Estudio #{estudioId}
                </h1>
            </div>
            <div aria-live="polite">{contenido}</div>
            <Link to="/paciente/estudios" className="inline-block text-xs font-medium text-[#0B4F8A] hover:underline">
                ← Volver a mis estudios
            </Link>
        </div>
    );
}