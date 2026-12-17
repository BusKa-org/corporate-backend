"""On-demand trip request (RF-10) and cancellation (RF-19)."""

from datetime import timedelta

from buska_core.transaction import lock_rows

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.transaction import transactional
from app.models.base import db
from app.models.enum import StatusSolicitacao, StatusViagem, TipoViagem, UserRole, UserStatus
from app.models.onibus import Onibus
from app.models.rota import Rota
from app.models.user import Aluno, Motorista, User
from app.models.viagem import AlunosConfirmados, SolicitacaoViagem, Viagem
from app.services import (
    capacidade_service,
    janelas_service,
    parametros_operacao_service,
    viagens_service,
)
from app.services.notificacao_service import NotificacaoService
from app.services.rotas_service import travar_e_reler_rota
from app.utils import tempo

# States in which the on-demand round occupies the vehicle.
ESTADOS_ATIVOS_SOB_DEMANDA = (
    StatusViagem.SOLICITADA,
    StatusViagem.BUFFER_ABERTO,
    StatusViagem.EM_ANDAMENTO,
)


def _buscar_aluno(user_id: str) -> Aluno:
    aluno = db.session.get(Aluno, user_id)
    if not aluno:
        raise ForbiddenError("Apenas alunos podem solicitar viagens")
    return aluno


def _escolher_motorista(janela):
    """The window's driver, or None if the account is not ACTIVE. Locks the driver row.

    An active driver on another trip, resting, paused or off hours is refused.
    """
    # Locked so a concurrent deactivation either sees this trip or runs before the re-read.
    lock_rows(db.session, (User.id, janela.motorista_id))
    motorista = db.session.get(Motorista, janela.motorista_id, populate_existing=True)
    if motorista is None or motorista.status != UserStatus.ACTIVE:
        return None
    pode, motivo, _ = viagens_service.disponibilidade_motorista(
        motorista, tempo.agora_utc(), considerar_pausa=True
    )
    if not pode:
        raise ConflictError(f"O motorista desta rota está indisponível no momento. {motivo}")
    return janela.motorista_id


def _mensagem_fora_da_janela(onibus_id, agora_local) -> str:
    dia = viagens_service._get_dia_semana_enum(agora_local.date())
    janelas = janelas_service.listar_janelas_do_dia(onibus_id, dia)
    if not janelas:
        return "Fora da janela de disponibilidade. Não há operação hoje."

    horarios = []
    for j in janelas:
        horarios.append(f"{j.hora_inicio.strftime('%H:%M')}–{j.hora_fim.strftime('%H:%M')}")
    return f"Fora da janela de disponibilidade. Horários de hoje: {', '.join(horarios)}."


