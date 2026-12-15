"""Ticket endpoint documentation models (políticas, concessões, movimentos, consumo, saldo)."""

from flask_restx import fields


def _list(api, name, item):
    return api.model(name, {"items": fields.List(fields.Nested(item)), "total": fields.Integer()})


def register_models(api):
    """Register ticket models with the API namespace."""

    regras = {
        "vigencia_inicio": fields.Date(description="Início da vigência"),
        "vigencia_fim": fields.Date(
            description="Fim da vigência (mandar no PUT encerra a política)"
        ),
        "teto": fields.Integer(description="Máximo de tickets acumulados (RECARGA)"),
        "recarga_quantidade": fields.Integer(description="Tickets por recarga (RECARGA)"),
        "recarga_intervalo_minutos": fields.Integer(description="Intervalo entre recargas"),
        "recarga_dias_semana": fields.List(
            fields.Integer, description="Dias da recarga, 0 = segunda ... 6 = domingo"
        ),
        "janela": fields.String(
            enum=["DIA", "SEMANA", "MES", "HORAS"], description="Janela (COTA)"
        ),
        "janela_horas": fields.Integer(description="Tamanho da janela HORAS"),
        "devolve_ao_finalizar": fields.Boolean(
            description="Devolve o ticket quando a viagem acaba"
        ),
        "no_show_penalidade": fields.Integer(description="Tickets tirados a cada no-show"),
        "cancelamento_prazo_horas": fields.Integer(
            description="Até quantas horas antes cancelar devolve o ticket"
        ),
        "antecedencia_min_horas": fields.Integer(description="Antecedência mínima para confirmar"),
        "antecedencia_max_dias": fields.Integer(description="Antecedência máxima para confirmar"),
        "rota_id": fields.String(description="Só viagens desta rota"),
        "sentido": fields.String(enum=["IDA", "VOLTA", "CIRCULAR"], description="Só este sentido"),
        "horario_de": fields.String(description="Só viagens a partir deste horário (HH:MM:SS)"),
        "horario_ate": fields.String(description="Só viagens até este horário (HH:MM:SS)"),
    }
    tipo = fields.String(enum=["RECARGA", "COTA", "ILIMITADO"], description="Tipo da política")

    politica_create_request = api.model(
        "PoliticaTicketCreateRequest",
        {
            "nome": fields.String(required=True, min_length=1, max_length=100),
            "tipo": fields.String(required=True, enum=["RECARGA", "COTA", "ILIMITADO"]),
            "grupo_id": fields.String(description="Alvo: grupo"),
            "usuario_id": fields.String(description="Alvo: pessoa. Sem os dois, a organização"),
            **regras,
        },
    )

    politica_update_request = api.model(
        "PoliticaTicketUpdateRequest",
        {"nome": fields.String(min_length=1, max_length=100), "tipo": tipo, **regras},
    )

    politica_response = api.model(
        "PoliticaTicketResponse",
        {
            "id": fields.String(description="UUID"),
            "nome": fields.String(),
            "tipo": tipo,
            "alvo": fields.String(enum=["ORGANIZACAO", "GRUPO", "PESSOA"]),
            "grupo_id": fields.String(),
            "usuario_id": fields.String(),
            **regras,
            "created_at": fields.DateTime(),
        },
    )

    concessao_request = api.model(
        "ConcessaoTicketRequest",
        {
            "politica_id": fields.String(required=True, description="UUID da política"),
            "usuario_id": fields.String(description="Uma pessoa"),
            "grupo_id": fields.String(description="Ou os membros atuais de um grupo"),
            "quantidade": fields.Integer(
                required=True, min=1, description="Tickets somados ao bônus"
            ),
            "motivo": fields.String(max_length=255),
        },
    )

    concessao_response = api.model(
        "ConcessaoTicketResponse",
        {
            "politica_id": fields.String(),
            "passageiros": fields.Integer(description="Quantos passageiros receberam"),
            "quantidade": fields.Integer(description="Tickets por passageiro"),
        },
    )

    movimento_response = api.model(
        "MovimentoTicketResponse",
        {
            "id": fields.String(),
            "usuario_id": fields.String(),
            "usuario_nome": fields.String(),
            "politica_id": fields.String(),
            "politica_nome": fields.String(),
            "viagem_id": fields.String(),
            "tipo": fields.String(enum=["GASTO", "DEVOLUCAO", "CONCESSAO", "NO_SHOW"]),
            "quantidade": fields.Integer(),
            "motivo": fields.String(),
            "criado_por": fields.String(description="UUID de quem concedeu"),
            "created_at": fields.DateTime(),
        },
    )

    contagens = {
        "gastos": fields.Integer(),
        "devolvidos": fields.Integer(),
        "concedidos": fields.Integer(),
        "no_shows": fields.Integer(),
        "penalidades": fields.Integer(),
        "consumo_liquido": fields.Integer(),
        "viagens": fields.Integer(),
    }
    consumo_politica_response = api.model(
        "ConsumoPoliticaResponse",
        {
            "politica_id": fields.String(description="Sem politica_id na consulta"),
            "usuario_id": fields.String(description="Com politica_id na consulta: o passageiro"),
            "nome": fields.String(description="Nome da política, ou do passageiro"),
            "alvo": fields.String(description="Sem politica_id na consulta"),
            "tipo": fields.String(description="Sem politica_id na consulta"),
            "passageiros": fields.Integer(description="Sem politica_id na consulta"),
            **contagens,
        },
    )

    saldo_response = api.model(
        "SaldoTicketResponse",
        {
            "politica_id": fields.String(),
            "nome": fields.String(),
            "tipo": fields.String(),
            "teto": fields.Integer(),
            "quantidade": fields.Integer(description="Saldo; null em ILIMITADO"),
            "bonus": fields.Integer(description="Tickets concedidos pelo gestor"),
            "proxima_recarga_em": fields.DateTime(),
            "rota_id": fields.String(),
            "sentido": fields.String(),
            "horario_de": fields.String(),
            "horario_ate": fields.String(),
        },
    )

    custo_request = api.model(
        "CustoViagemRequest",
        {"custo_tickets": fields.Integer(required=True, min=1, description="Tickets por viagem")},
    )

    custo_response = api.model(
        "CustoViagemResponse",
        {"id": fields.String(description="UUID da viagem"), "custo_tickets": fields.Integer()},
    )

    return {
        "politica_create_request": politica_create_request,
        "politica_update_request": politica_update_request,
        "politica_response": politica_response,
        "politica_list_response": _list(api, "PoliticaTicketListResponse", politica_response),
        "concessao_request": concessao_request,
        "concessao_response": concessao_response,
        "movimento_list_response": _list(api, "MovimentoTicketListResponse", movimento_response),
        "consumo_list_response": _list(api, "ConsumoTicketListResponse", consumo_politica_response),
        "saldo_list_response": _list(api, "SaldoTicketListResponse", saldo_response),
        "custo_request": custo_request,
        "custo_response": custo_response,
    }
