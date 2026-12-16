import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from .base import db
from .enum import StatusSolicitacao, StatusViagem

if TYPE_CHECKING:
    from .rota import Rota


class Viagem(db.Model):
    __tablename__ = "viagem"

    id = db.Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=db.text("uuid_generate_v4()"),
    )
    data = db.Column(db.Date, nullable=False)
    horario_rota_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("horario_rota.id", ondelete="SET NULL"), nullable=True
    )
    # On-demand trips have no horario_rota, so the route is stored here too.
    rota_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("rota.id", ondelete="SET NULL"), nullable=True, index=True
    )

    motorista_id = db.Column(
        UUID(as_uuid=True),
        db.ForeignKey("motorista.usuario_id", ondelete="RESTRICT"),
        nullable=True,
    )
    veiculo_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("onibus.id", ondelete="RESTRICT"), nullable=True
    )

    status = db.Column(
        db.Enum(StatusViagem, name="status_viagem"),
        default=StatusViagem.AGENDADA,
        server_default="AGENDADA",
    )

    inicio_real = db.Column(db.DateTime(timezone=True), nullable=True)
    fim_real = db.Column(db.DateTime(timezone=True), nullable=True)
    km_real = db.Column(db.Numeric(10, 2), nullable=True)

    motorista_lat = db.Column(db.Numeric(10, 8), nullable=True)
    motorista_lon = db.Column(db.Numeric(11, 8), nullable=True)
    motorista_gps_hora = db.Column(db.DateTime(timezone=True), nullable=True)
    # it must change to a version 2
    aviso_24h_enviado = db.Column(db.Boolean, default=False, nullable=False)
    aviso_10min_enviado = db.Column(db.Boolean, default=False, nullable=False)

    # How many tickets this trip costs. Copied from the timetable when the trip is generated.
    custo_tickets = db.Column(db.Integer, default=1, server_default="1", nullable=False)
    buffer_fim = db.Column(db.DateTime(timezone=True), nullable=True)
    # Created by the gestor: runs without student requests and ignores minimo_alunos.
    garantida = db.Column(db.Boolean, default=False, server_default="false", nullable=False)
    # Manager alerted that the driver did not start within the deadline (RF-11, secondary flow).
    aviso_prazo_enviado = db.Column(
        db.Boolean, default=False, server_default="false", nullable=False
    )

    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True), server_default=db.func.now(), onupdate=db.func.now()
    )

    horario_rota = relationship("HorarioRota")
    rota = relationship("Rota")
    motorista = relationship("Motorista")
    veiculo = relationship("Onibus")

    @property
    def rota_efetiva(self) -> "Rota | None":
        # On-demand trips have no horario_rota; older fixed trips may lack rota_id.
        if self.rota is not None:
            return self.rota
        if self.horario_rota is not None:
            return self.horario_rota.rota
        return None

    pontos_visitados = relationship(
        "ViagemPonto",
        back_populates="viagem",
        order_by="ViagemPonto.ordem",
        cascade="all, delete-orphan",
    )

    alunos_confirmados = relationship(
        "AlunosConfirmados", back_populates="viagem", cascade="all, delete-orphan"
    )

    solicitacoes = relationship(
        "SolicitacaoViagem", back_populates="viagem", cascade="all, delete-orphan"
    )