def solicitar_viagem(user_id: str, rota_id: str) -> SolicitacaoViagem:
    """Register the student as interested in the on-demand route's round.

    Raises: ForbiddenError, NotFoundError, ValidationError, ConflictError
    """
    aluno = _buscar_aluno(user_id)

    rota = db.session.get(Rota, rota_id)
    if not rota or not rota.ativa:
        raise NotFoundError("Rota não encontrada")

    if rota.organizacao_id != aluno.organizacao_id:
        raise ForbiddenError("Acesso negado")

    if rota.tipo == TipoViagem.FIXA:
        raise ValidationError("Rota de horário fixo, use a confirmação de presença")

    with transactional():
        # Route first, as in rotas_service: a switch-off either sees this round or runs before it.
        travar_e_reler_rota(rota)
        if not rota.ligada:
            raise ValidationError("Rota desligada, não aceita novas solicitações")

        # Read after the lock: the gestor may have changed the vehicle while we waited.
        if rota.veiculo_padrao_id is None:
            raise ValidationError(
                "Rota sem veículo padrão definido, não é possível solicitar viagem"
            )
        veiculo_id = rota.veiculo_padrao_id

        # Vehicle serializes the first concurrent requests: only one creates the trip.
        # Student serializes their requests on routes of different vehicles: only one stays active.
        lock_rows(db.session, (Onibus.id, veiculo_id), (User.id, aluno.usuario_id))
        viagens_service.exigir_conta_ativa(aluno.usuario_id)

        agora_local = tempo.agora_local()
        janela = janelas_service.buscar_janela_ativa(veiculo_id, agora_local)
        if janela is None:
            raise ValidationError(_mensagem_fora_da_janela(veiculo_id, agora_local))

        solicitacao_ativa = (
            db.session.query(SolicitacaoViagem)
            .join(Viagem)
            .filter(
                SolicitacaoViagem.aluno_id == aluno.usuario_id,
                SolicitacaoViagem.status == StatusSolicitacao.ATIVA,
                Viagem.status.in_(ESTADOS_ATIVOS_SOB_DEMANDA),
            )
            .first()
        )
        if solicitacao_ativa:
            raise ConflictError("Você já possui uma solicitação de viagem ativa")

        em_outra_viagem = (
            db.session.query(AlunosConfirmados)
            .join(Viagem)
            .filter(
                AlunosConfirmados.aluno_id == aluno.usuario_id,
                AlunosConfirmados.confirmacao.is_(True),
                Viagem.status == StatusViagem.EM_ANDAMENTO,
            )
            .first()
        )
        if em_outra_viagem:
            raise ConflictError("Você já está em outra viagem em andamento")

        viagem = viagens_service.buscar_viagem_ativa_do_veiculo(veiculo_id)
        if viagem is not None:
            if viagem.status == StatusViagem.EM_ANDAMENTO:
                raise ConflictError("O veículo já está em rota, aguarde a próxima rodada")
            if viagem.rota_id != rota.id:
                raise ConflictError("O veículo está atendendo outra rota no momento")
        else:
            motorista_id = _escolher_motorista(janela)
            if motorista_id is None:
                raise ValidationError("Nenhum motorista ativo nesta janela de disponibilidade")
            viagem = Viagem(
                rota_id=rota.id,
                horario_rota_id=None,
                data=agora_local.date(),
                veiculo_id=veiculo_id,
                motorista_id=motorista_id,
                status=StatusViagem.SOLICITADA,
            )
            db.session.add(viagem)
            db.session.flush()

            NotificacaoService._criar_notificacao_interna(
                usuario_id=motorista_id,
                titulo="Nova solicitação de viagem",
                mensagem=f"Um passageiro solicitou a rota {rota.nome}. Inicie o percurso quando estiver pronto.",
            )

        solicitacao = SolicitacaoViagem(
            viagem_id=viagem.id,
            aluno_id=aluno.usuario_id,
            status=StatusSolicitacao.ATIVA,
        )
        db.session.add(solicitacao)
        db.session.flush()

        return solicitacao


def cancelar_solicitacao(user_id: str, viagem_id: str) -> SolicitacaoViagem:
    """Cancel the student's active request on the trip. After the start it becomes a dropout.

    Raises: ForbiddenError, NotFoundError, ValidationError
    """
    aluno = _buscar_aluno(user_id)

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    with transactional():
        viagem = travar_viagem(viagem)
        return cancelar_na_viagem_travada(aluno, viagem)


def travar_viagem(viagem: Viagem) -> Viagem:
    """Lock vehicle and trip and return the re-read trip.

    Same lock order as the request (vehicle, then trip): joining the round, starting
    the route and closing the buffer all wait for the cancellation.
    """
    lock_rows(db.session, (Onibus.id, viagem.veiculo_id))
    return (
        db.session.query(Viagem)
        .filter(Viagem.id == viagem.id)
        .with_for_update(key_share=True)
        .populate_existing()
        .one()
    )


def solicitacoes_ativas_do_aluno(aluno_id) -> list[SolicitacaoViagem]:
    return (
        db.session.query(SolicitacaoViagem)
        .join(Viagem, Viagem.id == SolicitacaoViagem.viagem_id)
        .filter(
            SolicitacaoViagem.aluno_id == aluno_id,
            SolicitacaoViagem.status == StatusSolicitacao.ATIVA,
            Viagem.status.in_(ESTADOS_ATIVOS_SOB_DEMANDA),
        )
        .populate_existing()
        .all()
    )


