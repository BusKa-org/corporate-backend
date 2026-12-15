"""User service - CRUD operations, driver creation, password management."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any, cast

from buska_core import auth as core_auth
from buska_core.auth.models import as_utc
from flask_jwt_extended import create_access_token
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import with_polymorphic

from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.models.base import db
from app.models.enum import StatusViagem, UserRole, UserStatus
from app.models.onibus import JanelaDisponibilidade
from app.models.password_reset import PasswordResetToken
from app.models.rota import DiasOperacao, HorarioRota, Rota
from app.models.user import Aluno, Gestor, Motorista, User
from app.models.viagem import Viagem
from app.services import solicitacoes_service
from app.services.auth_service import senha_como_cadastrada
from app.services.viagens_service import (
    _get_dia_semana_enum,
    motivo_fora_do_expediente,
    motoristas_em_viagem,
    status_motorista,
)
from app.utils import (
    audit_logger,
    tempo,
    validate_cpf,
    validate_email,
    validate_password,
    validate_uuid,
)

logger = logging.getLogger(__name__)


def _get_user_or_404(user_id: str) -> User:
    """Get user by ID or raise NotFoundError."""
    validate_uuid(user_id, "User ID")
    user = db.session.get(User, user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")
    return user


def _get_gestor_or_403(
    user_id: str,
    message: str = "Apenas gestores podem executar esta ação",
    require_active: bool = False,
) -> Gestor:
    """`require_active` is for mutations: a pending or disabled gestor only reads."""
    user = _get_user_or_404(user_id)
    if user.role != UserRole.GESTOR:
        raise ForbiddenError(message)
    if require_active and user.status != UserStatus.ACTIVE:
        raise ForbiddenError("Apenas gestores com conta ativa podem executar esta ação")
    return cast(Gestor, user)


def _preencher_status_motoristas(users: list[User]) -> None:
    """Compute each driver's state for the response, with one query for the whole list."""
    motorista_ids = []
    for user in users:
        if isinstance(user, Motorista):
            motorista_ids.append(user.id)
    if not motorista_ids:
        return
    em_viagem = motoristas_em_viagem(motorista_ids)
    agora = datetime.now(UTC)
    for user in users:
        if isinstance(user, Motorista):
            user.status_motorista = status_motorista(user, agora, user.id in em_viagem)


def get_all_users(current_user_id: str) -> list[User]:
    """List all users in the same organizacao (gestor only)."""
    gestor = _get_gestor_or_403(current_user_id, "Apenas gestores podem listar usuários")
    # with_polymorphic loads each subtype's columns in the same query (no N+1)
    todos = with_polymorphic(User, "*")
    users = db.session.query(todos).filter(todos.organizacao_id == gestor.organizacao_id).all()
    _preencher_status_motoristas(users)
    return users


def get_user_by_id(user_id: str, current_user_id: str | None = None) -> User:
    """
    Get user by ID with tenant isolation.
    Users can view themselves, gestores can view users in their organizacao.
    """
    user = _get_user_or_404(user_id)

    if current_user_id is None:
        _preencher_status_motoristas([user])
        return user

    current_user = _get_user_or_404(current_user_id)

    if str(user_id) == str(current_user_id):
        _preencher_status_motoristas([user])
        return user

    if current_user.role == UserRole.GESTOR and user.organizacao_id == current_user.organizacao_id:
        _preencher_status_motoristas([user])
        return user

    audit_logger.log_security_event(
        event_type="unauthorized_user_access",
        severity="medium",
        user_id=current_user_id,
        details={"target_user_id": user_id},
    )
    raise ForbiddenError("Sem permissão para visualizar este usuário")


def update_user(user_id: str, data: dict[str, Any]) -> User:
    """Update user data (nome, email, password, telefone)."""
    user = _get_user_or_404(user_id)

    if nome := data.get("nome"):
        user.nome = nome.strip()

    if email := data.get("email"):
        email_validated = validate_email(email)
        if existing := db.session.query(User).filter_by(email=email_validated).first():
            if existing.id != user.id:
                raise ConflictError("Email já está em uso")
        user.email = email_validated

    if password := data.get("password"):
        password = validate_password(password)
        user.senha_hash = core_auth.hash_password(password)

    if telefone := data.get("telefone"):
        user.telefone = telefone.strip()

    try:
        db.session.commit()
        return user
    except (ValidationError, ConflictError):
        raise
    except Exception:
        db.session.rollback()
        logger.exception("Error updating user")
        raise AppError("Erro ao atualizar usuário", 500)


