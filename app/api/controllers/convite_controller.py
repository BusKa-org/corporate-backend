from typing import Any

from flask import request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.api.contracts import convite_contract
from app.extensions import (
    limite_auth_por_email,
    limite_auth_por_token,
    limite_sensivel_por_email,
)
from app.schemas.convite_schema import (
    ConviteAceiteRequestSchema,
    ConviteListQuerySchema,
    ConviteResponseSchema,
    ConvitesCreateRequestSchema,
    PinSolicitarRequestSchema,
    PinValidarRequestSchema,
    SugestaoGruposQuerySchema,
)
from app.schemas.grupo_schema import GrupoResponseSchema
from app.services import convite_service, grupo_service

api = Namespace("convites", description="Convites de cadastro de passageiros")

# API contracts (Swagger documentation)
models = convite_contract.register_models(api)

# Validation schemas (Marshmallow)
convites_create_schema = ConvitesCreateRequestSchema()
convite_list_query_schema = ConviteListQuerySchema()
convite_aceite_schema = ConviteAceiteRequestSchema()
convite_response_schema = ConviteResponseSchema()
pin_solicitar_schema = PinSolicitarRequestSchema()
pin_validar_schema = PinValidarRequestSchema()
sugestao_grupos_query_schema = SugestaoGruposQuerySchema()
grupo_response_schema = GrupoResponseSchema()


@api.route("")
class ConviteListResource(Resource):
    @api.doc("listar_convites", responses={200: "Convites da organização", 403: "Não é gestor"})
    @api.param("estado", "PENDENTE, CONCLUIDO ou CANCELADO", _in="query")
    @api.response(200, "Success", models["convite_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """(Manager) Lists the organization's invites. Optional filter: ?estado="""
        filtros = convite_list_query_schema.load(request.args.to_dict())
        convites = convite_service.listar_convites(get_jwt_identity(), filtros["estado"])
        return {
            "items": convite_response_schema.dump(convites, many=True),
            "total": len(convites),
        }, 200

    @api.doc(
        "criar_convites",
        responses={200: "Resultado por linha", 400: "Lote inválido", 403: "Não é gestor"},
    )
    @api.expect(models["convites_create_request"])
    @api.response(200, "Success", models["convites_create_response"])
    @jwt_required()
    def post(self) -> tuple[dict[str, Any], int]:
        """(Manager) Invites by e-mail, up to 500 per call. Body: {"convites": [{"email", ...}]}"""
        payload = convites_create_schema.load(request.get_json(silent=True) or {})
        resultados = convite_service.criar_convites(get_jwt_identity(), payload["convites"])
        return {"resultados": resultados}, 200


@api.route("/sugestao-grupos")
class ConviteSugestaoGruposResource(Resource):
    @api.doc(
        "sugerir_grupos_do_convite",
        responses={200: "Grupos sugeridos", 400: "E-mail inválido", 403: "Não é gestor"},
    )
    @api.param("email", "E-mail do convidado", _in="query")
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """(Manager) Groups suggested for the e-mail's domain. Suggests only, writes nothing. ?email="""
        filtros = sugestao_grupos_query_schema.load(request.args.to_dict())
        grupos = grupo_service.sugerir_grupos(get_jwt_identity(), filtros["email"])
        return {"items": grupo_response_schema.dump(grupos, many=True), "total": len(grupos)}, 200


@api.route("/<string:convite_id>")
class ConviteResource(Resource):
    @api.doc(
        "cancelar_convite", responses={200: "Cancelado", 404: "Não encontrado", 409: "Não pendente"}
    )
    @jwt_required()
    def delete(self, convite_id: str) -> tuple[dict[str, str], int]:
        """(Manager) Cancels a pending invite"""
        convite_service.cancelar_convite(get_jwt_identity(), convite_id)
        return {"message": "Convite cancelado"}, 200


@api.route("/<string:convite_id>/reenviar")
class ConviteReenviarResource(Resource):
    @api.doc(
        "reenviar_convite", responses={200: "Reenviado", 404: "Não encontrado", 409: "Não pendente"}
    )
    @api.response(200, "Success", models["convite_response"])
    @jwt_required()
    def post(self, convite_id: str) -> tuple[dict[str, Any], int]:
        """(Manager) Resends a pending invite. The previous link stops working."""
        convite = convite_service.reenviar_convite(get_jwt_identity(), convite_id)
        return convite_response_schema.dump(convite), 200


@api.route("/aceite/<string:token>")
class ConviteAceiteResource(Resource):
    @api.doc(
        "consultar_convite",
        responses={200: "Dados do convite", 404: "Convite inválido ou expirado"},
    )
    @api.response(200, "Success", models["convite_dados_response"])
    @limite_auth_por_token
    def get(self, token: str) -> tuple[dict[str, Any], int]:
        """(Public) Data filled in by the manager and the fields still missing"""
        return convite_service.consultar_por_token(token), 200

    @api.doc(
        "concluir_convite",
        responses={
            201: "Cadastro concluído",
            400: "Dados inválidos",
            404: "Convite inválido ou expirado",
            409: "E-mail ou CPF já cadastrado",
        },
    )
    @api.expect(models["convite_aceite_request"])
    @limite_auth_por_token
    def post(self, token: str) -> tuple[dict[str, str], int]:
        """(Public) Completes sign-up: nome, cpf, telefone, instituicao_id, senha, accessibility"""
        payload = convite_aceite_schema.load(request.get_json(silent=True) or {})
        convite_service.concluir_convite(token, payload)
        return {"message": "Cadastro concluído. Entre com seu e-mail e senha."}, 201


@api.route("/pin")
class ConvitePinSolicitarResource(Resource):
    @api.doc("solicitar_pin_do_convite", responses={200: "Resposta igual para qualquer e-mail"})
    @api.expect(models["pin_solicitar_request"])
    @limite_auth_por_email
    def post(self) -> tuple[dict[str, str], int]:
        """(Public) Sends a 10-minute PIN to the e-mail, if it is enabled. Body: {"email"}"""
        payload = pin_solicitar_schema.load(request.get_json(silent=True) or {})
        convite_service.solicitar_pin(payload["email"])
        return {
            "message": "Se o e-mail estiver habilitado, enviamos um PIN válido por 10 minutos."
        }, 200


@api.route("/pin/validar")
class ConvitePinValidarResource(Resource):
    @api.doc(
        "validar_pin_do_convite", responses={200: "PIN correto", 400: "PIN inválido ou expirado"}
    )
    @api.expect(models["pin_validar_request"])
    @api.response(200, "Success", models["pin_validar_response"])
    @limite_sensivel_por_email
    def post(self) -> tuple[dict[str, str], int]:
        """(Public) Checks the PIN, returns the token for /aceite/<token>. Body: {"email", "pin"}"""
        payload = pin_validar_schema.load(request.get_json(silent=True) or {})
        token = convite_service.validar_pin(payload["email"], payload["pin"])
        return {"token": token}, 200
