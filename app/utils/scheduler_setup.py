"""Periodic jobs of this app. buska_core.scheduler.init_scheduler decides whether to run them."""

from collections.abc import Callable, Mapping
from typing import Any

from buska_core.scheduler import with_app_context
from flask import Flask, current_app

from app.extensions import scheduler
from app.tasks.convite_tasks import enviar_convites_pendentes
from app.tasks.notificacao_tasks import (
    INTERVALO_JOB_10MIN_MINUTOS,
    INTERVALO_JOB_24H_MINUTOS,
    verificar_viagens_10min,
    verificar_viagens_24h,
)
from app.tasks.retencao_tasks import job_anonimizar_retencoes
from app.tasks.ticket_tasks import avisar_tickets_recarregados
from app.tasks.viagem_tasks import job_alertar_prazo_inicio, job_fechar_buffers_expirados


# The job store pickles jobs, and the Flask app does not pickle: these wrappers take no
# args and hand the tasks the app from the scheduler's context instead of `args=[app]`.
@with_app_context(scheduler)
def _job_24h() -> None:
    verificar_viagens_24h(current_app)


@with_app_context(scheduler)
def _job_10min() -> None:
    verificar_viagens_10min(current_app)


@with_app_context(scheduler)
def _job_tickets() -> None:
    avisar_tickets_recarregados(current_app)


@with_app_context(scheduler)
def _job_fechar_buffers() -> None:
    job_fechar_buffers_expirados(current_app)


@with_app_context(scheduler)
def _job_prazo_inicio() -> None:
    job_alertar_prazo_inicio(current_app)


def registrar_jobs(config: Mapping[str, Any], add_job: Callable[..., object]) -> None:
    add_job(id="job_24h", func=_job_24h, trigger="interval", minutes=INTERVALO_JOB_24H_MINUTOS)
    add_job(
        id="job_10min", func=_job_10min, trigger="interval", minutes=INTERVALO_JOB_10MIN_MINUTOS
    )
    add_job(id="job_convites", func=enviar_convites_pendentes, trigger="interval", minutes=1)
    add_job(id="job_tickets", func=_job_tickets, trigger="interval", minutes=15)
    add_job(
        id="job_retencao",
        func=job_anonimizar_retencoes,
        # Quarterly (Jan, Apr, Jul, Oct). The job store is persistent and misfires run
        # late, so a scheduler that was down that day runs it when it comes back.
        trigger="cron",
        month="1,4,7,10",
        day=1,
        hour=3,
        minute=0,
    )
    add_job(
        id="job_fechar_buffers",
        func=_job_fechar_buffers,
        trigger="interval",
        seconds=config["JOB_BUFFER_INTERVALO_SEGUNDOS"],
    )
    add_job(
        id="job_prazo_inicio",
        func=_job_prazo_inicio,
        trigger="interval",
        seconds=config["JOB_PRAZO_INICIO_INTERVALO_SEGUNDOS"],
    )


def registrar_job(
    app: Flask, func: Callable[..., object], trigger: str, *, id: str, **kw: Any
) -> None:
    """Plugin entry for a periodic job; a no-op outside the scheduler process (RUN_SCHEDULER off).

    func must be module-level (the job store pickles it by reference). Call it from the
    plugin's register(): the scheduler is already running, so the job starts right away.
    """
    if not app.config["RUN_SCHEDULER"]:
        return
    scheduler.add_job(id=id, func=func, trigger=trigger, replace_existing=True, **kw)
