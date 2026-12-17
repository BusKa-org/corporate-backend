from typing import Any

from buska_core.responses import list_envelope
from flask import request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.api.contracts import onibus_contract
from app.schemas.onibus_schema import (
    OnibusCreateRequestSchema,
    OnibusListResponseSchema,
    OnibusResponseSchema,
    OnibusUpdateRequestSchema,
)
from app.services import onibus_service

api = Namespace("onibus", description="Gerenciamento da Frota")

# API contracts (Swagger documentation)
models = onibus_contract.register_models(api)

# Validation schemas (Marshmallow)
onibus_create_request_schema = OnibusCreateRequestSchema()
onibus_update_request_schema = OnibusUpdateRequestSchema()
onibus_response_schema = OnibusResponseSchema()
onibus_list_response_schema = OnibusListResponseSchema()


@api.route("/")
class OnibusListResource(Resource):
    @api.doc("list_onibus")
    @api.response(200, "Success", models["onibus_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """Lists the organization's fleet"""
        current_user_id = get_jwt_identity()
        onibus_list = onibus_service.list_all(current_user_id)
        return (
            onibus_list_response_schema.dump(list_envelope(onibus_list)),
            200,
        )

    @api.doc("create_onibus")
    @api.expect(models["onibus_create_request"])
    @api.response(201, "Created", models["onibus_response"])
    @jwt_required()
    def post(self) -> tuple[dict[str, Any], int]:
        """Registers a new bus"""
        current_user_id = get_jwt_identity()
        data = request.get_json(silent=True) or {}
        payload = onibus_create_request_schema.load(data)
        onibus = onibus_service.create_onibus(current_user_id, payload)
        return onibus_response_schema.dump(onibus), 201


@api.route("/<string:id>")
class OnibusResource(Resource):
    @api.doc("get_onibus")
    @api.response(200, "Success", models["onibus_response"])
    @jwt_required()
    def get(self, id: str) -> tuple[dict[str, Any], int]:
        """Bus details"""
        current_user_id = get_jwt_identity()
        onibus = onibus_service.get_by_id(current_user_id, id)
        return onibus_response_schema.dump(onibus), 200

    @api.doc("update_onibus")
    @api.expect(models["onibus_update_request"])
    @api.response(200, "Updated", models["onibus_response"])
    @jwt_required()
    def patch(self, id: str) -> tuple[dict[str, Any], int]:
        """Updates a bus"""
        current_user_id = get_jwt_identity()
        data = request.get_json(silent=True) or {}
        payload = onibus_update_request_schema.load(data)
        onibus = onibus_service.update_onibus(current_user_id, id, payload)
        return onibus_response_schema.dump(onibus), 200

    @api.doc("delete_onibus")
    @jwt_required()
    def delete(self, id: str) -> tuple[dict[str, Any], int]:
        """Removes a bus"""
        current_user_id = get_jwt_identity()
        onibus_service.delete_onibus(current_user_id, id)
        return {"message": "Ônibus removido com sucesso"}, 200
