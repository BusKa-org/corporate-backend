"""Trips (Viagem) service - trip management, student confirmations."""

import logging
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from buska_core.geo import haversine_distance_meters
from flask import current_app
from sqlalchemy import Interval, and_, case, exists, func, literal, or_, select

from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.transaction import transactional
from app.extensions import scheduler
from app.models.base import db
from app.models.enum import (
    DiaDaSemana,
    SentidoViagem,
    StatusMotorista,
    StatusSolicitacao,
    StatusViagem,
    TipoViagem,
    UserRole,
    UserStatus,
)
from app.models.geo import Ponto
from app.models.onibus import JanelaDisponibilidade, Onibus
from app.models.rota import DiasOperacao, HorarioRota, Rota, RotaAluno, RotaPonto
from app.models.user import Aluno, Motorista, User
from app.models.viagem import (
    AlunosConfirmados,
    SolicitacaoViagem,
    TelemetriaViagem,
    Viagem,
    ViagemPonto,
)
from app.services import capacidade_service, parametros_operacao_service
from app.services.notificacao_service import NotificacaoService
from app.services.rotas_service import travar_e_reler_rota, travar_rota
from app.services.ticket_service import (
    cobrar_confirmacao,
    devolver_a_todos_os_confirmados,
    devolver_ao_desmarcar,
    tratar_tickets_ao_finalizar,
)
from app.tasks.viagem_tasks import realizar_auto_checkin
from app.utils import audit_logger, tempo, validate_uuid

logger = logging.getLogger(__name__)


def _get_dia_semana_enum(data_obj: date) -> DiaDaSemana:
    """Convert weekday (0=Monday) to DiaDaSemana enum."""
    dias_map = {
        0: DiaDaSemana.SEG,
        1: DiaDaSemana.TER,
        2: DiaDaSemana.QUA,
        3: DiaDaSemana.QUI,
        4: DiaDaSemana.SEX,
        5: DiaDaSemana.SAB,
        6: DiaDaSemana.DOM,
    }
    dia = dias_map.get(data_obj.weekday())
    if not dia:
        raise ValidationError("Data inválida para cálculo do dia da semana")
    return dia


def juntar_rota(query):
    """Join Rota for any trip: on-demand trips have no horario_rota, only rota_id."""
    # rota_id is nullable and older fixed trips may only have horario_rota_id
    return query.outerjoin(HorarioRota, Viagem.horario_rota_id == HorarioRota.id).join(
        Rota, Rota.id == func.coalesce(Viagem.rota_id, HorarioRota.rota_id)
    )


def _rota_da_viagem(viagem: Viagem) -> Rota | None:
    # On-demand trips have no horario_rota; older fixed trips may lack rota_id.
    if viagem.rota is not None:
        return viagem.rota
    if viagem.horario_rota is not None:
        return viagem.horario_rota.rota
    return None


def _exigir_viagem_da_organizacao(viagem: Viagem, user: User) -> None:
    """Raise NotFoundError unless the trip's route belongs to the user's organização."""
    # 404, not 403, so trip ids do not leak across tenants.
    rota = _rota_da_viagem(viagem)
    if rota is None or rota.organizacao_id != user.organizacao_id:
        raise NotFoundError("Viagem não encontrada")


def _travar_viagem(viagem_id) -> Viagem:
    """Reload the trip with a row lock held until commit.

    Raises: NotFoundError
    """
    # key_share: FOR NO KEY UPDATE, so inserts of rows that reference the trip are not blocked.
    viagem = (
        db.session.query(Viagem)
        .filter(Viagem.id == viagem_id)
        .with_for_update(of=Viagem, key_share=True)
        .populate_existing()
        .first()
    )
    # The trip may have been deleted while we waited for the lock.
    if viagem is None:
        raise NotFoundError("Viagem não encontrada")
    return viagem


def _popular_dados_da_viagem(viagem_obj: Viagem, rota_obj: Rota) -> None:
    """Copy the route's stops to the trip.

    Passengers are no longer copied from a permanent subscription: each trip has
    its own list, created when the student confirms presence (fixed trip) or when
    the on-demand buffer closes (RF-15).
    """
    pontos_rota = (
        db.session.query(RotaPonto).filter_by(rota_id=rota_obj.id).order_by(RotaPonto.ordem).all()
    )

    ordem_real = 1
    for pr in pontos_rota:
        vp = ViagemPonto(
            viagem_id=viagem_obj.id, ponto_id=pr.ponto_id, ordem=ordem_real, visitado=False
        )
        db.session.add(vp)
        ordem_real += 1


def get_proximas_viagens_aluno(user_id: str) -> list[Viagem]:
    """Returns upcoming scheduled trips for the logged student."""
    aluno = db.session.get(User, user_id)
    if not aluno or aluno.role != UserRole.ALUNO:
        raise ForbiddenError("Apenas alunos podem ver sua agenda de viagens")

    hoje = tempo.agora_local().date()

    query = (
        juntar_rota(db.session.query(Viagem))
        .join(RotaAluno, Rota.id == RotaAluno.rota_id)
        .outerjoin(
            AlunosConfirmados,
            (AlunosConfirmados.viagem_id == Viagem.id) & (AlunosConfirmados.aluno_id == aluno.id),
        )
        # NOTE: ViagemAgendaAlunoResponseSchema._find_confirmacao takes records[0]
        # from alunos_confirmados. This only works correctly because each aluno
        # has at most one confirmation per viagem (composite PK). If this query
        # ever needs to return all students' confirmations, add
        # .options(contains_eager(Viagem.alunos_confirmados)) to pre-filter the
        # relationship to this aluno via the outerjoin above.
        .filter(
            RotaAluno.aluno_id == aluno.id,
            Viagem.status.in_([StatusViagem.AGENDADA, StatusViagem.EM_ANDAMENTO]),
            Viagem.data >= hoje,
        )
        .order_by(Viagem.data.asc(), HorarioRota.horario_saida.asc().nulls_last())
    )

    viagens = query.all()

    return viagens


