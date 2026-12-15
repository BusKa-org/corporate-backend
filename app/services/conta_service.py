"""Passenger account deletion (LGPD Art. 18).

The user row is kept and anonymized so the history of finished trips stays
linked to an id without personal data. Whatever has no statistical value is deleted.
"""

import hashlib
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from buska_core.auth import verify_password
from buska_core.notifications import send_email
from sqlalchemy import select

from app.core.exceptions import ForbiddenError, NotFoundError, UnauthorizedError
from app.core.transaction import transactional
from app.models.base import db
from app.models.consentimento import REVOGACAO, Consentimento
from app.models.credencial_embarque import CredencialEmbarque
from app.models.enum import StatusViagem, UserRole, UserStatus
from app.models.geo import Endereco, Ponto
from app.models.grupo import GrupoMembro, hoje
from app.models.notificacao import Notificacao
from app.models.password_reset import PasswordResetToken
from app.models.retencao_legal import RetencaoLegal
from app.models.rota import RotaAluno
from app.models.user import Aluno, User
from app.models.viagem import AlunosConfirmados, Viagem
from app.services import solicitacoes_service
from app.services.aluno_service import apagar_foto
from app.services.auth_service import senha_como_cadastrada
from app.services.consentimento_service import VERSAO_TERMO_VIGENTE
from app.services.user_service import _get_conta_gerenciavel, _get_gestor_or_403
from app.utils import audit_logger
from app.utils.validators import validate_uuid

logger = logging.getLogger(__name__)

# ponytail: 10 anos, prazo geral de prescrição civil (art. 205 do Código Civil). Decisão da
# equipe, sem validação jurídica formal. Passado o prazo, e-mail e CPF viram hashes.
ANOS_DE_RETENCAO = 10
LIMITE_ANONIMIZACAO_POR_EXECUCAO = 500
EM_VIAGEM = (
    "Você está em uma viagem em andamento. Conclua ou cancele a participação "
    "antes de excluir a conta."
)
EM_VIAGEM_GESTOR = (
    "O passageiro está em uma viagem em andamento. Aguarde o fim da viagem para removê-lo."
)


def _anonimizar(user: User) -> None:
    """The only place that knows which fields hold personal data."""
    user.nome = "Usuário removido"
    user.email = f"removido-{user.id}@removido.invalid"
    # ponytail: 40 bits do uuid, colisão vira ConflictError. Coluna cpf é única e obrigatória.
    user.cpf = f"del-{user.id.hex[:10]}"
    user.telefone = None
    user.fcm_token = None
    user.receber_notificacoes = False
    # A value no valid hash produces, so the login never matches.
    user.senha_hash = "!"
    user.status = UserStatus.DELETED

    if isinstance(user, Aluno):
        user.matricula = None
        user.foto_url = None
        # Health data (LGPD art. 11), with no statistical value after deletion.
        user.necessidades_acessibilidade = []
        user.observacao_acessibilidade = None
        user.data_nascimento = None
        user.nome_responsavel = None
        user.cpf_responsavel = None


def _apagar_ponto_casa(user: User) -> None:
    """The student's home latitude, longitude and address have no statistical value."""
    if not isinstance(user, Aluno) or user.ponto_casa_id is None:
        return
    ponto_id = user.ponto_casa_id
    user.ponto_casa_id = None
    db.session.flush()
    Endereco.query.filter_by(ponto_id=ponto_id).delete()
    Ponto.query.filter_by(id=ponto_id).delete()


def _apagar_dados_sem_valor_estatistico(aluno_id) -> None:
    Notificacao.query.filter_by(usuario_id=aluno_id).delete()
    CredencialEmbarque.query.filter_by(aluno_id=aluno_id).delete()
    PasswordResetToken.query.filter_by(user_id=aluno_id).delete()
    RotaAluno.query.filter_by(aluno_id=aluno_id).delete()
    # Memberships stay as group history, but the person stops being a current member.
    GrupoMembro.query.filter(
        GrupoMembro.usuario_id == aluno_id, GrupoMembro.data_fim.is_(None)
    ).update({"data_fim": hoje()}, synchronize_session=False)

    # Presence on a finished trip stays (statistics). The rest goes.
    viagens_finalizadas = db.session.query(Viagem.id).filter(
        Viagem.status == StatusViagem.FINALIZADA
    )
    AlunosConfirmados.query.filter(
        AlunosConfirmados.aluno_id == aluno_id,
        AlunosConfirmados.viagem_id.notin_(viagens_finalizadas),
    ).delete(synchronize_session=False)


