"""The generic trip services run fixed-route trips without the PaqTcPB modules plugged in."""

import ast
from datetime import timedelta
from pathlib import Path

import pytest
from blinker import Signal

from app.core import hooks
from app.models.enum import StatusViagem, TipoViagem, UserStatus
from app.models.user import User
from app.models.viagem import AlunosConfirmados, Viagem
from app.services import viagens_service
from app.utils import tempo
from tests.factories.rota_factory import RotaFactory

SERVICOS_GENERICOS = ("viagens_service", "user_service", "conta_service", "rotas_service")
MODULOS_DO_CLIENTE = {
    "solicitacoes_service",
    "buffer_service",
    "capacidade_service",
    "janelas_service",
    "ticket_service",
    "parametros_operacao_service",
    "extensoes_paqtcpb",
    "rotas_sob_demanda",
    "buffer_tasks",
}
MODELOS_DO_CLIENTE = {"JanelaDisponibilidade", "SolicitacaoViagem", "PoliticaTicket"}


def _nomes_importados(caminho: Path) -> set[str]:
    nomes: set[str] = set()
    for no in ast.walk(ast.parse(caminho.read_text())):
        if isinstance(no, ast.Import):
            for alias in no.names:
                nomes.update(alias.name.split("."))
        elif isinstance(no, ast.ImportFrom):
            nomes.update((no.module or "").split("."))
            for alias in no.names:
                nomes.add(alias.name)
    return nomes


@pytest.mark.parametrize("servico", SERVICOS_GENERICOS)
def test_servico_generico_nao_importa_modulos_do_cliente(servico):
    caminho = Path(__file__).resolve().parents[2] / "app" / "services" / f"{servico}.py"
    proibidos = _nomes_importados(caminho) & (MODULOS_DO_CLIENTE | MODELOS_DO_CLIENTE)
    assert proibidos == set()


@pytest.fixture()
def sem_extensoes(monkeypatch):
    """As if `extensoes_paqtcpb.registrar()` never ran."""
    monkeypatch.setattr(hooks, "tipos_de_viagem", {})
    for nome in (
        "checagens_de_veiculo",
        "compromissos_do_motorista",
        "viagens_do_aluno",
        "estados_que_ocupam_veiculo",
        "estados_em_rota",
    ):
        monkeypatch.setattr(hooks, nome, [])
    for nome in (
        "viagem_cancelada",
        "viagem_finalizada",
        "aluno_desativado",
        "presenca_confirmada",
        "presenca_desmarcada",
        "confirmados_dispensados",
        "viagem_gerada",
    ):
        monkeypatch.setattr(hooks, nome, Signal())


def _proxima_segunda():
    hoje = tempo.agora_local().date()
    return hoje + timedelta(days=7 - hoje.weekday())


@pytest.mark.integration
def test_gerar_viagem_fixa_sem_extensoes(_db, sem_extensoes, gestor, motorista, rota, dia_operacao):
    viagem = viagens_service.gerar_viagem(
        str(gestor.user.id),
        {"rota_id": rota.id, "data": _proxima_segunda(), "motorista_id": motorista.user.id},
    )
    assert viagem.status == StatusViagem.AGENDADA


@pytest.mark.integration
def test_ciclo_da_viagem_fixa_sem_extensoes(
    _db,
    sem_extensoes,
    gestor,
    motorista,
    aluno,
    rota_aluno,
    rota_ponto,
    ponto,
    dia_operacao,
    viagem_futura_agendada_com_motorista,
):
    viagem_id = viagem_futura_agendada_com_motorista.id
    registro = viagens_service.confirmar_presenca_aluno(
        str(aluno.user.id), viagem_id, {"confirmacao": True, "ponto_embarque_id": ponto.id}
    )
    assert registro.confirmacao is True

    r = motorista.client.put(f"/v1/viagens/{viagem_id}/acao", json={"acao": "INICIAR"})
    assert r.status_code == 200, r.get_json()
    r = motorista.client.put(f"/v1/viagens/{viagem_id}/acao", json={"acao": "FINALIZAR"})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    assert _db.session.get(Viagem, viagem_id).status == StatusViagem.FINALIZADA


@pytest.mark.integration
def test_cancelar_e_desativar_aluno_sem_extensoes(
    _db, sem_extensoes, gestor, aluno, viagem_futura_agendada_com_motorista
):
    viagem_id = viagem_futura_agendada_com_motorista.id
    _db.session.add(
        AlunosConfirmados(viagem_id=viagem_id, aluno_id=aluno.user.id, confirmacao=True)
    )
    _db.session.commit()

    r = gestor.client.post(f"/v1/users/{aluno.user.id}/desativar")
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    assert _db.session.get(User, aluno.user.id).status == UserStatus.DISABLED
    assert _db.session.get(AlunosConfirmados, (viagem_id, aluno.user.id)).confirmacao is False

    resultado = viagens_service.cancelar_viagem(str(gestor.user.id), viagem_id)
    assert resultado["message"] == "Viagem cancelada com sucesso"


@pytest.mark.integration
def test_rota_fixa_sem_extensoes(_db, sem_extensoes, gestor):
    horario = {"horario_saida": "08:00", "sentido": "IDA", "dias": ["SEG"]}
    r = gestor.client.post("/v1/rotas/", json={"nome": "Linha", "horarios": [horario]})
    assert r.status_code == 201, r.get_json()

    r = gestor.client.put(f"/v1/rotas/{r.get_json()['id']}", json={"nome": "Linha 2"})
    assert r.status_code == 200, r.get_json()


@pytest.mark.integration
def test_rota_de_tipo_sem_extensao_e_recusada(_db, sem_extensoes, gestor):
    r = gestor.client.post("/v1/rotas/", json={"nome": "Circuito", "tipo": "SOB_DEMANDA"})
    assert r.status_code == 400, r.get_json()


@pytest.mark.integration
def test_rota_fixa_recusa_parametros_de_buffer_sem_extensoes(_db, sem_extensoes, gestor, rota):
    r = gestor.client.post("/v1/rotas/", json={"nome": "Linha", "buffer_minutos": 5})
    assert r.status_code == 400, r.get_json()
    # An explicit null is what the create schema defaults to: not a value.
    r = gestor.client.post("/v1/rotas/", json={"nome": "Linha", "prazo_inicio_minutos": None})
    assert r.status_code == 201, r.get_json()

    r = gestor.client.put(f"/v1/rotas/{rota.id}", json={"prazo_inicio_minutos": 10})
    assert r.status_code == 400, r.get_json()


@pytest.mark.integration
def test_rota_de_tipo_sem_extensao_ja_gravada_nao_gera_viagem_nem_horario(
    _db, sem_extensoes, gestor, organizacao, onibus
):
    antiga = RotaFactory(
        organizacao_id=organizacao.id,
        tipo=TipoViagem.SOB_DEMANDA,
        buffer_minutos=5,
        prazo_inicio_minutos=10,
        motorista_padrao_id=None,
        veiculo_padrao_id=onibus.id,
    )
    _db.session.add(antiga)
    _db.session.commit()

    r = gestor.client.post(
        "/v1/viagens/", json={"rota_id": str(antiga.id), "data": str(_proxima_segunda())}
    )
    assert r.status_code == 400, r.get_json()
    assert r.get_json()["error"]["message"] == "Tipo de rota não suportado"

    horario = {"horario_saida": "08:00", "sentido": "IDA", "dias": ["SEG"]}
    r = gestor.client.post(f"/v1/rotas/{antiga.id}/horarios", json=horario)
    assert r.status_code == 400, r.get_json()
