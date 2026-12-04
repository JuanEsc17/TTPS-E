

async function requestCupones(url, { token, method = "GET", body, signal } = {}) {
    const headers = {
        Authorization: `Bearer ${token}` };
    if (body!== undefined) {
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

export async function crearCuponesRequest({ token, descuentoPorcentaje, cantidad }) {
    return requestCupones("/api/v1/cupones", {
        token,
        method: "POST",
        body: { descuento_porcentaje: descuentoPorcentaje, cantidad }
    });
}

export async function listarCuponesRequest({ token, signal }) {
    return requestCupones("/api/v1/cupones", { token, signal });
}

export async function listarMedicosAsignablesRequest({ token, signal }) {
    return requestCupones("/api/v1/cupones/medicos", { token, signal });
}

export async function asignarCuponAMedicoRequest({ token, cuponId, medicoId }) {
    return requestCupones(`/api/v1/cupones/${cuponId}/asignar-medico`, {
        token, method: "POST", body: { medico_id: medicoId },
    });
}

export async function asignarCuponAPacienteRequest({ token, cuponId, pacienteId }) {
    return requestCupones(`/api/v1/cupones/${cuponId}/asignar-paciente`, {
        token, method: "POST", body: { paciente_id: pacienteId },
    });
}

export async function listarMisCuponesRequest({ token, signal }) {
    return requestCupones("/api/v1/pacientes/mi-perfil/cupones", { token, signal });
}