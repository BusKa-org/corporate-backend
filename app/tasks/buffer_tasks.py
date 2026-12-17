"""Background jobs of the on-demand buffer window and start deadline."""

from app.services import buffer_service


def job_fechar_buffers_expirados(app) -> None:
    with app.app_context():
        buffer_service.fechar_buffers_expirados()


def job_alertar_prazo_inicio(app) -> None:
    with app.app_context():
        buffer_service.alertar_prazo_inicio()
