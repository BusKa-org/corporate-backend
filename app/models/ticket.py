"""Trip tickets: policy (the rule), per-person balance and movement history.

A policy lives at one of three levels: organization, group or person. The balance is per
person and per policy. Refills are computed on read (see `app/services/ticket_saldo.py`).
"""

import uuid

from sqlalchemy.dialects.postgresql import ARRAY, UUID

from .base import db
from .enum import JanelaCota, SentidoViagem, TipoMovimentoTicket, TipoPoliticaTicket


class PoliticaTicket(db.Model):
    __tablename__ = "politica_ticket"
    __table_args__ = (
        # Target is the organization (both null), a group or a person. Never both.
        db.CheckConstraint(
            "grupo_id IS NULL OR usuario_id IS NULL", name="ck_politica_ticket_um_alvo"
        ),
        db.Index("idx_politica_ticket_organizacao", "organizacao_id"),
        db.Index("idx_politica_ticket_grupo", "grupo_id"),
        db.Index("idx_politica_ticket_usuario", "usuario_id"),
    )

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organizacao_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("organizacao.id", ondelete="CASCADE"), nullable=False
    )
    grupo_id = db.Column(UUID(as_uuid=True), db.ForeignKey("grupo.id", ondelete="CASCADE"))
    usuario_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("aluno.usuario_id", ondelete="CASCADE")
    )
    nome = db.Column(db.String(100), nullable=False)
    tipo = db.Column(db.Enum(TipoPoliticaTicket, name="tipo_politica_ticket"), nullable=False)

    vigencia_inicio = db.Column(db.Date)
    vigencia_fim = db.Column(db.Date)

    # RECARGA: maximum tickets. COTA: tickets per window.
    teto = db.Column(db.Integer)

    # RECARGA only. Days from 0 (Monday) to 6 (Sunday). Null: every day.
    recarga_quantidade = db.Column(db.Integer)
    recarga_intervalo_minutos = db.Column(db.Integer)
    recarga_dias_semana = db.Column(ARRAY(db.Integer))

    # COTA only. `janela_horas` applies only to the HORAS window.
    janela = db.Column(db.Enum(JanelaCota, name="janela_cota_ticket"))
    janela_horas = db.Column(db.Integer)

    devolve_ao_finalizar = db.Column(
        db.Boolean, nullable=False, default=False, server_default="false"
    )
    no_show_penalidade = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    cancelamento_prazo_horas = db.Column(db.Integer)
    antecedencia_min_horas = db.Column(db.Integer)
    antecedencia_max_dias = db.Column(db.Integer)

    # Scope: the policy applies only to trips matching every filled field.
    rota_id = db.Column(UUID(as_uuid=True), db.ForeignKey("rota.id", ondelete="CASCADE"))
    sentido = db.Column(db.Enum(SentidoViagem, name="sentido_viagem"))
    horario_de = db.Column(db.Time)
    horario_ate = db.Column(db.Time)

    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), nullable=False)


class SaldoTicket(db.Model):
    """A person's balance in a policy. An ILIMITADO policy has no row."""

    __tablename__ = "saldo_ticket"

    usuario_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("aluno.usuario_id", ondelete="CASCADE"), primary_key=True
    )
    politica_id = db.Column(
        UUID(as_uuid=True),
        db.ForeignKey("politica_ticket.id", ondelete="CASCADE"),
        primary_key=True,
    )
    quantidade = db.Column(db.Integer, nullable=False)
    # Spent before `quantidade` and uncapped. Comes from manual grants and refund overflow.
    bonus = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    # RECARGA: last refill applied. COTA: start of the window applied.
    referencia_em = db.Column(db.DateTime(timezone=True), nullable=False)
    aguardando_aviso = db.Column(db.Boolean, nullable=False, default=False, server_default="false")


class MovimentoTicket(db.Model):
    """History. `quantidade` is always positive; the sign comes from the type.
    Refills computed on read are not recorded here."""

    __tablename__ = "movimento_ticket"
    __table_args__ = (
        db.Index("idx_movimento_ticket_politica", "politica_id", "created_at"),
        db.Index("idx_movimento_ticket_usuario", "usuario_id", "created_at"),
    )

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    usuario_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("aluno.usuario_id", ondelete="CASCADE"), nullable=False
    )
    # RESTRICT: a policy with history is never deleted, it ends with `vigencia_fim`.
    politica_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("politica_ticket.id", ondelete="RESTRICT"), nullable=False
    )
    viagem_id = db.Column(UUID(as_uuid=True), db.ForeignKey("viagem.id", ondelete="SET NULL"))
    tipo = db.Column(db.Enum(TipoMovimentoTicket, name="tipo_movimento_ticket"), nullable=False)
    quantidade = db.Column(db.Integer, nullable=False)
    motivo = db.Column(db.String(255))
    criado_por = db.Column(UUID(as_uuid=True), db.ForeignKey("usuario.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), nullable=False)