def _aplicar_jornada(motorista: Motorista, data: dict[str, Any]) -> None:
    """Copy working-hours fields present in `data` onto the driver and validate them."""
    if "horario_inicio" in data:
        motorista.horario_inicio = data["horario_inicio"]
    if "horario_fim" in data:
        motorista.horario_fim = data["horario_fim"]
    if "dias_trabalho" in data:
        dias = data["dias_trabalho"]
        if dias is None:
            motorista.dias_trabalho = None
        else:
            valores: list[str] = []
            for dia in dias:
                if dia.value not in valores:
                    valores.append(dia.value)
            motorista.dias_trabalho = valores

    inicio = motorista.horario_inicio
    fim = motorista.horario_fim
    if (inicio is None) != (fim is None):
        raise ValidationError("Informe o início e o fim do horário de trabalho")
    if inicio is not None and inicio == fim:
        raise ValidationError("Início e fim do horário de trabalho não podem ser iguais")


def _exigir_viagens_dentro_da_jornada(motorista: Motorista) -> None:
    """Scheduled trips still to come must fit the edited working days and hours."""
    # Same lock as exigir_motorista_ativo: a concurrent gerar_viagem sees the new hours or
    # its trip is seen here.
    db.session.execute(
        select(User.id).where(User.id == motorista.id).with_for_update(key_share=True)
    )
    viagens = (
        db.session.query(Viagem.data, HorarioRota.horario_saida)
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .filter(
            Viagem.motorista_id == motorista.id,
            Viagem.status == StatusViagem.AGENDADA,
            Viagem.data >= tempo.agora_local().date(),
        )
        .order_by(Viagem.data, HorarioRota.horario_saida)
        .all()
    )
    fora: list[str] = []
    for data_viagem, horario_saida in viagens:
        dia = _get_dia_semana_enum(data_viagem)
        if motivo_fora_do_expediente(motorista, dia, horario_saida) is not None:
            fora.append(f"{data_viagem.strftime('%d/%m/%Y')} {horario_saida.strftime('%H:%M')}")
    if fora:
        raise ConflictError(
            "Reatribua as viagens agendadas fora da nova jornada do motorista: " + ", ".join(fora)
        )

    # Same rule as rotas_service._exigir_motorista_cobre_grade, seen from the driver's side.
    grade = (
        db.session.query(Rota.nome, HorarioRota.horario_saida, DiasOperacao.dia)
        .join(HorarioRota, HorarioRota.rota_id == Rota.id)
        .join(DiasOperacao, DiasOperacao.horario_rota_id == HorarioRota.id)
        .filter(
            Rota.motorista_padrao_id == motorista.id,
            Rota.ativa.is_(True),
            HorarioRota.ativo.is_(True),
        )
        .order_by(Rota.nome, HorarioRota.horario_saida)
        .all()
    )
    rotas_fora: list[str] = []
    for nome_rota, horario_saida, dia in grade:
        if motivo_fora_do_expediente(motorista, dia, horario_saida) is not None:
            rotas_fora.append(f"{nome_rota} ({dia.value} {horario_saida.strftime('%H:%M')})")
    if rotas_fora:
        raise ConflictError(
            "Troque o motorista padrão das rotas fora da nova jornada do motorista: "
            + ", ".join(rotas_fora)
        )


def create_motorista(gestor_id: str, data: dict[str, Any]) -> Motorista:
    """Create a new driver (gestor only)."""
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem cadastrar motoristas", require_active=True
    )

    email = validate_email(data.get("email", ""))
    cpf_clean = validate_cpf(data.get("cpf", ""))

    if db.session.query(User).filter((User.email == email) | (User.cpf == cpf_clean)).first():
        raise ConflictError("Email ou CPF já cadastrado")

    if not (cnh := data.get("cnh", "").strip()):
        raise ValidationError("CNH é obrigatória para motoristas")

    if db.session.query(Motorista).filter_by(cnh=cnh).first():
        raise ConflictError("CNH já cadastrada")

    password = validate_password(data.get("password", ""))

    try:
        new_motorista = Motorista(
            organizacao_id=gestor.organizacao_id,
            nome=data["nome"],
            email=email,
            senha_hash=core_auth.hash_password(password),
            cpf=cpf_clean,
            telefone=data.get("telefone", "").strip(),
            role=UserRole.MOTORISTA,
            cnh=cnh,
        )
        _aplicar_jornada(new_motorista, data)

        db.session.add(new_motorista)
        db.session.commit()
        _preencher_status_motoristas([new_motorista])
        return new_motorista

    except (ValidationError, ConflictError, ForbiddenError):
        raise
    except Exception:
        db.session.rollback()
        logger.exception("Error creating motorista")
        raise AppError("Erro ao criar motorista", 500)


