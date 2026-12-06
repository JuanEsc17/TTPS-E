"""Servicio de seguimiento geografico de muestras en el mapa (Escenario 32)."""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from src.core.models import (
    CentroExtraccion,
    EstadoEstudio,
    Estudio,
    Muestra,
    OrdenDelDiaParada,
    PosicionTransporte,
    Rol,
    Usuario,
)
from src.core.models.reglas import LAB_CENTRAL_COORDS
from src.core.repos.logistica_repo import LogisticaRepo
from src.core.services.excepciones import (
    ErrorBaseDatos,
    ErrorConflicto,
    ErrorDatosInvalidos,
    ErrorNoEncontrado,
    ErrorSinPermiso,
)

_ESTADOS_PREVIOS_RECOGIDA = frozenset(
    {
        EstadoEstudio.CREADO,
        EstadoEstudio.PENDIENTE_AUTORIZACION,
        EstadoEstudio.AUTORIZADO,
        EstadoEstudio.RECHAZADO,
        EstadoEstudio.TURNO_SACADO,
        EstadoEstudio.LISTA_PARA_RETIRAR,
        EstadoEstudio.REMUESTREO_REQUERIDO,
    }
)


def parsear_coordenadas(
    latitud_raw: Any,
    longitud_raw: Any,
    *,
    obligatorias: bool,
) -> tuple[float, float] | None:
    """Valida coordenadas GPS reales dentro de [-90, 90] y [-180, 180]."""
    if latitud_raw is None and longitud_raw is None:
        if obligatorias:
            raise ErrorDatosInvalidos(
                "Debe informar latitud y longitud validas.",
                codigo="COORDENADAS_INVALIDAS",
            )
        return None

    if latitud_raw is None or longitud_raw is None:
        raise ErrorDatosInvalidos(
            "Debe informar tanto latitud como longitud.",
            codigo="COORDENADAS_INVALIDAS",
        )

    if isinstance(latitud_raw, bool) or isinstance(longitud_raw, bool):
        raise ErrorDatosInvalidos(
            "Las coordenadas deben ser valores numericos reales.",
            codigo="COORDENADAS_INVALIDAS",
        )

    try:
        latitud = float(latitud_raw)
        longitud = float(longitud_raw)
    except (TypeError, ValueError) as exc:
        raise ErrorDatosInvalidos(
            "Las coordenadas deben ser valores numericos reales.",
            codigo="COORDENADAS_INVALIDAS",
        ) from exc

    if not math.isfinite(latitud) or not math.isfinite(longitud):
        raise ErrorDatosInvalidos(
            "Las coordenadas no pueden ser NaN ni infinitas.",
            codigo="COORDENADAS_INVALIDAS",
        )

    if not (-90.0 <= latitud <= 90.0) or not (-180.0 <= longitud <= 180.0):
        raise ErrorDatosInvalidos(
            "Las coordenadas de latitud o longitud se encuentran fuera de rango.",
            codigo="COORDENADAS_INVALIDAS",
        )

    return latitud, longitud


