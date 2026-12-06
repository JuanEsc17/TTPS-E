// Lee la respuesta estándar del backend ({ ok, data } / { ok, error, code, retryable })
async function leerRespuesta(resp) {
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

    return leerRespuesta(resp);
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

// Escenario 04 · Handoff 1 / Escenario 05 · Handoff 2: el administrativo carga la decisión de la obra social
export function registrarAutorizacionRequest({
    token,
    estudioId,
    resultado,
    motivoRechazo,
    codigoCupon,
    demandaId = null,
    porcentajeCobertura = null,
}) {
    const esAutorizada = resultado === "autorizada";
    const esReautorizacion = demandaId !== null && demandaId !== undefined;
    return requestAutorizaciones(`/api/v1/estudios/${estudioId}/autorizaciones`, {
        token,
        method: "POST",
        body: {
            resultado,
            motivo_rechazo: esAutorizada ? null : textoONull(motivoRechazo),
            codigo_cupon: esAutorizada ? textoONull(codigoCupon) : null,
            demanda_id: esReautorizacion ? demandaId : null,
            porcentaje_cobertura: esAutorizada && esReautorizacion ? textoONull(porcentajeCobertura) : null,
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

// Escenario 05 · Handoff 1: el paciente sube el PDF de la decisión judicial favorable
export async function cargarDemandaRequest({ token, estudioId, archivo }) {
    const formData = new FormData();
    formData.append("archivo_pdf", archivo);
    const resp = await fetch(`/api/v1/estudios/${estudioId}/demandas`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: formData,
    });
    return leerRespuesta(resp);
}

// Escenario 05 · Handoff 3: descarga del PDF de la demanda (administrativo o paciente titular)
export async function descargarPdfDemandaRequest({ token, estudioId, demandaId }) {
    const resp = await fetch(`/api/v1/estudios/${estudioId}/demandas/${demandaId}/pdf`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    if (!resp.ok) {
        await leerRespuesta(resp);   // si falló, el backend manda JSON con code: se lanza ese error
    }
    return resp.blob();
}