def update_motorista(gestor_id: str, motorista_id: str, data: dict[str, Any]) -> Motorista:
    """Gestor updates a driver of the same organizacao, including working hours."""
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem editar motoristas", require_active=True
    )

    user = _get_user_or_404(motorista_id)
    if user.role != UserRole.MOTORISTA:
        raise NotFoundError("Motorista não encontrado")
    if user.organizacao_id != gestor.organizacao_id:
        raise ForbiddenError("Proibido editar motoristas de outra organização")
    motorista = cast(Motorista, user)

    if nome := data.get("nome"):
        motorista.nome = nome
    if telefone := data.get("telefone"):
        motorista.telefone = telefone
    if cnh := data.get("cnh"):
        existing = db.session.query(Motorista).filter_by(cnh=cnh).first()
        if existing and existing.id != motorista.id:
            raise ConflictError("CNH já cadastrada para outro motorista", field="cnh")
        motorista.cnh = cnh

    try:
        _aplicar_jornada(motorista, data)
        if "horario_inicio" in data or "horario_fim" in data or "dias_trabalho" in data:
            _exigir_viagens_dentro_da_jornada(motorista)
    except (ValidationError, ConflictError):
        db.session.rollback()
        raise

    db.session.commit()
    audit_logger.log_user_action(
        action="update_motorista",
        user_id=gestor_id,
        resource_type="motorista",
        resource_id=motorista_id,
    )
    _preencher_status_motoristas([motorista])
    return motorista


def change_password(user_id: str, data: dict[str, Any]) -> str:
    """Change the password (asks for the current one) and return a fresh JWT.

    Tokens issued before the change, including the caller's, stop working.
    """
    user = _get_user_or_404(user_id)

    current_password = data.get("current_password")
    new_password = data.get("new_password")

    if not current_password or not new_password:
        raise ValidationError("Senha atual e nova senha são obrigatórias")

    # Hashes made before buska_core came from the stripped password. Retry stripped only
    # when not locked, so core's lock check still runs before any hash comparison.
    bloqueada_ate = user.troca_senha_bloqueada_ate
    if not bloqueada_ate or as_utc(bloqueada_ate) <= datetime.now(UTC):
        senha_atual = senha_como_cadastrada(user.senha_hash, current_password)
        if senha_atual != current_password and new_password.strip() == senha_atual:
            raise ValidationError("Nova senha deve ser diferente da senha atual")
        current_password = senha_atual

    core_auth.change_password(
        db.session,
        user=user,
        current_password=current_password,
        new_password=new_password,
        confirmation=new_password,
        token_model=PasswordResetToken,
        audit_logger=audit_logger.logger,
    )
    audit_logger.log_user_action(
        action="change_password",
        user_id=user_id,
        resource_type="user",
        resource_id=user_id,
    )
    return create_access_token(identity=str(user.id), additional_claims={"role": str(user.role)})


def get_motoristas_by_municipio(
    gestor_id: str, status: UserStatus | None = None
) -> list[Motorista]:
    """Gestor lists its organization's drivers, optionally by account status (RF-02, RF-06)."""
    gestor = _get_gestor_or_403(gestor_id, "Apenas gestores podem listar motoristas")

    # Query Motorista directly: through User, the driver columns came one query per row
    q = db.session.query(Motorista).filter(Motorista.organizacao_id == gestor.organizacao_id)
    if status:
        q = q.filter(Motorista.status == status)
    motoristas = q.all()
    _preencher_status_motoristas(motoristas)

    return motoristas


