from functools import partial
from pathlib import Path

import pytest
from apscheduler.jobstores.memory import MemoryJobStore
from buska_core.scheduler import init_scheduler
from flask import Flask
from flask_apscheduler import APScheduler

from app.core.config import Settings
from app.utils.scheduler_setup import registrar_jobs

REPO_ROOT = Path(__file__).parents[2]

# Variables that must reach the production containers. A missing FLASK_ENV was
# the root cause of the scheduler never running on the VM.
ENV_OBRIGATORIAS = [
    "FLASK_ENV",
    "TZ",
    "RUN_SCHEDULER",
    "FIREBASE_CREDENTIALS",
    "CORS_ORIGINS",
    "FRONTEND_URL",
    "MAIL_SERVER",
]

JOBS_ESPERADOS = {
    "job_24h",
    "job_10min",
    "job_convites",
    "job_retencao",
    "job_tickets",
    "job_fechar_buffers",
    "job_prazo_inicio",
}


@pytest.fixture()
def scheduler_app():
    """Minimal, isolated app with an in-memory job store."""
    app = Flask("scheduler_test")
    app.config["SCHEDULER_API_ENABLED"] = False
    app.config["SCHEDULER_JOBSTORES"] = {"default": MemoryJobStore()}
    app.config["JOB_BUFFER_INTERVALO_SEGUNDOS"] = 30
    app.config["JOB_PRAZO_INICIO_INTERVALO_SEGUNDOS"] = 60
    return app


@pytest.fixture()
def sched():
    scheduler = APScheduler()
    yield scheduler
    if scheduler.running:
        scheduler.shutdown(wait=False)


def _iniciar(app, scheduler, run_scheduler, monkeypatch):
    if run_scheduler:
        monkeypatch.setenv("RUN_SCHEDULER", "true")
    else:
        monkeypatch.delenv("RUN_SCHEDULER", raising=False)
    init_scheduler(
        app,
        scheduler,
        settings=Settings.load(),
        register_jobs=partial(registrar_jobs, app.config),
    )


def test_init_scheduler_registra_todos_os_jobs(scheduler_app, sched, monkeypatch):
    _iniciar(scheduler_app, sched, True, monkeypatch)

    assert {job.id for job in sched.get_jobs()} == JOBS_ESPERADOS
    # The shared job store pickles each job: no Flask app in args, func importable by name.
    for job in sched.get_jobs():
        assert job.args == ()
        assert ":" in job.func_ref


def test_init_scheduler_nao_registra_nada_sem_run_scheduler(scheduler_app, sched, monkeypatch):
    """Ensures the API's 4 workers (and the test suite) run without a scheduler."""
    _iniciar(scheduler_app, sched, False, monkeypatch)

    assert sched.get_jobs() == []


def test_compose_de_producao_repassa_env_obrigatorias():
    # Read as text, with no yaml dependency. Switch to yaml.safe_load if per-service
    # assertions are ever needed.
    texto = (REPO_ROOT / "docker-compose.prod.yml").read_text()

    ausentes = [chave for chave in ENV_OBRIGATORIAS if f"{chave}:" not in texto]

    assert not ausentes, f"faltando em docker-compose.prod.yml: {ausentes}"


def test_compose_de_producao_tem_servico_scheduler():
    texto = (REPO_ROOT / "docker-compose.prod.yml").read_text()

    assert "buska_scheduler" in texto
    assert "app.scheduler_main" in texto


def _job_qualquer():
    pass


def test_job_store_descarta_linha_com_func_que_nao_importa_mais(tmp_path):
    """A job that moved out of the product leaves a row whose func no longer imports.

    APScheduler logs it and deletes the row on the next read; the scheduler does not crash.
    """
    import pickle

    from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
    from apscheduler.schedulers.background import BackgroundScheduler
    from sqlalchemy import select

    store = SQLAlchemyJobStore(url=f"sqlite:///{tmp_path / 'jobs.db'}")
    scheduler = BackgroundScheduler(jobstores={"default": store})
    scheduler.start(paused=True)
    try:
        scheduler.add_job(_job_qualquer, "interval", id="vivo", minutes=1)
        scheduler.add_job(_job_qualquer, "interval", id="velho", minutes=1)
        estado = store.lookup_job("velho").__getstate__()
        estado["func"] = "app.tasks.nao_existe:job_removido"
        with store.engine.begin() as conn:
            conn.execute(
                store.jobs_t.update()
                .where(store.jobs_t.c.id == "velho")
                .values(job_state=pickle.dumps(estado))
            )

        assert [job.id for job in scheduler.get_jobs()] == ["vivo"]
        with store.engine.begin() as conn:
            assert conn.execute(select(store.jobs_t.c.id)).scalars().all() == ["vivo"]
    finally:
        scheduler.shutdown(wait=False)
