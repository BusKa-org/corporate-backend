"""Plugs the PaqTcPB ticket module into the generic trip services through `app.core.hooks`.

The only place that wires it: next round this moves, unchanged, into the client plugin.
Safe to call more than once (one app per test session, several in some tests).
"""

from app.core import hooks
from app.services import ticket_service


def registrar() -> None:
    # Blinker ignores a receiver connected twice.
    hooks.presenca_confirmada.connect(ticket_service.cobrar_confirmacao)
    hooks.presenca_desmarcada.connect(ticket_service.devolver_ao_desmarcar)
    hooks.confirmados_dispensados.connect(ticket_service.devolver_a_todos_os_confirmados)
    hooks.viagem_finalizada.connect(ticket_service.tratar_tickets_ao_finalizar)
    hooks.viagem_gerada.connect(ticket_service.copiar_custo_do_horario)
