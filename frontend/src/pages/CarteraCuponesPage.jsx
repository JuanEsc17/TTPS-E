import { useEffect, useMemo, useState } from "react";

import {
    asignarCuponAMedicoRequest,
    asignarCuponAPacienteRequest,
    listarCuponesRequest,
    listarMedicosAsignablesRequest,
} from "../api/cupones";
import { listarPacientesRequest } from "../api/pacientes";

// Etiqueta y color de cada estado derivado del backend (_estado en cupon_service)
const ESTADOS = {
    disponible: { etiqueta: "Disponible", clase: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
    medico: { etiqueta: "Asignado a médico", clase: "bg-sky-50 text-sky-700 ring-sky-200" },
    paciente: { etiqueta: "Asignado a paciente", clase: "bg-indigo-50 text-indigo-700 ring-indigo-200" },
    usado: { etiqueta: "Usado", clase: "bg-slate-100 text-slate-600 ring-slate-200" },
    vencido: { etiqueta: "Vencido", clase: "bg-amber-50 text-amber-800 ring-amber-200" },
};

const MENSAJES_POR_CODIGO = {
    CUPON_NO_DISPONIBLE: "El cupón ya fue asignado, usado o venció. Actualizamos la lista.",
    PACIENTE_YA_TIENE_CUPON: "Ese paciente ya recibió un cupón: se permite uno por paciente.",
    PACIENTE_NO_VINCULADO: "Solo podés asignar cupones a tus pacientes.",
    CUPON_NO_PERTENECE_AL_MEDICO: "Este cupón no está asignado a vos.",
    CUPON_NO_PERTENECE_AL_GERENTE: "Este cupón lo creó otro gerente.",
    CUPONES_API_NO_DISPONIBLE: "El servicio de cupones no está disponible en este momento.",
    CUPONES_API_CONFIGURACION: "El servicio de cupones no está bien configurado. Contactá al administrador.",
    CUPONES_API_RECHAZO: "El servicio de cupones rechazó la asignación.",
    DB_ERROR: "No se pudo completar la asignación.",
};

function formatearFecha(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export default function CarteraCuponesPage({ sesion }) {
    const token = sesion?.access_token;
    const rol = sesion?.usuario?.rol;
    const esGerente = rol === "gerente_medico";
    const esMedico = rol === "medico" || esGerente;

    const [recargaId, setRecargaId] = useState(0);
    const [carga, setCarga] = useState({ recargaId: -1, cupones: [], medicos: [], pacientes: [], error: "" });
    const [seleccion, setSeleccion] = useState({});      // { [cuponId]: "id destino elegido" }
    const [asignandoId, setAsignandoId] = useState(null);
    const [aviso, setAviso] = useState(null);            // { tipo: "ok" | "error", texto }

    useEffect(() => {
        if (!token || !esMedico) return;
        const controller = new AbortController();
        const { signal } = controller;
        Promise.all([
            listarCuponesRequest({ token, signal }),
            esGerente ? listarMedicosAsignablesRequest({ token, signal }) : Promise.resolve([]),
            listarPacientesRequest(token),
        ])
            .then(([cupones, medicos, pacientes]) => {
                if (signal.aborted) return;
                setCarga({ recargaId, cupones, medicos, pacientes, error: "" });
            })
            .catch((err) => {
                if (err?.name === "AbortError" || signal.aborted) return;
                setCarga({ recargaId, cupones: [], medicos: [], pacientes: [], error: err.message });
            });
        return () => controller.abort();
    }, [token, esMedico, esGerente, recargaId]);

        const cargando = Boolean(token) && carga.recargaId !== recargaId;

    // Mapas id -> nombre para mostrar "Asignado a ..." (el backend solo devuelve ids)
    const nombreMedico = useMemo(
        () => new Map(carga.medicos.map((m) => [m.id, `${m.apellido}, ${m.nombre}`])),
        [carga.medicos],
    );
    const nombrePaciente = useMemo(
        () => new Map(carga.pacientes.map((p) => [p.paciente_id, `${p.apellido}, ${p.nombre}`])),
        [carga.pacientes],
    );
    const miMedicoId = carga.medicos.find((m) => m.es_usuario_actual)?.id ?? null;
    const pacientesConCupon = new Set(carga.cupones.map((c) => c.paciente_id).filter(Boolean));

    // Qué acción corresponde a cada fila según estado y rol
    function accionDe(cupon) {
        if (cupon.estado === "disponible" && esGerente) return "medico";
        if (cupon.estado === "medico" && (!esGerente || cupon.medico_id === miMedicoId)) return "paciente";
        return null;
    }
    async function asignar(cupon, tipo) {
        const destinoId = Number(seleccion[cupon.id]);
        if (!destinoId) {
            setAviso({ tipo: "error", texto: tipo === "medico" ? "Elegí un médico." : "Elegí un paciente." });
            return;
        }
        setAsignandoId(cupon.id);
        setAviso(null);
        try {
            const actualizado = tipo === "medico"
                ? await asignarCuponAMedicoRequest({ token, cuponId: cupon.id, medicoId: destinoId })
                : await asignarCuponAPacienteRequest({ token, cuponId: cupon.id, pacienteId: destinoId });
            setCarga((c) => ({ ...c, cupones: c.cupones.map((x) => (x.id === actualizado.id ? actualizado : x)) }));
            setSeleccion((s) => {
                const resto = { ...s };
                delete resto[cupon.id];
                return resto;
            });
            setAviso({ tipo: "ok", texto: `Cupón ${cupon.codigo} asignado correctamente.` });
        } catch (err) {
            const mensaje = MENSAJES_POR_CODIGO[err.code] || err.message;
            setAviso({ tipo: "error", texto: err.retryable ? `${mensaje} Podés volver a intentarlo.` : mensaje });
            if (err.code === "CUPON_NO_DISPONIBLE") setRecargaId((n) => n + 1);
        } finally {
            setAsignandoId(null);
        }
    }
    if (!esMedico) {
        return (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
                Solo los médicos pueden gestionar cupones.
            </div>
        );
    }

    return (
        <div className="space-y-6">
            <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">Cupones de descuento</p>
                <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">Cartera de cupones</h1>
                <p className="mt-1 text-sm text-slate-600">
                    {esGerente
                        ? "Asigná tus cupones disponibles a los médicos, o a tus pacientes los que tenés asignados."
                        : "Asigná tus cupones a tus pacientes. Cada paciente puede recibir uno solo."}
                </p>
            </div>

            {aviso && (
                <div
                    role={aviso.tipo === "error" ? "alert" : "status"}
                    className={`rounded-xl border px-3.5 py-2.5 text-xs font-medium ${aviso.tipo === "error"
                        ? "border-red-200 bg-red-50 text-red-700"
                        : "border-emerald-200 bg-emerald-50 text-emerald-700"}`}
                >
                    {aviso.texto}
                </div>
            )}

            {cargando && <p className="text-sm text-slate-500">Cargando cupones…</p>}
            {!cargando && carga.error && (
                <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
                    {carga.error}{" "}
                    <button type="button" onClick={() => setRecargaId((n) => n + 1)} className="font-semibold underline">
                        Reintentar
                    </button>
                </div>
            )}
            {!cargando && !carga.error && carga.cupones.length === 0 && (
                <p className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
                    {esGerente ? "Todavía no creaste cupones." : "No tenés cupones asignados."}
                </p>
            )}
            {!cargando && carga.cupones.length > 0 && (
                <div className="overflow-x-auto rounded-2xl border border-slate-100 bg-white shadow-xs">
                    <table className="w-full text-left text-xs text-slate-700">
                        <caption className="sr-only">Cupones y su estado de asignación</caption>
                        <thead className="bg-slate-50 text-[11px] uppercase tracking-wider text-slate-500">
                            <tr>
                                <th scope="col" className="px-4 py-2.5">Código</th>
                                <th scope="col" className="px-4 py-2.5">Descuento</th>
                                <th scope="col" className="px-4 py-2.5">Vence</th>
                                <th scope="col" className="px-4 py-2.5">Estado</th>
                                <th scope="col" className="px-4 py-2.5">Asignado a</th>
                                <th scope="col" className="px-4 py-2.5">Acción</th>
                            </tr>
                        </thead>
                        <tbody>
                            {carga.cupones.map((c) => {
                                const accion = accionDe(c);
                                const estado = ESTADOS[c.estado] || ESTADOS.usado;
                                const asignadoA = c.paciente_id
                                    ? nombrePaciente.get(c.paciente_id) || `Paciente #${c.paciente_id}`
                                    : c.medico_id
                                        ? (c.medico_id === miMedicoId || !esGerente ? "Vos" : nombreMedico.get(c.medico_id))
                                        : "—";
                                const opciones = accion === "medico"
                                    ? carga.medicos.map((m) => ({ id: m.id, texto: `${m.apellido}, ${m.nombre} (${m.matricula})` }))
                                    : carga.pacientes
                                        .filter((p) => !pacientesConCupon.has(p.paciente_id))
                                        .map((p) => ({ id: p.paciente_id, texto: `${p.apellido}, ${p.nombre} — DNI ${p.dni}` }));
                                const idSelect = `cupon-${c.id}-destino`;

                                return (
                                    <tr key={c.id} className="border-t border-slate-100 align-middle">
                                        <td className="px-4 py-2.5 font-mono text-sm font-semibold text-slate-900">{c.codigo}</td>
                                        <td className="px-4 py-2.5">{c.descuento_porcentaje}%</td>
                                        <td className="px-4 py-2.5">{formatearFecha(c.vigente_hasta)}</td>
                                        <td className="px-4 py-2.5">
                                            <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${estado.clase}`}>
                                                {estado.etiqueta}
                                            </span>
                                        </td>
                                        <td className="px-4 py-2.5">{asignadoA}</td>
                                        <td className="px-4 py-2.5">
                                            {accion ? (
                                                <div className="flex items-center gap-2">
                                                    <label htmlFor={idSelect} className="sr-only">
                                                        {accion === "medico" ? "Médico destino" : "Paciente destino"} del cupón {c.codigo}
                                                    </label>
                                                    <select
                                                        id={idSelect}
                                                        value={seleccion[c.id] ?? ""}
                                                        onChange={(e) => setSeleccion((s) => ({ ...s, [c.id]: e.target.value }))}
                                                        className="max-w-56 rounded-lg border border-slate-300/80 bg-white px-2 py-1.5 text-xs focus:border-[#0B4F8A] focus:outline-none focus:ring-2 focus:ring-[#0B4F8A]/15"
                                                    >
                                                        <option value="">{accion === "medico" ? "Elegí un médico…" : "Elegí un paciente…"}</option>
                                                        {opciones.map((o) => <option key={o.id} value={o.id}>{o.texto}</option>)}
                                                    </select>
                                                    <button
                                                        type="button"
                                                        onClick={() => asignar(c, accion)}
                                                        disabled={asignandoId === c.id || !seleccion[c.id]}
                                                        className="rounded-lg bg-[#0B4F8A] px-3 py-1.5 text-[11px] font-medium text-white transition hover:bg-[#093E6D] disabled:opacity-50"
                                                    >
                                                        {asignandoId === c.id ? "Asignando…" : "Asignar"}
                                                    </button>
                                                </div>
                                            ) : (
                                                <span className="text-slate-400">—</span>
                                            )}
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}
        </div>
    );
}
