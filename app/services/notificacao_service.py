"""Notification service - management notifications for users."""

import logging
from typing import Any

from buska_core.notifications import NotificationService
from buska_core.push import FcmPushSender
from flask import current_app

from app.core.exceptions import AppError, ForbiddenError, NotFoundError, ValidationError
from app.models.base import db
from app.models.enum import StatusSolicitacao, StatusViagem, UserRole, UserStatus
from app.models.notificacao import Notificacao
from app.models.rota import Rota, RotaAluno
from app.models.user import User
from app.models.viagem import AlunosConfirmados, SolicitacaoViagem, Viagem
from app.utils import audit_logger
from app.utils.validators import validate_uuid

logger = logging.getLogger(__name__)


def _notificacoes() -> NotificationService:
    sender = FcmPushSender(current_app.config["PUSH_DATA_TTL_SECONDS"])
    # db.session() is the real Session: the scoped proxy lacks get_nested_transaction().
    return NotificationService(db.session(), Notificacao, sender)


def _exigir_remetente(user: User, viagem_id: str | None) -> None:
    """Gestores send anywhere; a motorista only to its own trip while it is running."""
    if user.role == UserRole.GESTOR:
        return
    if user.role != UserRole.MOTORISTA:
        raise ForbiddenError("Apenas gestores ou motoristas podem enviar comunicados.")
    if not viagem_id:
        raise ForbiddenError("Motoristas devem informar viagem_id para enviar avisos.")
    viagem = db.session.get(Viagem, validate_uuid(viagem_id, "viagem_id"))
    if not viagem or str(viagem.motorista_id) != str(user.id):
        raise ForbiddenError("Você só pode enviar avisos para viagens que você está conduzindo.")
    if viagem.status != StatusViagem.EM_ANDAMENTO:
        raise ForbiddenError("Você só pode enviar avisos durante uma viagem em andamento.")


def _destinatario_individual(user: User, destinatario_id: str) -> set:
    destinatario = db.session.get(User, validate_uuid(destinatario_id, "destinatario_id"))
    # One 404 for missing, deleted or other-org users, so ids do not leak across tenants.
    if (
        not destinatario
        or destinatario.organizacao_id != user.organizacao_id
        or destinatario.status == UserStatus.DELETED
    ):
        raise NotFoundError("Usuário destinatário não encontrado.")
    return {destinatario.id}


def _inscritos_da_rota(user: User, rota_id: str) -> set:
    rota = db.session.get(Rota, validate_uuid(rota_id, "rota_id"))
    if not rota or rota.organizacao_id != user.organizacao_id:
        raise NotFoundError("Rota não encontrada.")
    # A route's audience is its subscriber list; the on-demand round is addressed by viagem_id.
    usuarios = set()
    for inscricao in RotaAluno.query.filter_by(rota_id=rota_id).all():
        usuarios.add(inscricao.aluno_id)
    return usuarios


def _publico_da_viagem(user: User, viagem_id: str) -> set:
    viagem = db.session.get(Viagem, validate_uuid(viagem_id, "viagem_id"))
    rota = viagem.rota_efetiva if viagem else None
    if not viagem or not rota or rota.organizacao_id != user.organizacao_id:
        raise NotFoundError("Viagem não encontrada.")
    if viagem.status in (StatusViagem.FINALIZADA, StatusViagem.CANCELADA):
        raise ValidationError("Não é possível enviar aviso para uma viagem encerrada.")

    usuarios = set()
    # The motorista sending the notice does not need a copy of it.
    motorista = viagem.motorista
    if (
        motorista is not None
        and str(motorista.id) != str(user.id)
        and motorista.status == UserStatus.ACTIVE
    ):
        usuarios.add(motorista.id)
    confirmados = AlunosConfirmados.query.filter_by(viagem_id=viagem_id, confirmacao=True).all()
    for confirmado in confirmados:
        usuarios.add(confirmado.aluno_id)
    # On demand, before the buffer ends, the audience is the active requests.
    solicitacoes = SolicitacaoViagem.query.filter_by(
        viagem_id=viagem_id, status=StatusSolicitacao.ATIVA
    ).all()
    for solicitacao in solicitacoes:
        usuarios.add(solicitacao.aluno_id)
    return usuarios


