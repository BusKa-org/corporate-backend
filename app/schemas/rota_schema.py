from flask import current_app
from marshmallow import fields, validate

from app.models.enum import TipoViagem
from app.schemas.common import BaseSchema

from .horario_schema import HorarioCreateRequestSchema, HorarioResponseSchema
from .ponto_schema import PontoFlatResponseSchema

# ==========================================
# Input Schemas (Validation)
# ==========================================


class RotaPontoAddRequestSchema(BaseSchema):
    """Schema for adding a point to a route."""

    ponto_id = fields.String(required=True)
    ordem = fields.Integer(required=True)


class RotaPontosAddRequestSchema(BaseSchema):
    """Schema for adding points to a route."""

    pontos = fields.List(fields.Nested(RotaPontoAddRequestSchema), required=True)


class RotaHorarioCreateRequestSchema(HorarioCreateRequestSchema):
    """Schema for route schedule input: same rules as POST /rotas/<id>/horarios."""


def validar_buffer_minutos(valor: int) -> None:
    """Limit read at call time: each deployment sets it in .env (ROTA_BUFFER_MINUTOS_MAX)."""
    validate.Range(min=1, max=current_app.config["ROTA_BUFFER_MINUTOS_MAX"])(valor)


def validar_prazo_inicio_minutos(valor: int) -> None:
    validate.Range(min=1, max=current_app.config["ROTA_PRAZO_INICIO_MINUTOS_MAX"])(valor)


DURACAO_ESTIMADA = validate.Range(min=1, max=1440)


class RotaCreateRequestSchema(BaseSchema):
    """Schema for creating a new route."""

    nome = fields.String(required=True)
    tipo = fields.Enum(TipoViagem, load_default=TipoViagem.FIXA)
    buffer_minutos = fields.Integer(load_default=None, validate=validar_buffer_minutos)
    prazo_inicio_minutos = fields.Integer(load_default=None, validate=validar_prazo_inicio_minutos)
    duracao_estimada_minutos = fields.Integer(load_default=None, validate=DURACAO_ESTIMADA)
    motorista_padrao_id = fields.String(load_default=None)
    veiculo_padrao_id = fields.String(load_default=None)
    pontos = fields.List(fields.Nested(RotaPontoAddRequestSchema), load_default=[])
    horarios = fields.List(fields.Nested(RotaHorarioCreateRequestSchema), load_default=[])


class RotaUpdateRequestSchema(BaseSchema):
    """Schema for updating a route.

    All fields are optional. Only fields present in the request body are updated.
    Pass null explicitly to clear an assignment (e.g. motorista_padrao_id=null).
    """

    nome = fields.String()
    # Only so the change is rejected with 400 instead of silently ignoring the field.
    tipo = fields.Enum(TipoViagem)
    motorista_padrao_id = fields.String(allow_none=True)
    veiculo_padrao_id = fields.String(allow_none=True)
    buffer_minutos = fields.Integer(validate=validar_buffer_minutos)
    prazo_inicio_minutos = fields.Integer(validate=validar_prazo_inicio_minutos)
    duracao_estimada_minutos = fields.Integer(allow_none=True, validate=DURACAO_ESTIMADA)
    ligada = fields.Boolean()


# ==========================================
# Response Schemas (Serialization)
# ==========================================


class RotaResponseSchema(BaseSchema):
    id = fields.String()
    nome = fields.String()
    tipo = fields.Enum(TipoViagem)
    buffer_minutos = fields.Integer()
    prazo_inicio_minutos = fields.Integer()
    duracao_estimada_minutos = fields.Integer()
    ligada = fields.Boolean()
    motorista_id = fields.Method("get_motorista_id")
    veiculo_id = fields.Method("get_veiculo_id")
    organizacao_id = fields.String()
    municipio_nome = fields.Method("get_municipio_nome")
    municipio_uf = fields.Method("get_municipio_uf")

    def get_motorista_id(self, obj):
        return str(obj.motorista_padrao_id) if obj.motorista_padrao_id else None

    def get_veiculo_id(self, obj):
        return str(obj.veiculo_padrao_id) if obj.veiculo_padrao_id else None

    def get_municipio_nome(self, obj):
        if obj.organizacao:
            return obj.organizacao.nome
        return None

    def get_municipio_uf(self, obj):
        if obj.organizacao:
            return obj.organizacao.estado
        return None


class RotaDetailResponseSchema(RotaResponseSchema):
    """Extended schema with nested relationships."""

    pontos = fields.Method("get_pontos")
    horarios = fields.Nested(HorarioResponseSchema, many=True, attribute="grade_horarios_ativos")

    def get_pontos(self, obj):
        return PontoFlatResponseSchema(many=True).dump(
            [rota_ponto.ponto for rota_ponto in obj.pontos_padrao]
        )


class RotaListResponseSchema(BaseSchema):
    items = fields.List(fields.Nested(RotaResponseSchema), required=True)
    total = fields.Integer(required=True)