def confirmar_presenca_aluno(
    user_id: str, viagem_id: str, data: dict[str, Any]
) -> AlunosConfirmados:
    """Student confirms or cancels attendance."""
    aluno = db.session.get(Aluno, user_id)
    if not aluno:
        # fallback to role check (polymorphic table)
        aluno_user = db.session.get(User, user_id)
        if aluno_user and aluno_user.role == UserRole.ALUNO:
            aluno = db.session.get(Aluno, user_id)

    if not aluno:
        raise ForbiddenError("Aluno não encontrado")

    confirmacao: bool = data["confirmacao"]
    ponto_embarque_id = data.get("ponto_embarque_id")

    with transactional():
        viagem = db.session.get(Viagem, viagem_id)
        if not viagem:
            raise NotFoundError("Viagem não encontrada")

        if viagem.rota and viagem.rota.tipo == TipoViagem.SOB_DEMANDA:
            raise ValidationError(
                "Viagens sob demanda não usam confirmação de presença. "
                "Solicite a viagem pela rota (POST /v1/rotas/<id>/solicitacoes)."
            )

        horario = viagem.horario_rota
        if not horario:
            raise NotFoundError("Horário da viagem não encontrado")

        # Trip before student, the system-wide lock order (travar_viagem, excluir_conta).
        # FOR SHARE: confirmers of one trip run in parallel, but INICIAR's FOR UPDATE waits.
        viagem = (
            db.session.query(Viagem)
            .filter(Viagem.id == viagem.id)
            .with_for_update(read=True)
            .populate_existing()
            .one()
        )
        # A double tap waits for the first and finds the record already created (200,
        # same result) instead of hitting the PK (409).
        db.session.execute(
            select(User.id).where(User.id == aluno.usuario_id).with_for_update(key_share=True)
        )
        capacidade_service.exigir_conta_ativa(aluno.usuario_id)

        if viagem.status == StatusViagem.EM_ANDAMENTO and not confirmacao:
            desistencia = _desistir_apos_partida(viagem, aluno)
            if desistencia is not None:
                return desistencia
            # Never confirmed: falls through to the plain unconfirm, a 200 as before.
        # Once the trip left, attendance is evidence (no-show/boarding) and only a dropout
        # may still change it.
        elif viagem.status != StatusViagem.AGENDADA:
            raise ConflictError(
                f"Não é possível alterar a presença em uma viagem com status {viagem.status.name}"
            )

        registro = db.session.get(
            AlunosConfirmados, (viagem.id, aluno.usuario_id), populate_existing=True
        )

        if not registro:
            inscricao = db.session.get(RotaAluno, (horario.rota_id, aluno.usuario_id))
            if not inscricao:
                raise ForbiddenError("Você não está inscrito na rota desta viagem")

            registro = AlunosConfirmados(
                viagem_id=viagem.id,
                aluno_id=aluno.usuario_id,
                confirmacao=False,
                ponto_embarque_id=None,
                ponto_destino_id=None,
            )
            db.session.add(registro)

        if confirmacao:
            inscrito_em_outra = (
                db.session.query(AlunosConfirmados)
                .join(Viagem)
                .filter(
                    AlunosConfirmados.aluno_id == aluno.usuario_id,
                    AlunosConfirmados.viagem_id != viagem.id,
                    AlunosConfirmados.confirmacao.is_(True),
                    Viagem.status == StatusViagem.EM_ANDAMENTO,
                )
                .first()
            )
            if inscrito_em_outra:
                raise ConflictError("Você já está em outra viagem em andamento")

            # schema already enforces ponto_embarque_id presence on confirmacao=True
            ponto_valido = (
                db.session.query(RotaPonto)
                .filter_by(rota_id=horario.rota_id, ponto_id=ponto_embarque_id)
                .first()
            )
            if not ponto_valido:
                raise NotFoundError("Ponto de embarque não encontrado na rota")

            ponto_destino_inferido = None
            if horario.sentido == SentidoViagem.IDA:
                if aluno.instituicao and aluno.instituicao.ponto_id:
                    ponto_destino_inferido = aluno.instituicao.ponto_id
            else:
                if aluno.ponto_casa_id:
                    ponto_destino_inferido = aluno.ponto_casa_id

            cobrar_confirmacao(aluno, viagem, horario, registro, datetime.now(UTC))

            registro.confirmacao = True
            registro.ponto_embarque_id = ponto_embarque_id
            registro.ponto_destino_id = ponto_destino_inferido
        else:
            devolver_ao_desmarcar(registro, viagem, datetime.now(UTC))
            registro.confirmacao = False
            registro.ponto_embarque_id = None
            registro.ponto_destino_id = None

        return registro


def notificar_desistencia_ao_motorista(viagem: Viagem, aluno: Aluno) -> None:
    """Tells the driver a passenger dropped out of a trip in progress (fixed or on-demand)."""
    if viagem.motorista_id:
        NotificacaoService._criar_notificacao_interna(
            usuario_id=viagem.motorista_id,
            titulo="Desistência de passageiro",
            mensagem=f"O passageiro {aluno.nome} desistiu da viagem em andamento.",
        )


def _desistir_apos_partida(viagem: Viagem, aluno: Aluno) -> AlunosConfirmados | None:
    """Fixed trip dropout after departure: leaves the boarding list, the dashboard lists it.

    Returns None when the student has no attendance row, so the caller keeps the old 200.
    """
    # Same row lock as boarding (embarque_service._travar_registro): either the boarding
    # or the dropout wins, never both.
    registro = (
        db.session.query(AlunosConfirmados)
        .filter_by(viagem_id=viagem.id, aluno_id=aluno.usuario_id)
        .with_for_update()
        .populate_existing()
        .one_or_none()
    )
    if registro is None:
        return None
    if registro.embarcou:
        raise ConflictError("Você já embarcou nesta viagem e não pode mais desistir dela")
    # Already unconfirmed (or a repeated dropout): idempotent, keeps the first desistencia_em.
    if not registro.confirmacao:
        return registro

    devolver_ao_desmarcar(registro, viagem, datetime.now(UTC))
    registro.confirmacao = False
    registro.desistencia_em = _agora()
    notificar_desistencia_ao_motorista(viagem, aluno)
    return registro


def listar_pontos_embarque(user_id: str, viagem_id: str) -> list[dict]:
    """Return the boarding stops available for a specific trip.

    Raises: ForbiddenError, NotFoundError, AppError
    """
    aluno = db.session.get(User, user_id)
    if not aluno or aluno.role != UserRole.ALUNO:
        raise ForbiddenError("Acesso restrito a alunos")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    rota_id = viagem.rota_id
    if rota_id is None and viagem.horario_rota is not None:
        rota_id = viagem.horario_rota.rota_id
    if rota_id is None:
        raise NotFoundError("Rota da viagem não encontrada")

    inscricao = db.session.query(RotaAluno).filter_by(rota_id=rota_id, aluno_id=aluno.id).first()

    if not inscricao:
        raise ForbiddenError("Você não está inscrito na rota desta viagem")

    pontos_query = (
        db.session.query(RotaPonto, Ponto)
        .join(Ponto, RotaPonto.ponto_id == Ponto.id)
        .filter(RotaPonto.rota_id == rota_id)
        .order_by(RotaPonto.ordem)
        .all()
    )

    resultado = []
    for rp, ponto_obj in pontos_query:
        resultado.append(
            {
                "ponto_id": str(ponto_obj.id),
                "apelido": ponto_obj.apelido,
                "latitude": float(ponto_obj.latitude),
                "longitude": float(ponto_obj.longitude),
                "ordem": rp.ordem,
            }
        )

    return resultado