class NotificacaoService:

    @staticmethod
    def _criar_notificacao_interna(usuario_id: str, titulo: str, mensagem: str) -> Notificacao:
        # The push goes out only after the caller commits; a rollback drops it.
        usuario = db.session.get(User, usuario_id)
        fcm_token = usuario.fcm_token if usuario else None
        nova: Notificacao = _notificacoes().create(usuario_id, titulo, mensagem, fcm_token)
        return nova

    @staticmethod
    def notificar_por_gestor(user_id: str, dados: dict[str, Any]) -> dict[str, Any]:
        user = db.session.get(User, user_id)
        if not user:
            raise ForbiddenError("Usuário não encontrado.")

        destinatario_id = dados.get("destinatario_id")
        rota_id = dados.get("rota_id")
        viagem_id = dados.get("viagem_id")
        titulo = dados.get("titulo")
        mensagem = dados.get("mensagem")

        _exigir_remetente(user, viagem_id)
        if destinatario_id and user.role != UserRole.GESTOR:
            raise ForbiddenError("Apenas gestores podem enviar avisos individuais.")

        if not titulo or not mensagem:
            raise ValidationError("Título e mensagem são obrigatórios.")

        # rota_id + viagem_id would let a motorista reach a whole route through its own trip.
        if (destinatario_id and (rota_id or viagem_id)) or (rota_id and viagem_id):
            raise ValidationError(
                "Informe apenas um destino: rota_id, viagem_id ou destinatario_id."
            )

        if destinatario_id:
            usuarios_notificados = _destinatario_individual(user, destinatario_id)
        elif rota_id:
            usuarios_notificados = _inscritos_da_rota(user, rota_id)
        elif viagem_id:
            usuarios_notificados = _publico_da_viagem(user, viagem_id)
        else:
            raise ValidationError(
                "Informe o ID de uma rota (rota_id), viagem (viagem_id) ou usuário (destinatario_id)."
            )

        if not usuarios_notificados:
            raise NotFoundError("Nenhum usuário encontrado para receber este aviso.")

        try:
            for aluno_id in usuarios_notificados:
                NotificacaoService._criar_notificacao_interna(aluno_id, titulo, mensagem)

            db.session.commit()
            audit_logger.log_user_action(
                action="enviar_notificacao_massa",
                user_id=user_id,
                resource_type="notificacao",
                details={
                    "destinatario_id": destinatario_id,
                    "rota_id": rota_id,
                    "viagem_id": viagem_id,
                },
            )

            return {
                "message": f"Notificação enviada para {len(usuarios_notificados)} usuário(s) com sucesso."
            }

        except Exception:
            db.session.rollback()
            logger.exception("Erro ao disparar notificações")
            raise AppError("Erro ao enviar notificações", 500)

    @staticmethod
    def listar_notificacoes(user_id: str) -> list[Notificacao]:
        """List the logged-in user's notices"""
        stmt = _notificacoes().query(user_id).order_by(Notificacao.created_at.desc())
        return list(db.session.scalars(stmt))

    @staticmethod
    def marcar_lida(user_id: str, notificacao_id: str) -> dict[str, str]:
        _notificacoes().mark_read(user_id, validate_uuid(notificacao_id, "id"))
        return {"message": "Notificação marcada como lida."}

    @staticmethod
    def notificar_alunos_viagem_iniciada(viagem_id: str) -> None:
        """Find the students confirmed on the trip and send the departure notice."""
        try:
            confirmados = AlunosConfirmados.query.filter_by(
                viagem_id=viagem_id, confirmacao=True
            ).all()

            for conf in confirmados:
                NotificacaoService._criar_notificacao_interna(
                    usuario_id=conf.aluno_id,
                    titulo="🚌 Viagem Iniciada!",
                    mensagem="O motorista acabou de iniciar a rota. Acompanhe o trajeto no aplicativo!",
                )

            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error(
                f"Falha ao orquestrar notificações de início da viagem {viagem_id}: {str(e)}"
            )
