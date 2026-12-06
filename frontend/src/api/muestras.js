async function requestMuestras(url, { token, method = "GET", body } = {}) {
    const headers = { Authorization: `Bearer ${token}` };
    if (body !== undefined) {
        headers["Content-Type"] = "application/json";
    }

    const resp = await fetch(url, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || "No se pudo completar la operación.");
        err.code = data.code;
        err.status = resp.status;
        throw err;
    }
    return data.data;
}

export function listarTurnosPendientesMuestraRequest(
    token,
    { dni, estudioId, centroId, fecha, fechaDesde, fechaHasta } = {}
) {
    const params = new URLSearchParams();
    if (dni && String(dni).trim()) {
        params.set("dni", String(dni).trim());
    }
    if (estudioId !== undefined && estudioId !== null && String(estudioId).trim() !== "") {
        params.set("estudio_id", String(estudioId).trim());
    }
    if (centroId !== undefined && centroId !== null && String(centroId).trim() !== "") {
        params.set("centro_id", String(centroId).trim());
    }
    if (fecha && String(fecha).trim()) {
        params.set("fecha", String(fecha).trim());
    }
    if (fechaDesde && String(fechaDesde).trim()) {
        params.set("fecha_desde", String(fechaDesde).trim());
    }
    if (fechaHasta && String(fechaHasta).trim()) {
        params.set("fecha_hasta", String(fechaHasta).trim());
    }
    const qs = params.toString();
    return requestMuestras(`/api/v1/muestras/pendientes${qs ? `?${qs}` : ""}`, { token });
}

export function registrarTomaMuestraRequest({ token, turnoId, tomadaEn } = {}) {
    const body = tomadaEn ? { tomada_en: tomadaEn } : {};
    return requestMuestras(`/api/v1/muestras/turnos/${turnoId}/toma`, {
        token,
        method: "POST",
        body,
    });
}

export function listarEstudiosRemuestreablesRequest(
    token,
    { dni, estudioId } = {}
) {
    const params = new URLSearchParams();
    if (dni && String(dni).trim()) {
        params.set("dni", String(dni).trim());
    }
    if (estudioId !== undefined && estudioId !== null && String(estudioId).trim() !== "") {
        params.set("estudio_id", String(estudioId).trim());
    }
    const qs = params.toString();
    return requestMuestras(`/api/v1/muestras/remuestreables${qs ? `?${qs}` : ""}`, { token });
}

export function solicitarRemuestreoRequest({
    token,
    estudioId,
    motivoDescarte,
    observacionesCalidad,
    motivo,
}) {
    return requestMuestras(`/api/v1/estudios/${estudioId}/remuestreo`, {
        token,
        method: "POST",
        body: {
            motivo_descarte: motivoDescarte,
            observaciones_calidad: observacionesCalidad?.trim() || null,
            motivo: motivo?.trim() || "",
        },
    });
}