def exigir_motorista_ativo(motorista_id: Any, organizacao_id: Any) -> uuid.UUID:
    """Lock the driver row first: a concurrent deactivation either sees the new work or wins."""
    motorista_uuid = validate_uuid(str(motorista_id), "ID do motorista")
    db.session.execute(
        select(User.id).where(User.id == motorista_uuid).with_for_update(key_share=True)
    )
    motorista = db.session.get(Motorista, motorista_uuid, populate_existing=True)
    if not motorista:
        raise NotFoundError("Motorista não encontrado")
    if motorista.organizacao_id != organizacao_id:
        raise ValidationError("Motorista não pertence à organização")
    if motorista.status != UserStatus.ACTIVE:
        raise ValidationError("Motorista sem cadastro ativo")
    return motorista_uuid


def duracao_da_viagem(rota: Rota) -> timedelta:
    """How long a trip of `rota` occupies its driver and vehicle (RF-05)."""
    minutos = rota.duracao_estimada_minutos
    if minutos is None:
        minutos = current_app.config["VIAGEM_DURACAO_PADRAO_MINUTOS"]
    return timedelta(minutes=minutos)


def _horario_ocupado(filtro: Any, inicio: datetime, fim: datetime, excluir: Any = None) -> bool:
    """Another trip matching `filtro` overlaps [inicio, fim), in naive local time.

    Fixed trips occupy from their departure; on-demand ones (no horario_rota) from their
    start, or creation while not started, and only while active. Both for their route's
    duration. Lock the vehicle and driver first, so a concurrent booking is seen.
    `excluir` is a trip id left out (the trip being re-checked).
    """
    fuso = current_app.config["TIMEZONE"]
    duracao = func.coalesce(
        Rota.duracao_estimada_minutos, current_app.config["VIAGEM_DURACAO_PADRAO_MINUTOS"]
    ) * literal(timedelta(minutes=1), Interval)
    inicio_outra = case(
        (Viagem.horario_rota_id.isnot(None), Viagem.data + HorarioRota.horario_saida),
        else_=func.timezone(fuso, func.coalesce(Viagem.inicio_real, Viagem.created_at)),
    )
    fixa_pendente = and_(
        Viagem.horario_rota_id.isnot(None),
        Viagem.status.notin_((StatusViagem.CANCELADA, StatusViagem.FINALIZADA)),
        # Durations are at most 24 h, so only a trip of the day before or after can reach in.
        Viagem.data.between(inicio.date() - timedelta(days=1), fim.date()),
    )
    sob_demanda_ativa = and_(
        Viagem.horario_rota_id.is_(None),
        Viagem.status.in_(ESTADOS_ATIVOS_SOB_DEMANDA),
    )
    consulta = juntar_rota(db.session.query(Viagem.id)).filter(
        filtro,
        or_(fixa_pendente, sob_demanda_ativa),
        inicio_outra < fim,
        inicio_outra + duracao > inicio,
    )
    if excluir is not None:
        consulta = consulta.filter(Viagem.id != excluir)
    return consulta.first() is not None


def exigir_viagens_agendadas_sem_sobreposicao(rota: Rota) -> None:
    """After `rota`'s duration changed: its scheduled trips must not overlap another trip.

    Locks every vehicle, then every driver, of those trips. Call with the route locked.
    """
    db.session.flush()  # the overlap query reads the route's new duration
    viagens = (
        db.session.query(Viagem, HorarioRota.horario_saida)
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .filter(
            HorarioRota.rota_id == rota.id,
            Viagem.status == StatusViagem.AGENDADA,
            Viagem.data >= tempo.agora_local().date(),
        )
        .all()
    )
    veiculo_ids: set[Any] = set()
    motorista_ids: set[Any] = set()
    for viagem, _ in viagens:
        if viagem.veiculo_id is not None:
            veiculo_ids.add(viagem.veiculo_id)
        if viagem.motorista_id is not None:
            motorista_ids.add(viagem.motorista_id)
    # Vehicles before drivers, each in id order, as in gerar_viagem.
    for veiculo_id in sorted(veiculo_ids):
        db.session.execute(
            select(Onibus.id).where(Onibus.id == veiculo_id).with_for_update(key_share=True)
        )
    for motorista_id in sorted(motorista_ids):
        db.session.execute(
            select(User.id).where(User.id == motorista_id).with_for_update(key_share=True)
        )
    duracao = duracao_da_viagem(rota)
    for viagem, saida in viagens:
        inicio = datetime.combine(viagem.data, saida)
        quando = f"{viagem.data.strftime('%d/%m/%Y')} às {saida.strftime('%H:%M')}"
        fim = inicio + duracao
        if viagem.motorista_id is not None and _horario_ocupado(
            Viagem.motorista_id == viagem.motorista_id, inicio, fim, excluir=viagem.id
        ):
            raise ConflictError(
                f"O motorista já tem outra viagem que se sobrepõe à de {quando} com a nova duração"
            )
        if viagem.veiculo_id is not None and _horario_ocupado(
            Viagem.veiculo_id == viagem.veiculo_id, inicio, fim, excluir=viagem.id
        ):
            raise ConflictError(
                f"O veículo já tem outra viagem que se sobrepõe à de {quando} com a nova duração"
            )


def exigir_alocacao_possivel(
    motorista_id: uuid.UUID | None, veiculo_id: Any, dia: date, hora: time, duracao: timedelta
) -> None:
    """The driver and the vehicle can take a trip on `dia` leaving at `hora` (local time)
    and lasting `duracao`.

    Only rules known in advance; on another trip, resting or paused is checked at the start.
    Lock the vehicle, then the driver (exigir_motorista_ativo), before calling it.

    Raises: ValidationError, ConflictError, NotFoundError
    """
    if dia < tempo.agora_local().date():
        raise ValidationError("Não é possível gerar viagem para uma data passada")
    dia_semana = _get_dia_semana_enum(dia)
    quando = f"{dia.strftime('%d/%m/%Y')} às {hora.strftime('%H:%M')}"
    inicio = datetime.combine(dia, hora)
    fim = inicio + duracao

    if motorista_id is not None:
        motorista = db.session.get(Motorista, motorista_id)
        if motorista is None:
            raise NotFoundError("Motorista não encontrado")
        motivo = motivo_fora_do_expediente(motorista, dia_semana, hora)
        if motivo is not None:
            raise ValidationError(motivo)
        if _horario_ocupado(Viagem.motorista_id == motorista_id, inicio, fim):
            raise ConflictError(f"O motorista já tem outra viagem que se sobrepõe à de {quando}")

    if veiculo_id is not None:
        if not _veiculo_na_janela(veiculo_id, dia_semana, hora):
            raise ValidationError(
                f"Veículo fora da janela de disponibilidade em {dia_semana.value} {quando}"
            )
        if _horario_ocupado(Viagem.veiculo_id == veiculo_id, inicio, fim):
            raise ConflictError(f"O veículo já tem outra viagem que se sobrepõe à de {quando}")