def cancelar_na_viagem_travada(aluno: Aluno, viagem: Viagem) -> SolicitacaoViagem:
    """Cancellation rules (RF-19), without commit. The trip must be locked (`travar_viagem`)."""
    solicitacao = (
        db.session.query(SolicitacaoViagem)
        .filter_by(
            viagem_id=viagem.id,
            aluno_id=aluno.usuario_id,
            status=StatusSolicitacao.ATIVA,
        )
        .populate_existing()
        .first()
    )
    if not solicitacao:
        raise NotFoundError("Solicitação ativa não encontrada para esta viagem")

    if viagem.status in (StatusViagem.FINALIZADA, StatusViagem.CANCELADA):
        raise ValidationError(
            f"Não é possível cancelar a solicitação de uma viagem com status {viagem.status.name}"
        )

    if viagem.status == StatusViagem.EM_ANDAMENTO:
        # Locked like embarque_service._travar_registro so a boarding in flight cannot slip
        # past this check. No deadlock: boarding locks credentials and this row, never the trip.
        passageiro = (
            db.session.query(AlunosConfirmados)
            .filter_by(viagem_id=viagem.id, aluno_id=aluno.usuario_id)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )
        if passageiro and passageiro.embarcou:
            raise ConflictError("Você já embarcou nesta viagem e não pode mais desistir dela")

        solicitacao.cancelada_em = tempo.agora_utc()
        # The seat is not reopened: the vehicle already left counting on the passenger.
        solicitacao.status = StatusSolicitacao.DESISTENCIA
        # Leaves the driver's boarding list (RF-16/RF-17).
        if passageiro:
            passageiro.confirmacao = False
        viagens_service.notificar_desistencia_ao_motorista(viagem, aluno)
        cancelar_se_sem_passageiros(viagem)
        return solicitacao

    if viagem.status not in (StatusViagem.SOLICITADA, StatusViagem.BUFFER_ABERTO):
        raise ValidationError(
            f"Não é possível cancelar a solicitação de uma viagem com status {viagem.status.name}"
        )

    solicitacao.cancelada_em = tempo.agora_utc()
    # The load vector only counts ATIVA requests: cancelling already gives the leg back (RF-14).
    solicitacao.status = StatusSolicitacao.CANCELADA
    db.session.flush()

    if viagem.status == StatusViagem.SOLICITADA:
        cancelar_se_sem_passageiros(viagem)

    return solicitacao


def cancelar_se_sem_passageiros(viagem: Viagem) -> bool:
    """Cancel the trip, without commit, when no active request is left, and tell the driver.

    Applies to gestor trips too: `garantida` only skips the minimum while someone is left.
    """
    restantes = (
        db.session.query(SolicitacaoViagem.id)
        .filter_by(viagem_id=viagem.id, status=StatusSolicitacao.ATIVA)
        .count()
    )
    if restantes > 0:
        return False

    viagens_service.marcar_cancelada(viagem)
    if viagem.motorista_id:
        NotificacaoService._criar_notificacao_interna(
            usuario_id=viagem.motorista_id,
            titulo="Viagem cancelada",
            mensagem="Nenhum passageiro restou na viagem, que foi cancelada. O veículo volta a ficar ocioso.",
        )
    return True


def declarar_trajeto(user_id: str, viagem_id: str, data: dict) -> SolicitacaoViagem:
    """RF-13: the student declares origin and destination in the buffer; capacity decides (RF-14).

    Whoever got the buffer notice without having requested joins the trip right here.
    Raises: ForbiddenError, NotFoundError, ValidationError, ConflictError
    """
    aluno = _buscar_aluno(user_id)

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    ja_solicitou = (
        db.session.query(SolicitacaoViagem.id)
        .filter_by(viagem_id=viagem.id, aluno_id=aluno.usuario_id, status=StatusSolicitacao.ATIVA)
        .first()
    )
    if not ja_solicitou and viagem.status == StatusViagem.BUFFER_ABERTO and viagem.rota_id:
        solicitar_viagem(user_id, str(viagem.rota_id))

    try:
        return capacidade_service.validar_e_reservar(
            viagem.id, aluno.usuario_id, data["ponto_origem_id"], data["ponto_destino_id"]
        )
    except ConflictError as e:
        raise ConflictError(f"{e.message}. Tente novamente na próxima rodada.") from e


