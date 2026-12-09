from __future__ import annotations

from datetime import date, datetime
from typing import Any

from marshmallow import ValidationError as MarshmallowValidationError, fields, validates_schema
from marshmallow.validate import Length, OneOf, Range

from app.models.enum import StatusViagem
from app.schemas.common import BaseSchema, PaginacaoQuerySchema

# -------------------------
# Common helpers / fields
# -------------------------


class DateISOField(fields.Field):
    """YYYY-MM-DD <-> datetime.date"""

    default_error_messages = {
        "invalid": "Data inválida. Use YYYY-MM-DD",
        "required": "Campo obrigatório",
    }

    def _deserialize(self, value: Any, attr: str | None, data: Any, **kwargs) -> date:
        if value is None:
            raise MarshmallowValidationError(self.error_messages["required"])

        if isinstance(value, date) and not isinstance(value, datetime):
            return value

        if isinstance(value, str):
            try:
                return datetime.strptime(value.strip(), "%Y-%m-%d").date()
            except ValueError:
                raise MarshmallowValidationError(self.error_messages["invalid"])

        raise MarshmallowValidationError(self.error_messages["invalid"])

    def _serialize(self, value: Any, attr: str | None, obj: Any, **kwargs) -> str | None:
        if value is None:
            return None
        if isinstance(value, date):
            return value.isoformat()
        return str(value)


class EnumByNameField(fields.Field):
    """Accepts enum by NAME (e.g. 'AGENDADA') and returns Enum instance."""

    def __init__(self, enum_cls, **kwargs):
        super().__init__(**kwargs)
        self.enum_cls = enum_cls
        self.allowed = [e.name for e in enum_cls]

    def _deserialize(self, value: Any, attr: str | None, data: Any, **kwargs):
        if value is None:
            return None
        if isinstance(value, self.enum_cls):
            return value
        if isinstance(value, str):
            v = value.strip()
            if v in self.allowed:
                return self.enum_cls[v]
        raise MarshmallowValidationError(f"Valor inválido. Use um de: {', '.join(self.allowed)}")

    def _serialize(self, value: Any, attr: str | None, obj: Any, **kwargs):
        if value is None:
            return None
        return value.name if hasattr(value, "name") else str(value)


# ==========================================
# Input Schemas (Validation)
# ==========================================


class ViagemCreateRequestSchema(BaseSchema):
    """Schema for creating a new trip."""

    rota_id = fields.UUID(required=True)
    data = fields.Date(required=True)
    horario_rota_id = fields.UUID(load_default=None, allow_none=True)
    motorista_id = fields.UUID(load_default=None, allow_none=True)


class ViagemConfirmacaoRequestSchema(BaseSchema):
    """Schema for student trip confirmation."""

    confirmacao = fields.Boolean(required=True)
    ponto_embarque_id = fields.UUID(load_default=None, allow_none=True)

    @validates_schema
    def validate_confirmacao(self, data: dict[str, Any], **kwargs) -> None:
        if data.get("confirmacao") is True and not data.get("ponto_embarque_id"):
            raise MarshmallowValidationError(
                {"ponto_embarque_id": ["Para confirmar, selecione um ponto de embarque."]}
            )


class ViagemAcaoRequestSchema(BaseSchema):
    """PUT /viagens/<id>/acao"""

    acao = fields.String(required=True, validate=OneOf(["INICIAR", "FINALIZAR"]))


class ViagemCancelarRequestSchema(BaseSchema):
    """PUT /viagens/<id>/cancelar"""

    motivo = fields.String(load_default=None, allow_none=True, validate=Length(max=255))


class LocalizacaoRequestSchema(BaseSchema):
    """POST /viagens/<id>/localizacao and /localizacao-aluno"""

    latitude = fields.Float(required=True, validate=Range(min=-90, max=90))
    longitude = fields.Float(required=True, validate=Range(min=-180, max=180))


class ViagemListQuerySchema(PaginacaoQuerySchema):
    """GET /viagens?data_inicio=...&status=..."""

    # NOTE: these are query params, so everything comes as string.
    data_inicio = DateISOField(required=False, allow_none=True)
    data_fim = DateISOField(required=False, allow_none=True)

    status = EnumByNameField(StatusViagem, required=False, allow_none=True)
    motorista_id = fields.UUID(required=False, allow_none=True)
    rota_id = fields.UUID(required=False, allow_none=True)

    @validates_schema
    def validate_date_range(self, data: dict[str, Any], **kwargs) -> None:
        di = data.get("data_inicio")
        df = data.get("data_fim")
        if di and df and df < di:
            raise MarshmallowValidationError({"data_fim": ["data_fim deve ser >= data_inicio."]})