def _veiculo_na_janela(veiculo_id: Any, dia: DiaDaSemana, hora: time) -> bool:
    """RF-05: inside one of the vehicle's windows. A vehicle with no window has no limit."""
    janelas = db.session.query(JanelaDisponibilidade.id).filter(
        JanelaDisponibilidade.onibus_id == veiculo_id
    )
    if janelas.first() is None:
        return True
    dentro = janelas.filter(
        JanelaDisponibilidade.dia == dia,
        JanelaDisponibilidade.hora_inicio <= hora,
        JanelaDisponibilidade.hora_fim > hora,
    ).first()
    return dentro is not None


def _resolver_horario(rota: Rota, dia: DiaDaSemana, horario_rota_id: Any) -> HorarioRota:
    """Active schedule of the route for the weekday: the one asked for, or the only one.

    Raises: NotFoundError, ValidationError
    """
    ativos_no_dia = (
        db.session.query(HorarioRota)
        .join(DiasOperacao)
        .filter(
            HorarioRota.rota_id == rota.id,
            HorarioRota.ativo.is_(True),
            DiasOperacao.dia == dia,
        )
        .order_by(HorarioRota.horario_saida)
    )

    if horario_rota_id is None:
        candidatos = ativos_no_dia.all()
        if not candidatos:
            raise NotFoundError(f"Horário não encontrado para a rota {rota.nome} em {dia.value}")
        if len(candidatos) > 1:
            opcoes = []
            for h in candidatos:
                opcoes.append(
                    {
                        "id": str(h.id),
                        "sentido": h.sentido.value,
                        "horario_saida": h.horario_saida.strftime("%H:%M"),
                    }
                )
            raise ValidationError(
                f"A rota tem {len(candidatos)} horários em {dia.value}; informe horario_rota_id",
                details={"horarios": opcoes},
            )
        return candidatos[0]

    horario = db.session.get(HorarioRota, horario_rota_id)
    if not horario or horario.rota_id != rota.id:
        raise NotFoundError("Horário não encontrado nesta rota")

    if not horario.ativo:
        raise NotFoundError("Horário não está mais ativo; use o horário atual")

    for dia_operacao in horario.dias:
        if dia_operacao.dia == dia:
            return horario
    raise ValidationError(f"O horário informado não opera em {dia.value}")