def buscar_rodada_ativa(user_id: str, rota_id: str) -> dict:
    """Active round of the on-demand route, for users who missed the push (RF-12, secondary flow).

    Without a round, returns viagem None and today's windows.
    Raises: ForbiddenError, NotFoundError, ValidationError
    """
    user = db.session.get(User, user_id)
    if not user or user.role not in (UserRole.ALUNO, UserRole.GESTOR, UserRole.MOTORISTA):
        raise ForbiddenError("Acesso negado")

    rota = db.session.get(Rota, rota_id)
    if not rota or not rota.ativa:
        raise NotFoundError("Rota não encontrada")

    if rota.organizacao_id != user.organizacao_id:
        raise ForbiddenError("Acesso negado")

    if rota.tipo == TipoViagem.FIXA:
        raise ValidationError("Rota de horário fixo não tem rodada sob demanda")

    resultado: dict = {"viagem": None, "minha_solicitacao": None, "janelas_hoje": []}
    if rota.veiculo_padrao_id is None:
        return resultado

    agora_local = tempo.agora_local()
    dia = viagens_service._get_dia_semana_enum(agora_local.date())
    resultado["janelas_hoje"] = janelas_service.listar_janelas_do_dia(rota.veiculo_padrao_id, dia)

    viagem = viagens_service.buscar_viagem_ativa_do_veiculo(rota.veiculo_padrao_id)
    # Vehicle busy with another route: this route has no round.
    if viagem is None or viagem.rota_id != rota.id:
        return resultado

    segundos_restantes = None
    if viagem.status == StatusViagem.BUFFER_ABERTO and viagem.buffer_fim:
        segundos_restantes = int((viagem.buffer_fim - tempo.agora_utc()).total_seconds())
        if segundos_restantes < 0:
            segundos_restantes = 0

    resultado["viagem"] = {
        "id": viagem.id,
        "status": viagem.status.value,
        "rota_id": viagem.rota_id,
        "created_at": viagem.created_at,
        "inicio_real": viagem.inicio_real,
        "buffer_fim": viagem.buffer_fim,
        "segundos_restantes_buffer": segundos_restantes,
        "motorista": viagem.motorista,
        "veiculo": viagem.veiculo,
    }

    if user.role == UserRole.ALUNO:
        resultado["minha_solicitacao"] = (
            db.session.query(SolicitacaoViagem)
            .filter_by(viagem_id=viagem.id, aluno_id=user.id, status=StatusSolicitacao.ATIVA)
            .first()
        )

    return resultado


# Hooks the on-demand model plugs into the generic trip services (see extensoes_paqtcpb).


