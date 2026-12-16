"""Gestor creates a guaranteed on-demand trip (RF-10, RF-11)."""

from app.models.enum import StatusViagem, TipoPoliticaTicket
from app.models.notificacao import Notificacao
from app.models.parametros_operacao import ParametrosOperacao
from app.models.ticket import PoliticaTicket
from app.models.viagem import AlunosConfirmados, Viagem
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


def _declarar(aluno, viagem_id, origem, destino):
    r = aluno.client.post(
        f"/v1/viagens/{viagem_id}/declaracao",
        json={"ponto_origem_id": str(origem.id), "ponto_destino_id": str(destino.id)},
    )
    assert r.status_code == 200, r.get_data(as_text=True)


def _status(_db, viagem_id):
    _db.session.expire_all()
    return _db.session.get(Viagem, viagem_id).status


def _avisos_de_cancelamento(motorista):
    return Notificacao.query.filter_by(
        usuario_id=motorista.user.id, titulo="Viagem cancelada"
    ).count()


def test_cancelar_ultima_solicitacao_cancela_garantida(
    _db, gestor, aluno, rota_sob_demanda, motorista, janela, relogio
):
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    assert aluno.client.post(f"/v1/rotas/{rota_sob_demanda.id}/solicitacoes").status_code == 201

    r = aluno.client.delete(f"/v1/viagens/{viagem_id}/solicitacao")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert _status(_db, viagem_id) == StatusViagem.CANCELADA
    assert _avisos_de_cancelamento(motorista) == 1


def test_ultimo_passageiro_sai_no_buffer_e_o_fechamento_cancela_garantida(
    _db, gestor, aluno, motorista, circuito, pontos_circuito, janela, relogio
):
    p1, _, p3, _ = pontos_circuito
    viagem_id = _criar(gestor, circuito, motorista).get_json()["id"]
    assert motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso").status_code == 200
    _declarar(aluno, viagem_id, p1, p3)

    assert aluno.client.delete(f"/v1/viagens/{viagem_id}/solicitacao").status_code == 200
    # The seat stays open for the rest of the round (RF-19).
    assert _status(_db, viagem_id) == StatusViagem.BUFFER_ABERTO

    relogio.avancar(minutes=circuito.buffer_minutos + 1)
    buffer_service.fechar_buffers_expirados()

    assert _status(_db, viagem_id) == StatusViagem.CANCELADA
    assert AlunosConfirmados.query.filter_by(viagem_id=viagem_id).count() == 0
    assert _avisos_de_cancelamento(motorista) == 1


def test_ultimo_passageiro_desiste_em_andamento_cancela_garantida(
    _db, gestor, aluno, motorista, circuito, pontos_circuito, janela, relogio
):
    p1, _, p3, _ = pontos_circuito
    viagem_id = _criar(gestor, circuito, motorista).get_json()["id"]
    assert motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso").status_code == 200
    _declarar(aluno, viagem_id, p1, p3)
    relogio.avancar(minutes=circuito.buffer_minutos + 1)
    buffer_service.fechar_buffers_expirados()
    assert _status(_db, viagem_id) == StatusViagem.EM_ANDAMENTO

    r = aluno.client.delete(f"/v1/viagens/{viagem_id}/solicitacao")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == "DESISTENCIA"
    viagem = _db.session.get(Viagem, viagem_id)
    assert _status(_db, viagem_id) == StatusViagem.CANCELADA
    assert viagem.fim_real is not None
    assert _avisos_de_cancelamento(motorista) == 1


def test_garantida_inicia_percurso_sem_o_minimo_de_alunos(
    _db, gestor, motorista, rota_sob_demanda, organizacao, relogio
):
    _minimo(_db, organizacao, 3)
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]

    r = motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == StatusViagem.BUFFER_ABERTO.value


def test_buffer_da_garantida_vazio_cancela(
    _db, gestor, motorista, rota_sob_demanda, organizacao, circuito, pontos_circuito, relogio
):
    _minimo(_db, organizacao, 3)
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    assert motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso").status_code == 200
    relogio.avancar(minutes=rota_sob_demanda.buffer_minutos + 1)

    assert buffer_service.fechar_buffers_expirados() == 1

    assert _status(_db, viagem_id) == StatusViagem.CANCELADA
    assert _avisos_de_cancelamento(motorista) == 1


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
    _db,
    gestor,
    aluno,
    motorista,
    rota_sob_demanda,
    organizacao,
    circuito,
    pontos_circuito,
    janela,
    relogio,
):
    """Sem horario, o código de tickets não quebra (custo padrão 1)."""
    p1, _, p3, _ = pontos_circuito
    _com_politica_de_tickets(_db, organizacao)
    viagem_id = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    assert _db.session.get(Viagem, viagem_id).horario_rota_id is None
    assert _db.session.get(Viagem, viagem_id).custo_tickets == 1
    assert motorista.client.post(f"/v1/viagens/{viagem_id}/iniciar-percurso").status_code == 200
    # With nobody on board the buffer close would cancel the trip.
    _declarar(aluno, viagem_id, p1, p3)
    relogio.avancar(minutes=rota_sob_demanda.buffer_minutos + 1)
    assert buffer_service.fechar_buffers_expirados() == 1

    r = gestor.client.put(f"/v1/viagens/{viagem_id}/acao", json={"acao": "FINALIZAR"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == "FINALIZADA"

    outra = _criar(gestor, rota_sob_demanda, motorista).get_json()["id"]
    r = gestor.client.put(f"/v1/viagens/{outra}/cancelar")
    assert r.status_code == 200, r.get_data(as_text=True)
