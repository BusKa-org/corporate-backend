import os
from datetime import UTC, date, datetime, time, timedelta

import psycopg2
import pytest
from apscheduler.jobstores.memory import MemoryJobStore
from buska_core.testing import Actor, AuthenticatedClient, require_test_database
from dotenv import load_dotenv
from flask_jwt_extended import create_access_token
from sqlalchemy.engine import make_url

from app import create_app
from app.core.config import Settings
from app.models.base import db
from app.models.consentimento import ACEITE, Consentimento
from app.models.enum import DiaDaSemana, StatusViagem, TipoViagem, UserStatus
from app.services import parametros_operacao_service
from app.services.consentimento_service import VERSAO_TERMO_VIGENTE
from tests.factories.geo_factory import PontoFactory
from tests.factories.onibus_factory import JanelaDisponibilidadeFactory, OnibusFactory
from tests.factories.organizacao_factory import OrganizacaoFactory
from tests.factories.rota_factory import (
    DiasOperacaoFactory,
    HorarioRotaFactory,
    RotaAlunoFactory,
    RotaFactory,
    RotaPontoFactory,
)
from tests.factories.user_factory import AlunoFactory, GestorFactory, MotoristaFactory
from tests.factories.viagem_factory import (
    AlunosConfirmadosFactory,
    SolicitacaoViagemFactory,
    ViagemFactory,
)

# The suite must never start the scheduler. The variable can leak from the dev shell.
os.environ.pop("RUN_SCHEDULER", None)

load_dotenv()

# `_db` calls db.drop_all(). Never let that point at the dev/prod database:
# default to a dedicated "<db>_test" database, and refuse to run at all if
# the resolved URI doesn't look like a test database.
_TEST_DB_URI = os.getenv("TEST_DATABASE_URI") or Settings.load().SQLALCHEMY_DATABASE_URI + "_test"
# Each xdist worker (pytest -n) gets its own database: `_db` drops every table after each test.
_worker = os.getenv("PYTEST_XDIST_WORKER")
if _worker:
    _url = make_url(_TEST_DB_URI)
    _TEST_DB_URI = _url.set(database=f"test_{_worker}_{_url.database}").render_as_string(
        hide_password=False
    )
_db_name = make_url(_TEST_DB_URI).database or ""
assert _db_name.endswith("_test") or _db_name.startswith(
    "test_"
), f"refusing to run tests against {_TEST_DB_URI}"


def _ensure_test_database(uri: str) -> None:
    """Create the test database if missing, with the same PostGIS extensions
    `database/init.sql` sets up for the dev database, so tests work without a
    manual setup step. The app user (e.g. buska_user) has no CREATEDB/superuser
    privilege — same as in dev — so this uses the postgres superuser, exactly
    like `infra/database.yml` does for the dev container."""
    url = make_url(uri)
    admin_user = os.getenv("POSTGRES_USER", "postgres")
    admin_password = os.getenv("POSTGRES_PASSWORD", "postgres")

    try:
        admin_conn = psycopg2.connect(
            host=url.host,
            port=url.port,
            user=admin_user,
            password=admin_password,
            dbname="postgres",
        )
    except psycopg2.OperationalError as e:
        raise RuntimeError(
            f"test DB setup needs superuser credentials; set POSTGRES_USER/POSTGRES_PASSWORD ({e})"
        ) from e
    admin_conn.autocommit = True
    try:
        with admin_conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (url.database,))
            if not cur.fetchone():
                cur.execute(f'CREATE DATABASE "{url.database}" OWNER "{url.username}"')
    finally:
        admin_conn.close()

    conn = psycopg2.connect(
        host=url.host, port=url.port, user=admin_user, password=admin_password, dbname=url.database
    )
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS postgis")
            cur.execute("CREATE EXTENSION IF NOT EXISTS postgis_topology")
            cur.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')
            cur.execute(f'GRANT ALL PRIVILEGES ON DATABASE "{url.database}" TO "{url.username}"')
            cur.execute(f'GRANT ALL PRIVILEGES ON SCHEMA public TO "{url.username}"')
            cur.execute(
                f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO "{url.username}"'
            )
            cur.execute(
                f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO "{url.username}"'
            )
    finally:
        conn.close()


