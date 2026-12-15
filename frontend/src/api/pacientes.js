function authHeaders(token) {
    return {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
    };
}

async function parseResponse(resp, fallbackMsg) {
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
        let mensaje = data.error || fallbackMsg;
        if (data.detalles && typeof data.detalles === "object") {
            const campos = Object.entries(data.detalles)
                .map(([campo, errs]) => `${campo}: ${Array.isArray(errs) ? errs.join(", ") : errs}`)
                .join(" | ");
            if (campos) {
                mensaje = `${mensaje} (${campos})`;
            }
        }
        const err = new Error(mensaje);
        err.code = data.code;
        err.status = resp.status;
        err.retryable = Boolean(data.retryable);
        throw err;
    }
    return data.data;
}

export async function listarPacientesRequest(token) {
    const resp = await fetch("/api/v1/pacientes", {
        headers: { Authorization: `Bearer ${token}` },
    });
    return parseResponse(resp, "No se pudieron cargar los pacientes.");
}

export async function listarPatologiasRequest(token) {
    const resp = await fetch("/api/v1/patologias", {
        headers: { Authorization: `Bearer ${token}` },
    });
    return parseResponse(resp, "No se pudieron cargar las patologías.");
}

export async function buscarSintomasSnomedRequest(token, q) {
    const params = new URLSearchParams({ q, limite: "15" });
    const resp = await fetch(`/api/v1/snomed/sintomas?${params.toString()}`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    return parseResponse(resp, "No se pudo consultar SNOMED.");
}

export async function validarSintomasPatologiaRequest(
    token,
    patologiaId,
    sintomasSnomedIds,
    sintomasSeleccionados
) {
    const resp = await fetch(`/api/v1/patologias/${patologiaId}/validar-sintomas`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({
            sintomas_snomed_ids: sintomasSnomedIds,
            sintomas_seleccionados: sintomasSeleccionados,
        }),
    });
    return parseResponse(resp, "Los síntomas no validan la patología seleccionada.");
}

export async function altaPacienteRequest(token, payload) {
    const resp = await fetch("/api/v1/pacientes", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
    });
    return parseResponse(resp, "No se pudo dar de alta al paciente.");
}

export async function obtenerFamiliaresRequest(token, pacienteId) {
    const resp = await fetch(`/api/v1/pacientes/${pacienteId}/familiares`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    return parseResponse(resp, "No se pudo cargar la información familiar.");
}

export async function actualizarFamiliaresRequest(token, pacienteId, familiares) {
    const resp = await fetch(`/api/v1/pacientes/${pacienteId}/familiares`, {
        method: "PUT",
        headers: authHeaders(token),
        body: JSON.stringify({ familiares }),
    });
    return parseResponse(resp, "No se pudo actualizar la información familiar.");
}

export async function obtenerFamiliogramaSvgRequest(token, pacienteId) {
    const resp = await fetch(`/api/v1/pacientes/${pacienteId}/familiograma`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        throw new Error(data.error || "No se pudo cargar el familiograma.");
    }
    return resp.text();
}

const EXTENSION_POR_MIME = {
    "audio/webm": "webm",
    "audio/mp4": "mp4",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
};

export async function transcribirHistoriaClinicaRequest(token, audioBlob, pacienteId = null) {
    const mimeBase = (audioBlob?.type || "audio/webm").split(";")[0].trim().toLowerCase();
    const ext = EXTENSION_POR_MIME[mimeBase] || "webm";
    const form = new FormData();
    form.append("audio", audioBlob, `historia_clinica.${ext}`);
    if (pacienteId) {
        form.append("paciente_id", String(pacienteId));
    }
    const resp = await fetch("/api/v1/pacientes/historia-clinica/transcribir", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: form,
    });
    return parseResponse(resp, "No se pudo transcribir la grabación.");
}

export async function actualizarHistoriaClinicaRequest(token, pacienteId, historiaClinica) {
    const resp = await fetch(`/api/v1/pacientes/${pacienteId}/historia-clinica`, {
        method: "PATCH",
        headers: authHeaders(token),
        body: JSON.stringify({ historia_clinica: historiaClinica }),
    });
    return parseResponse(resp, "No se pudo actualizar la historia clínica.");
}

export async function listarMedicosAutorizadosRequest(token, { signal } = {}) {
    const resp = await fetch("/api/v1/pacientes/mi-perfil/medicos-autorizados", {
        headers: { Authorization: `Bearer ${token}` },
        signal,
    });
    return parseResponse(resp, "No se pudieron cargar los médicos autorizados.");
}

export async function autorizarMedicosRequest(token, { medicosIds, motivo = "" }) {
    const body = { medicos_ids: medicosIds };
    if (motivo && motivo.trim()) {
        body.motivo = motivo.trim();
    }
    const resp = await fetch("/api/v1/pacientes/mi-perfil/medicos-autorizados", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(body),
    });
    return parseResponse(resp, "No se pudo otorgar la autorización a los médicos seleccionados.");
}

export async function revocarAutorizacionMedicoRequest(token, medicoId, { motivo = "" } = {}) {
    const opciones = {
        method: "DELETE",
        headers: authHeaders(token),
    };
    if (motivo && motivo.trim()) {
        opciones.body = JSON.stringify({ motivo: motivo.trim() });
    }
    const resp = await fetch(`/api/v1/pacientes/mi-perfil/medicos-autorizados/${medicoId}`, opciones);
    return parseResponse(resp, "No se pudo revocar la autorización del médico.");
}

export async function obtenerHistoriaClinicaRequest(token, pacienteId, { signal } = {}) {
    const resp = await fetch(`/api/v1/pacientes/${pacienteId}/historia-clinica`, {
        headers: { Authorization: `Bearer ${token}` },
        signal,
    });
    return parseResponse(resp, "No se pudo consultar la historia clínica del paciente.");
}
