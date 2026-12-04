import L from "leaflet";

export function crearIconoMarcador({ texto, fondo, borde, anillo, escala = 1 }) {
    const el = document.createElement("div");
    el.style.width = "30px";
    el.style.height = "30px";
    el.style.borderRadius = "9999px";
    el.style.backgroundColor = fondo;
    el.style.color = "#ffffff";
    el.style.border = `2.5px solid ${borde}`;
    el.style.boxShadow = anillo
        ? `0 0 0 5px ${anillo}, 0 4px 10px rgba(15, 23, 42, 0.25)`
        : "0 3px 8px rgba(15, 23, 42, 0.25)";
    el.style.display = "flex";
    el.style.alignItems = "center";
    el.style.justifyContent = "center";
    el.style.fontSize = texto.length > 2 ? "10px" : "12px";
    el.style.fontWeight = "700";
    el.style.transform = `scale(${escala})`;
    el.style.transition = "transform 150ms ease";
    el.textContent = texto;

    return L.divIcon({
        html: el.outerHTML,
        className: "",
        iconSize: [30, 30],
        iconAnchor: [15, 15],
        popupAnchor: [0, -16],
    });
}

export function crearPopupDom(titulo, subtitulo, estado) {
    const cont = document.createElement("div");
    cont.style.minWidth = "170px";

    const strong = document.createElement("p");
    strong.style.margin = "0";
    strong.style.fontWeight = "700";
    strong.style.fontSize = "12px";
    strong.style.color = "#0f172a";
    strong.textContent = titulo;
    cont.appendChild(strong);

    if (subtitulo) {
        const dir = document.createElement("p");
        dir.style.margin = "2px 0 0";
        dir.style.fontSize = "11px";
        dir.style.color = "#475569";
        dir.textContent = subtitulo;
        cont.appendChild(dir);
    }

    if (estado) {
        const est = document.createElement("p");
        est.style.margin = "6px 0 0";
        est.style.fontSize = "11px";
        est.style.fontWeight = "600";
        est.style.color = "#0B4F8A";
        est.textContent = estado;
        cont.appendChild(est);
    }

    return cont;
}
