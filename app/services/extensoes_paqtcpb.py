"""Plugs the PaqTcPB modules (on-demand trips, availability windows, tickets) into the
generic trip services through `app.core.hooks`.

The only place that wires them: next round this moves, unchanged, into the client plugin.
Safe to call more than once (one app per test session, several in some tests).
"""

from app.core import hooks
from app.models.enum import StatusViagem, TipoViagem
from app.services import janelas_service, rotas_sob_demanda, solicitacoes_service, ticket_service


def _adicionar(lista: list, item) -> None:
    if item not in lista:
        lista.append(item)


def registrar() -> None:
    hooks.tipos_de_viagem[TipoViagem.SOB_DEMANDA] = hooks.TipoViagemHandler(
        gerar_viagem=solicitacoes_service.gerar_viagem_garantida,
        confirmar_presenca=solicitacoes_service.recusar_confirmacao_de_presenca,
        descanso_apos_viagem=solicitacoes_service.gravar_pausa_entre_viagens,
        validar_parametros_rota=rotas_sob_demanda.validar_parametros_sob_demanda,
        tem_grade=False,
    )
    hooks.tipos_de_viagem[TipoViagem.FIXA] = hooks.TipoViagemHandler(
        validar_parametros_rota=rotas_sob_demanda.recusar_parametros_sob_demanda,
    )
    _adicionar(hooks.estados_que_ocupam_veiculo, StatusViagem.SOLICITADA)
    _adicionar(hooks.estados_que_ocupam_veiculo, StatusViagem.BUFFER_ABERTO)
    _adicionar(hooks.estados_em_rota, StatusViagem.BUFFER_ABERTO)
    _adicionar(hooks.checagens_de_veiculo, janelas_service.exigir_veiculo_na_janela)
    _adicionar(hooks.compromissos_do_motorista, solicitacoes_service.motorista_tem_rodada_aberta)
    _adicionar(hooks.compromissos_do_motorista, janelas_service.motorista_tem_janela)
    _adicionar(hooks.viagens_do_aluno, solicitacoes_service.viagens_solicitadas_pelo_aluno)

    # Blinker ignores a receiver connected twice.
    hooks.aluno_desativado.connect(solicitacoes_service.cancelar_solicitacoes_do_aluno)
    hooks.viagem_cancelada.connect(solicitacoes_service.cancelar_solicitacoes_da_viagem)
    hooks.presenca_confirmada.connect(ticket_service.cobrar_confirmacao)
    hooks.presenca_desmarcada.connect(ticket_service.devolver_ao_desmarcar)
    hooks.confirmados_dispensados.connect(ticket_service.devolver_a_todos_os_confirmados)
    hooks.viagem_finalizada.connect(ticket_service.tratar_tickets_ao_finalizar)
    hooks.viagem_gerada.connect(ticket_service.copiar_custo_do_horario)