@pytest.fixture(scope="session")
def app():
    _ensure_test_database(_TEST_DB_URI)
    app = create_app(
        config_overrides={
            "TESTING": True,
            "DEBUG": True,
            "JWT_SECRET_KEY": "change_this_secret_key_use_long_random_string",
            "SQLALCHEMY_DATABASE_URI": _TEST_DB_URI,
            "SQLALCHEMY_TRACK_MODIFICATIONS": False,
            # The suite does many logins in a row; the limit has its own tests.
            "RATELIMIT_ENABLED": False,
            # Keeps the paused API-side scheduler off the database.
            "SCHEDULER_JOBSTORES": {"default": MemoryJobStore()},
        }
    )
    return app


@pytest.fixture()
def _db(app):
    with app.app_context():
        require_test_database(db.engine, _db_name)
        db.create_all()
        yield db
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def db_engine(_db):
    return _db.engine


@pytest.fixture(autouse=True)
def _sem_consulta_de_senha_vazada(monkeypatch):
    # The new-password rules ask haveibeenpwned.com; tests never reach the network.
    monkeypatch.setattr("buska_core.auth.passwords.is_password_breached", lambda *a: False)


@pytest.fixture()
def parametros_operacao(app):
    """Fix the on-demand operation parameters for every organization, like a plugin would."""

    def fixar(minimo_alunos=1, pausa=0, antecedencia=0):
        fixos = parametros_operacao_service.ParametrosOperacao(
            minimo_alunos=minimo_alunos,
            pausa_entre_viagens_minutos=pausa,
            antecedencia_motorista_minutos=antecedencia,
        )

        def provedor(organizacao_id):
            return fixos

        parametros_operacao_service.registrar_provedor(app, provedor)

    yield fixar
    # The app is session-wide: put the default back for the next tests.
    parametros_operacao_service.registrar_provedor(
        app, parametros_operacao_service.parametros_padrao
    )


@pytest.fixture()
def client(app, _db):
    return app.test_client()


def aceitar_termo(_db, user_id) -> None:
    """The user accepts the current terms (drivers without it get 403 on almost every route)."""
    _db.session.add(Consentimento(usuario_id=user_id, versao=VERSAO_TERMO_VIGENTE, acao=ACEITE))
    _db.session.commit()


