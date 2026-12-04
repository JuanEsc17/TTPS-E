async function requestSampleSets(url, { token, signal } = {}) {
    const resp = await fetch(url, {
        headers: { Authorization: `Bearer ${token}` },
        signal,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || "No se pudieron consultar los sample-sets.");
        err.code = data.code;
        err.status = resp.status;
        throw err;
    }
    return data;
}

export async function listarSampleSetsRequest(token, { estado = "", signal } = {}) {
    const params = new URLSearchParams();
    if (estado && String(estado).trim()) {
        params.set("estado", String(estado).trim());
    }
    const qs = params.toString();
    const data = await requestSampleSets(`/api/sample-sets${qs ? `?${qs}` : ""}`, {
        token,
        signal,
    });
    return data.sample_sets || [];
}

export async function obtenerSampleSetRequest(token, sampleSetId, { signal } = {}) {
    const data = await requestSampleSets(`/api/sample-sets/${sampleSetId}`, {
        token,
        signal,
    });
    return data.sample_set || null;
}


export async function descargarCsvSampleSetRequest({ token, sampleSetId }) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    let resp;
    try {
        resp = await fetch(`/api/sample-sets/${sampleSetId}/csv`, {
            headers: { Authorization: `Bearer ${token}` },
            signal: controller.signal,
        });
    } catch (err) {
        if (err?.name === "AbortError") {
            throw new Error("La descarga del CSV demoró demasiado. Intentá nuevamente.", {
                cause: err,
            });
        }
        throw new Error("No se pudo conectar con el servidor para descargar el CSV.", {
            cause: err,
        });
    } finally {
        clearTimeout(timer);
    }

    if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        const err = new Error(data.error || "No se pudo descargar el CSV del sample-set.");
        err.code = data.code;
        err.status = resp.status;
        throw err;
    }

    const blob = await resp.blob();
    const fallback = `sample_set_${sampleSetId}.csv`;
    const disposition = resp.headers.get("Content-Disposition") || "";
    const match = disposition.match(/filename="?([^";]+)"?/i);
    const nombreArchivo = match?.[1]?.trim() || fallback;

    const url = URL.createObjectURL(blob);
    const enlace = document.createElement("a");
    enlace.href = url;
    enlace.download = nombreArchivo;
    document.body.appendChild(enlace);
    enlace.click();
    enlace.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return nombreArchivo;
}

function normalizarFechaLocal(fechaRaw) {
    const limpia = String(fechaRaw || "").trim();
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(limpia)) {
        return `${limpia}:00`;
    }
    return limpia;
}

export async function programarRetiroFedexRequest({
    token,
    sampleSetId,
    fechaRetiro,
    lugarRetiro,
}) {
    const resp = await fetch(`/api/sample-sets/${sampleSetId}/retiro-fedex`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
            fecha_retiro: normalizarFechaLocal(fechaRetiro),
            lugar_retiro: String(lugarRetiro || "").trim(),
        }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
        const err = new Error(
            data.error || "No se pudo programar el retiro con FedEx."
        );
        err.code = data.code;
        err.status = resp.status;
        throw err;
    }
    return data.sample_set;
}

export async function sincronizarFedexRequest({ token, sampleSetId, signal } = {}) {
    const resp = await fetch(`/api/sample-sets/${sampleSetId}/sincronizar-fedex`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        signal,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
        const err = new Error(
            data.error || "No se pudo consultar el seguimiento en FedEx."
        );
        err.code = data.code;
        err.status = resp.status;
        throw err;
    }
    return data;
}