def gerar_viagem_garantida(user: User, rota: Rota, data_viagem, motorista_id) -> Viagem:
    """Gestor opens the on-demand round himself: SOLICITADA with no student request.

    Raises: ValidationError, ConflictError, NotFoundError
    """
    if user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas o gestor pode criar viagem garantida")
    if not motorista_id:
        raise ValidationError("Informe o motorista da viagem garantida")
    if data_viagem != tempo.agora_local().date():
        raise ValidationError("A viagem garantida sob demanda só pode ser criada para hoje")

    with transactional():
        travar_e_reler_rota(rota)
        if not rota.ligada:
            raise ValidationError("Rota desligada, não é possível gerar viagens")
        if rota.veiculo_padrao_id is None:
            raise ValidationError("Rota sem veículo padrão definido")
        lock_rows(db.session, (Onibus.id, rota.veiculo_padrao_id))
        if viagens_service.buscar_viagem_ativa_do_veiculo(rota.veiculo_padrao_id) is not None:
            raise ConflictError("O veículo já tem uma rodada sob demanda em andamento")

        motorista_uuid = viagens_service.exigir_motorista_ativo(motorista_id, rota.organizacao_id)
        viagens_service.exigir_alocacao_possivel(
            motorista_uuid,
            rota.veiculo_padrao_id,
            data_viagem,
            tempo.agora_local().time(),
            viagens_service.duracao_da_viagem(rota),
        )
        viagem = Viagem(
            rota_id=rota.id,
            horario_rota_id=None,
            data=data_viagem,
            veiculo_id=rota.veiculo_padrao_id,
            motorista_id=motorista_uuid,
            status=StatusViagem.SOLICITADA,
            garantida=True,
        )
        db.session.add(viagem)
        db.session.flush()
        NotificacaoService._criar_notificacao_interna(
            usuario_id=str(motorista_uuid),
            titulo="Viagem garantida",
            mensagem=f"O gestor criou uma viagem da rota {rota.nome}. Inicie o percurso quando estiver pronto.",
        )
        return viagem


def recusar_confirmacao_de_presenca(viagem: Viagem) -> None:
    raise ValidationError(
        "Viagens sob demanda não usam confirmação de presença. "
        "Solicite a viagem pela rota (POST /v1/rotas/<id>/solicitacoes)."
    )


def gravar_pausa_entre_viagens(viagem: Viagem) -> None:
    """The organization pause goes to `pausa_ate` and only follows on-demand trips."""
    rota = viagem.rota
    parametros = parametros_operacao_service.parametros_da_organizacao(rota.organizacao_id)
    if parametros.pausa_entre_viagens_minutos > 0:
        viagem.motorista.pausa_ate = viagem.fim_real + timedelta(
            minutes=parametros.pausa_entre_viagens_minutos
        )


def motorista_tem_rodada_aberta(motorista_id) -> bool:
    """An open on-demand round blocks whatever its date (it may cross midnight)."""
    rodada = (
        db.session.query(Viagem.id)
        .filter(
            Viagem.motorista_id == motorista_id,
            Viagem.status.in_([StatusViagem.SOLICITADA, StatusViagem.BUFFER_ABERTO]),
        )
        .first()
    )
    return rodada is not None


def viagens_solicitadas_pelo_aluno(aluno_id) -> list:
    viagem_ids = []
    for solicitacao in solicitacoes_ativas_do_aluno(aluno_id):
        viagem_ids.append(solicitacao.viagem_id)
    return viagem_ids


def cancelar_solicitacoes_do_aluno(aluno: Aluno, viagens_travadas: dict, **_) -> None:
    """RF-19 on deactivation or deletion; the generic side already checked every trip."""
    for solicitacao in solicitacoes_ativas_do_aluno(aluno.usuario_id):
        cancelar_na_viagem_travada(aluno, viagens_travadas[solicitacao.viagem_id])


def cancelar_solicitacoes_da_viagem(
    viagem: Viagem, alunos_notificados: set, complemento_motivo: str, **_
) -> None:
    """The gestor cancelled the trip: cancel its requests and tell whoever was not told yet."""
    solicitacoes = SolicitacaoViagem.query.filter_by(
        viagem_id=viagem.id, status=StatusSolicitacao.ATIVA
    ).all()
    for solicitacao in solicitacoes:
        solicitacao.status = StatusSolicitacao.CANCELADA
        solicitacao.cancelada_em = tempo.agora_utc()
        if solicitacao.aluno_id in alunos_notificados:
            continue
        alunos_notificados.add(solicitacao.aluno_id)
        NotificacaoService._criar_notificacao_interna(
            usuario_id=solicitacao.aluno_id,
            titulo="Viagem Cancelada",
            mensagem=f"Atenção! A viagem sob demanda que você solicitou foi cancelada pela organização. Faça uma nova solicitação se ainda precisar.{complemento_motivo}",
        )
