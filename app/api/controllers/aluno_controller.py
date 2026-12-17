from typing import Any

from flask import Response, request, send_file
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource, reqparse
from werkzeug.datastructures import FileStorage

from app.api.contracts import aluno_contract, ticket_contract
from app.core.exceptions import ValidationError
from app.schemas.aluno_schema import (
    AlunoListResponseSchema,
    AlunoMeUpdateRequestSchema,
    AlunoResponseSchema,
)
from app.schemas.projeto_schema import AlunoProjetoRequestSchema
from app.schemas.ticket_schema import (
    MovimentoTicketResponseSchema,
    SaldoTicketResponseSchema,
    limite_da_requisicao,
)
from app.schemas.user_schema import UserStatusQuerySchema
from app.services import aluno_service, conta_service, projeto_service, ticket_service

api = Namespace("alunos", description="Área do Aluno (App)")

# API contracts (Swagger documentation)
models = aluno_contract.register_models(api)
ticket_models = ticket_contract.register_models(api)

# Validation schemas (Marshmallow)
me_update_schema = AlunoMeUpdateRequestSchema()
aluno_response_schema = AlunoResponseSchema()
aluno_list_response_schema = AlunoListResponseSchema()
saldo_ticket_response_schema = SaldoTicketResponseSchema()
movimento_ticket_response_schema = MovimentoTicketResponseSchema()
aluno_projeto_request_schema = AlunoProjetoRequestSchema()
user_status_query_schema = UserStatusQuerySchema()

foto_upload_parser = reqparse.RequestParser()
foto_upload_parser.add_argument(
    "foto", location="files", type=FileStorage, required=True, help="JPEG, PNG ou WEBP"
)


@api.route("/me")
class AlunoMeResource(Resource):
    @api.doc("aluno_profile")
    @api.expect(models["me_update_request"])
    @api.response(200, "Success", models["aluno_response"])
    @jwt_required()
    def put(self) -> tuple[dict[str, Any], int]:
        """Student updates their profile (personal data + address)"""
        user_id = get_jwt_identity()
        data = request.get_json(silent=True) or {}
        payload = me_update_schema.load(data)

        aluno = aluno_service.update_me(user_id, payload)
        return aluno_response_schema.dump(aluno), 200


@api.route("/me/foto")
class AlunoMeFotoResource(Resource):
    @api.doc("aluno_upload_foto")
    @api.expect(foto_upload_parser)
    @api.response(200, "Success", models["aluno_response"])
    @jwt_required()
    def put(self) -> tuple[dict[str, Any], int]:
        """Student uploads their own photo (multipart, field `foto`)"""
        user_id = get_jwt_identity()
        arquivo = request.files.get("foto")
        if arquivo is None:
            raise ValidationError("Envie a foto no campo 'foto' (multipart/form-data)")

        aluno = aluno_service.salvar_foto(user_id, arquivo.stream)
        return aluno_response_schema.dump(aluno), 200


@api.route("/<string:aluno_id>/foto")
class AlunoFotoResource(Resource):
    @api.doc("get_aluno_foto")
    @api.produces(["image/jpeg", "image/png", "image/webp"])
    @jwt_required()
    def get(self, aluno_id: str) -> Response:
        """Student photo (the student, the organization's manager, or the trip's driver)"""
        user_id = get_jwt_identity()
        caminho, tipo = aluno_service.buscar_foto(user_id, aluno_id)
        return send_file(caminho, mimetype=tipo, max_age=0)


