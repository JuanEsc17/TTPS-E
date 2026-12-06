import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
    listarAvisosRequest,
    marcarAvisoLeidoRequest,
    marcarTodosAvisosLeidosRequest,
} from "../api/resultados";
import { descargarConsentimientoTurnoPdfRequest } from "../api/turnos";

const ROLES_CON_ENLACE_RESULTADO = new Set([
    "paciente",
    "medico",
    "gerente_medico",
    "bioinformatico",
]);

function resolverDestinoAviso(aviso, rol) {
    const msg = aviso.mensaje || "";
    const puedeAbrirResultado = ROLES_CON_ENLACE_RESULTADO.has(rol);

    if (puedeAbrirResultado && /reevaluaci[oó]n|diagn[oó]stico vus|resultado vus/i.test(msg)) {
        return {
            to: aviso.estudio_id ? `/estudios/${aviso.estudio_id}/resultado` : "/seguimiento-vus",
            label: "Ver seguimiento VUS →",
            clase: "text-amber-800",
        };
    }
    if (puedeAbrirResultado && aviso.estudio_id && /resultado/i.test(msg)) {
        return {
            to: `/estudios/${aviso.estudio_id}/resultado`,
            label: "Ver resultado →",
        };
    }
    if (rol === "bioinformatico" && /reanalisis|bioinformatic/i.test(msg)) {
        return { to: "/bioinformatica/cola", label: "Ir a bandeja →" };
    }
    if (rol === "administrativo") {
        if (/demanda judicial|reautorizaci[oó]n/i.test(msg)) {
            return { to: "/administracion/autorizaciones", label: "Ver autorizaciones →" };
        }
        if (/sampleset|sample.?set/i.test(msg)) {
            return {
                to: aviso.sample_set_id
                    ? `/administracion/sample-sets?sampleSetId=${aviso.sample_set_id}`
                    : "/administracion/sample-sets",
                label: "Ver sample set →",
            };
        }
        if (/presupuesto/i.test(msg)) {
            return { to: "/administracion/presupuestos", label: "Ver presupuestos →" };
        }
        if (/remuestreo/i.test(msg)) {
            return { to: "/administracion/remuestreos", label: "Ver remuestreos →" };
        }
        return { to: "/administracion/estudios", label: "Ir a administración →" };
    }
    if (rol === "paciente") {
        // Escenarios 04/05: la obra social rechazó → cargar la demanda judicial
        if (aviso.estudio_id && /rechaz/i.test(msg) && /demanda/i.test(msg)) {
            return { to: `/paciente/estudios/${aviso.estudio_id}/pago`, label: "Cargar demanda →" };
        }
        if (aviso.turno_id && /consentimiento|orden de extracci[oó]n/i.test(msg)) {
            return { to: "/paciente/mis-turnos", esConsentimiento: true };
        }
        if (/remuestreo|sacar turno|solicitar (?:un |su )?(?:nuevo )?turno/i.test(msg)) {            return {
                to: aviso.estudio_id
                    ? `/paciente/estudios/${aviso.estudio_id}/turno`
                    : "/paciente/turno",
                label: /remuestreo|nuevo/i.test(msg) ? "Sacar nuevo turno →" : "Sacar turno →",
            };
        }
        if (/presupuesto|cuota|pago|mercadopago/i.test(msg)) {
            return {
                to: aviso.estudio_id
                    ? `/paciente/estudios/${aviso.estudio_id}/pago`
                    : "/paciente/estudios",
                label: /cuota/i.test(msg) ? "Ver cuotas →" : "Ver pago →",
            };
        }
        if (/turno/i.test(msg)) {
            return { to: "/paciente/mis-turnos", label: "Ver mis turnos →" };
        }
        return { to: "/paciente/estudios", label: "Ver mis estudios →" };
    }
    if (rol === "medico" || rol === "gerente_medico") {
        if (/historia cl[ií]nica/i.test(msg)) {
            return { to: "/medico/pacientes", label: "Ver pacientes →" };
        }
        return { to: "/medico/estudios", label: "Ver estudios →" };
    }
    if (rol === "transportista") {
        return { to: "/transporte/orden-del-dia", label: "Ver orden del día →" };
    }
    return null;
}