def excluir_conta(user_id: str, email: str, senha: str) -> None:
    # Cheap pre-check so a deleted or non-student account takes no locks; re-checked after the lock.
    user = db.session.get(User, user_id)
    if user is None or user.status == UserStatus.DELETED:
        raise NotFoundError("Usuário não encontrado")
    if user.role != UserRole.ALUNO:
        raise ForbiddenError("Somente passageiros podem excluir a própria conta")

    # Same lock order as the rest of the system: vehicle and trip before the student.
    viagens_travadas = solicitacoes_service.travar_viagens_do_aluno(user_id)

    # FOR NO KEY UPDATE serializes two deletions without blocking FK KEY SHARE locks of inserts.
    db.session.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))
    user = db.session.get(User, user_id, populate_existing=True)
    if user is None or user.status == UserStatus.DELETED:
        raise NotFoundError("Usuário não encontrado")
    if user.role != UserRole.ALUNO:
        raise ForbiddenError("Somente passageiros podem excluir a própria conta")
    assert isinstance(user, Aluno)

    email_confere = email.strip().lower() == user.email.lower()
    senha_confere = verify_password(user.senha_hash, senha_como_cadastrada(user.senha_hash, senha))
    if not email_confere or not senha_confere:
        audit_logger.log_security_event(
            event_type="failed_account_deletion",
            severity="medium",
            user_id=str(user.id),
            details={"reason": "invalid_credentials"},
        )
        raise UnauthorizedError("Credenciais inválidas")

    _apagar_conta(user, viagens_travadas, EM_VIAGEM)
    # Only the id, never the e-mail (the original e-mail must not leave a new trace in the log).
    audit_logger.log_user_action(
        action="delete_account", user_id=str(user.id), resource_type="user"
    )


def excluir_passageiro(gestor_id: str, aluno_id: str) -> None:
    """Gestor removes a passenger of its organization the same way self-deletion does (RF-20)."""
    aluno_uuid = validate_uuid(aluno_id, "Aluno ID")
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem remover passageiros", require_active=True
    )
    _get_conta_gerenciavel(gestor, aluno_uuid, (UserRole.ALUNO,))

    viagens_travadas = solicitacoes_service.travar_viagens_do_aluno(aluno_uuid)
    db.session.execute(select(User.id).where(User.id == aluno_uuid).with_for_update(key_share=True))
    user = db.session.get(User, aluno_uuid, populate_existing=True)
    if user is None or user.status == UserStatus.DELETED:
        raise NotFoundError("Usuário não encontrado")
    assert isinstance(user, Aluno)

    _apagar_conta(user, viagens_travadas, EM_VIAGEM_GESTOR)
    audit_logger.log_user_action(
        action="excluir_passageiro",
        user_id=gestor_id,
        resource_type="user",
        resource_id=str(aluno_uuid),
    )


def _apagar_conta(
    user: Aluno, viagens_travadas: dict[uuid.UUID, Viagem], msg_em_viagem: str
) -> None:
    """Anonymize the locked student and delete what has no statistical value, then notify."""
    email_original = user.email
    aluno_id = user.id

    with transactional():
        # Raises 409 while in a trip; else gives the legs back like the student cancelling.
        # Confirmations are left alone: the bulk delete below removes them.
        solicitacoes_service.liberar_aluno(
            user, viagens_travadas, msg_em_viagem=msg_em_viagem, retirar_confirmacoes=False
        )
        _apagar_ponto_casa(user)
        _apagar_dados_sem_valor_estatistico(aluno_id)
        db.session.add(
            RetencaoLegal(
                usuario_id=aluno_id,
                email=email_original,
                cpf=user.cpf,
                reter_ate=datetime.now(UTC) + timedelta(days=ANOS_DE_RETENCAO * 365),
            )
        )
        db.session.add(
            Consentimento(usuario_id=aluno_id, versao=VERSAO_TERMO_VIGENTE, acao=REVOGACAO)
        )
        _anonimizar(user)

    # After the commit: if the transaction fails, the photo is still valid.
    try:
        apagar_foto(str(aluno_id))
    except OSError:
        logger.exception("Falha ao apagar a foto do usuário %s", aluno_id)

    try:
        send_email(
            to=email_original,
            subject="Conta excluída",
            body_plain=(
                "Sua conta e seus dados pessoais foram excluídos. "
                "O histórico de viagens foi mantido apenas de forma anonimizada. "
                "Por obrigação legal, seu e-mail e seu CPF ficam guardados com acesso "
                f"restrito por {ANOS_DE_RETENCAO} anos, para eventual apuração de "
                "ocorrências, e depois são apagados."
            ),
        )
    except Exception:
        logger.exception("Falha ao enviar confirmação de exclusão para o usuário %s", aluno_id)


def _hash_irreversivel(valor: str) -> str:
    """SHA-256 hash with a random salt that is thrown away.

    A plain CPF hash could be brute-forced (there are only about 10^9 possible CPFs).
    With the salt discarded, no one can recover the value or check a guess.
    """
    sal = secrets.token_bytes(16)
    return hashlib.sha256(sal + valor.encode()).hexdigest()


def anonimizar_retencoes_vencidas() -> int:
    """Replace retained e-mail and CPF with hashes once the retention period is over.

    Returns how many rows were anonymized. Runs every 3 months and is safe to
    re-run on rows already anonymized.
    """
    agora = datetime.now(UTC)
    vencidas = (
        RetencaoLegal.query.filter(
            RetencaoLegal.reter_ate <= agora,
            RetencaoLegal.anonimizado_em.is_(None),
        )
        .limit(LIMITE_ANONIMIZACAO_POR_EXECUCAO)
        .all()
    )

    for retencao in vencidas:
        retencao.email = _hash_irreversivel(retencao.email)
        retencao.cpf = _hash_irreversivel(retencao.cpf)
        retencao.anonimizado_em = agora

    db.session.commit()
    return len(vencidas)
