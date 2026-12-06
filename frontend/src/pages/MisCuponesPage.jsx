import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { listarMisCuponesRequest } from "../api/cupones";

function formatearFecha(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export default function MisCuponesPage({ sesion }) {
    const token = sesion?.access_token;
    const esPaciente = sesion?.usuario?.rol === "paciente";
    const [carga, setCarga] = useState({ lista: null, error: "" });
    const [copiado, setCopiado] = useState("");

    useEffect(() => {
        if (!token || !esPaciente) return;
        const controller = new AbortController();
        listarMisCuponesRequest({ token, signal: controller.signal })
            .then((lista) => { if (!controller.signal.aborted) setCarga({ lista, error: "" }); })
            .catch((err) => {
                if (err?.name === "AbortError" || controller.signal.aborted) return;
                setCarga({ lista: [], error: err.message });
            });
        return () => controller.abort();
    }, [token, esPaciente]);

    async function copiar(codigo) {
        try {
            await navigator.clipboard.writeText(codigo);
            setCopiado(codigo);
        } catch {
            setCopiado("");
        }
    }

    if (!esPaciente) {
        return <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">Solo para pacientes.</div>;
    }

    return (
        <div className="space-y-6">
            <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-[#0B4F8A]">Pagos</p>
                <h1 className="font-titulo mt-1 text-2xl font-semibold text-slate-900 sm:text-3xl">Mis cupones</h1>
                <p className="mt-1 text-sm text-slate-600">Ingresá el código al pagar tu estudio para obtener el descuento.</p>
            </div>

            {carga.lista === null && <p className="text-sm text-slate-500">Cargando…</p>}
            {carga.error && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">{carga.error}</div>}
            {carga.lista?.length === 0 && !carga.error && (
                <p className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600">No tenés cupones disponibles.</p>
            )}

            <ul className="grid gap-4 sm:grid-cols-2">
                {carga.lista?.map((c) => (
                    <li key={c.id} className="rounded-2xl border border-[#0B4F8A]/15 bg-white p-5 shadow-xs">
                        <p className="text-3xl font-semibold text-[#0B4F8A]">{c.descuento_porcentaje}%</p>
                        <p className="mt-1 text-xs text-slate-500">Vence el {formatearFecha(c.vigente_hasta)}</p>
                        <div className="mt-3 flex items-center justify-between gap-2 rounded-xl bg-slate-50 px-3 py-2">
                            <span className="font-mono text-sm font-semibold text-slate-900">{c.codigo}</span>
                            <button type="button" onClick={() => copiar(c.codigo)} className="text-[11px] font-medium text-[#0B4F8A] hover:underline">
                                {copiado === c.codigo ? "Copiado ✓" : "Copiar"}
                            </button>
                        </div>
                    </li>
                ))}
            </ul>

            <Link to="/paciente/estudios" className="inline-block text-sm font-medium text-[#0B4F8A] hover:underline">
                Ir a mis estudios para pagar →
            </Link>
        </div>
    );
}