# ==========================================
# Response Schemas (Serialization)
# ==========================================


def _rota_da_viagem(obj):
    # On-demand trips have no horario_rota; older fixed trips may lack rota_id.
    if obj.rota:
        return obj.rota
    if obj.horario_rota:
        return obj.horario_rota.rota
    return None


class MessageResponseSchema(BaseSchema):
    message = fields.String(required=True)


class ViagemAlunoConfirmacaoResponseSchema(BaseSchema):
    aluno_id = fields.String()
    nome = fields.String(attribute="aluno.nome")
    # The driver checks the photo at boarding (RF-17) and sees who needs help.
    foto_url = fields.String(attribute="aluno.foto_url", dump_default=None)
    necessidades_acessibilidade = fields.List(
        fields.String(), attribute="aluno.necessidades_acessibilidade"
    )
    observacao_acessibilidade = fields.String(
        attribute="aluno.observacao_acessibilidade", dump_default=None
    )
    confirmacao = fields.Boolean()
    ponto_embarque = fields.String(attribute="ponto_embarque.apelido")
    ponto_destino = fields.String(attribute="ponto_destino.apelido")


class ViagemPontoResponseSchema(BaseSchema):
    ponto_id = fields.String()
    apelido = fields.String(attribute="ponto.apelido")
    ordem = fields.Integer()
    visitado = fields.Boolean()
    chegada_real = fields.DateTime()


class ViagemResponseSchema(BaseSchema):
    id = fields.String()
    data = fields.Date()
    status = fields.Method("get_status")
    custo_tickets = fields.Integer()
    motorista_nome = fields.String(attribute="motorista.nome", dump_default="Sem Motorista")
    veiculo_placa = fields.String(attribute="veiculo.placa", dump_default="Sem Veículo")

    horario_inicio = fields.Method("get_horario_inicio")
    horario_fim = fields.DateTime(attribute="fim_real")
    inicio_real = fields.DateTime()  # Actual start time for elapsed calculation
    buffer_fim = fields.DateTime()
    garantida = fields.Boolean()
    tipo = fields.Method("get_tipo")
    rota_id = fields.Method("get_rota_id")
    rota_nome = fields.Method("get_rota_nome")

    pontos = fields.List(fields.Nested(ViagemPontoResponseSchema), attribute="pontos_visitados")
    alunos = fields.List(
        fields.Nested(ViagemAlunoConfirmacaoResponseSchema), attribute="alunos_confirmados"
    )

    total_alunos = fields.Method("get_total_alunos")
    alunos_confirmados_count = fields.Method("get_alunos_confirmados_count")

    def get_total_alunos(self, obj):
        """Total students enrolled in the route."""
        rota = _rota_da_viagem(obj)
        if rota:
            return len(rota.alunos_inscritos)
        return 0

    def get_alunos_confirmados_count(self, obj):
        """Number of students who confirmed presence."""
        if obj.alunos_confirmados:
            return sum(1 for a in obj.alunos_confirmados if a.confirmacao)
        return 0

    def get_status(self, obj):
        """Get status as string."""
        if obj.status:
            return obj.status.name if hasattr(obj.status, "name") else str(obj.status)
        return "AGENDADA"

    def get_horario_inicio(self, obj):
        if obj.horario_rota:
            return str(obj.horario_rota.horario_saida)
        return None

    def get_tipo(self, obj):
        if obj.horario_rota:
            return obj.horario_rota.sentido.name
        return None

    def get_rota_id(self, obj):
        rota = _rota_da_viagem(obj)
        return str(rota.id) if rota else None

    def get_rota_nome(self, obj):
        rota = _rota_da_viagem(obj)
        return rota.nome if rota else None

    origem = fields.Method("get_origem")
    destino = fields.Method("get_destino")

    def get_origem(self, obj):
        rota = _rota_da_viagem(obj)
        if rota:
            if rota.pontos_padrao and len(rota.pontos_padrao) > 0:
                primeiro_ponto = sorted(rota.pontos_padrao, key=lambda p: p.ordem)[0]
                if primeiro_ponto.ponto:
                    return primeiro_ponto.ponto.apelido
        return None

    def get_destino(self, obj):
        rota = _rota_da_viagem(obj)
        if rota:
            if rota.pontos_padrao and len(rota.pontos_padrao) > 0:
                ultimo_ponto = sorted(rota.pontos_padrao, key=lambda p: p.ordem)[-1]
                if ultimo_ponto.ponto:
                    return ultimo_ponto.ponto.apelido
        return None

    alunos_embarcados_count = fields.Method("get_alunos_embarcados_count")

    def get_alunos_embarcados_count(self, obj):
        """Counts only students the turnstile/geofencing recorded as boarded (embarcou=True)"""
        if obj.alunos_confirmados:
            return sum(1 for a in obj.alunos_confirmados if a.embarcou)
        return 0


