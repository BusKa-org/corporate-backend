"""Grupo endpoint documentation models."""

from flask_restx import fields


def register_models(api):
    """Register grupo models with the API namespace."""

    grupo_create_request = api.model(
        "GrupoCreateRequest",
        {
            "nome": fields.String(
                required=True,
                min_length=1,
                max_length=100,
                description="Nome do grupo, único na organização",
            ),
            "descricao": fields.String(max_length=255, description="Descrição"),
            "data_inicio": fields.Date(description="Início do grupo (opcional)"),
            "data_fim": fields.Date(description="Fim do grupo; sem data, vale até ser encerrado"),
            "grupo_pai_id": fields.String(description="UUID de um grupo raiz (um nível só)"),
        },
    )

    grupo_update_request = api.model(
        "GrupoUpdateRequest",
        {
            "nome": fields.String(min_length=1, max_length=100, description="Novo nome"),
            "descricao": fields.String(max_length=255, description="Descrição"),
            "data_inicio": fields.Date(description="Início do grupo"),
            "data_fim": fields.Date(description="Encerra ou renova o grupo; null reabre"),
            "grupo_pai_id": fields.String(description="UUID de um grupo raiz; null tira o pai"),
        },
    )

    grupo_response = api.model(
        "GrupoResponse",
        {
            "id": fields.String(description="UUID"),
            "grupo_pai_id": fields.String(description="UUID do grupo pai"),
            "nome": fields.String(description="Nome"),
            "descricao": fields.String(description="Descrição"),
            "data_inicio": fields.Date(description="Início do grupo"),
            "data_fim": fields.Date(description="Fim do grupo"),
            "ativo": fields.Boolean(description="Já começou e não foi encerrado"),
            "created_at": fields.DateTime(description="Data de criação"),
        },
    )

    grupo_list_response = api.model(
        "GrupoListResponse",
        {
            "items": fields.List(fields.Nested(grupo_response)),
            "total": fields.Integer(description="Total de grupos"),
        },
    )

    membro_add_request = api.model(
        "MembroAddRequest",
        {"usuario_id": fields.String(required=True, description="UUID do passageiro")},
    )

    membro_response = api.model(
        "MembroResponse",
        {
            "grupo_id": fields.String(description="UUID do grupo do vínculo (pode ser subgrupo)"),
            "grupo_nome": fields.String(description="Nome do grupo do vínculo"),
            "usuario_id": fields.String(description="UUID do passageiro"),
            "nome": fields.String(description="Nome do passageiro"),
            "data_inicio": fields.Date(description="Entrada no grupo"),
            "data_fim": fields.Date(description="Saída do grupo; null se ainda participa"),
            "atual": fields.Boolean(description="Vínculo aberto em grupo não encerrado"),
            "viagens_confirmadas": fields.Integer(description="Viagens não canceladas no período"),
            "viagens_finalizadas": fields.Integer(description="Viagens finalizadas no período"),
            "viagens_com_presenca": fields.Integer(description="Viagens com embarque registrado"),
        },
    )

    membro_list_response = api.model(
        "MembroListResponse",
        {
            "items": fields.List(fields.Nested(membro_response)),
            "total": fields.Integer(description="Total de vínculos"),
        },
    )

    regra_email_create_request = api.model(
        "RegraEmailCreateRequest",
        {
            "dominio": fields.String(
                required=True, description="Domínio de e-mail, com ou sem @. Ex.: nubank.com"
            ),
        },
    )

    regra_email_response = api.model(
        "RegraEmailResponse",
        {
            "id": fields.String(description="UUID"),
            "dominio": fields.String(description="Domínio em minúsculas, sem @"),
            "created_at": fields.DateTime(description="Data de criação"),
        },
    )

    regra_email_list_response = api.model(
        "RegraEmailListResponse",
        {
            "items": fields.List(fields.Nested(regra_email_response)),
            "total": fields.Integer(description="Total de regras"),
        },
    )

    return {
        "grupo_create_request": grupo_create_request,
        "grupo_update_request": grupo_update_request,
        "grupo_response": grupo_response,
        "grupo_list_response": grupo_list_response,
        "membro_add_request": membro_add_request,
        "membro_list_response": membro_list_response,
        "regra_email_create_request": regra_email_create_request,
        "regra_email_response": regra_email_response,
        "regra_email_list_response": regra_email_list_response,
    }
