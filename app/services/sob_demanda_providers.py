"""The on-demand engine's answers to the generic extension points in `app.core.providers`.

`register_defaults` is the single place they are wired, so the whole set can move
to a client plugin later.
"""

from typing import Any

from sqlalchemy import func, select

from app.core import providers
from app.models.base import db
from app.models.enum import StatusSolicitacao, StatusViagem
from app.models.geo import Ponto
from app.models.viagem import SolicitacaoViagem, Viagem


def negacoes_por_ponto(viagens: Any) -> list[dict]:
    """Bottlenecks: where demand exceeded capacity (RF-14).

    Denials without a declared boarding stop are left out: they cannot be assigned
    to a stop, and by construction they should not exist, since denial only happens
    after origin/destination is declared (RF-13).
    """
    total = func.count().label("negacoes")
    linhas = db.session.execute(
        select(SolicitacaoViagem.ponto_embarque_id, Ponto.apelido, total)
        .select_from(SolicitacaoViagem)
        .join(viagens, viagens.c.id == SolicitacaoViagem.viagem_id)
        .join(Ponto, Ponto.id == SolicitacaoViagem.ponto_embarque_id)
        .where(SolicitacaoViagem.status == StatusSolicitacao.NEGADA)
        .group_by(SolicitacaoViagem.ponto_embarque_id, Ponto.apelido)
        .order_by(total.desc(), Ponto.apelido)
    ).all()
    return [
        {"ponto_id": str(ponto_id), "apelido": apelido, "negacoes": negacoes}
        for ponto_id, apelido, negacoes in linhas
    ]


def desistencias() -> Any:
    """DESISTENCIA requests (RF-19), dated by `cancelada_em`, never `created_at`."""
    # One row per (trip, student) even if old data holds several DESISTENCIA requests.
    return (
        select(
            SolicitacaoViagem.viagem_id,
            SolicitacaoViagem.aluno_id,
            func.max(SolicitacaoViagem.cancelada_em).label("registrado_em"),
        )
        .where(SolicitacaoViagem.status == StatusSolicitacao.DESISTENCIA)
        .group_by(SolicitacaoViagem.viagem_id, SolicitacaoViagem.aluno_id)
        .subquery()
    )


def solicitantes_ativos(viagem_id: str) -> list:
    solicitacoes = SolicitacaoViagem.query.filter_by(
        viagem_id=viagem_id, status=StatusSolicitacao.ATIVA
    ).all()
    alunos = []
    for solicitacao in solicitacoes:
        alunos.append(solicitacao.aluno_id)
    return alunos


def trajeto_aceito_no_buffer(aluno_id: Any, motorista_id: Any) -> bool:
    """During the buffer, the passenger is whoever already had their route accepted."""
    trajeto_aceito = (
        db.session.query(SolicitacaoViagem)
        .join(Viagem, Viagem.id == SolicitacaoViagem.viagem_id)
        .filter(
            SolicitacaoViagem.aluno_id == aluno_id,
            SolicitacaoViagem.status == StatusSolicitacao.ATIVA,
            SolicitacaoViagem.ponto_embarque_id.isnot(None),
            Viagem.motorista_id == motorista_id,
            Viagem.status == StatusViagem.BUFFER_ABERTO,
        )
        .first()
    )
    return trajeto_aceito is not None


def register_defaults() -> None:
    providers.dashboard_indicators["negacoes_por_ponto"] = negacoes_por_ponto
    providers.dropout_sources["sob_demanda"] = desistencias
    providers.trip_recipients["solicitantes"] = solicitantes_ativos
    providers.driver_passenger_checks["sob_demanda"] = trajeto_aceito_no_buffer
