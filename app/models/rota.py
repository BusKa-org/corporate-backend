import uuid

from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from .base import db
from .enum import DiaDaSemana, SentidoViagem, TipoViagem


class Rota(db.Model):
    __tablename__ = "rota"
    __table_args__ = (
        db.CheckConstraint(
            "tipo = 'FIXA' OR (buffer_minutos IS NOT NULL AND prazo_inicio_minutos IS NOT NULL)",
            name="ck_rota_parametros_sob_demanda",
        ),
        # Up to 24 h: the overlap check only looks one day back and ahead.
        db.CheckConstraint(
            "duracao_estimada_minutos BETWEEN 1 AND 1440",
            name="ck_rota_duracao_estimada_minutos",
        ),
    )

    id = db.Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=db.text("uuid_generate_v4()"),
    )
    organizacao_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("organizacao.id", ondelete="CASCADE"), nullable=False
    )
    nome = db.Column(db.String(100), nullable=False)
    tipo = db.Column(
        db.Enum(TipoViagem, name="tipo_viagem"),
        nullable=False,
        default=TipoViagem.FIXA,
        server_default=TipoViagem.FIXA.value,
    )

    buffer_minutos = db.Column(db.Integer, nullable=True)
    prazo_inicio_minutos = db.Column(db.Integer, nullable=True)
    # How long a trip occupies driver and vehicle (RF-05); null = VIAGEM_DURACAO_PADRAO_MINUTOS.
    duracao_estimada_minutos = db.Column(db.Integer, nullable=True)

    motorista_padrao_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("motorista.usuario_id", ondelete="SET NULL")
    )

    veiculo_padrao_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("onibus.id", ondelete="SET NULL")
    )

    # A route with trips is deactivated instead of deleted, so its trips keep route and schedule.
    ativa = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    # Gestor on/off switch: a switched-off route stays visible but takes no new trips.
    ligada = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at = db.Column(
        db.DateTime(timezone=True), server_default=db.func.now(), onupdate=db.func.now()
    )

    organizacao = relationship("Organizacao")
    motorista_padrao = relationship("Motorista")
    veiculo_padrao = relationship("Onibus")

    pontos_padrao = relationship(
        "RotaPonto", back_populates="rota", order_by="RotaPonto.ordem", cascade="all, delete-orphan"
    )

    grade_horarios = relationship(
        "HorarioRota", back_populates="rota", cascade="all, delete-orphan"
    )
    grade_horarios_ativos = relationship(
        "HorarioRota",
        primaryjoin="and_(Rota.id == HorarioRota.rota_id, HorarioRota.ativo.is_(True))",
        viewonly=True,
    )
    alunos_inscritos = relationship("RotaAluno", backref="rota", cascade="all, delete-orphan")


class RotaPonto(db.Model):
    __tablename__ = "rota_ponto"

    rota_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("rota.id", ondelete="CASCADE"), primary_key=True
    )

    ponto_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("ponto.id", ondelete="RESTRICT"), primary_key=True
    )

    ordem = db.Column(db.Integer, nullable=False)

    rota = relationship("Rota", back_populates="pontos_padrao")
    ponto = relationship("Ponto")


class HorarioRota(db.Model):
    __tablename__ = "horario_rota"

    id = db.Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=db.text("uuid_generate_v4()"),
    )

    rota_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("rota.id", ondelete="CASCADE"), nullable=False
    )

    horario_saida = db.Column(db.Time, nullable=False)
    sentido = db.Column(db.Enum(SentidoViagem, name="sentido_viagem"), nullable=False)
    custo_tickets = db.Column(db.Integer, default=1, server_default="1", nullable=False)
    # Trips read time and direction live from here, so a schedule with trips is
    # retired (ativo=False) instead of edited or deleted.
    ativo = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    rota = relationship("Rota", back_populates="grade_horarios")

    dias = relationship("DiasOperacao", back_populates="horario", cascade="all, delete-orphan")


class DiasOperacao(db.Model):
    __tablename__ = "dias_operacao"

    id = db.Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=db.text("uuid_generate_v4()"),
    )

    horario_rota_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("horario_rota.id", ondelete="CASCADE"), nullable=False
    )

    dia = db.Column(db.Enum(DiaDaSemana, name="dia_da_semana"), nullable=False)

    horario = relationship("HorarioRota", back_populates="dias")


class RotaAluno(db.Model):
    __tablename__ = "rota_aluno"

    rota_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("rota.id", ondelete="CASCADE"), primary_key=True
    )
    aluno_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("aluno.usuario_id", ondelete="CASCADE"), primary_key=True
    )

    data_inscricao = db.Column(db.DateTime, server_default=db.func.now())
