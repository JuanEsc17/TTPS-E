"""Validacion de entrada del Escenario 04 (autorizacion por obra social)."""
from __future__ import annotations

from typing import Any

from src.core.models.enums import ResultadoAutorizacion
from src.core.services.excepciones import ErrorDatosInvalidos

CODIGO_INVALIDO = "DATOS_AUTORIZACION_INVALIDOS"
RESULTADOS_VALIDOS = {
    ResultadoAutorizacion.AUTORIZADA.value: ResultadoAutorizacion.AUTORIZADA,
    ResultadoAutorizacion.RECHAZADA.value: ResultadoAutorizacion.RECHAZADA,
}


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