function formatearFechaAviso(iso) {
    if (!iso) return "";
    const fecha = new Date(iso);
    if (Number.isNaN(fecha.getTime())) return "";
    return fecha.toLocaleString("es-AR", {
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    });
}

export default function CampanaAvisos({ sesion }) {
    const navigate = useNavigate();
    const token = sesion?.access_token;
    const rol = sesion?.usuario?.rol;

    const [abierto, setAbierto] = useState(false);
    const [recargaId, setRecargaId] = useState(0);
    const [marcandoTodos, setMarcandoTodos] = useState(false);
    const [descargandoTurnoId, setDescargandoTurnoId] = useState(null);
    const [errorDescarga, setErrorDescarga] = useState("");
    const claveActual = `${token || ""}:${recargaId}`;
    const [estadoCarga, setEstadoCarga] = useState({
        clave: null,
        token: null,
        noLeidos: 0,
        avisos: [],
        error: "",
    });

    const contenedorRef = useRef(null);
    const botonRef = useRef(null);
    const marcandoIdsRef = useRef(new Set());

    useEffect(() => {
        if (!token) return;
        const controller = new AbortController();

        listarAvisosRequest(token, { limite: 20, signal: controller.signal })
            .then(({ no_leidos, avisos }) => {
                if (controller.signal.aborted) return;
                setEstadoCarga({
                    clave: claveActual,
                    token,
                    noLeidos: no_leidos,
                    avisos,
                    error: "",
                });
            })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setEstadoCarga((prev) => ({
                    clave: claveActual,
                    token,
                    noLeidos: prev.token === token ? prev.noLeidos : 0,
                    avisos: prev.token === token ? prev.avisos : [],
                    error: err.message || "No se pudieron cargar los avisos.",
                }));
            });

        return () => controller.abort();
    }, [token, claveActual]);

    useEffect(() => {
        const onActualizar = () => setRecargaId((n) => n + 1);
        window.addEventListener("avisos:actualizar", onActualizar);
        return () => window.removeEventListener("avisos:actualizar", onActualizar);
    }, []);

    useEffect(() => {
        if (!abierto) return;
        const onClickFuera = (e) => {
            if (contenedorRef.current && !contenedorRef.current.contains(e.target)) {
                setAbierto(false);
            }
        };
        const onKeyDown = (e) => {
            if (e.key === "Escape") {
                setAbierto(false);
                botonRef.current?.focus();
            }
        };
        document.addEventListener("mousedown", onClickFuera);
        document.addEventListener("keydown", onKeyDown);
        return () => {
            document.removeEventListener("mousedown", onClickFuera);
            document.removeEventListener("keydown", onKeyDown);
        };
    }, [abierto]);

    const mismoUsuario = estadoCarga.token === token;
    const cargando = Boolean(token) && estadoCarga.clave !== claveActual;
    const noLeidos = mismoUsuario ? estadoCarga.noLeidos : 0;

    async function handleDescargarConsentimiento(turnoId) {
        if (!token || !turnoId || descargandoTurnoId) return;
        setDescargandoTurnoId(turnoId);
        setErrorDescarga("");
        try {
            await descargarConsentimientoTurnoPdfRequest({ token, turnoId });
        } catch (err) {
            setErrorDescarga(
                err?.message || "No se pudo descargar el PDF de consentimiento."
            );
        } finally {
            setDescargandoTurnoId(null);
        }
    }
    const avisos = mismoUsuario ? estadoCarga.avisos : [];
    const error = estadoCarga.clave === claveActual ? estadoCarga.error : "";

    function handleToggle() {
        const proximo = !abierto;
        setAbierto(proximo);
        if (proximo) setRecargaId((n) => n + 1);
    }

    async function handleMarcarLeido(aviso) {
        if (!token || !aviso || aviso.leido || marcandoIdsRef.current.has(aviso.id)) return;
        marcandoIdsRef.current.add(aviso.id);
        setEstadoCarga((prev) => {
            if (prev.token !== token) return prev;
            const existiaNoLeido = prev.avisos.some((a) => a.id === aviso.id && !a.leido);
            if (!existiaNoLeido) return prev;
            return {
                ...prev,
                noLeidos: Math.max(0, prev.noLeidos - 1),
                avisos: prev.avisos.map((a) =>
                    a.id === aviso.id ? { ...a, leido: true } : a
                ),
            };
        });
        try {
            const res = await marcarAvisoLeidoRequest({ token, avisoId: aviso.id });
            setEstadoCarga((prev) =>
                prev.token === token ? { ...prev, noLeidos: res.no_leidos } : prev
            );
        } catch {
            setRecargaId((n) => n + 1);
        } finally {
            marcandoIdsRef.current.delete(aviso.id);
        }
    }

    async function handleMarcarTodosLeidos() {
        if (!token || marcandoTodos || noLeidos <= 0) return;
        setMarcandoTodos(true);
        try {
            await marcarTodosAvisosLeidosRequest(token);
            setEstadoCarga((prev) =>
                prev.token === token
                    ? {
                          ...prev,
                          noLeidos: 0,
                          avisos: prev.avisos.map((a) => ({ ...a, leido: true })),
                      }
                    : prev
            );
        } catch {
            setRecargaId((n) => n + 1);
        } finally {
            setMarcandoTodos(false);
        }
    }

    function handleClickAviso(aviso, destino) {
        handleMarcarLeido(aviso);
        if (destino?.to) {
            setAbierto(false);
            navigate(destino.to);
        }
    }

    const etiquetaBoton =
        noLeidos > 0
            ? `Avisos (${noLeidos} sin leer)`
            : "Avisos del sistema";

    return (
        <div ref={contenedorRef} className="relative">
            <button
                ref={botonRef}
                type="button"
                onClick={handleToggle}
                aria-label={etiquetaBoton}
                aria-expanded={abierto}
                aria-haspopup="dialog"
                aria-controls="panel-avisos"
                className="relative flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200/80 bg-white/85 text-slate-600 transition hover:border-[#0B4F8A]/40 hover:bg-white hover:text-[#0B4F8A] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A]"
            >
                <svg
                    viewBox="0 0 24 24"
                    className="h-4.5 w-4.5"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                >
                    <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" />
                    <path d="M13.73 21a2 2 0 0 1-3.46 0" />
                </svg>
                {noLeidos > 0 && (
                    <span
                        aria-hidden="true"
                        className="absolute -top-1 -right-1 flex min-w-4.5 items-center justify-center rounded-full bg-[#0B4F8A] px-1 py-0.5 text-[10px] leading-none font-bold text-white shadow-xs"
                    >
                        {noLeidos > 99 ? "99+" : noLeidos}
                    </span>
                )}
            </button>

            {abierto && (
                <section
                    id="panel-avisos"
                    role="dialog"
                    aria-label="Avisos del sistema"
                    className="absolute right-0 mt-2 w-[min(23rem,calc(100vw-2rem))] overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-xl shadow-[#062846]/15"
                >
                    <div className="flex items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/80 px-4 py-3">
                        <div className="flex items-center gap-2">
                            <h2 className="text-xs font-semibold text-slate-900">Avisos</h2>
                            {noLeidos > 0 && (
                                <span className="rounded-full bg-[#EAF2FA] px-2 py-0.5 text-[10px] font-semibold text-[#0B4F8A]">
                                    {noLeidos} sin leer
                                </span>
                            )}
                        </div>
                        <div className="flex items-center gap-3">
                            {noLeidos > 0 && (
                                <button
                                    type="button"
                                    onClick={handleMarcarTodosLeidos}
                                    disabled={marcandoTodos || cargando}
                                    aria-label="Marcar todas las notificaciones como leídas"
                                    className="text-[11px] font-semibold text-[#0B4F8A] hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] disabled:opacity-50"
                                >
                                    {marcandoTodos ? "Marcando..." : "Leer todas"}
                                </button>
                            )}
                            <button
                                type="button"
                                onClick={() => setRecargaId((n) => n + 1)}
                                disabled={cargando || marcandoTodos}
                                className="text-[11px] font-semibold text-slate-600 hover:text-[#0B4F8A] hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] disabled:opacity-50"
                            >
                                {cargando ? "Actualizando..." : "Actualizar"}
                            </button>
                        </div>
                    </div>

                    <div className="max-h-80 overflow-y-auto">
                        {error ? (
                            <div role="alert" className="space-y-2 p-4 text-xs text-red-700">
                                <p>{error}</p>
                                <button
                                    type="button"
                                    onClick={() => setRecargaId((n) => n + 1)}
                                    className="font-semibold underline"
                                >
                                    Reintentar
                                </button>
                            </div>
                        ) : cargando && avisos.length === 0 ? (
                            <p role="status" className="p-4 text-xs text-slate-500">
                                Cargando avisos...
                            </p>
                        ) : avisos.length === 0 ? (
                            <p className="p-5 text-center text-xs text-slate-500">
                                No tenés avisos registrados por el momento.
                            </p>
                        ) : (
                            <ul className="divide-y divide-slate-100">
                                {avisos.map((aviso) => {
                                    const destino = resolverDestinoAviso(aviso, rol);
                                    const fecha = formatearFechaAviso(
                                        aviso.enviado_en || aviso.created_at
                                    );
                                    const esInteractivo = Boolean(destino?.to) || !aviso.leido;
                                    return (
                                        <li
                                            key={aviso.id}
                                            onClick={() => handleClickAviso(aviso, destino)}
                                            className={`px-4 py-3 text-xs transition ${
                                                aviso.leido
                                                    ? `bg-white text-slate-600 ${esInteractivo ? "cursor-pointer hover:bg-slate-50" : ""}`
                                                    : "cursor-pointer border-l-2 border-[#0B4F8A] bg-[#EAF2FA]/45 text-slate-900 hover:bg-[#EAF2FA]/80"
                                            }`}
                                        >
                                            <div className="flex items-start justify-between gap-2">
                                                <p className={aviso.leido ? "font-normal" : "font-medium"}>
                                                    {aviso.mensaje}
                                                </p>
                                                {!aviso.leido && (
                                                    <button
                                                        type="button"
                                                        onClick={(e) => {
                                                            e.stopPropagation();
                                                            handleMarcarLeido(aviso);
                                                        }}
                                                        aria-label="Marcar notificación como leída"
                                                        title="Marcar como leída"
                                                        className="shrink-0 rounded-full bg-[#0B4F8A] px-1.5 py-0.5 text-[10px] font-semibold text-white transition hover:bg-[#093E6D] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] focus-visible:ring-offset-1"
                                                    >
                                                        Nuevo
                                                    </button>
                                                )}
                                            </div>
                                            <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-slate-500">
                                                <span>{fecha}</span>
                                                {destino?.esConsentimiento ? (
                                                    <div className="flex flex-col items-end gap-1">
                                                        <button
                                                            type="button"
                                                            onClick={(e) => {
                                                                e.stopPropagation();
                                                                handleMarcarLeido(aviso);
                                                                handleDescargarConsentimiento(
                                                                    aviso.turno_id
                                                                );
                                                            }}
                                                            disabled={
                                                                descargandoTurnoId ===
                                                                aviso.turno_id
                                                            }
                                                            className="font-semibold text-[#0B4F8A] hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] disabled:opacity-60"
                                                        >
                                                            {descargandoTurnoId === aviso.turno_id
                                                                ? "Descargando..."
                                                                : "Descargar PDF →"}
                                                        </button>
                                                        {errorDescarga && (
                                                            <span className="text-[10px] text-red-600">
                                                                {errorDescarga}
                                                            </span>
                                                        )}
                                                    </div>
                                                ) : destino?.to ? (
                                                    <Link
                                                        to={destino.to}
                                                        onClick={(e) => {
                                                            e.stopPropagation();
                                                            handleMarcarLeido(aviso);
                                                            setAbierto(false);
                                                        }}
                                                        className={`font-semibold hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[#0B4F8A] ${destino.clase || "text-[#0B4F8A]"}`}
                                                    >
                                                        {destino.label}
                                                    </Link>
                                                ) : null}
                                            </div>
                                        </li>
                                    );
                                })}
                            </ul>
                        )}
                    </div>
                </section>
            )}
        </div>
    );
}
