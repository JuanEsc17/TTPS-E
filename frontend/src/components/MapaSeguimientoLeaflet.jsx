import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { crearIconoMarcador, crearPopupDom } from "./mapaLeafletHelpers";

function formatearHoraCorta(iso) {
    if (!iso) return "";
    const fecha = new Date(iso);
    if (Number.isNaN(fecha.getTime())) return iso;
    return fecha.toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit" });
}

function esCoordenadaValida(punto) {
    return (
        punto &&
        Number.isFinite(Number(punto.latitud)) &&
        Number.isFinite(Number(punto.longitud))
    );
}

export default function MapaSeguimientoLeaflet({ seguimiento, centrarTrigger = 0 }) {
    const contenedorRef = useRef(null);
    const mapaRef = useRef(null);
    const capaRef = useRef(null);
    const ultimaClaveVistaRef = useRef("");

    const enTransito = Boolean(seguimiento?.en_transito);

    useEffect(() => {
        if (!contenedorRef.current || mapaRef.current) return;

        const mapa = L.map(contenedorRef.current, {
            center: [-34.921577, -57.938436],
            zoom: 11,
            zoomControl: true,
        });

        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            attribution: "&copy; OpenStreetMap",
            maxZoom: 19,
        }).addTo(mapa);

        const capa = L.layerGroup().addTo(mapa);
        mapaRef.current = mapa;
        capaRef.current = capa;

        return () => {
            mapa.remove();
            mapaRef.current = null;
            capaRef.current = null;
        };
    }, []);

    useEffect(() => {
        const mapa = mapaRef.current;
        const capa = capaRef.current;
        if (!mapa || !capa || !seguimiento) return;

        const centro = seguimiento.centro_extraccion;
        const lab = seguimiento.laboratorio_central;
        const posActual = seguimiento.posicion_actual;
        const historial = Array.isArray(seguimiento.historial_posiciones)
            ? seguimiento.historial_posiciones
            : [];
        const enViaje = Boolean(seguimiento.en_transito);

        capa.clearLayers();

        const puntosBounds = [];
        const origenCoords = esCoordenadaValida(centro)
            ? [Number(centro.latitud), Number(centro.longitud)]
            : null;
        const labCoords = esCoordenadaValida(lab)
            ? [Number(lab.latitud), Number(lab.longitud)]
            : null;
        const actualCoords = esCoordenadaValida(posActual)
            ? [Number(posActual.latitud), Number(posActual.longitud)]
            : null;

        const puntosRecorrido = [];
        if (origenCoords) {
            puntosRecorrido.push(origenCoords);
            puntosBounds.push(origenCoords);
        }
        for (const p of historial) {
            if (!esCoordenadaValida(p)) continue;
            const coords = [Number(p.latitud), Number(p.longitud)];
            const previo = puntosRecorrido[puntosRecorrido.length - 1];
            if (!previo || previo[0] !== coords[0] || previo[1] !== coords[1]) {
                puntosRecorrido.push(coords);
            }
            puntosBounds.push(coords);
        }
        if (!enViaje && labCoords) {
            const ultimo = puntosRecorrido[puntosRecorrido.length - 1];
            if (!ultimo || ultimo[0] !== labCoords[0] || ultimo[1] !== labCoords[1]) {
                puntosRecorrido.push(labCoords);
            }
        }
        if (labCoords) {
            puntosBounds.push(labCoords);
        }
        if (actualCoords) {
            puntosBounds.push(actualCoords);
        }

        // Recorrido ya realizado (solido cyan)
        if (puntosRecorrido.length >= 2) {
            L.polyline(puntosRecorrido, {
                color: "#0891B2",
                weight: 4,
                opacity: 0.92,
            }).addTo(capa);
        }

        // Tramo estimado restante hasta Laboratorio Central (punteado azul mientras esta en viaje)
        if (enViaje && actualCoords && labCoords) {
            L.polyline([actualCoords, labCoords], {
                color: "#0B4F8A",
                weight: 3,
                opacity: 0.6,
                dashArray: "7, 7",
            }).addTo(capa);
        }

        // Puntos intermedios del historial GPS
        historial.forEach((p, idx) => {
            if (!esCoordenadaValida(p)) return;
            const esUltimo = idx === historial.length - 1;
            if (enViaje && esUltimo) return;

            const coords = [Number(p.latitud), Number(p.longitud)];
            const puntoMarker = L.circleMarker(coords, {
                radius: 4.5,
                color: "#0B4F8A",
                weight: 2,
                fillColor: "#67E8F9",
                fillOpacity: 1,
            });
            puntoMarker.bindPopup(
                crearPopupDom(
                    p.etiqueta || `Punto registrado #${idx + 1}`,
                    `${coords[0].toFixed(4)}, ${coords[1].toFixed(4)}`,
                    p.registrada_en ? `Hora: ${formatearHoraCorta(p.registrada_en)}` : ""
                )
            );
            puntoMarker.addTo(capa);
        });

        // Marcador de origen: Centro de extraccion
        if (origenCoords) {
            const iconoOrigen = crearIconoMarcador({
                texto: "C",
                fondo: "#0B4F8A",
                borde: "#ffffff",
                anillo: "rgba(11, 79, 138, 0.18)",
            });
            L.marker(origenCoords, { icon: iconoOrigen, zIndexOffset: 200 })
                .bindPopup(
                    crearPopupDom(
                        centro.nombre || "Centro de extracción",
                        centro.direccion,
                        seguimiento.retirada_en
                            ? `Retirada a las ${formatearHoraCorta(seguimiento.retirada_en)}`
                            : "Origen de la muestra"
                    )
                )
                .addTo(capa);
        }

        // Marcador de posicion actual en transito
        if (enViaje && actualCoords) {
            const iconoEnvio = crearIconoMarcador({
                texto: "M",
                fondo: "#D97706",
                borde: "#ffffff",
                anillo: "rgba(217, 119, 6, 0.30)",
                escala: 1.12,
            });
            L.marker(actualCoords, { icon: iconoEnvio, zIndexOffset: 600 })
                .bindPopup(
                    crearPopupDom(
                        "Tu muestra en camino",
                        `${actualCoords[0].toFixed(4)}, ${actualCoords[1].toFixed(4)}`,
                        posActual?.registrada_en
                            ? `Última señal: ${formatearHoraCorta(posActual.registrada_en)}`
                            : "Traslado hacia Laboratorio Central"
                    )
                )
                .addTo(capa);
        }

        // Marcador de destino: Laboratorio Central
        if (labCoords) {
            const iconoLab = crearIconoMarcador({
                texto: "Lab",
                fondo: enViaje ? "#0f172a" : "#059669",
                borde: "#ffffff",
                anillo: enViaje
                    ? "rgba(15, 23, 42, 0.18)"
                    : "rgba(5, 150, 105, 0.28)",
                escala: enViaje ? 1 : 1.08,
            });
            L.marker(labCoords, { icon: iconoLab, zIndexOffset: enViaje ? 300 : 600 })
                .bindPopup(
                    crearPopupDom(
                        lab.nombre || "Laboratorio Central",
                        "La Plata · Destino final",
                        enViaje
                            ? "En camino hacia este laboratorio"
                            : seguimiento.llegada_lab_central
                                ? `Entregada a las ${formatearHoraCorta(seguimiento.llegada_lab_central)}`
                                : "Muestra recibida en laboratorio central"
                    )
                )
                .addTo(capa);
        }

        const claveVista = `${seguimiento.estudio_id}:${centrarTrigger}:${puntosBounds.length}`;
        if (claveVista !== ultimaClaveVistaRef.current && puntosBounds.length > 0) {
            ultimaClaveVistaRef.current = claveVista;
            if (puntosBounds.length === 1) {
                mapa.setView(puntosBounds[0], 13);
            } else {
                mapa.fitBounds(puntosBounds, { padding: [42, 42], maxZoom: 14 });
            }
        }
    }, [seguimiento, centrarTrigger]);

    return (
        <div className="overflow-hidden rounded-xl border border-slate-200/90 bg-slate-100">
            <div
                ref={contenedorRef}
                className="relative z-0 h-80 w-full sm:h-[420px]"
                aria-label="Mapa de seguimiento en tiempo real de la muestra"
            />
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 bg-slate-50/90 px-3.5 py-2.5 text-[11px] text-slate-600">
                <div className="flex flex-wrap items-center gap-3.5">
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-2.5 w-2.5 rounded-full bg-[#0B4F8A]" aria-hidden="true" />
                        Centro origen (C)
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                        <span className="h-2.5 w-2.5 rounded-full bg-[#0891B2]" aria-hidden="true" />
                        Recorrido realizado
                    </span>
                    {enTransito ? (
                        <span className="inline-flex items-center gap-1.5">
                            <span className="h-2.5 w-2.5 rounded-full bg-amber-600" aria-hidden="true" />
                            Ubicación actual (M)
                        </span>
                    ) : (
                        <span className="inline-flex items-center gap-1.5">
                            <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" aria-hidden="true" />
                            Entregada en Lab Central
                        </span>
                    )}
                    {enTransito && (
                        <span className="inline-flex items-center gap-1.5">
                            <span className="h-2.5 w-2.5 rounded-full bg-slate-900" aria-hidden="true" />
                            Lab Central (destino)
                        </span>
                    )}
                </div>
                <span className="text-[10px] text-slate-500">
                    {enTransito ? "Seguimiento en vivo" : "Traslado finalizado"}
                </span>
            </div>
        </div>
    );
}
