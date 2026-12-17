"""Rota endpoint documentation models."""

from flask_restx import fields

from app.api.contracts.ponto_contract import register_models as register_ponto_models
from app.models.enum import TipoViagem

TIPOS_VIAGEM = [t.value for t in TipoViagem]
BUFFER_DESC = "SOB_DEMANDA: duração do buffer em minutos (1 até ROTA_BUFFER_MINUTOS_MAX)"
PRAZO_DESC = (
    "SOB_DEMANDA: prazo do motorista para iniciar, em minutos "
    "(1 até ROTA_PRAZO_INICIO_MINUTOS_MAX)"
)
DURACAO_DESC = (
    "Quanto tempo uma viagem ocupa motorista e veículo, em minutos (1 a 1440); "
    "null usa VIAGEM_DURACAO_PADRAO_MINUTOS"
)


def register_models(api):
    """Register rota models with the API namespace."""

    ponto_models = register_ponto_models(api)
    ponto_flat_response = ponto_models["ponto_flat_response"]

    rota_horario_create_request = api.model(
        "RotaHorarioCreateRequest",
        {
            "horario_saida": fields.String(required=True, description="Horário (HH:MM)"),
            "sentido": fields.String(required=True, description="IDA, VOLTA ou CIRCULAR"),
            "dias": fields.List(
                fields.String, required=True, description="Dias da semana (SEG, TER, ...)"
            ),
        },
    )

    rota_ponto_add_request = api.model(
        "RotaPontoAddRequest",
        {
            "ponto_id": fields.String(required=True, description="UUID do ponto"),
            "ordem": fields.Integer(required=True, description="Ordem na rota"),
        },
    )

    rota_pontos_add_request = api.model(
        "RotaPontosAddRequest",
        {
            "pontos": fields.List(
                fields.Nested(rota_ponto_add_request), required=True, description="Pontos da rota"
            ),
        },
    )

    rota_create_request = api.model(
        "RotaCreateRequest",
        {
            "nome": fields.String(required=True, description="Nome da rota"),
            "tipo": fields.String(enum=TIPOS_VIAGEM, description="Padrão: FIXA"),
            "buffer_minutos": fields.Integer(
                description=f"{BUFFER_DESC}, padrão ROTA_BUFFER_MINUTOS_PADRAO"
            ),
            "prazo_inicio_minutos": fields.Integer(
                description=f"{PRAZO_DESC}, padrão ROTA_PRAZO_INICIO_MINUTOS_PADRAO"
            ),
            "duracao_estimada_minutos": fields.Integer(description=DURACAO_DESC),
            "motorista_padrao_id": fields.String(description="UUID do motorista padrão"),
            "veiculo_padrao_id": fields.String(description="UUID do veículo padrão"),
            "pontos": fields.List(
                fields.Nested(rota_ponto_add_request), description="Pontos da rota"
            ),
            "horarios": fields.List(
                fields.Nested(rota_horario_create_request), description="Grade de horários"
            ),
        },
    )

    rota_update_request = api.model(
        "RotaUpdateRequest",
        {
            "nome": fields.String(description="Nome da rota"),
            "tipo": fields.String(
                enum=TIPOS_VIAGEM,
                description="Não pode ser alterado: só o tipo atual é aceito (outro valor dá 400)",
            ),
            "buffer_minutos": fields.Integer(description=BUFFER_DESC),
            "prazo_inicio_minutos": fields.Integer(description=PRAZO_DESC),
            "duracao_estimada_minutos": fields.Integer(description=DURACAO_DESC),
            "motorista_padrao_id": fields.String(
                description="UUID do motorista padrão (null remove)"
            ),
            "veiculo_padrao_id": fields.String(description="UUID do veículo padrão (null remove)"),
            "ligada": fields.Boolean(
                description="Liga ou desliga a rota; desligada não aceita novas viagens"
            ),
        },
    )

    rota_response = api.model(
        "RotaResponse",
        {
            "id": fields.String(description="UUID"),
            "nome": fields.String(description="Nome"),
            "tipo": fields.String(enum=TIPOS_VIAGEM),
            "buffer_minutos": fields.Integer(description=BUFFER_DESC),
            "prazo_inicio_minutos": fields.Integer(description=PRAZO_DESC),
            "duracao_estimada_minutos": fields.Integer(description=DURACAO_DESC),
            "ligada": fields.Boolean(description="Rota ligada (aceita novas viagens)"),
            "motorista_id": fields.String(description="UUID do motorista padrão"),
            "veiculo_id": fields.String(description="UUID do veículo padrão"),
            "organizacao_id": fields.String(description="UUID da organização"),
            "municipio_nome": fields.String(description="Nome do município"),
            "municipio_uf": fields.String(description="UF do município"),
        },
    )

    rota_list_response = api.model(
        "RotaListResponse",
        {
            "items": fields.List(fields.Nested(rota_response)),
            "total": fields.Integer(description="Total de rotas"),
        },
    )

    rota_horario_response = api.model(
        "RotaHorarioResponse",
        {
            "id": fields.String(description="UUID"),
            "horario_saida": fields.String(description="Horário"),
            "sentido": fields.String(description="Sentido"),
            "dias": fields.List(fields.String, description="Dias"),
        },
    )

    rota_horario_list_response = api.model(
        "RotaHorarioListResponse",
        {
            "items": fields.List(fields.Nested(rota_horario_response)),
            "total": fields.Integer(description="Total de horários"),
        },
    )

    rota_ponto_list_response = api.model(
        "RotaPontoListResponse",
        {
            "items": fields.List(fields.Nested(ponto_flat_response)),
            "total": fields.Integer(description="Total de pontos"),
        },
    )

    rota_detail_response = api.model(
        "RotaDetailResponse",
        {
            **rota_response,
            "pontos": fields.List(fields.Nested(ponto_flat_response)),
            "horarios": fields.List(fields.Nested(rota_horario_response)),
        },
    )

    return {
        "rota_create_request": rota_create_request,
        "rota_response": rota_response,
        "rota_update_request": rota_update_request,
        "rota_horario_create_request": rota_horario_create_request,
        "rota_horario_response": rota_horario_response,
        "rota_horario_list_response": rota_horario_list_response,
        "rota_ponto_add_request": rota_ponto_add_request,
        "rota_ponto_list_response": rota_ponto_list_response,
        "rota_pontos_add_request": rota_pontos_add_request,
        "rota_list_response": rota_list_response,
        "rota_detail_response": rota_detail_response,
    }
