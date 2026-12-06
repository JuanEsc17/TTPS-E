async function requestPagos(url, { token, method = "GET", body, signal } = {}) {
    const headers = { Authorization: `Bearer ${token}` };
    if (body !== undefined) {
        headers["Content-Type"] = "application/json";
    }

    const resp = await fetch(url, {
        method,
        headers,
        signal,
        body: body !== undefined ? JSON.stringify(body) : undefined,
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

export function obtenerResumenPagoRequest({ token, estudioId, signal }) {
    return requestPagos(`/api/v1/estudios/${estudioId}/pago`, { token, signal });
}

export function iniciarPagoRequest({ token, estudioId, cantidadCuotas, codigoCupon }) {
    const body = { cantidad_cuotas: Number(cantidadCuotas) };
    const cupon = (codigoCupon || "").trim();
    if (cupon) {
        body.codigo_cupon = cupon;
    }
    return requestPagos(`/api/v1/estudios/${estudioId}/pagos`, { token, method: "POST", body });
}

export function listarCuotasEstudioRequest({ token, estudioId, signal }) {
    return requestPagos(`/api/v1/estudios/${estudioId}/cuotas`, { token, signal });
}

export function pagarCuotaRequest({ token, cuotaId }) {
    return requestPagos(`/api/v1/cuotas/${cuotaId}/pagar`, { token, method: "POST" });
}

// Escenario 39: el administrativo consulta las cuotas de todos los pacientes
export function listarCuotasAdminRequest({ token, filtros = {}, pagina = 1, limite = 20, signal }) {
    const params = new URLSearchParams();
    for (const [clave, valor] of Object.entries(filtros)) {
        const limpio = String(valor ?? "").trim();
        if (limpio) params.set(clave, limpio);
    }
    params.set("pagina", String(pagina));
    params.set("limite", String(limite));
    return requestPagos(`/api/v1/administracion/cuotas?${params}`, { token, signal });
}