from typing import Any

from flask import request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.api.contracts import grupo_contract
from app.schemas.grupo_schema import (
    GrupoCreateRequestSchema,
    GrupoResponseSchema,
    GrupoUpdateRequestSchema,
    MembroAddRequestSchema,
    MembroResponseSchema,
    RegraEmailCreateRequestSchema,
    RegraEmailResponseSchema,
)
from app.services import grupo_service

api = Namespace("grupos", description="Grupos de passageiros")

# API contracts (Swagger documentation)
models = grupo_contract.register_models(api)

# Validation schemas (Marshmallow)
grupo_create_schema = GrupoCreateRequestSchema()
grupo_update_schema = GrupoUpdateRequestSchema()
membro_add_schema = MembroAddRequestSchema()
grupo_response_schema = GrupoResponseSchema()
membro_response_schema = MembroResponseSchema()
regra_create_schema = RegraEmailCreateRequestSchema()
regra_response_schema = RegraEmailResponseSchema()


@api.route("")
class GrupoListResource(Resource):
    @api.doc("listar_grupos", responses={200: "Grupos da organização", 403: "Não é gestor"})
    @api.response(200, "Success", models["grupo_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """(Manager) Lists the organization's groups"""
        grupos = grupo_service.listar_grupos(get_jwt_identity())
        return {"items": grupo_response_schema.dump(grupos, many=True), "total": len(grupos)}, 200

    @api.doc(
        "criar_grupo",
        responses={201: "Grupo criado", 400: "Dados inválidos", 409: "Nome já usado"},
    )
    @api.expect(models["grupo_create_request"])
    @api.response(201, "Created", models["grupo_response"])
    @jwt_required()
    def post(self) -> tuple[dict[str, Any], int]:
        """(Manager) Creates a group. Body: nome, descricao?, data_inicio?, data_fim?, grupo_pai_id?"""
        payload = grupo_create_schema.load(request.get_json(silent=True) or {})
        grupo = grupo_service.criar_grupo(get_jwt_identity(), payload)
        return grupo_response_schema.dump(grupo), 201


@api.route("/<string:grupo_id>")
class GrupoResource(Resource):
    @api.doc(
        "atualizar_grupo",
        responses={200: "Grupo atualizado", 404: "Não encontrado", 409: "Nome já usado"},
    )
    @api.expect(models["grupo_update_request"])
    @api.response(200, "Success", models["grupo_response"])
    @jwt_required()
    def put(self, grupo_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) Updates only the fields sent. End or renew by sending data_fim."""
        payload = grupo_update_schema.load(request.get_json(silent=True) or {})
        grupo = grupo_service.atualizar_grupo(get_jwt_identity(), grupo_id, payload)
        return grupo_response_schema.dump(grupo), 200

    @api.doc(
        "apagar_grupo",
        responses={200: "Apagado", 404: "Não encontrado", 409: "Tem subgrupos"},
    )
    @jwt_required()
    def delete(self, grupo_id: str) -> tuple[dict[str, str], int]:
        """(Manager) Deletes the group and its membership history"""
        grupo_service.apagar_grupo(get_jwt_identity(), grupo_id)
        return {"message": "Grupo apagado"}, 200


@api.route("/<string:grupo_id>/membros")
class GrupoMembrosResource(Resource):
    @api.doc("listar_membros_do_grupo", responses={200: "Vínculos do grupo"})
    @api.response(200, "Success", models["membro_list_response"])
    @jwt_required()
    def get(self, grupo_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) Group and subgroup memberships, current and past, with trips in the period"""
        membros = grupo_service.listar_membros(get_jwt_identity(), grupo_id)
        return {
            "items": membro_response_schema.dump(membros, many=True),
            "total": len(membros),
        }, 200

    @api.doc(
        "adicionar_membro_ao_grupo",
        responses={
            201: "Membro adicionado",
            404: "Não encontrado",
            409: "Já é membro ou grupo encerrado",
        },
    )
    @api.expect(models["membro_add_request"])
    @jwt_required()
    def post(self, grupo_id: str) -> tuple[dict[str, str], int]:
        """(Manager) Adds a passenger to the group. Body: {"usuario_id"}"""
        payload = membro_add_schema.load(request.get_json(silent=True) or {})
        grupo_service.adicionar_membro(get_jwt_identity(), grupo_id, payload["usuario_id"])
        return {"message": "Membro adicionado"}, 201


@api.route("/<string:grupo_id>/membros/<string:usuario_id>")
class GrupoMembroResource(Resource):
    @api.doc("remover_membro_do_grupo", responses={200: "Removido", 404: "Não participa do grupo"})
    @jwt_required()
    def delete(self, grupo_id: str, usuario_id: str) -> tuple[dict[str, str], int]:
        """(Manager) Closes the passenger's membership. History is kept."""
        grupo_service.remover_membro(get_jwt_identity(), grupo_id, usuario_id)
        return {"message": "Membro removido"}, 200


@api.route("/<string:grupo_id>/regras-email")
class GrupoRegrasEmailResource(Resource):
    @api.doc("listar_regras_email_do_grupo", responses={200: "Domínios que sugerem este grupo"})
    @api.response(200, "Success", models["regra_email_list_response"])
    @jwt_required()
    def get(self, grupo_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) E-mail domains that suggest this group on invitations"""
        regras = grupo_service.listar_regras_email(get_jwt_identity(), grupo_id)
        return {"items": regra_response_schema.dump(regras, many=True), "total": len(regras)}, 200

    @api.doc(
        "criar_regra_email_do_grupo",
        responses={201: "Regra criada", 400: "Domínio inválido", 409: "Domínio já cadastrado"},
    )
    @api.expect(models["regra_email_create_request"])
    @api.response(201, "Created", models["regra_email_response"])
    @jwt_required()
    def post(self, grupo_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) Adds a domain that suggests this group. Body: {"dominio": "@nubank.com"}"""
        payload = regra_create_schema.load(request.get_json(silent=True) or {})
        regra = grupo_service.criar_regra_email(get_jwt_identity(), grupo_id, payload)
        return regra_response_schema.dump(regra), 201


@api.route("/<string:grupo_id>/regras-email/<string:regra_id>")
class GrupoRegraEmailResource(Resource):
    @api.doc("apagar_regra_email_do_grupo", responses={200: "Apagada", 404: "Não encontrada"})
    @jwt_required()
    def delete(self, grupo_id: str, regra_id: str) -> tuple[dict[str, str], int]:
        """(Manager) Deletes the rule. Invitations already sent are unchanged."""
        grupo_service.apagar_regra_email(get_jwt_identity(), grupo_id, regra_id)
        return {"message": "Regra apagada"}, 200