class ViagemAgendaAlunoResponseSchema(BaseSchema):
    """
    Agenda payload for a student's upcoming trips.

    Expects Viagem.alunos_confirmados to be pre-loaded via contains_eager
    filtered to the requesting aluno (see get_proximas_viagens_aluno).
    """

    viagem_id = fields.Method("get_viagem_id")
    data = fields.Date()
    dia_semana = fields.Method("get_dia_semana")
    horario_saida = fields.Method("get_horario_saida")
    sentido = fields.Method("get_sentido")
    rota_id = fields.Method("get_rota_id")
    rota_nome = fields.Method("get_rota_nome")
    status_confirmacao = fields.Method("get_status_confirmacao")
    ponto_embarque_id = fields.Method("get_ponto_embarque_id")
    # Trip status and capacity — exposed so students can see bus occupancy
    status_viagem = fields.Method("get_status_viagem")
    alunos_confirmados_count = fields.Method("get_alunos_confirmados_count")
    total_alunos = fields.Method("get_total_alunos")

    def get_status_viagem(self, obj):
        if obj.status:
            return obj.status.name if hasattr(obj.status, "name") else str(obj.status)
        return "AGENDADA"

    def get_alunos_confirmados_count(self, obj):
        if obj.alunos_confirmados:
            return sum(1 for a in obj.alunos_confirmados if a.confirmacao)
        return 0

    def get_total_alunos(self, obj):
        """Total students subscribed to the route."""
        rota = _rota_da_viagem(obj)
        if rota:
            from app.models.rota import RotaAluno

            return RotaAluno.query.filter_by(rota_id=rota.id).count()
        return 0

    def _find_confirmacao(self, obj):
        # alunos_confirmados is pre-filtered to the requesting aluno by the
        # service query (contains_eager + outerjoin condition on aluno_id).
        records = obj.alunos_confirmados or []
        return records[0] if records else None

    def get_viagem_id(self, obj):
        return str(obj.id)

    def get_dia_semana(self, obj):
        dias_map = {0: "SEG", 1: "TER", 2: "QUA", 3: "QUI", 4: "SEX", 5: "SAB", 6: "DOM"}
        return dias_map.get(obj.data.weekday()) if obj.data else None

    def get_horario_saida(self, obj):
        return str(obj.horario_rota.horario_saida) if obj.horario_rota else None

    def get_sentido(self, obj):
        return obj.horario_rota.sentido.name if obj.horario_rota else None

    def get_rota_id(self, obj):
        rota = _rota_da_viagem(obj)
        return str(rota.id) if rota else None

    def get_rota_nome(self, obj):
        rota = _rota_da_viagem(obj)
        return rota.nome if rota else None

    def get_status_confirmacao(self, obj):
        c = self._find_confirmacao(obj)
        return bool(c.confirmacao) if c else False

    def get_ponto_embarque_id(self, obj):
        c = self._find_confirmacao(obj)
        return str(c.ponto_embarque_id) if (c and c.ponto_embarque_id) else None


# On-demand route declaration (RF-13)


class DeclaracaoTrajetoRequestSchema(BaseSchema):
    """RF-13: origin and destination among the circuit's fixed stops."""

    ponto_origem_id = fields.UUID(required=True)
    ponto_destino_id = fields.UUID(required=True)

    @validates_schema
    def validate_pontos(self, data: dict[str, Any], **kwargs) -> None:
        if data.get("ponto_origem_id") == data.get("ponto_destino_id"):
            raise MarshmallowValidationError(
                {"ponto_destino_id": ["A origem e o destino precisam ser pontos diferentes."]}
            )


class ViagemListResponseSchema(BaseSchema):
    items = fields.List(fields.Nested(ViagemResponseSchema))
    total = fields.Integer()


class ViagemAgendaAlunoListResponseSchema(BaseSchema):
    items = fields.List(fields.Nested(ViagemAgendaAlunoResponseSchema))
    total = fields.Integer()