@pytest.fixture()
def organizacao(_db):
    p = OrganizacaoFactory()
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def other_organizacao(_db):
    p = OrganizacaoFactory()
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def gestor(client, app, _db, organizacao):
    u = GestorFactory(organizacao_id=organizacao.id)
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def other_gestor(client, app, _db, other_organizacao):
    u = GestorFactory(organizacao_id=other_organizacao.id)
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def aluno(client, app, _db, organizacao):
    u = AlunoFactory(organizacao_id=organizacao.id)
    _db.session.add(u)
    _db.session.commit()
    # Passenger who already accepted the terms. The LGPD tests revoke when needed.
    _db.session.add(Consentimento(usuario_id=u.id, versao=VERSAO_TERMO_VIGENTE, acao=ACEITE))
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def aluno_pending(client, app, _db, organizacao):
    u = AlunoFactory(organizacao_id=organizacao.id)
    u.status = UserStatus.PENDING_SIGNUP
    u.signup_completed_at = None
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def other_aluno(client, app, _db, other_organizacao):
    u = AlunoFactory(organizacao_id=other_organizacao.id)
    _db.session.add(u)
    _db.session.commit()
    # Passenger who already accepted the terms, like the `aluno` fixture.
    _db.session.add(Consentimento(usuario_id=u.id, versao=VERSAO_TERMO_VIGENTE, acao=ACEITE))
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def ponto(_db, organizacao):
    p = PontoFactory(organizacao_id=organizacao.id)
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def motorista(client, app, _db, organizacao):
    m = MotoristaFactory(organizacao_id=organizacao.id)
    _db.session.add(m)
    _db.session.commit()
    aceitar_termo(_db, m.id)

    with app.app_context():
        token = create_access_token(identity=str(m.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=m, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def other_motorista(client, app, _db, other_organizacao):
    m = MotoristaFactory(organizacao_id=other_organizacao.id)
    _db.session.add(m)
    _db.session.commit()
    aceitar_termo(_db, m.id)

    with app.app_context():
        token = create_access_token(identity=str(m.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=m, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def onibus(_db, organizacao):
    o = OnibusFactory(organizacao_id=organizacao.id)
    _db.session.add(o)
    _db.session.commit()
    return o


@pytest.fixture()
def rota(_db, organizacao, motorista, onibus):
    r = RotaFactory(
        organizacao_id=organizacao.id,
        motorista_padrao_id=motorista.user.id,
        veiculo_padrao_id=onibus.id,
    )
    _db.session.add(r)
    _db.session.commit()
    return r


@pytest.fixture()
def horario_rota(_db, rota):
    h = HorarioRotaFactory(rota_id=rota.id)
    _db.session.add(h)
    _db.session.commit()
    return h


@pytest.fixture()
def dia_operacao(_db, horario_rota):
    d = DiasOperacaoFactory(horario_rota_id=horario_rota.id, dia=DiaDaSemana.SEG)
    _db.session.add(d)
    _db.session.commit()
    return d


@pytest.fixture()
def dia_operacao_quarta(_db, horario_rota):
    d = DiasOperacaoFactory(horario_rota_id=horario_rota.id, dia=DiaDaSemana.QUA)
    _db.session.add(d)
    _db.session.commit()
    return d


@pytest.fixture()
def rota_ponto(_db, rota, ponto):
    rp = RotaPontoFactory(rota_id=rota.id, ponto_id=ponto.id, ordem=1)
    _db.session.add(rp)
    _db.session.commit()
    return rp


@pytest.fixture()
def rota_aluno(_db, rota, aluno):
    ra = RotaAlunoFactory(rota_id=rota.id, aluno_id=aluno.user.id)
    _db.session.add(ra)
    _db.session.commit()
    return ra


@pytest.fixture()
def viagem_futura_agendada_com_motorista(_db, horario_rota, motorista):
    v = ViagemFactory(
        horario_rota_id=horario_rota.id,
        data=date.today() + timedelta(days=7),
        status=StatusViagem.AGENDADA,
        motorista_id=motorista.user.id,
    )
    _db.session.add(v)
    _db.session.commit()
    return v


@pytest.fixture()
def viagem_futura_iniciada_com_motorista(_db, horario_rota, motorista):
    v = ViagemFactory(
        horario_rota_id=horario_rota.id,
        data=date.today() + timedelta(days=7),
        status=StatusViagem.EM_ANDAMENTO,
        motorista_id=motorista.user.id,
        inicio_real=datetime.now(UTC),
    )
    _db.session.add(v)
    _db.session.commit()
    return v


# On-demand circuit with per-leg capacity (RF-13 to RF-18).
#
# A circuit of four ordered stops gives three segments (P1→P2, P2→P3, P3→P4),
# the minimum to exercise disjoint routes reusing the same seat in the
# capacity check (RF-14).


@pytest.fixture()
def pontos_circuito(_db, organizacao):
    pontos = [PontoFactory(organizacao_id=organizacao.id) for _ in range(4)]
    _db.session.add_all(pontos)
    _db.session.commit()
    return pontos


@pytest.fixture()
def circuito(_db, rota_sob_demanda, pontos_circuito):
    """The on-demand route with the four stops in order."""
    for ordem, p in enumerate(pontos_circuito, start=1):
        _db.session.add(RotaPontoFactory(rota_id=rota_sob_demanda.id, ponto_id=p.id, ordem=ordem))
    _db.session.commit()
    return rota_sob_demanda


@pytest.fixture()
def viagem_buffer_aberto(_db, circuito, motorista, onibus):
    """Circuit trip with the buffer opened by the real clock, still without requests."""
    v = ViagemFactory(
        data=date.today(),
        rota_id=circuito.id,
        motorista_id=motorista.user.id,
        veiculo_id=onibus.id,
        status=StatusViagem.BUFFER_ABERTO,
        buffer_fim=datetime.now(UTC) + timedelta(minutes=5),
    )
    _db.session.add(v)
    _db.session.commit()
    return v


def reservar_trajeto(_db, viagem, aluno_id, origem_id, destino_id):
    """Request (if not yet requested) and declare the route on the trip."""
    from app.models.enum import StatusSolicitacao
    from app.models.viagem import SolicitacaoViagem
    from app.services import capacidade_service

    ativa = (
        _db.session.query(SolicitacaoViagem)
        .filter_by(viagem_id=viagem.id, aluno_id=aluno_id, status=StatusSolicitacao.ATIVA)
        .first()
    )
    if not ativa:
        _db.session.add(SolicitacaoViagemFactory(viagem_id=viagem.id, aluno_id=aluno_id))
        _db.session.commit()
    return capacidade_service.validar_e_reservar(viagem.id, aluno_id, origem_id, destino_id)


@pytest.fixture()
def confirmacao_aluno(_db, viagem_futura_agendada_com_motorista, aluno, ponto):
    conf = AlunosConfirmadosFactory(
        viagem_id=viagem_futura_agendada_com_motorista.id,
        aluno_id=aluno.user.id,
        confirmacao=False,
        ponto_embarque_id=None,
        ponto_destino_id=None,
    )
    _db.session.add(conf)
    _db.session.commit()
    return conf


# ---------------------------------------------------------------------------
# On-demand trips (RF-05, RF-10, RF-11, RF-12, RF-19)
# ---------------------------------------------------------------------------

# Monday 10:00 in the default time zone (America/Sao_Paulo, UTC-3): inside the 08:00-12:00 window.
SEGUNDA_10H_LOCAL = datetime(2026, 11, 2, 13, 0, tzinfo=UTC)


class Relogio:
    def __init__(self, agora: datetime):
        self.agora = agora

    def ajustar(self, agora: datetime) -> None:
        self.agora = agora

    def avancar(self, **delta: float) -> None:
        self.agora = self.agora + timedelta(**delta)


@pytest.fixture()
def relogio(monkeypatch):
    """Pins app.utils.tempo.agora_utc (and so agora_local). Starts at SEGUNDA_10H_LOCAL."""
    from app.utils import tempo

    r = Relogio(SEGUNDA_10H_LOCAL)
    monkeypatch.setattr(tempo, "agora_utc", lambda: r.agora)
    return r


@pytest.fixture()
def rota_sob_demanda(_db, organizacao, onibus):
    r = RotaFactory(
        organizacao_id=organizacao.id,
        tipo=TipoViagem.SOB_DEMANDA,
        buffer_minutos=5,
        prazo_inicio_minutos=10,
        motorista_padrao_id=None,
        veiculo_padrao_id=onibus.id,
    )
    _db.session.add(r)
    _db.session.commit()
    return r


@pytest.fixture()
def janela(_db, onibus, motorista):
    """Monday 08:00-12:00 window of the `onibus`, with the `motorista`."""
    j = JanelaDisponibilidadeFactory(
        onibus_id=onibus.id,
        motorista_id=motorista.user.id,
        dia=DiaDaSemana.SEG,
        hora_inicio=time(8, 0),
        hora_fim=time(12, 0),
    )
    _db.session.add(j)
    _db.session.commit()
    return j


@pytest.fixture()
def viagem_solicitada(_db, rota_sob_demanda, onibus, motorista, aluno):
    """SOLICITADA trip of the on-demand route, with an ATIVA request from the `aluno`."""
    v = ViagemFactory(
        rota_id=rota_sob_demanda.id,
        horario_rota_id=None,
        data=SEGUNDA_10H_LOCAL.date(),
        status=StatusViagem.SOLICITADA,
        motorista_id=motorista.user.id,
        veiculo_id=onibus.id,
        created_at=SEGUNDA_10H_LOCAL,
    )
    _db.session.add(v)
    _db.session.flush()
    _db.session.add(SolicitacaoViagemFactory(viagem_id=v.id, aluno_id=aluno.user.id))
    _db.session.commit()
    return v