class MapaSeguimientoService:
    """Casos de uso de telemetria GPS en ruta y consulta del mapa por el paciente."""

    @staticmethod
    def _serializar_punto_mapa(
        latitud: float,
        longitud: float,
        registrada_en: datetime | None,
        etiqueta: str | None = None,
    ) -> dict[str, Any]:
        punto: dict[str, Any] = {
            "latitud": latitud,
            "longitud": longitud,
            "registrada_en": registrada_en.isoformat() if registrada_en else None,
        }
        if etiqueta:
            punto["etiqueta"] = etiqueta
        return punto

    @staticmethod
    def _resolver_etiqueta_punto(
        pos: PosicionTransporte,
        parada_origen: OrdenDelDiaParada | None,
        centro_origen: CentroExtraccion,
    ) -> str:
        """Distingue si un punto corresponde al retiro inicial, a otra parada o a GPS en ruta."""
        paradas_orden = (
            parada_origen.orden.paradas
            if parada_origen is not None and parada_origen.orden is not None
            else []
        )
        for p in paradas_orden:
            if p.retirada_en is None or pos.registrada_en is None:
                continue
            mismo_ts = pos.registrada_en == p.retirada_en
            cercano_en_centro = (
                p.centro is not None
                and abs((pos.registrada_en - p.retirada_en).total_seconds()) <= 5
                and abs(pos.latitud - p.centro.latitud) < 1e-4
                and abs(pos.longitud - p.centro.longitud) < 1e-4
            )
            if mismo_ts or cercano_en_centro:
                if parada_origen is not None and p.id == parada_origen.id:
                    return f"Retiro en {centro_origen.nombre}"
                nombre_parada = p.centro.nombre if p.centro else f"Centro #{p.centro_id}"
                return f"Recogida en ruta · {nombre_parada}"
        return "Ubicación en tránsito (GPS)"

    @staticmethod
    def _serializar_transportista(parada: OrdenDelDiaParada | None) -> dict[str, Any] | None:
        transportista = parada.orden.transportista if parada and parada.orden else None
        usuario = transportista.usuario if transportista else None
        if transportista is None or usuario is None:
            return None
        return {
            "id": transportista.id,
            "nombre": f"{usuario.nombre} {usuario.apellido}".strip(),
            "provincia": transportista.provincia,
            "telefono": usuario.telefono,
        }

    @staticmethod
    def _validar_estudio_y_origen(
        *,
        estudio_id: int,
        usuario: Usuario,
    ) -> tuple[Estudio, Muestra, CentroExtraccion]:
        """Valida permisos del paciente, estado retirado y centro de extraccion de origen."""
        if usuario.rol != Rol.PACIENTE:
            raise ErrorSinPermiso(
                "Solo el paciente titular puede consultar el mapa de seguimiento.",
                codigo="ESTUDIO_AJENO",
            )

        estudio = LogisticaRepo.obtener_estudio_para_mapa(estudio_id)
        if estudio is None:
            raise ErrorNoEncontrado("Estudio no encontrado.", codigo="ESTUDIO_NO_ENCONTRADO")

        if estudio.paciente is None or estudio.paciente.usuario_id != usuario.id:
            raise ErrorSinPermiso(
                "No tiene permisos para consultar el seguimiento de este estudio.",
                codigo="ESTUDIO_AJENO",
            )

        if estudio.estado in _ESTADOS_PREVIOS_RECOGIDA:
            raise ErrorConflicto(
                "La muestra aun no se encuentra en camino al laboratorio central "
                f"(estado actual: {estudio.estado.value}).",
                codigo="MUESTRA_AUN_NO_EN_CAMINO",
            )

        muestra = estudio.muestra_vigente
        if muestra is None or muestra.turno_id is None:
            raise ErrorConflicto(
                "La muestra aun no registra recogida en centro de extraccion.",
                codigo="MUESTRA_AUN_NO_EN_CAMINO",
            )

        turno = LogisticaRepo.obtener_turno_con_centro(muestra.turno_id)
        if turno is None or turno.centro is None:
            raise ErrorConflicto(
                "No se encontro el centro de extraccion asociado a la muestra.",
                codigo="MUESTRA_AUN_NO_EN_CAMINO",
            )

        return estudio, muestra, turno.centro

    @classmethod
    def registrar_posicion_transporte(
        cls,
        *,
        orden_id: int,
        usuario_actual_id: int,
        latitud: Any,
        longitud: Any,
        ahora: datetime | None = None,
    ) -> dict[str, Any]:
        """Registra una posicion GPS del transportista mientras traslada muestras."""
        transportista, orden = LogisticaRepo.obtener_transportista_y_orden(
            usuario_actual_id,
            orden_id,
        )
        if not transportista:
            raise ErrorSinPermiso(
                "El usuario no posee un perfil de transportista.",
                codigo="ORDEN_AJENA",
            )
        if not orden:
            raise ErrorNoEncontrado(
                f"La orden del dia {orden_id} no existe.",
                codigo="ORDEN_NO_ENCONTRADA",
            )
        if orden.transportista_id != transportista.id:
            raise ErrorSinPermiso(
                "No tiene permisos para operar sobre esta orden del dia.",
                codigo="ORDEN_AJENA",
            )

        en_transito = any(
            p.retirada_en is not None and p.llegada_lab_central is None for p in orden.paradas
        )
        if not en_transito:
            raise ErrorConflicto(
                "La orden del dia no tiene muestras recogidas en transito hacia el lab central.",
                codigo="RECORRIDO_NO_ACTIVO",
            )

        coords = parsear_coordenadas(latitud, longitud, obligatorias=True)
        assert coords is not None
        lat_val, lon_val = coords

        marca_tiempo = ahora or datetime.now()
        try:
            posicion = LogisticaRepo.registrar_posicion(
                orden_id=orden.id,
                latitud=lat_val,
                longitud=lon_val,
                registrada_en=marca_tiempo,
            )
            LogisticaRepo.guardar_cambios()
        except SQLAlchemyError as exc:
            LogisticaRepo.deshacer_cambios()
            raise ErrorBaseDatos("Error al registrar la posicion del transportista.") from exc

        return {
            "posicion_id": posicion.id,
            "orden_id": orden.id,
            "latitud": posicion.latitud,
            "longitud": posicion.longitud,
            "registrada_en": posicion.registrada_en.isoformat(),
        }

    @classmethod
    def obtener_mapa_seguimiento(
        cls,
        *,
        estudio_id: int,
        usuario: Usuario,
    ) -> dict[str, Any]:
        """Devuelve el recorrido y ubicacion actual de la muestra para su paciente."""
        estudio, muestra, centro = cls._validar_estudio_y_origen(
            estudio_id=estudio_id,
            usuario=usuario,
        )

        en_transito = estudio.estado == EstadoEstudio.EN_CAMINO_LAB_CENTRAL
        parada = LogisticaRepo.obtener_parada_seguimiento(
            centro.id,
            solo_en_camino=en_transito,
            llegada_muestra=muestra.llegada_lab_central,
        )

        posiciones = (
            LogisticaRepo.listar_posiciones_orden_desde(
                parada.orden_id,
                desde=parada.retirada_en,
                hasta=parada.llegada_lab_central,
            )
            if parada is not None and parada.retirada_en is not None
            else []
        )

        historial = [
            cls._serializar_punto_mapa(
                pos.latitud,
                pos.longitud,
                pos.registrada_en,
                etiqueta=cls._resolver_etiqueta_punto(pos, parada, centro),
            )
            for pos in posiciones
        ]

        retirada_dt = parada.retirada_en if parada else None
        llegada_dt = (
            parada.llegada_lab_central
            if parada is not None and parada.llegada_lab_central is not None
            else muestra.llegada_lab_central
        )

        if historial:
            posicion_actual = historial[-1]
        elif en_transito:
            posicion_actual = cls._serializar_punto_mapa(
                centro.latitud,
                centro.longitud,
                retirada_dt,
                etiqueta=f"Retiro en {centro.nombre}",
            )
        else:
            posicion_actual = cls._serializar_punto_mapa(
                LAB_CENTRAL_COORDS["lat"],
                LAB_CENTRAL_COORDS["lon"],
                llegada_dt,
                etiqueta="Entrega en Laboratorio Central",
            )

        return {
            "estudio_id": estudio.id,
            "estado_estudio": estudio.estado.value,
            "en_transito": en_transito,
            "muestra_id": muestra.id,
            "centro_extraccion": {
                "id": centro.id,
                "nombre": centro.nombre,
                "direccion": centro.direccion,
                "provincia": centro.provincia,
                "latitud": centro.latitud,
                "longitud": centro.longitud,
            },
            "laboratorio_central": {
                "nombre": "Laboratorio Central",
                "latitud": LAB_CENTRAL_COORDS["lat"],
                "longitud": LAB_CENTRAL_COORDS["lon"],
            },
            "transportista": cls._serializar_transportista(parada),
            "tomada_en": muestra.tomada_en.isoformat() if muestra.tomada_en else None,
            "retirada_en": retirada_dt.isoformat() if retirada_dt else None,
            "llegada_lab_central": llegada_dt.isoformat() if llegada_dt else None,
            "posicion_actual": posicion_actual,
            "historial_posiciones": historial,
        }
