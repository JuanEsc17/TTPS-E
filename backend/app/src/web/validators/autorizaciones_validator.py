"""Validacion de entrada del Escenario 04 (autorizacion por obra social)."""
from __future__ import annotations


from decimal import Decimal, InvalidOperation
from typing import Any

from src.core.models.enums import ResultadoAutorizacion
from src.core.services.excepciones import ErrorDatosInvalidos, ErrorDominio


CODIGO_INVALIDO = "DATOS_AUTORIZACION_INVALIDOS"
RESULTADOS_VALIDOS = {
    ResultadoAutorizacion.AUTORIZADA.value: ResultadoAutorizacion.AUTORIZADA,
    ResultadoAutorizacion.RECHAZADA.value: ResultadoAutorizacion.RECHAZADA,
}
MAX_BYTES_DEMANDA = 5 * 1024 * 1024        # limite de la API de obras sociales (pag. 13)
MARGEN_MULTIPART = 64 * 1024               # cabeceras del multipart
FIRMA_PDF = b"%PDF-"


def _error_pdf(mensaje: str) -> ErrorDominio:
    return ErrorDominio(mensaje, codigo="PDF_DEMANDA_INVALIDO", http_status=400)


def validar_archivo_demanda(archivos: Any, content_length: int | None) -> bytes:
    """Devuelve los bytes del PDF o lanza 400 PDF_DEMANDA_INVALIDO. No confia en el MIME del cliente."""
    if content_length and content_length > MAX_BYTES_DEMANDA + MARGEN_MULTIPART:
        raise _error_pdf("El archivo supera el máximo de 5 MB.")
    archivo = archivos.get("archivo_pdf")
    if archivo is None:
        raise _error_pdf("Adjuntá el PDF con la decisión judicial en el campo 'archivo_pdf'.")
    contenido = archivo.read(MAX_BYTES_DEMANDA + 1)
    if not contenido:
        raise _error_pdf("El archivo PDF está vacío.")
    if len(contenido) > MAX_BYTES_DEMANDA:
        raise _error_pdf("El archivo supera el máximo de 5 MB.")
    if not contenido.startswith(FIRMA_PDF):
        raise _error_pdf("El archivo no es un PDF válido.")
    return contenido


def _entero_positivo_opcional(payload: dict[str, Any], campo: str) -> int | None:
    valor = payload.get(campo)
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ErrorDatosInvalidos(f"El campo '{campo}' debe ser un entero positivo.", codigo=CODIGO_INVALIDO)
    return valor


def _porcentaje_opcional(payload: dict[str, Any], campo: str) -> Decimal | None:
    valor = payload.get(campo)
    if valor is None:
        return None
    try:
        if isinstance(valor, bool):
            raise InvalidOperation
        porcentaje = Decimal(str(valor))
    except InvalidOperation:
        porcentaje = None
    if porcentaje is None or not porcentaje.is_finite() or not Decimal(0) <= porcentaje <= Decimal(100):
        raise ErrorDatosInvalidos(f"El campo '{campo}' debe ser un número entre 0 y 100.",
                                  codigo=CODIGO_INVALIDO)
    return porcentaje


def _texto_opcional(payload: dict[str, Any], campo: str, maximo: int) -> str | None:
    valor = payload.get(campo)
    if valor is None:
        return None
    if not isinstance(valor, str) or not valor.strip() or len(valor.strip()) > maximo:
        raise ErrorDatosInvalidos(
            f"El campo '{campo}' debe ser un texto de 1 a {maximo} caracteres.", codigo=CODIGO_INVALIDO)
    return valor.strip()


def validar_registrar_autorizacion(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ErrorDatosInvalidos("El cuerpo de la solicitud debe ser un objeto JSON valido.",
                                  codigo=CODIGO_INVALIDO)
    resultado = RESULTADOS_VALIDOS.get(str(payload.get("resultado") or "").strip().lower())
    if resultado is None:
        raise ErrorDatosInvalidos("El campo 'resultado' debe ser 'autorizada' o 'rechazada'.",
                                  codigo=CODIGO_INVALIDO)
    motivo = _texto_opcional(payload, "motivo_rechazo", 500)
    rechazada = resultado == ResultadoAutorizacion.RECHAZADA
    if rechazada and (motivo is None or len(motivo) < 3):
        raise ErrorDatosInvalidos("Indicá el motivo del rechazo (3 a 500 caracteres).",
                                  codigo=CODIGO_INVALIDO)
    return {
        "resultado": resultado,
        "motivo_rechazo": motivo if rechazada else None,
        "codigo_cupon": _texto_opcional(payload, "codigo_cupon", 80),
        "demanda_id": _entero_positivo_opcional(payload, "demanda_id"),
        "porcentaje_cobertura": _porcentaje_opcional(payload, "porcentaje_cobertura"),
    }



def validar_seleccionar_obra_social(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ErrorDatosInvalidos("El cuerpo de la solicitud debe ser un objeto JSON valido.")
    rnos = payload.get("obra_social_rnos")
    if not isinstance(rnos, str) or not rnos.strip() or len(rnos.strip()) > 20:
        raise ErrorDatosInvalidos("El campo 'obra_social_rnos' debe ser un texto de 1 a 20 caracteres.",
                                  codigo="OBRA_SOCIAL_RNOS_INVALIDO")
    return {"obra_social_rnos": rnos.strip()}


def validar_buscar_obras_sociales(args: Any) -> dict[str, Any]:
    texto = str(args.get("texto") or "").strip()
    if not 2 <= len(texto) <= 100:
        raise ErrorDatosInvalidos("Escribí entre 2 y 100 caracteres para buscar.",
                                  codigo="TEXTO_BUSQUEDA_INVALIDO")
    return {"texto": texto}