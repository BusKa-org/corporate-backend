"""Gestor creates a guaranteed on-demand trip (RF-10, RF-11)."""

from app.models.enum import StatusViagem, TipoPoliticaTicket
from app.models.notificacao import Notificacao
from app.models.parametros_operacao import ParametrosOperacao
from app.models.ticket import PoliticaTicket
from app.models.viagem import Viagem
from app.services import buffer_service

HOJE = "2026-11-02"


def _criar(gestor, rota, motorista, data=HOJE):
    return gestor.client.post(
        "/v1/viagens/",
        json={"rota_id": str(rota.id), "data": data, "motorista_id": str(motorista.user.id)},
    )


def _minimo(_db, organizacao, minimo):
    _db.session.add(
        ParametrosOperacao(
            organizacao_id=organizacao.id,
            minimo_alunos=minimo,
            pausa_entre_viagens_minutos=0,
            antecedencia_motorista_minutos=0,
        )
    )
    _db.session.commit()


def test_gestor_cria_viagem_garantida_solicitada(_db, gestor, rota_sob_demanda, motorista, relogio):
    r = _criar(gestor, rota_sob_demanda, motorista)

    assert r.status_code == 201, r.get_data(as_text=True)
    assert r.get_json()["status"] == "SOLICITADA"
    assert r.get_json()["garantida"] is True
    viagem = _db.session.get(Viagem, r.get_json()["id"])
    assert viagem.solicitacoes == []
    assert viagem.motorista_id == motorista.user.id
    assert Notificacao.query.filter_by(usuario_id=motorista.user.id).count() == 1


def test_viagem_garantida_exige_motorista_hoje_e_veiculo_livre(
    _db, gestor, rota_sob_demanda, motorista, relogio
):
    sem_motorista = gestor.client.post(
        "/v1/viagens/", json={"rota_id": str(rota_sob_demanda.id), "data": HOJE}
    )
    assert sem_motorista.status_code == 400

    assert _criar(gestor, rota_sob_demanda, motorista, data="2026-11-03").status_code == 400

    assert _criar(gestor, rota_sob_demanda, motorista).status_code == 201
    assert _criar(gestor, rota_sob_demanda, motorista).status_code == 409


def test_cancelar_ultima_solicitacao_nao_cancela_garantida(
    _db, gestor, aluno, rota_sob_demanda, motorista, janela, relogio
):
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    assert aluno.client.post(f"/v1/rotas/{rota_sob_demanda.id}/solicitacoes").status_code == 201

    r = aluno.client.delete(f"/v1/viagens/{viagem_id}/solicitacao")

    assert r.status_code == 200, r.get_data(as_text=True)
    _db.session.expire_all()
    assert _db.session.get(Viagem, viagem_id).status == StatusViagem.SOLICITADA


def test_garantida_inicia_percurso_sem_o_minimo_de_alunos(
    _db, gestor, motorista, rota_sob_demanda, organizacao, relogio
):
    _minimo(_db, organizacao, 3)
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]

    r = motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == StatusViagem.BUFFER_ABERTO.value


def test_buffer_da_garantida_vazio_nao_cancela(
    _db, gestor, motorista, rota_sob_demanda, organizacao, circuito, pontos_circuito, relogio
):
    _minimo(_db, organizacao, 3)
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    assert motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso").status_code == 200
    relogio.avancar(minutes=rota_sob_demanda.buffer_minutos + 1)

    assert buffer_service.fechar_buffers_expirados() == 1

    _db.session.expire_all()
    assert _db.session.get(Viagem, viagem_id).status == StatusViagem.EM_ANDAMENTO


def test_motorista_nao_cria_viagem_garantida(_db, rota_sob_demanda, motorista, relogio):
    assert _criar(motorista, rota_sob_demanda, motorista).status_code == 403


def _com_politica_de_tickets(_db, organizacao):
    _db.session.add(
        PoliticaTicket(
            organizacao_id=organizacao.id, nome="Org", tipo=TipoPoliticaTicket.RECARGA, teto=5
        )
    )
    _db.session.commit()


def test_garantida_sem_horario_finaliza_e_cancela_com_tickets_ativos(
    _db, gestor, motorista, rota_sob_demanda, organizacao, circuito, pontos_circuito, relogio
):
    """Sem horario e sem confirmados, o código de tickets não quebra (custo padrão 1)."""
    _com_politica_de_tickets(_db, organizacao)
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    assert _db.session.get(Viagem, viagem_id).horario_rota_id is None
    assert _db.session.get(Viagem, viagem_id).custo_tickets == 1
    assert motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso").status_code == 200
    relogio.avancar(minutes=rota_sob_demanda.buffer_minutos + 1)
    assert buffer_service.fechar_buffers_expirados() == 1

    r = gestor.client.put(f"/v1/viagens/{viagem_id}/acao", json={"acao": "FINALIZAR"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == "FINALIZADA"

    outra = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    r = gestor.client.put(f"/v1/viagens/{outra}/cancelar")
    assert r.status_code == 200, r.get_data(as_text=True)
