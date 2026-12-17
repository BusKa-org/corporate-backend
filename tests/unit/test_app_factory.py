"""Contract tests for create_app()."""

import pytest
from apscheduler.jobstores.memory import MemoryJobStore

from app import create_app

# The scheduler's job store follows the overridden URI; these hosts do not exist.
SEM_JOB_STORE_NO_BANCO = {"SCHEDULER_JOBSTORES": {"default": MemoryJobStore()}}


@pytest.fixture()
def _job_store_no_banco_de_teste(app, monkeypatch):
    # create_app() without overrides points at DB_NAME; its job store is what connects.
    monkeypatch.setenv("SCHEDULER_JOBSTORE_URL", app.config["SQLALCHEMY_DATABASE_URI"])


def test_create_app_applies_config_overrides():
    """Overrides must reach every config key, including ones set late (e.g.
    MAX_CONTENT_LENGTH) and read early (e.g. DEBUG, used by setup_logging)."""
    app = create_app(
        config_overrides={
            "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg2://x:y@nowhere/z",
            "MAX_CONTENT_LENGTH": 1,
            **SEM_JOB_STORE_NO_BANCO,
        }
    )
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "postgresql+psycopg2://x:y@nowhere/z"
    assert app.config["MAX_CONTENT_LENGTH"] == 1


def test_create_app_override_reaches_the_bound_engine():
    """The engine Flask-SQLAlchemy actually bound must use the overridden URI."""
    from app.models.base import db

    uri = "postgresql+psycopg2://override:pass@127.0.0.1:6543/override_db"
    app = create_app(config_overrides={"SQLALCHEMY_DATABASE_URI": uri, **SEM_JOB_STORE_NO_BANCO})
    with app.app_context():
        assert db.engine.url.database == "override_db"


@pytest.mark.usefixtures("_job_store_no_banco_de_teste")
def test_create_app_without_overrides_still_works():
    app = create_app()
    assert app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql")


@pytest.mark.usefixtures("_job_store_no_banco_de_teste")
def test_create_app_calls_explicit_plugins():
    calls = []

    def fake_plugin(app, api):
        calls.append((app, api))

    create_app(plugins=[fake_plugin])
    assert len(calls) == 1
    app_arg, api_arg = calls[0]
    assert app_arg.name == "app"
    assert hasattr(api_arg, "add_namespace")


@pytest.mark.usefixtures("_job_store_no_banco_de_teste")
def test_create_app_empty_plugin_list_skips_discovery(monkeypatch):
    """plugins=[] means 'no plugins', not 'discover them'."""
    import app as app_module

    monkeypatch.setattr(
        app_module,
        "discover_plugins",
        lambda group: (_ for _ in ()).throw(AssertionError("discovery ran")),
    )
    create_app(plugins=[])  # must not raise


@pytest.mark.usefixtures("_job_store_no_banco_de_teste")
def test_plugin_can_register_a_namespace():
    from flask_restx import Namespace, Resource

    ns = Namespace("plugintest", path="/plugintest")

    @ns.route("/ping")
    class Ping(Resource):
        def get(self):
            return {"pong": True}

    def plugin(app, api):
        api.add_namespace(ns, path="/v1/plugintest")

    app = create_app(plugins=[plugin])
    client = app.test_client()
    assert client.get("/v1/plugintest/ping").status_code == 200


def test_user_factory_cria_com_senha_conhecida():
    """`create_with_password` was broken and nobody noticed.

    It passed `_raw_password` straight to the model constructor, which raises
    TypeError. With no caller, nothing failed. This test is the caller.
    """
    from werkzeug.security import check_password_hash

    from tests.factories.user_factory import AlunoFactory, GestorFactory, MotoristaFactory

    for fabrica in (AlunoFactory, GestorFactory, MotoristaFactory):
        usuario = fabrica.create_with_password("SenhaConhecida123!")
        assert check_password_hash(usuario.senha_hash, "SenhaConhecida123!"), fabrica.__name__

    # The default still applies to those who do not ask for a specific password.
    assert check_password_hash(AlunoFactory().senha_hash, "StrongPass123!")


def _acme_job():
    pass


def _acme_plugin(app, api):
    from flask_restx import Namespace, Resource

    from app.utils.scheduler_setup import registrar_job

    ns = Namespace("acme", path="/acme")

    @ns.route("/ping")
    class Ping(Resource):
        def get(self):
            return {"pong": True}

    api.add_namespace(ns, path="/v1/acme")
    registrar_job(app, _acme_job, "interval", id="acme_job", minutes=5)


@pytest.mark.parametrize("run_scheduler", [True, False])
def test_plugin_registra_rota_e_job_so_no_processo_do_scheduler(run_scheduler, monkeypatch):
    from app.extensions import scheduler

    if run_scheduler:
        monkeypatch.setenv("RUN_SCHEDULER", "true")
    try:
        app = create_app(
            config_overrides={"SCHEDULER_JOBSTORES": {"default": MemoryJobStore()}},
            plugins=[_acme_plugin],
        )

        assert app.test_client().get("/v1/acme/ping").status_code != 404
        assert (scheduler.get_job("acme_job") is not None) is run_scheduler
    finally:
        # FLASK_DEBUG skips start(): jobs then sit in a pending list that outlives create_app().
        scheduler.remove_all_jobs()
        if scheduler.running:
            scheduler.shutdown(wait=False)
