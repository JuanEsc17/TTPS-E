import { useEffect, useRef, useState } from "react";
import { transcribirHistoriaClinicaRequest } from "../api/pacientes";

const MAX_AUDIO_BYTES = 15 * 1024 * 1024;
const MIMES_CANDIDATOS = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
    "audio/ogg",
];

function elegirMimeSoportado() {
    if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
        return "";
    }
    return MIMES_CANDIDATOS.find((mime) => MediaRecorder.isTypeSupported(mime)) || "";
}

function formatearTiempo(seg) {
    const m = String(Math.floor(seg / 60)).padStart(2, "0");
    const s = String(seg % 60).padStart(2, "0");
    return `${m}:${s}`;
}

export default function BotonGrabarHistoriaClinica({
    token,
    onTranscripcion,
    disabled = false,
}) {
    const [grabando, setGrabando] = useState(false);
    const [transcribiendo, setTranscribiendo] = useState(false);
    const [segundos, setSegundos] = useState(0);
    const [error, setError] = useState("");

    const recorderRef = useRef(null);
    const streamRef = useRef(null);
    const chunksRef = useRef([]);
    const timerRef = useRef(null);
    const montadoRef = useRef(true);

    function liberarRecursos() {
        if (timerRef.current) {
            clearInterval(timerRef.current);
            timerRef.current = null;
        }
        if (streamRef.current) {
            streamRef.current.getTracks().forEach((track) => track.stop());
            streamRef.current = null;
        }
        recorderRef.current = null;
    }

    useEffect(() => {
        montadoRef.current = true;
        return () => {
            montadoRef.current = false;
            if (recorderRef.current && recorderRef.current.state !== "inactive") {
                recorderRef.current.onstop = null;
                recorderRef.current.stop();
            }
            liberarRecursos();
        };
    }, []);

    async function enviarAudio(blob) {
        if (!blob || blob.size === 0) {
            setError("La grabación está vacía. Intentá dictar nuevamente.");
            return;
        }
        if (blob.size > MAX_AUDIO_BYTES) {
            setError("La grabación supera el límite máximo de 15 MB.");
            return;
        }
        setTranscribiendo(true);
        setError("");
        try {
            const data = await transcribirHistoriaClinicaRequest(token, blob);
            if (!montadoRef.current) return;
            const texto = (data?.historia_clinica || "").trim();
            if (texto) {
                onTranscripcion?.(texto);
            } else {
                setError("No se detectó voz clara en la grabación. Intentá nuevamente.");
            }
        } catch (err) {
            if (montadoRef.current) {
                setError(err.message || "No se pudo transcribir el audio. Podés reintentar o escribirlo manualmente.");
            }
        } finally {
            if (montadoRef.current) {
                setTranscribiendo(false);
            }
        }
    }

    async function handleToggle() {
        if (transcribiendo || disabled) return;
        setError("");

        if (grabando && recorderRef.current) {
            setGrabando(false);
            recorderRef.current.stop();
            return;
        }

        if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
            setError("Tu navegador no soporta grabación de audio. Escribí el resumen manualmente.");
            return;
        }

        try {
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            const mimeType = elegirMimeSoportado();
            const recorder = mimeType
                ? new MediaRecorder(stream, { mimeType })
                : new MediaRecorder(stream);

            streamRef.current = stream;
            recorderRef.current = recorder;
            chunksRef.current = [];

            recorder.ondataavailable = (ev) => {
                if (ev.data && ev.data.size > 0) {
                    chunksRef.current.push(ev.data);
                }
            };

            recorder.onerror = () => {
                liberarRecursos();
                if (montadoRef.current) {
                    setGrabando(false);
                    setError("Ocurrió un error al capturar el audio del micrófono.");
                }
            };

            recorder.onstop = () => {
                const tipoFinal = recorder.mimeType || mimeType || "audio/webm";
                const blob = new Blob(chunksRef.current, { type: tipoFinal });
                chunksRef.current = [];
                liberarRecursos();
                if (montadoRef.current) {
                    enviarAudio(blob);
                }
            };

            recorder.start();
            setSegundos(0);
            setGrabando(true);
            timerRef.current = setInterval(() => {
                setSegundos((prev) => prev + 1);
            }, 1000);
        } catch (err) {
            liberarRecursos();
            if (err?.name === "NotAllowedError") {
                setError("Permiso de micrófono denegado. Habilitalo en el navegador o escribí el resumen.");
            } else if (err?.name === "NotFoundError") {
                setError("No se encontró ningún micrófono disponible en este dispositivo.");
            } else {
                setError("No se pudo iniciar la grabación de audio.");
            }
        }
    }

    return (
        <div className="flex flex-col items-end gap-1">
            <button
                type="button"
                onClick={handleToggle}
                disabled={disabled || transcribiendo}
                className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1 text-xs font-semibold transition disabled:opacity-60 ${
                    grabando
                        ? "border-red-300 bg-red-50 text-red-700"
                        : "border-[#0B4F8A]/30 bg-[#EAF2FA] text-[#0B4F8A] hover:bg-[#DCEAF7]"
                }`}
            >
                <span
                    className={`h-2 w-2 rounded-full ${
                        grabando
                            ? "animate-pulse bg-red-600"
                            : transcribiendo
                              ? "animate-pulse bg-amber-500"
                              : "bg-[#0B4F8A]"
                    }`}
                />
                {grabando
                    ? `Detener grabación (${formatearTiempo(segundos)})`
                    : transcribiendo
                      ? "Transcribiendo audio..."
                      : "Grabar historia clínica (voz)"}
            </button>
            {error && (
                <p role="alert" className="text-[11px] font-medium text-amber-700">
                    {error}
                </p>
            )}
        </div>
    );
}
