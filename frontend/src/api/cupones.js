

async function requestCupones(url, { token, method = "GET", body } = {}) {
    const headers = {
        Authorization: `Bearer ${token}` };
    if (body!== undefined) {
        headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(url, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined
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

export async function crearCuponesRequest({ token, descuentoPorcentaje, cantidad }) {
    return requestCupones("/api/v1/cupones", {
        token,
        method: "POST",
        body: { descuento_porcentaje: descuentoPorcentaje, cantidad }
    });
}