def _gerar_viagem_garantida(user: User, rota: Rota, data_viagem: date, motorista_id: Any) -> Viagem:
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
        # Same lock as solicitar_viagem: a student request and this creation run one after the other.
        travar_e_reler_rota(rota)
        if not rota.ligada:
            raise ValidationError("Rota desligada, não é possível gerar viagens")
        if rota.veiculo_padrao_id is None:
            raise ValidationError("Rota sem veículo padrão definido")
        db.session.execute(
            select(Onibus.id)
            .where(Onibus.id == rota.veiculo_padrao_id)
            .with_for_update(key_share=True)
        )
        if buscar_viagem_ativa_do_veiculo(rota.veiculo_padrao_id) is not None:
            raise ConflictError("O veículo já tem uma rodada sob demanda em andamento")

        motorista_uuid = exigir_motorista_ativo(motorista_id, rota.organizacao_id)
        exigir_alocacao_possivel(
            motorista_uuid,
            rota.veiculo_padrao_id,
            data_viagem,
            tempo.agora_local().time(),
            duracao_da_viagem(rota),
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


def gerar_viagem(user_id: str, data_input: dict) -> Viagem:
    """Generate ONE trip for ONE specific route (manual mode).

    Raises: ForbiddenError, NotFoundError, ValidationError, ConflictError, AppError
    """
    user = db.session.get(User, user_id)
    if not user or user.role not in (UserRole.GESTOR, UserRole.MOTORISTA):
        raise ForbiddenError("Permissão negada")

    rota_id = data_input.get("rota_id")
    motorista_id = data_input.get("motorista_id")

    data_viagem = data_input.get("data")
    if not data_viagem:
        raise ValidationError("Data é obrigatória")

    rota = db.session.get(Rota, rota_id)
    if not rota or not rota.ativa:
        raise NotFoundError("Rota não encontrada")

    if rota.organizacao_id != user.organizacao_id:
        raise ForbiddenError("Acesso negado")

    if rota.tipo == TipoViagem.SOB_DEMANDA:
        return _gerar_viagem_garantida(user, rota, data_viagem, motorista_id)

    dia_semana = _get_dia_semana_enum(data_viagem)

    # Same lock as the schedule edits in rotas_service: two generators, or a generator
    # and an edit, run one after the other, and every read below sees the committed state.
    travar_e_reler_rota(rota)
    if not rota.ligada:
        raise ValidationError("Rota desligada, não é possível gerar viagens")
    if rota.veiculo_padrao_id is None:
        raise ValidationError("Rota sem veículo padrão definido")
    horario_selecionado = _resolver_horario(rota, dia_semana, data_input.get("horario_rota_id"))

    # By time and direction, not horario_rota_id: a versioned schedule gets a new id.
    existente = (
        db.session.query(Viagem.id)
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .filter(
            HorarioRota.rota_id == rota.id,
            HorarioRota.sentido == horario_selecionado.sentido,
            HorarioRota.horario_saida == horario_selecionado.horario_saida,
            Viagem.data == data_viagem,
            Viagem.status != StatusViagem.CANCELADA,
        )
        .first()
    )
    if existente:
        raise ConflictError(
            f"Viagem já gerada para este dia/horário: {data_viagem} {horario_selecionado.horario_saida.strftime('%H:%M')}"
        )

    with transactional():
        # Vehicle before driver, as in solicitar_viagem and janelas_service: two routes
        # sharing the vehicle book the same slot one after the other.
        db.session.execute(
            select(Onibus.id)
            .where(Onibus.id == rota.veiculo_padrao_id)
            .with_for_update(key_share=True)
        )
        motorista_uuid = None
        if motorista_id:
            motorista_uuid = exigir_motorista_ativo(motorista_id, rota.organizacao_id)
        exigir_alocacao_possivel(
            motorista_uuid,
            rota.veiculo_padrao_id,
            data_viagem,
            horario_selecionado.horario_saida,
            duracao_da_viagem(rota),
        )
        nova_viagem = Viagem(
            data=data_viagem,
            horario_rota_id=horario_selecionado.id,
            rota_id=rota.id,
            motorista_id=motorista_id,
            veiculo_id=rota.veiculo_padrao_id,
            status=StatusViagem.AGENDADA,
            custo_tickets=horario_selecionado.custo_tickets,
        )
        db.session.add(nova_viagem)
        db.session.flush()  # ensure nova_viagem.id

        _popular_dados_da_viagem(nova_viagem, rota)

        return nova_viagem


def calcular_fim_descanso(
    periodos: list[tuple[datetime, datetime | None]],
    agora: datetime,
    max_direcao: timedelta,
    descanso: timedelta,
) -> datetime | None:
    """Return when the driver may drive again, or None if they may drive now.

    `periodos` are (inicio, fim) of the driver's trips; fim=None means still driving.
    Trips separated by a gap of at least `descanso` count as a rest and reset the
    continuous driving time.
    """
    bloco_inicio: datetime | None = None
    ultimo_fim: datetime | None = None
    for inicio, fim in sorted(periodos, key=lambda p: p[0]):
        if fim is None:
            fim = agora
        if ultimo_fim is None or inicio - ultimo_fim >= descanso:
            bloco_inicio = inicio
            ultimo_fim = fim
        elif fim > ultimo_fim:
            ultimo_fim = fim

    if bloco_inicio is None or ultimo_fim is None:
        return None
    if agora - ultimo_fim >= descanso:
        return None
    if ultimo_fim - bloco_inicio < max_direcao:
        return None
    return ultimo_fim + descanso


def _agora() -> datetime:
    """Current time; a function so tests can patch it."""
    return tempo.agora_utc()


def _periodos_de_direcao(
    motorista_id: Any, agora: datetime
) -> list[tuple[datetime, datetime | None]]:
    """(inicio_real, fim_real) of the driver's trips started in the last 24 h."""
    # A continuous driving stretch longer than 24 h would already have been blocked.
    viagens = (
        db.session.query(Viagem.inicio_real, Viagem.fim_real)
        .filter(
            Viagem.motorista_id == motorista_id,
            Viagem.inicio_real.isnot(None),
            Viagem.inicio_real >= agora - timedelta(hours=24),
        )
        .all()
    )
    periodos: list[tuple[datetime, datetime | None]] = []
    for inicio_real, fim_real in viagens:
        periodos.append((inicio_real, fim_real))
    return periodos


def _fim_descanso_motorista(motorista: Motorista, agora: datetime) -> datetime | None:
    horas_max = current_app.config["MOTORISTA_HORAS_MAX_DIRECAO"]
    minutos_descanso = current_app.config["MOTORISTA_DESCANSO_MINUTOS"]
    return calcular_fim_descanso(
        _periodos_de_direcao(motorista.id, agora),
        agora,
        timedelta(hours=horas_max),
        timedelta(minutes=minutos_descanso),
    )


# An open buffer already commits the driver: they are about to leave on that trip.
ESTADOS_EM_ROTA = (StatusViagem.BUFFER_ABERTO, StatusViagem.EM_ANDAMENTO)


def motoristas_em_viagem(motorista_ids: list[Any]) -> set[Any]:
    """Ids, among `motorista_ids`, of drivers with a trip in ESTADOS_EM_ROTA (one query)."""
    if not motorista_ids:
        return set()
    linhas = (
        db.session.query(Viagem.motorista_id)
        .filter(
            Viagem.motorista_id.in_(motorista_ids),
            Viagem.status.in_(ESTADOS_EM_ROTA),
        )
        .distinct()
        .all()
    )
    ids: set[Any] = set()
    for (motorista_id,) in linhas:
        ids.add(motorista_id)
    return ids


def status_motorista(
    motorista: Motorista, agora: datetime, em_viagem: bool | None = None
) -> StatusMotorista:
    """Driver state, computed from trips and `descanso_ate` (never stored).

    Pass `em_viagem` (from `motoristas_em_viagem`) to skip the EXISTS query in lists.
    """
    if em_viagem is None:
        em_viagem = db.session.query(
            exists().where(
                Viagem.motorista_id == motorista.id,
                Viagem.status.in_(ESTADOS_EM_ROTA),
            )
        ).scalar()
    if em_viagem:
        return StatusMotorista.EM_ROTA
    if motorista.descanso_ate is not None and motorista.descanso_ate > agora:
        return StatusMotorista.EM_DESCANSO_OBRIGATORIO
    return StatusMotorista.ATIVO


def _horario_liberacao(liberado_em: datetime, agora_local: datetime) -> str:
    liberado_local = liberado_em.astimezone(agora_local.tzinfo)
    horario = liberado_local.strftime("%H:%M")
    if liberado_local.date() != agora_local.date():
        horario += liberado_local.strftime(" do dia %d/%m")
    return horario


def motivo_fora_do_expediente(motorista: Motorista, dia: DiaDaSemana, hora: time) -> str | None:
    """Why the driver does not work on `dia` at `hora` (local), or None if they do."""
    inicio = motorista.horario_inicio
    fim = motorista.horario_fim

    dia_do_turno = dia
    # The after-midnight part of a 22:00-06:00 shift belongs to the day the shift started.
    if inicio is not None and fim is not None and inicio >= fim and hora < fim:
        semana = list(DiaDaSemana)
        dia_do_turno = semana[semana.index(dia) - 1]

    if motorista.dias_trabalho:
        if dia_do_turno.value not in motorista.dias_trabalho:
            dias = ", ".join(motorista.dias_trabalho)
            return f"{dia_do_turno.value} não é dia de trabalho do motorista (dias: {dias})"

    if inicio is not None and fim is not None:
        if inicio < fim:
            dentro = inicio <= hora < fim
        else:
            # Shift that crosses midnight, e.g. 22:00-06:00
            dentro = hora >= inicio or hora < fim
        if not dentro:
            return (
                "Fora do horário de trabalho do motorista "
                f"({inicio.strftime('%H:%M')} às {fim.strftime('%H:%M')})"
            )
    return None


def disponibilidade_motorista(
    motorista: Motorista, agora: datetime, considerar_pausa: bool = False
) -> tuple[bool, str | None, datetime | None]:
    """Whether the driver can start a trip at `agora`, without raising.

    Returns (pode_trabalhar, motivo, livre_a_partir_de). `livre_a_partir_de` is only
    known for a mandatory rest or pause; it is None otherwise. `considerar_pausa` is for
    on-demand flows only: the organization pause never blocks a fixed trip.
    """
    fuso = ZoneInfo(current_app.config["TIMEZONE"])
    agora_local = agora.astimezone(fuso)

    status = status_motorista(motorista, agora)
    if status == StatusMotorista.EM_ROTA:
        return False, "Motorista já está em rota", None

    liberado_em = None
    if status == StatusMotorista.EM_DESCANSO_OBRIGATORIO:
        liberado_em = motorista.descanso_ate
    else:
        # Also recompute from history: covers trips from before `descanso_ate` existed.
        liberado_em = _fim_descanso_motorista(motorista, agora)
    pausa_ate = motorista.pausa_ate if considerar_pausa else None
    if pausa_ate is not None and pausa_ate > agora:
        if liberado_em is None or pausa_ate > liberado_em:
            horario = _horario_liberacao(pausa_ate, agora_local)
            motivo = (
                f"Motorista em pausa mínima entre viagens. Poderá dirigir novamente às {horario}."
            )
            return False, motivo, pausa_ate
    if liberado_em is not None:
        horas_max = current_app.config["MOTORISTA_HORAS_MAX_DIRECAO"]
        minutos_descanso = current_app.config["MOTORISTA_DESCANSO_MINUTOS"]
        horario = _horario_liberacao(liberado_em, agora_local)
        motivo = (
            f"Motorista atingiu {horas_max}h de direção contínua e precisa descansar "
            f"{minutos_descanso} min. Poderá dirigir novamente às {horario}."
        )
        return False, motivo, liberado_em

    motivo_expediente = motivo_fora_do_expediente(
        motorista, _get_dia_semana_enum(agora_local.date()), agora_local.time()
    )
    if motivo_expediente is not None:
        return False, motivo_expediente, None

    return True, None, None


def validar_jornada_motorista(
    motorista: Motorista, agora: datetime, considerar_pausa: bool = False
) -> None:
    """Block starting a trip while on another trip, during rest or outside working hours."""
    pode, motivo, _ = disponibilidade_motorista(motorista, agora, considerar_pausa)
    if pode:
        return
    if status_motorista(motorista, agora) == StatusMotorista.EM_ROTA:
        raise ConflictError("Motorista já está em rota em outra viagem")
    raise ForbiddenError(motivo or "Motorista indisponível")


def _gravar_descanso_apos_viagem(viagem: Viagem) -> None:
    """After a started trip ends (finished or cancelled): store the rest end, if owed.

    The organization pause goes to `pausa_ate` and only follows on-demand trips.
    """
    motorista = viagem.motorista
    fim = viagem.fim_real
    motorista.descanso_ate = _fim_descanso_motorista(motorista, fim)
    # On-demand trips always have rota_id; fixed ones may only have horario_rota.
    rota = viagem.rota
    if rota is not None and rota.tipo == TipoViagem.SOB_DEMANDA:
        parametros = parametros_operacao_service.parametros_da_organizacao(rota.organizacao_id)
        if parametros.pausa_entre_viagens_minutos > 0:
            motorista.pausa_ate = fim + timedelta(minutes=parametros.pausa_entre_viagens_minutos)


def list_viagens_motorista(user_id: str) -> list[Viagem]:
    """List trips assigned to the driver."""
    return (
        db.session.query(Viagem).filter_by(motorista_id=user_id).order_by(Viagem.data.desc()).all()
    )


def controlar_viagem(user_id: str, viagem_id: str, data: dict[str, Any]) -> Viagem:
    """Start or finish a trip: only its driver or a manager of its organização may."""
    user = db.session.get(User, user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")

    if user.role not in (UserRole.MOTORISTA, UserRole.GESTOR):
        raise ForbiddenError("Apenas o motorista ou o gestor podem iniciar ou finalizar viagens")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    # 404 for someone else's trip too, so trip ids do not leak.
    if user.role == UserRole.MOTORISTA:
        if viagem.motorista_id != user.id:
            raise NotFoundError("Viagem não encontrada")
    else:
        _exigir_viagem_da_organizacao(viagem, user)

    acao = data.get("acao")

    with transactional():
        if acao == "INICIAR":
            if viagem.status != StatusViagem.AGENDADA:
                raise ValidationError(
                    f"Não é possível iniciar viagem com status {viagem.status.name}"
                )
            # Route before trip, as in update_rota: a past AGENDADA trip does not block a
            # switch-off, so the start itself must see it.
            rota = viagem.rota
            if rota is None and viagem.horario_rota is not None:
                rota = viagem.horario_rota.rota
            if rota is not None:
                travar_e_reler_rota(rota)
                if not rota.ligada:
                    raise ValidationError("Rota desligada, não é possível iniciar a viagem")
            # Vehicle before trip, as in solicitacoes_service.travar_viagem.
            if viagem.veiculo_id is not None:
                db.session.execute(
                    select(Onibus.id)
                    .where(Onibus.id == viagem.veiculo_id)
                    .with_for_update(key_share=True)
                )
        # Lock the trip until commit: the driver and a gestor may act on it at the same
        # time (start, finish or cancel), and the second one must see the updated state.
        viagem = _travar_viagem(viagem.id)
        if acao == "INICIAR":
            if viagem.status != StatusViagem.AGENDADA:
                raise ValidationError(
                    f"Não é possível iniciar viagem com status {viagem.status.name}"
                )
            # Same rule as iniciar_percurso: nobody could drive or send GPS.
            if viagem.motorista_id is None:
                raise ConflictError("Viagem sem motorista atribuído")
            if viagem.veiculo_id is not None:
                if buscar_viagem_ativa_do_veiculo(viagem.veiculo_id) is not None:
                    raise ConflictError("O veículo já está em outra viagem ou rodada sob demanda")
            agora = _agora()
            # Lock the usuario row too, as exigir_motorista_ativo does, so a concurrent
            # deactivation either sees this trip or wins.
            db.session.execute(
                select(User.id)
                .where(User.id == viagem.motorista_id)
                .with_for_update(key_share=True)
            )
            motorista = (
                db.session.query(Motorista)
                .filter(Motorista.id == viagem.motorista_id)
                .with_for_update(of=Motorista)
                .populate_existing()
                .one()
            )
            # A gestor may start it for the driver, so check the account is still active.
            if motorista.status != UserStatus.ACTIVE:
                raise ConflictError("Motorista sem cadastro ativo")
            validar_jornada_motorista(motorista, agora)
            motorista.descanso_ate = None
            viagem.status = StatusViagem.EM_ANDAMENTO
            viagem.inicio_real = agora

            NotificacaoService.notificar_alunos_viagem_iniciada(viagem_id=viagem_id)

        elif acao == "FINALIZAR":
            if viagem.status != StatusViagem.EM_ANDAMENTO:
                raise ValidationError("A viagem precisa estar em andamento para ser finalizada")
            viagem.status = StatusViagem.FINALIZADA
            viagem.fim_real = _agora()
            tratar_tickets_ao_finalizar(viagem, viagem.fim_real)
            db.session.flush()
            if viagem.motorista is not None:
                _gravar_descanso_apos_viagem(viagem)

            rastros = (
                TelemetriaViagem.query.filter_by(viagem_id=viagem.id)
                .order_by(TelemetriaViagem.timestamp.asc())
                .all()
            )

            km_total = 0.0
            if len(rastros) > 1:
                distancia_metros = 0.0
                for i in range(len(rastros) - 1):
                    p1 = rastros[i]
                    p2 = rastros[i + 1]
                    distancia_metros += haversine_distance_meters(
                        float(p1.latitude),
                        float(p1.longitude),
                        float(p2.latitude),
                        float(p2.longitude),
                    )
                km_total = round(distancia_metros / 1000.0, 2)

            viagem.km_real = km_total
        else:
            raise ValidationError("Ação inválida. Use INICIAR ou FINALIZAR")

    # After commit, so a rolled back change is not logged. A gestor may act for the driver.
    audit_logger.log_user_action(
        action=f"controlar_viagem_{acao.lower()}",
        user_id=user_id,
        resource_type="viagem",
        resource_id=viagem_id,
    )
    return viagem


def list_viagens_gestor(user_id: str, filters: dict[str, Any]) -> list[Viagem]:
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem acessar o histórico completo")

    query = juntar_rota(db.session.query(Viagem)).filter(Rota.organizacao_id == user.organizacao_id)

    if filters.get("data_inicio"):
        query = query.filter(Viagem.data >= filters.get("data_inicio"))

    if filters.get("data_fim"):
        query = query.filter(Viagem.data <= filters.get("data_fim"))

    if filters.get("status"):
        query = query.filter(Viagem.status == filters.get("status"))

    if filters.get("motorista_id"):
        query = query.filter(Viagem.motorista_id == filters.get("motorista_id"))

    if filters.get("rota_id"):
        query = query.filter(Rota.id == filters.get("rota_id"))

    return query.order_by(Viagem.data.desc(), Viagem.horario_rota_id).all()


def obter_viagem_gestor(user_id: str, viagem_id: str) -> Viagem:
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem consultar viagens")

    # 404 for another organization's trip too, so trip ids do not leak across tenants.
    viagem = (
        juntar_rota(db.session.query(Viagem))
        .filter(Viagem.id == viagem_id, Rota.organizacao_id == user.organizacao_id)
        .first()
    )
    if not viagem:
        raise NotFoundError("Viagem não encontrada")
    return viagem


def cancelar_viagem(user_id: str, viagem_id: str, motivo: str | None = None) -> dict[str, Any]:
    """Cancel a trip and notify its students and driver, with the gestor's optional reason."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem cancelar viagens")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    _exigir_viagem_da_organizacao(viagem, user)

    # Route, then trip, as in solicitar_viagem: a student joining the round either lands
    # before the cancel (and is cancelled with it) or sees the trip already cancelled.
    rota = _rota_da_viagem(viagem)
    if rota is not None:
        travar_rota(rota.id)
    # Locked so a FINALIZAR running at the same time cannot overwrite the cancel.
    viagem = _travar_viagem(viagem.id)
    if viagem.status in (StatusViagem.FINALIZADA, StatusViagem.CANCELADA):
        db.session.rollback()
        raise ConflictError(f"Não é possível cancelar uma viagem com status {viagem.status.name}")

    complemento_motivo = ""
    if motivo:
        complemento_motivo = f" Motivo: {motivo}"

    try:
        viagem.status = StatusViagem.CANCELADA
        # A started trip counts toward the driver's driving time, so it needs an end too.
        if viagem.inicio_real and not viagem.fim_real:
            viagem.fim_real = _agora()
            db.session.flush()
            if viagem.motorista is not None:
                _gravar_descanso_apos_viagem(viagem)

        confirmados = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, confirmacao=True).all()
        devolver_a_todos_os_confirmados(viagem, datetime.now(UTC))
        data_formatada = viagem.data.strftime("%d/%m/%Y")

        # After the buffer closes, an on-demand passenger is both confirmed and an active
        # request: notify each one once.
        alunos_notificados: set[Any] = set()
        for conf in confirmados:
            alunos_notificados.add(conf.aluno_id)
            NotificacaoService._criar_notificacao_interna(
                usuario_id=conf.aluno_id,
                titulo="Viagem Cancelada",
                mensagem=f"Atenção! A viagem da rota agendada para o dia {data_formatada} foi cancelada pela organização.{complemento_motivo}",
            )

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

        if viagem.motorista_id is not None:
            NotificacaoService._criar_notificacao_interna(
                usuario_id=viagem.motorista_id,
                titulo="Viagem Cancelada",
                mensagem=f"A viagem do dia {data_formatada} atribuída a você foi cancelada pela organização.{complemento_motivo}",
            )

        db.session.commit()

        audit_logger.log_user_action(
            action="cancelar_viagem",
            user_id=user_id,
            resource_type="viagem",
            resource_id=viagem_id,
            # Free text may hold personal data (LGPD), so the audit log keeps only a flag.
            details={"com_motivo": bool(motivo)},
        )

        return {
            "message": "Viagem cancelada com sucesso",
            "alunos_notificados": len(alunos_notificados),
        }
    except Exception:
        db.session.rollback()
        logger.exception("Erro ao cancelar viagem")
        raise AppError("Erro ao cancelar viagem", 500)


def definir_custo_da_viagem(user_id: str, viagem_id: str, custo_tickets: int) -> Viagem:
    """Gestor muda quantos tickets uma viagem agendada custa (evento, rota longa)."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem alterar o custo da viagem")

    viagem = db.session.get(Viagem, viagem_id)
    if viagem is None:
        raise NotFoundError("Viagem não encontrada")
    horario = db.session.get(HorarioRota, viagem.horario_rota_id)
    rota = db.session.get(Rota, horario.rota_id) if horario else None
    if rota is None or rota.organizacao_id != user.organizacao_id:
        raise NotFoundError("Viagem não encontrada")

    if viagem.status != StatusViagem.AGENDADA:
        raise ValidationError("Só uma viagem agendada pode mudar de custo")

    with transactional():
        viagem.custo_tickets = custo_tickets

    audit_logger.log_user_action(
        action="definir_custo_viagem",
        user_id=user_id,
        resource_type="viagem",
        resource_id=viagem_id,
    )
    return viagem


def atualizar_localizacao(user_id: str, viagem_id: str, data: dict) -> dict:
    """Update the driver's GPS, save telemetry and trigger the auto check-in."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.MOTORISTA:
        raise ForbiddenError("Apenas motoristas podem enviar localização em tempo real")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    _exigir_viagem_da_organizacao(viagem, user)
    # Authorize before the status check so other drivers cannot probe a trip's state;
    # a trip without a driver also falls here, so its assignment does not leak.
    if viagem.motorista_id != user.id:
        raise ForbiddenError("Apenas o motorista desta viagem pode enviar a localização.")

    if viagem.status != StatusViagem.EM_ANDAMENTO:
        raise ValidationError(f"A viagem não está em andamento (Status: {viagem.status.name})")

    agora = datetime.now(UTC)

    viagem.motorista_lat = data["latitude"]
    viagem.motorista_lon = data["longitude"]
    viagem.motorista_gps_hora = agora

    rastro = TelemetriaViagem(
        viagem_id=viagem.id, latitude=data["latitude"], longitude=data["longitude"], timestamp=agora
    )
    db.session.add(rastro)
    db.session.commit()

    proximos_pontos = (
        ViagemPonto.query.filter_by(viagem_id=viagem.id, visitado=False)
        .order_by(ViagemPonto.ordem)
        .all()
    )

    if not proximos_pontos:
        return {"message": "Todos os pontos já foram visitados. Viagem quase concluída!"}

    proximo_ponto = proximos_pontos[0]
    ponto_geo = proximo_ponto.ponto

    distancia_metros = haversine_distance_meters(
        float(data["latitude"]),
        float(data["longitude"]),
        float(ponto_geo.latitude),
        float(ponto_geo.longitude),
    )

    DISTANCIA_GATILHO = 1000

    if distancia_metros <= DISTANCIA_GATILHO and not proximo_ponto.aviso_aproximacao_enviado:
        alunos_neste_ponto = AlunosConfirmados.query.filter_by(
            viagem_id=viagem.id, confirmacao=True, ponto_embarque_id=ponto_geo.id, embarcou=False
        ).all()

        data_execucao = agora + timedelta(minutes=5)

        for conf in alunos_neste_ponto:
            NotificacaoService._criar_notificacao_interna(
                usuario_id=conf.aluno_id,
                titulo="🚌 O Ônibus está chegando!",
                mensagem=f"O motorista está a aproximadamente {int(distancia_metros)}m do seu ponto de embarque ({ponto_geo.apelido}). Prepare-se!",
            )

            job_id = f"checkin_{viagem.id}_{conf.aluno_id}"

            # The job store is shared by all workers: two pings at once must not collide.
            scheduler.add_job(
                id=job_id,
                func=realizar_auto_checkin,
                args=[str(viagem.id), str(conf.aluno_id), 1],
                trigger="date",
                run_date=data_execucao,
                replace_existing=True,
            )

        proximo_ponto.aviso_aproximacao_enviado = True
        db.session.commit()
        return {
            "message": "Localização salva. Ponto próximo alcançado, notificações e auto-checkin engatilhados!",
            "distancia_metros": int(distancia_metros),
        }

    return {
        "message": "Localização atualizada silenciosamente com telemetria.",
        "distancia_metros": int(distancia_metros),
    }


def obter_localizacao_onibus(user_id: str, viagem_id: str, sem_erro: bool = False) -> dict:
    """Return the bus's current location (driver GPS) for a trip in progress.

    The student (confirmed on the trip), the trip's driver or a manager of the
    trip's organization may query it. With sem_erro, a trip not in progress answers
    with a null position instead of 400; opt-in because old apps read any 200 as a position.
    """
    user = db.session.get(User, user_id)
    if not user:
        raise ForbiddenError("Acesso negado")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    _exigir_viagem_da_organizacao(viagem, user)
    # Authorize before the status check so outsiders cannot probe a trip's state.
    if user.role == UserRole.MOTORISTA:
        if viagem.motorista_id != user.id:
            raise ForbiddenError("Apenas o motorista desta viagem pode consultar a localização.")
    elif user.role == UserRole.ALUNO:
        conf = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, aluno_id=user.id).first()
        if not conf or not conf.confirmacao:
            raise ForbiddenError(
                "Você precisa estar confirmado nesta viagem para ver a localização do ônibus."
            )
    elif user.role != UserRole.GESTOR:
        raise ForbiddenError(
            "Apenas alunos confirmados, o motorista ou o gestor podem consultar a localização"
            " do ônibus."
        )

    if viagem.status != StatusViagem.EM_ANDAMENTO:
        if sem_erro:
            return {"latitude": None, "longitude": None, "atualizado_em": None}
        raise ValidationError(
            "A localização do ônibus só está disponível enquanto a viagem está em andamento."
        )

    return {
        "latitude": float(viagem.motorista_lat) if viagem.motorista_lat is not None else None,
        "longitude": float(viagem.motorista_lon) if viagem.motorista_lon is not None else None,
        "atualizado_em": (
            viagem.motorista_gps_hora.isoformat() if viagem.motorista_gps_hora else None
        ),
    }


def atualizar_localizacao_aluno(user_id: str, viagem_id: str, data: dict) -> dict:
    """Updates the student's current GPS coordinates for auto-checkin."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.ALUNO:
        raise ForbiddenError("Apenas alunos podem enviar a localização de embarque.")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada.")

    # Authorize before the status check so outsiders cannot probe a trip's state.
    conf = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, aluno_id=user.id).first()
    if not conf or not conf.confirmacao:
        raise ForbiddenError("O utilizador não está confirmado nesta viagem.")

    if viagem.status != StatusViagem.EM_ANDAMENTO:
        raise ValidationError("A viagem precisa de estar em andamento para rastrear o embarque.")

    if conf.embarcou:
        return {
            "message": "Embarque já realizado. O rastreio em tempo real pode ser desligado.",
            "embarcou": True,
        }

    agora = datetime.now(UTC)

    conf.aluno_lat = data["latitude"]
    conf.aluno_lon = data["longitude"]
    conf.aluno_gps_hora = agora

    db.session.commit()

    return {
        "message": "Localização do aluno atualizada com sucesso para validação de check-in.",
        "embarcou": False,
    }


# States in which the on-demand round occupies the vehicle. No trip in these states = Idle.
ESTADOS_ATIVOS_SOB_DEMANDA = (
    StatusViagem.SOLICITADA,
    StatusViagem.BUFFER_ABERTO,
    StatusViagem.EM_ANDAMENTO,
)


def buscar_viagem_ativa_do_veiculo(onibus_id) -> Viagem | None:
    return (
        db.session.query(Viagem)
        .filter(
            Viagem.veiculo_id == onibus_id,
            Viagem.status.in_(ESTADOS_ATIVOS_SOB_DEMANDA),
        )
        .order_by(Viagem.created_at.desc())
        .first()
    )