def update_profile(user_id: str, data: dict[str, Any]) -> User:
    """
    Update own profile fields (nome, telefone, receber_notificacoes).
    Motoristas may also update cnh.

    Raises: NotFoundError, ConflictError, ValidationError, AppError
    """
    user = _get_user_or_404(user_id)

    if nome := data.get("nome"):
        user.nome = nome.strip()

    if telefone := data.get("telefone"):
        user.telefone = telefone.strip()

    if "receber_notificacoes" in data:
        user.receber_notificacoes = bool(data["receber_notificacoes"])

    if user.role == UserRole.MOTORISTA and (cnh := data.get("cnh")):
        cnh = cnh.strip()
        existing = db.session.query(Motorista).filter_by(cnh=cnh).first()
        if existing and str(existing.id) != str(user_id):
            raise ConflictError("CNH já cadastrada para outro motorista", field="cnh")
        cast(Motorista, user).cnh = cnh

    try:
        db.session.commit()
        audit_logger.log_user_action(
            action="update_profile",
            user_id=user_id,
            resource_type="user",
            resource_id=user_id,
        )
        _preencher_status_motoristas([user])
        return user
    except Exception:
        db.session.rollback()
        logger.exception("Error updating profile")
        raise AppError("Erro ao atualizar perfil", 500)


def delete_motorista(gestor_id: str, motorista_id: str) -> None:
    """
    Remove a motorista account (gestor only, same organizacao).

    Raises: ForbiddenError, NotFoundError, AppError
    """
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem remover motoristas", require_active=True
    )

    motorista = db.session.get(User, motorista_id)
    if not motorista or motorista.role != UserRole.MOTORISTA:
        raise NotFoundError("Motorista não encontrado")

    if motorista.organizacao_id != gestor.organizacao_id:
        raise ForbiddenError("Proibido remover motoristas de outra organização")

    try:
        # Routes first, as everywhere else: ON DELETE SET NULL writes them after the motorista row.
        # shortcut: a route pointed here after this SELECT is written after the motorista row and
        # can deadlock with a tx holding that route (Postgres aborts one), revisit if it shows up.
        db.session.execute(
            select(Rota.id)
            .where(Rota.motorista_padrao_id == motorista.id)
            .order_by(Rota.id)
            .with_for_update(key_share=True)
        ).all()
        db.session.delete(motorista)
        db.session.commit()
        audit_logger.log_user_action(
            action="delete_motorista",
            user_id=gestor_id,
            resource_type="motorista",
            resource_id=motorista_id,
        )
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting motorista: {e}", exc_info=True)
        raise AppError(
            "Não é possível remover este motorista pois ele possui viagens vinculadas", 400
        )