@api.route("/")
class AlunoListResource(Resource):
    @api.doc("list_alunos_gestor")
    @api.param("status", "Filter by status (PENDING_APPROVAL, ACTIVE, ...)", _in="query")
    @api.param("projeto_id", "Filtra pelo projeto (UUID de um projeto da organização)", _in="query")
    @api.response(200, "Success", models["aluno_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Manager lists registered students"""
        user_id = get_jwt_identity()
        filtros = user_status_query_schema.load(request.args.to_dict())
        alunos = aluno_service.list_alunos_gestor(
            user_id,
            status=filtros["status"],
            projeto_id=request.args.get("projeto_id"),
            args=request.args,
        )
        return (
            aluno_list_response_schema.dump(
                {
                    "items": alunos,
                    "total": len(alunos),
                }
            ),
            200,
        )


@api.route("/<string:aluno_id>")
class AlunoDetailResource(Resource):
    @api.doc("get_aluno_detail")
    @api.response(200, "Success", models["aluno_response"])
    @jwt_required()
    def get(self, aluno_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) Gets a student's full details"""
        gestor_id = get_jwt_identity()
        aluno = aluno_service.get_aluno_by_id(gestor_id, aluno_id)
        return aluno_response_schema.dump(aluno), 200

    @api.doc(
        "update_aluno_gestor",
        responses={400: "Dados inválidos", 403: "Não é gestor ativo", 404: "Aluno não encontrado"},
    )
    @api.expect(models["me_update_request"])
    @api.response(200, "Success", models["aluno_response"])
    @jwt_required()
    def put(self, aluno_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) Edits a student's profile, same fields as PUT /me"""
        payload = me_update_schema.load(request.get_json(silent=True) or {})
        aluno = aluno_service.update_aluno_gestor(get_jwt_identity(), aluno_id, payload)
        return aluno_response_schema.dump(aluno), 200

    @api.doc(
        "delete_aluno_gestor",
        responses={
            200: "Passageiro removido",
            403: "Não é gestor ativo",
            404: "Aluno não encontrado ou já removido",
            409: "Viagem em andamento",
        },
    )
    @jwt_required()
    def delete(self, aluno_id: str) -> tuple[dict[str, str], int]:
        """(Manager) Removes a student: deletes and anonymizes data like self-deletion (RF-20)"""
        conta_service.excluir_passageiro(get_jwt_identity(), aluno_id)
        return {"message": "Passageiro removido com sucesso"}, 200


@api.route("/me/tickets")
class AlunoMeTicketsResource(Resource):
    @api.doc("aluno_tickets", responses={200: "Saldo por política vigente"})
    @api.response(200, "Success", ticket_models["saldo_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Saldo de tickets do passageiro, uma linha por política vigente"""
        saldos = ticket_service.listar_saldos_do_aluno(get_jwt_identity())
        return {
            "items": saldo_ticket_response_schema.dump(saldos, many=True),
            "total": len(saldos),
        }, 200


@api.route("/me/tickets/movimentos")
class AlunoMeTicketsMovimentosResource(Resource):
    @api.doc("aluno_tickets_movimentos", params={"limite": "Máximo de linhas (padrão 100)"})
    @api.response(200, "Success", ticket_models["movimento_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Histórico de tickets do passageiro, do mais novo ao mais velho"""
        linhas = ticket_service.listar_movimentos_do_aluno(
            get_jwt_identity(), limite_da_requisicao()
        )
        return {
            "items": movimento_ticket_response_schema.dump(linhas, many=True),
            "total": len(linhas),
        }, 200


@api.route("/<string:aluno_id>/tickets")
class AlunoTicketsResource(Resource):
    @api.doc(
        "get_aluno_tickets",
        responses={200: "Saldo por política vigente", 403: "Não é gestor", 404: "Não encontrado"},
    )
    @api.response(200, "Success", ticket_models["saldo_list_response"])
    @jwt_required()
    def get(self, aluno_id: str) -> tuple[dict[str, Any], int]:
        """(Gestor) Saldo de tickets de um passageiro da organização"""
        saldos = ticket_service.listar_saldos_do_passageiro(get_jwt_identity(), aluno_id)
        return {
            "items": saldo_ticket_response_schema.dump(saldos, many=True),
            "total": len(saldos),
        }, 200


@api.route("/<string:aluno_id>/tickets/movimentos")
class AlunoTicketsMovimentosResource(Resource):
    @api.doc(
        "get_aluno_tickets_movimentos",
        params={"limite": "Máximo de linhas (padrão 100)"},
        responses={403: "Não é gestor", 404: "Não encontrado"},
    )
    @api.response(200, "Success", ticket_models["movimento_list_response"])
    @jwt_required()
    def get(self, aluno_id: str) -> tuple[dict[str, Any], int]:
        """(Gestor) Histórico de tickets de um passageiro da organização"""
        linhas = ticket_service.listar_movimentos_do_passageiro(
            get_jwt_identity(), aluno_id, limite_da_requisicao()
        )
        return {
            "items": movimento_ticket_response_schema.dump(linhas, many=True),
            "total": len(linhas),
        }, 200


@api.route("/<string:aluno_id>/projeto")
class AlunoProjetoResource(Resource):
    @api.doc(
        "set_aluno_projeto",
        responses={
            400: "Dados inválidos ou projeto desativado",
            403: "Não é gestor ativo",
            404: "Aluno ou projeto não encontrado na organização",
        },
    )
    @api.expect(models["aluno_projeto_request"])
    @api.response(200, "Success", models["aluno_response"])
    @jwt_required()
    def put(self, aluno_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) Assigns the student to a project, or removes them with null"""
        payload = aluno_projeto_request_schema.load(request.get_json(silent=True) or {})
        aluno = projeto_service.definir_projeto_do_aluno(
            get_jwt_identity(), aluno_id, payload["projeto_id"]
        )
        return aluno_response_schema.dump(aluno), 200
