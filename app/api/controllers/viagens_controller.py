from typing import Any
from uuid import UUID

from flask import request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.api.contracts import (
    credencial_embarque_contract,
    ponto_contract,
    solicitacao_contract,
    ticket_contract,
    viagem_contract,
)
from app.api.contracts.viagem_parsers import parsers
from app.extensions import limite_tempo_real
from app.schemas.credencial_embarque_schema import CredencialEmbarqueResponseSchema
from app.schemas.ponto_schema import (
    PontoFlatListResponseSchema,
)
from app.schemas.solicitacao_schema import SolicitacaoResponseSchema
from app.schemas.ticket_schema import CustoViagemRequestSchema
from app.schemas.viagem_schema import (
    DeclaracaoTrajetoRequestSchema,
    LocalizacaoRequestSchema,
    MessageResponseSchema,
    ViagemAcaoRequestSchema,
    ViagemAgendaAlunoListResponseSchema,
    ViagemAlunoConfirmacaoResponseSchema,
    ViagemCancelarRequestSchema,
    ViagemConfirmacaoRequestSchema,
    ViagemCreateRequestSchema,
    ViagemListQuerySchema,
    ViagemListResponseSchema,
    ViagemResponseSchema,
)
from app.services import (
    buffer_service,
    credencial_embarque_service,
    solicitacoes_service,
    viagens_service,
)
from app.services.consentimento_service import exige_consentimento

api = Namespace("viagens", description="Execução de Viagens")

# API contracts (Swagger documentation)
ponto_models = ponto_contract.register_models(api)
credencial_embarque_models = credencial_embarque_contract.register_models(api)
solicitacao_models = solicitacao_contract.register_models(api)
models = viagem_contract.register_models(api)
ticket_models = ticket_contract.register_models(api)

# Validation schemas (Marshmallow)
viagem_response_schema = ViagemResponseSchema()
viagem_list_response_schema = ViagemListResponseSchema()

viagem_create_request_schema = ViagemCreateRequestSchema()
custo_viagem_request_schema = CustoViagemRequestSchema()
viagem_confirmacao_request_schema = ViagemConfirmacaoRequestSchema()
viagem_acao_request_schema = ViagemAcaoRequestSchema()
viagem_cancelar_request_schema = ViagemCancelarRequestSchema()

viagem_list_query_schema = ViagemListQuerySchema()

message_response_schema = MessageResponseSchema()
viagem_aluno_confirmacao_response_schema = ViagemAlunoConfirmacaoResponseSchema()
viagem_agenda_aluno_list_response_schema = ViagemAgendaAlunoListResponseSchema()

ponto_flat_list_response_schema = PontoFlatListResponseSchema()
credencial_embarque_response_schema = CredencialEmbarqueResponseSchema()
solicitacao_response_schema = SolicitacaoResponseSchema()

declaracao_trajeto_request_schema = DeclaracaoTrajetoRequestSchema()
localizacao_request_schema = LocalizacaoRequestSchema()


@api.route("/<uuid:id>/declaracao")
class ViagemDeclaracaoResource(Resource):
    @api.doc(
        "declarar_trajeto",
        responses={
            200: "Trajeto aceito",
            400: "Viagem fora do buffer ou pontos inválidos",
            409: "Sem lugar no trecho",
        },
    )
    @api.expect(models["declaracao_trajeto_request"])
    @api.response(200, "Trajeto aceito", solicitacao_models["solicitacao_response"])
    @jwt_required()
    @exige_consentimento
    def post(self, id: UUID) -> tuple[dict[str, Any], int]:
        """(Student) Declares origin and destination during the buffer (RF-13/RF-14)"""
        payload = declaracao_trajeto_request_schema.load(request.get_json(silent=True) or {})
        solicitacao = solicitacoes_service.declarar_trajeto(get_jwt_identity(), str(id), payload)
        return solicitacao_response_schema.dump(solicitacao), 200


