"""Esquemas Marshmallow para estudios de exoma y seguimiento anual VUS (Escenarios 2 y 43)."""
from marshmallow import (
    EXCLUDE,
    Schema,
    ValidationError,
    fields,
    pre_load,
    validate,
    validates_schema,
)


class AltaEstudioSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    paciente_id = fields.Int(required=True, strict=True)
    patologia_sospechada_id = fields.Int(required=True, strict=True)
    quiere_hallazgos_secundarios = fields.Bool(required=False, load_default=False)
    obra_social_id = fields.Int(required=False, allow_none=True, load_default=None, strict=True)
    genes_patologia_simbolos = fields.List(fields.Str(), required=False, load_default=list)
    genes_manuales_simbolos = fields.List(fields.Str(), required=False, load_default=list)


class ConsultaSeguimientoVusSchema(Schema):
    """Valida filtros de query string para GET /api/v1/estudios/seguimiento-vus (Escenario 43)."""

    class Meta:
        unknown = EXCLUDE

    desde = fields.Date(format="%Y-%m-%d", required=False, allow_none=True, load_default=None)
    hasta = fields.Date(format="%Y-%m-%d", required=False, allow_none=True, load_default=None)
    estado_plazo = fields.Str(
        required=False,
        allow_none=True,
        load_default=None,
        validate=validate.OneOf(["proximo_30d", "vencido", "vigente"]),
    )

    @pre_load
    def normalizar_vacios(self, data: dict, **kwargs):
        if not isinstance(data, dict):
            return {}
        normalizado = dict(data)
        for campo in ("desde", "hasta", "estado_plazo"):
            valor = normalizado.get(campo)
            if isinstance(valor, str):
                limpio = valor.strip()
                if not limpio:
                    normalizado[campo] = None
                elif campo == "estado_plazo":
                    normalizado[campo] = limpio.lower()
                else:
                    normalizado[campo] = limpio
        return normalizado

    @validates_schema
    def validar_rango_fechas(self, data: dict, **kwargs) -> None:
        desde = data.get("desde")
        hasta = data.get("hasta")
        if desde is not None and hasta is not None and desde > hasta:
            raise ValidationError(
                "La fecha 'desde' no puede ser posterior a 'hasta'.",
                field_name="desde",
            )