class SolicitacaoViagem(db.Model):
    """A student's interest in an on-demand trip (RF-10, RF-19).

    During the buffer the student declares origin and destination (RF-13); the
    capacity check decides whether the route fits (RF-14). When the buffer ends,
    those who declared become AlunosConfirmados.
    """

    __tablename__ = "solicitacao_viagem"
    __table_args__ = (
        db.Index(
            "uq_solicitacao_ativa",
            "viagem_id",
            "aluno_id",
            unique=True,
            postgresql_where=db.text("status = 'ATIVA'"),
        ),
    )

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    viagem_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("viagem.id", ondelete="CASCADE"), nullable=False
    )
    aluno_id = db.Column(
        UUID(as_uuid=True),
        db.ForeignKey("aluno.usuario_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = db.Column(
        db.Enum(StatusSolicitacao, name="status_solicitacao"),
        nullable=False,
        default=StatusSolicitacao.ATIVA,
        server_default=StatusSolicitacao.ATIVA.value,
    )
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    cancelada_em = db.Column(db.DateTime(timezone=True), nullable=True)

    ponto_embarque_id = db.Column(UUID(as_uuid=True), db.ForeignKey("ponto.id"), nullable=True)
    ponto_destino_id = db.Column(UUID(as_uuid=True), db.ForeignKey("ponto.id"), nullable=True)
    declarada_em = db.Column(db.DateTime(timezone=True), nullable=True)

    viagem = relationship("Viagem", back_populates="solicitacoes")
    aluno = relationship("Aluno")
    ponto_embarque = relationship("Ponto", foreign_keys=[ponto_embarque_id])
    ponto_destino = relationship("Ponto", foreign_keys=[ponto_destino_id])


class ViagemPonto(db.Model):
    """Tracks the trip's progress stop by stop."""

    __tablename__ = "viagem_ponto"

    viagem_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("viagem.id", ondelete="CASCADE"), primary_key=True
    )
    ponto_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("ponto.id", ondelete="RESTRICT"), primary_key=True
    )

    ordem = db.Column(db.Integer, nullable=False)
    visitado = db.Column(db.Boolean, server_default="false")

    chegada_estimada = db.Column(db.DateTime(timezone=True), nullable=True)
    chegada_real = db.Column(db.DateTime(timezone=True), nullable=True)

    aviso_aproximacao_enviado = db.Column(db.Boolean, server_default="false", nullable=False)

    viagem = relationship("Viagem", back_populates="pontos_visitados")
    ponto = relationship("Ponto")


class AlunosConfirmados(db.Model):
    """A trip passenger: who confirmed presence on a fixed trip, or whose route was
    accepted on an on-demand one (created when the buffer ends).
    """

    __tablename__ = "alunos_confirmados"

    viagem_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("viagem.id", ondelete="CASCADE"), primary_key=True
    )

    aluno_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("aluno.usuario_id", ondelete="CASCADE"), primary_key=True
    )

    confirmacao = db.Column(db.Boolean, server_default="true")

    ponto_embarque_id = db.Column(UUID(as_uuid=True), db.ForeignKey("ponto.id"))

    ponto_destino_id = db.Column(UUID(as_uuid=True), db.ForeignKey("ponto.id"))

    viagem = relationship("Viagem", back_populates="alunos_confirmados")
    aluno = relationship("Aluno")

    ponto_embarque = relationship("Ponto", foreign_keys=[ponto_embarque_id])

    ponto_destino = relationship("Ponto", foreign_keys=[ponto_destino_id])

    embarcou = db.Column(db.Boolean, default=False, nullable=False)

    # Policy that charged this confirmation and how much, so the refund happens only once.
    politica_ticket_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("politica_ticket.id", ondelete="SET NULL")
    )
    tickets_gastos = db.Column(db.Integer, default=0, server_default="0", nullable=False)

    tentativas_auto_checkin = db.Column(db.Integer, default=0, nullable=False)

    aluno_lat = db.Column(db.Numeric(10, 8), nullable=True)
    aluno_lon = db.Column(db.Numeric(11, 8), nullable=True)
    aluno_gps_hora = db.Column(db.DateTime(timezone=True), nullable=True)

    embarcado_em = db.Column(db.DateTime(timezone=True), nullable=True)

    # Fixed trip dropout after departure; on-demand dropouts live in SolicitacaoViagem.
    desistencia_em = db.Column(db.DateTime(timezone=True), nullable=True)


class TelemetriaViagem(db.Model):
    __tablename__ = "telemetria_viagem"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    viagem_id = db.Column(
        UUID(as_uuid=True),
        db.ForeignKey("viagem.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    latitude = db.Column(db.Numeric(10, 8), nullable=False)
    longitude = db.Column(db.Numeric(11, 8), nullable=False)

    timestamp = db.Column(
        db.DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    viagem = relationship(
        "Viagem",
        backref=db.backref("rastros_telemetria", lazy="dynamic", cascade="all, delete-orphan"),
    )