def _get_conta_gerenciavel(gestor: Gestor, user_id: uuid.UUID, roles: tuple[UserRole, ...]) -> User:
    if user_id == gestor.id:
        raise ValidationError("Você não pode alterar a situação da sua própria conta")
    user = db.session.get(User, user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")
    # Organization first: another org's gestor gets the same 403 whatever the role or status.
    if user.organizacao_id != gestor.organizacao_id:
        raise ForbiddenError("Proibido alterar contas de outra organização")
    if user.role not in roles or user.status == UserStatus.DELETED:
        raise NotFoundError("Usuário não encontrado")
    return user


def _exigir_motorista_sem_compromissos(motorista_id: Any) -> None:
    """The gestor reassigns trips and windows first; a disabled driver cannot run them."""
    em_andamento = (
        db.session.query(Viagem.id)
        .filter(Viagem.motorista_id == motorista_id, Viagem.status == StatusViagem.EM_ANDAMENTO)
        .first()
    )
    if em_andamento:
        raise ConflictError(solicitacoes_service.EM_VIAGEM)

    viagem_futura = (
        db.session.query(Viagem.id)
        .filter(
            Viagem.motorista_id == motorista_id,
            or_(
                and_(
                    Viagem.status == StatusViagem.AGENDADA,
                    Viagem.data >= tempo.agora_local().date(),
                ),
                # An open on-demand round blocks whatever its date (it may cross midnight).
                Viagem.status.in_([StatusViagem.SOLICITADA, StatusViagem.BUFFER_ABERTO]),
            ),
        )
        .first()
    )
    janela = (
        db.session.query(JanelaDisponibilidade.id)
        .filter(JanelaDisponibilidade.motorista_id == motorista_id)
        .first()
    )
    if viagem_futura or janela:
        raise ConflictError(
            "Reatribua as viagens futuras e as janelas de disponibilidade do motorista "
            "antes de desativá-lo"
        )

    rotas = (
        db.session.query(Rota.nome)
        .filter(Rota.motorista_padrao_id == motorista_id)
        .order_by(Rota.nome)
        .all()
    )
    if rotas:
        nomes: list[str] = []
        for rota in rotas:
            nomes.append(rota.nome)
        raise ConflictError(
            "Defina outro motorista padrão nas rotas antes de desativá-lo: " + ", ".join(nomes)
        )


def _mudar_status(
    gestor_id: str,
    user_id: str,
    de: tuple[UserStatus, ...],
    para: UserStatus,
    msg_conflito: str,
    action: str,
    roles: tuple[UserRole, ...] = (UserRole.ALUNO, UserRole.MOTORISTA),
) -> User:
    """Gestor moves an account of its organization from one of `de` to `para`."""
    # A bad id is always 400, before any check on the caller.
    user_uuid = validate_uuid(user_id, "User ID")
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem alterar a situação de contas", require_active=True
    )
    user = _get_conta_gerenciavel(gestor, user_uuid, roles)
    # Cheap answer before locking the student's trips; re-checked under the lock below.
    if user.status not in de:
        raise ConflictError(msg_conflito)

    try:
        viagens_travadas: dict[Any, Viagem] = {}
        if para == UserStatus.DISABLED and isinstance(user, Aluno):
            # Same lock order as the rest of the system: vehicle and trip before the student.
            viagens_travadas = solicitacoes_service.travar_viagens_do_aluno(user.id)

        # Plain FOR UPDATE: it waits for the KEY SHARE locks that new trips/windows/routes take.
        db.session.execute(select(User.id).where(User.id == user.id).with_for_update())
        db.session.refresh(user)
        if user.status not in de:
            raise ConflictError(msg_conflito)

        if para == UserStatus.DISABLED:
            if isinstance(user, Aluno):
                solicitacoes_service.liberar_aluno(user, viagens_travadas)
            else:
                _exigir_motorista_sem_compromissos(user.id)
            # Stop push notifications; the app registers a new token on the next login.
            user.fcm_token = None

        user.status = para
        db.session.commit()
    except AppError:
        db.session.rollback()
        raise
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error changing account status: {e}", exc_info=True)
        raise AppError("Erro ao alterar a situação da conta", 500)

    audit_logger.log_user_action(
        action=action,
        user_id=gestor_id,
        resource_type="user",
        resource_id=user_id,
    )
    _preencher_status_motoristas([user])
    return user


def ativar_motorista(gestor_id: str, motorista_id: str) -> Motorista:
    """Gestor approves a newly created driver of the same organizacao (RF-02, RF-06)."""
    # Only approves a pending signup; reactivating a disabled account is reativar_conta.
    user = _mudar_status(
        gestor_id,
        motorista_id,
        de=(UserStatus.PENDING_SIGNUP,),
        para=UserStatus.ACTIVE,
        msg_conflito="Somente motoristas com cadastro pendente podem ser ativados",
        action="ativar_motorista",
        roles=(UserRole.MOTORISTA,),
    )
    return cast(Motorista, user)


def desativar_conta(gestor_id: str, user_id: str) -> User:
    """Gestor deactivates a passenger or driver account; login and existing tokens stop working."""
    # Only ACTIVE accounts, so reactivating back to ACTIVE never skips a pending signup/approval.
    return _mudar_status(
        gestor_id,
        user_id,
        de=(UserStatus.ACTIVE,),
        para=UserStatus.DISABLED,
        msg_conflito="Apenas contas ativas podem ser desativadas",
        action="desativar_conta",
    )


def reativar_conta(gestor_id: str, user_id: str) -> User:
    """Gestor reactivates a deactivated passenger or driver account."""
    return _mudar_status(
        gestor_id,
        user_id,
        de=(UserStatus.DISABLED,),
        para=UserStatus.ACTIVE,
        msg_conflito="Apenas contas desativadas podem ser reativadas",
        action="reativar_conta",
    )


def update_fcm_token(user_id: str, data: dict[str, Any]) -> None:
    """Update the FCM token for a user."""
    user = _get_user_or_404(user_id)
    user.fcm_token = data.get("fcm_token")
    db.session.commit()
