async function requestAutorizaciones(url, { token, method = "GET", body, signal } = {}) {
    const headers = { Authorization: `Bearer ${token}` };
    if (body !== undefined) {
        headers["Content-Type"] = "application/json";
    }

    const resp = await fetch(url, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal,
    });

    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || "No se pudo completar la operación.");
        err.code = data.code;
        err.status = resp.status;
        err.retryable = Boolean(data.retryable);
        throw err;
    }
    return data.data;
}

function textoONull(valor) {
    const limpio = String(valor || "").trim();
    return limpio ? limpio : null;
}

// Escenario 04 · Handoff 3: bandeja del administrativo
export function listarPendientesAutorizacionRequest(token, { dni } = {}) {
    const params = new URLSearchParams();
    if (dni && String(dni).trim()) {
        params.set("dni", String(dni).trim());
    }
    const qs = params.toString();
    return requestAutorizaciones(`/api/v1/autorizaciones/pendientes${qs ? `?${qs}` : ""}`, { token });
}

// Escenario 04 · Handoff 1: el administrativo carga la decisión de la obra social
export function registrarAutorizacionRequest({ token, estudioId, resultado, motivoRechazo, codigoCupon }) {
    return requestAutorizaciones(`/api/v1/estudios/${estudioId}/autorizaciones`, {
        token,
        method: "POST",
        body: {
            resultado,
            motivo_rechazo: resultado === "rechazada" ? textoONull(motivoRechazo) : null,
            codigo_cupon: resultado === "autorizada" ? textoONull(codigoCupon) : null,
        },
    });
}

// Escenario 04 · Handoff 2: el paciente elige tramitar por obra social
export function seleccionarObraSocialRequest({ token, estudioId, obraSocialRnos }) {
    return requestAutorizaciones(`/api/v1/estudios/${estudioId}/obra-social`, {
        token,
        method: "POST",
        body: { obra_social_rnos: obraSocialRnos },
    });
}

// Escenario 04 · Handoff 4: el paciente busca su obra social en la API
export function buscarObrasSocialesRequest(token, texto, signal) {
    const params = new URLSearchParams({ texto: String(texto || "").trim() });
    return requestAutorizaciones(`/api/v1/obras-sociales/buscar?${params}`, { token, signal });
}