@api.route("/aluno/agenda")
class AlunoAgendaResource(Resource):
    @api.doc("list_viagens_aluno")
    @api.response(200, "Success", models["viagem_agenda_aluno_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        user_id = get_jwt_identity()
        agenda = viagens_service.get_proximas_viagens_aluno(user_id)
        return (
            viagem_agenda_aluno_list_response_schema.dump(
                {
                    "items": agenda,
                    "total": len(agenda),
                }
            ),
            200,
        )


@api.route("/<uuid:id>/pontos-embarque")
class ViagemPontosResource(Resource):
    @api.doc("list_pontos_embarque_viagem")
    @api.response(200, "Success", ponto_models["ponto_flat_list_response"])
    @jwt_required()
    def get(self, id: UUID) -> tuple[dict[str, Any], int]:
        """Lists all boarding stops available for this trip."""
        user_id = get_jwt_identity()
        pontos = viagens_service.listar_pontos_embarque(user_id, str(id))
        return (
            ponto_flat_list_response_schema.dump(
                {
                    "items": pontos,
                    "total": len(pontos),
                }
            ),
            200,
        )


@api.route("/<uuid:id>/credencial-embarque")
class ViagemCredencialEmbarqueResource(Resource):
    @api.doc("get_credencial_embarque_viagem")
    @api.response(200, "Success", credencial_embarque_models["credencial_embarque_response"])
    @jwt_required()
    @exige_consentimento
    def get(self, id: UUID) -> tuple[dict[str, Any], int]:
        """Returns the authenticated student's boarding QR for this trip."""
        user_id = get_jwt_identity()
        credencial = credencial_embarque_service.buscar_credencial_do_aluno(user_id, str(id))
        return credencial_embarque_response_schema.dump(credencial), 200


@api.route("/<uuid:id>/confirmacao")
class ViagemConfirmacaoResource(Resource):
    @api.doc("confirmar_presenca")
    @api.expect(models["viagem_confirmacao_request"])
    @api.response(200, "Success", models["viagem_aluno_confirmacao_response"])
    @jwt_required()
    @exige_consentimento
    def put(self, id: UUID) -> tuple[dict[str, Any], int]:
        user_id = get_jwt_identity()
        data = request.get_json(silent=True) or {}
        payload = viagem_confirmacao_request_schema.load(data)
        result = viagens_service.confirmar_presenca_aluno(user_id, str(id), payload)
        return viagem_aluno_confirmacao_response_schema.dump(result), 200


@api.route("/")
class ViagemListResource(Resource):
    @api.doc("list_all_viagens")
    @api.expect(parsers["viagem_list"])
    @api.response(200, "Success", models["viagem_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        user_id = get_jwt_identity()
        filters = viagem_list_query_schema.load(request.args.to_dict())
        viagens = viagens_service.list_viagens_gestor(user_id, filters)
        return (
            viagem_list_response_schema.dump(
                {
                    "items": viagens,
                    "total": len(viagens),
                }
            ),
            200,
        )

    @api.doc("create_viagem")
    @api.expect(models["viagem_create_request"])
    @api.response(201, "Created", models["viagem_response"])
    @jwt_required()
    def post(self) -> tuple[dict[str, Any], int]:
        user_id = get_jwt_identity()
        data = request.get_json(silent=True) or {}
        payload = viagem_create_request_schema.load(data)
        viagem = viagens_service.gerar_viagem(user_id, payload)
        return viagem_response_schema.dump(viagem), 201


@api.route("/<uuid:id>")
class ViagemResource(Resource):
    @api.doc("get_viagem")
    @api.response(200, "Success", models["viagem_response"])
    @jwt_required()
    def get(self, id: UUID) -> tuple[dict[str, Any], int]:
        """Gets one trip of the manager's organization (Manager)"""
        user_id = get_jwt_identity()
        viagem = viagens_service.obter_viagem_gestor(user_id, str(id))
        return viagem_response_schema.dump(viagem), 200


@api.route("/minhas")
class MinhasViagensResource(Resource):
    @api.doc("list_my_viagens")
    @api.response(200, "Success", models["viagem_list_response"])
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        user_id = get_jwt_identity()
        viagens = viagens_service.list_viagens_motorista(user_id)
        return (
            viagem_list_response_schema.dump(
                {
                    "items": viagens,
                    "total": len(viagens),
                }
            ),
            200,
        )


@api.route("/<uuid:id>/acao")
class ViagemAcaoResource(Resource):
    @api.doc("control_viagem")
    @api.expect(models["viagem_acao_request"])
    @api.response(200, "Success", models["viagem_response"])
    @jwt_required()
    def put(self, id: UUID) -> tuple[dict[str, Any], int]:
        user_id = get_jwt_identity()
        data = request.get_json(silent=True) or {}
        payload = viagem_acao_request_schema.load(data)
        viagem = viagens_service.controlar_viagem(user_id, str(id), payload)
        return viagem_response_schema.dump(viagem), 200


@api.route("/<uuid:id>/cancelar")
class ViagemCancelarResource(Resource):
    @api.doc("cancelar_viagem")
    @api.expect(models["viagem_cancelar_request"])
    @api.response(200, "Trip cancelled successfully", models["viagem_cancelar_response"])
    @jwt_required()
    def put(self, id: UUID) -> tuple[dict[str, Any], int]:
        """Cancels a trip and notifies its students and driver (Manager)"""
        user_id = get_jwt_identity()
        payload = viagem_cancelar_request_schema.load(request.get_json(silent=True) or {})
        result = viagens_service.cancelar_viagem(user_id, str(id), payload["motivo"])
        return result, 200


@api.route("/<uuid:id>/custo")
class ViagemCustoResource(Resource):
    @api.doc(
        "definir_custo_viagem",
        responses={
            200: "Custo atualizado",
            400: "Custo inválido ou viagem não agendada",
            403: "Não é gestor",
            404: "Não encontrada",
        },
    )
    @api.expect(ticket_models["custo_request"])
    @api.response(200, "Success", ticket_models["custo_response"])
    @jwt_required()
    def put(self, id: UUID) -> tuple[dict[str, Any], int]:
        """(Gestor) Define quantos tickets esta viagem agendada custa. Corpo: {"custo_tickets"}"""
        payload = custo_viagem_request_schema.load(request.get_json(silent=True) or {})
        viagem = viagens_service.definir_custo_da_viagem(
            get_jwt_identity(), str(id), payload["custo_tickets"]
        )
        return {"id": str(viagem.id), "custo_tickets": viagem.custo_tickets}, 200


@api.route("/<uuid:id>/localizacao")
class ViagemLocalizacaoResource(Resource):
    @api.doc("atualizar_localizacao_onibus")
    @api.expect(models["localizacao_request"])
    @api.response(200, "Success", models["localizacao_motorista_response"])
    @jwt_required()
    @limite_tempo_real
    def post(self, id: UUID):
        """(Driver) Sends the bus's current GPS coordinate in real time"""
        user_id = get_jwt_identity()
        data = localizacao_request_schema.load(request.get_json(silent=True) or {})

        result = viagens_service.atualizar_localizacao(user_id, str(id), data)
        return result, 200

    @api.doc(
        "obter_localizacao_onibus",
        params={"sem_erro": "Com 1, viagem fora de andamento responde 200 com posição nula"},
    )
    @api.response(200, "Success", models["localizacao_onibus_response"])
    @jwt_required()
    @limite_tempo_real
    def get(self, id: UUID):
        """(Student/Driver/Manager) Gets the bus's current location (trip in progress)."""
        user_id = get_jwt_identity()
        sem_erro = request.args.get("sem_erro", "").lower() in ("1", "true")
        result = viagens_service.obter_localizacao_onibus(user_id, str(id), sem_erro=sem_erro)
        return result, 200


@api.route("/<uuid:viagem_id>/localizacao-aluno")
class ViagemLocalizacaoAluno(Resource):
    """Endpoint for students to broadcast their real-time location during an active trip."""

    @api.doc("atualizar_localizacao_aluno", security="Bearer")
    @api.expect(models["localizacao_request"])
    @api.response(200, "Success", models["localizacao_aluno_response"])
    @jwt_required()
    @limite_tempo_real
    def post(self, viagem_id: UUID):
        """Receives the Student's real-time GPS for auto check-in (geofencing)."""
        current_user_id = get_jwt_identity()

        data = localizacao_request_schema.load(request.get_json(silent=True) or {})

        resultado = viagens_service.atualizar_localizacao_aluno(
            user_id=current_user_id, viagem_id=str(viagem_id), data=data
        )

        return resultado, 200


@api.route("/<uuid:id>/solicitacao")
class ViagemSolicitacaoResource(Resource):
    @api.doc("cancelar_solicitacao")
    @api.response(200, "Success", solicitacao_models["solicitacao_response"])
    @jwt_required()
    def delete(self, id: UUID) -> tuple[dict[str, Any], int]:
        """(Student) Cancels their own request. After the route starts it becomes a dropout."""
        user_id = get_jwt_identity()
        solicitacao = solicitacoes_service.cancelar_solicitacao(user_id, str(id))
        return solicitacao_response_schema.dump(solicitacao), 200


@api.route("/<uuid:id>/iniciar-percurso")
class ViagemIniciarPercursoResource(Resource):
    @api.doc("iniciar_percurso")
    @api.response(200, "Success", models["viagem_response"])
    @jwt_required()
    def post(self, id: UUID) -> tuple[dict[str, Any], int]:
        """(Driver) Starts the on-demand route and opens the buffer window (RF-11)"""
        user_id = get_jwt_identity()
        viagem = buffer_service.iniciar_percurso(user_id, str(id))
        return viagem_response_schema.dump(viagem), 200
