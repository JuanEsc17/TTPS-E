async function requestAuditoria(url, { token, signal } = {}) {
    const resp = await fetch(url, {
        method: "GET",
        headers: { Authorization: `Bearer ${token}` },
        signal,
    });

    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
        const err = new Error(data.error || "No se pudo consultar el registro de modificaciones.");
        err.code = data.code || "";
        err.status = resp.status;
        throw err;
    }
    return data.data;
}

function construirQuery({ entidadTipo, entidadId, accion, usuarioId, origen, desde, hasta, page, pageSize }) {
    const params = new URLSearchParams();
    if (entidadTipo) params.set("entidad_tipo", entidadTipo);
    if (entidadId) params.set("entidad_id", String(entidadId).trim());
    if (accion) params.set("accion", accion);
    if (usuarioId) params.set("usuario_id", String(usuarioId).trim());
    if (origen) params.set("origen", String(origen).trim());
    if (desde) params.set("desde", desde);
    if (hasta) params.set("hasta", hasta);
    if (page) params.set("page", String(page));
    if (pageSize) params.set("page_size", String(pageSize));
    const qs = params.toString();
    return qs ? `?${qs}` : "";
}

export function listarModificacionesRequest(
    token,
    {
        entidadTipo = "",
        entidadId = "",
        accion = "",
        usuarioId = "",
        desde = "",
        hasta = "",
        page = 1,
        pageSize = 10,
        signal,
    } = {}
) {
    const qs = construirQuery({
        entidadTipo,
        entidadId,
        accion,
        usuarioId,
        desde,
        hasta,
        page,
        pageSize: Math.min(10, Math.max(1, Number(pageSize) || 10)),
    });
    return requestAuditoria(`/api/v1/auditoria/modificaciones${qs}`, { token, signal });
}

export function listarModificacionesEntidadRequest(
    token,
    {
        entidadTipo,
        entidadId,
        accion = "",
        usuarioId = "",
        desde = "",
        hasta = "",
        page = 1,
        pageSize = 10,
        signal,
    }
) {
    const rutaBase =
        entidadTipo === "sample_set"
            ? `/api/v1/sample-sets/${entidadId}/modificaciones`
            : entidadTipo === "paciente"
                ? `/api/v1/pacientes/${entidadId}/modificaciones`
                : `/api/v1/estudios/${entidadId}/modificaciones`;

    const qs = construirQuery({
        accion,
        usuarioId,
        desde,
        hasta,
        page,
        pageSize: Math.min(10, Math.max(1, Number(pageSize) || 10)),
    });
    return requestAuditoria(`${rutaBase}${qs}`, { token, signal });
}
