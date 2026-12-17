"""Existing code with trips of routes without a timetable (rota_id, no horario_rota)."""

from datetime import UTC, date, datetime, timedelta

from app.models.enum import StatusViagem
from app.models.notificacao import Notificacao
from app.models.rota import RotaAluno
from app.services import viagens_service
from app.tasks.notificacao_tasks import verificar_viagens_10min, verificar_viagens_24h
from tests.factories.viagem_factory import ViagemFactory


def _viagem_sem_horario(_db, rota, motorista, status, data=None):
    v = ViagemFactory(
        rota_id=rota.id,
        horario_rota_id=None,
        data=data or date.today(),
        status=status,
        motorista_id=motorista.user.id,
        veiculo_id=rota.veiculo_padrao_id,
    )
    _db.session.add(v)
    _db.session.commit()
    return v


def test_gerar_viagem_fixa_grava_rota_id(gestor, rota, dia_operacao, relogio):
    viagem = viagens_service.gerar_viagem(
        str(gestor.user.id), {"rota_id": rota.id, "data": date(2026, 11, 2)}
    )
    assert viagem.rota_id == rota.id
    assert viagem.horario_rota_id == dia_operacao.horario_rota_id


def test_listagem_do_gestor_inclui_viagem_sem_horario(gestor, viagem_sem_horario, _db):
    viagem_sem_horario.buffer_fim = datetime(2026, 11, 2, 13, 5)
    _db.session.commit()

    r = gestor.client.get("/v1/viagens/")
    assert r.status_code == 200, r.get_data(as_text=True)
    items = r.get_json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["rota_id"] == str(viagem_sem_horario.rota_id)
    assert item["rota_nome"] == viagem_sem_horario.rota.nome
    assert item["status"] == "AGENDADA"
    assert item["horario_inicio"] is None
    assert item["tipo"] is None
    assert item["buffer_fim"] is not None

    r = gestor.client.get(f"/v1/viagens/?rota_id={viagem_sem_horario.rota_id}&status=AGENDADA")
    assert len(r.get_json()["items"]) == 1

    # Non-canonical spellings are normalized before reaching SQL.
    r = gestor.client.get(f"/v1/viagens/?rota_id=urn:uuid:{viagem_sem_horario.rota_id}")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert len(r.get_json()["items"]) == 1

    assert gestor.client.get("/v1/viagens/?rota_id=nao-e-uuid").status_code == 400


def test_agenda_do_aluno_com_viagem_sem_horario(
    aluno, circuito, motorista, _db, horario_rota, relogio
):
    # 23:30 in Sao Paulo is already the next day in UTC: the agenda must keep the local day.
    relogio.ajustar(datetime(2026, 11, 3, 2, 30, tzinfo=UTC))
    hoje_local = date(2026, 11, 2)
    _db.session.add(RotaAluno(rota_id=circuito.id, aluno_id=aluno.user.id))
    _db.session.add(RotaAluno(rota_id=horario_rota.rota_id, aluno_id=aluno.user.id))
    fixa = ViagemFactory(
        rota_id=horario_rota.rota_id,
        horario_rota_id=horario_rota.id,
        data=hoje_local,
        status=StatusViagem.AGENDADA,
    )
    _db.session.add(fixa)
    _db.session.commit()
    sem_horario = _viagem_sem_horario(
        _db, circuito, motorista, StatusViagem.EM_ANDAMENTO, hoje_local
    )

    r = aluno.client.get("/v1/viagens/aluno/agenda")
    assert r.status_code == 200, r.get_data(as_text=True)
    items = r.get_json()["items"]
    assert [i["viagem_id"] for i in items] == [str(fixa.id), str(sem_horario.id)]
    assert items[1]["horario_saida"] is None
    assert items[1]["rota_id"] == str(circuito.id)


def test_dashboard_funciona_com_viagem_sem_horario(gestor, circuito, motorista, _db):
    v = _viagem_sem_horario(_db, circuito, motorista, StatusViagem.FINALIZADA)
    v.km_real = 12.5
    _db.session.commit()
    hoje = date.today().isoformat()

    r = gestor.client.get(f"/v1/dashboard/relatorios/periodo?data_inicio={hoje}&data_fim={hoje}")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["viagens_realizadas"] == 1
    assert r.get_json()["km_total_rodado"] == 12.5

    assert gestor.client.get(f"/v1/dashboard/viagens/{v.id}/progresso").status_code == 200
    assert gestor.client.get(f"/v1/dashboard/viagens/{v.id}/trajeto-real").status_code == 200


def test_progresso_de_viagem_de_outra_organizacao_e_negado(
    gestor, other_gestor, circuito, motorista, _db
):
    v = _viagem_sem_horario(_db, circuito, motorista, StatusViagem.FINALIZADA)
    assert gestor.client.get(f"/v1/dashboard/viagens/{v.id}/progresso").status_code == 200
    # 404, not 403: the dashboard hides other organizations' trips entirely.
    assert other_gestor.client.get(f"/v1/dashboard/viagens/{v.id}/progresso").status_code == 404


def test_lembretes_ignoram_viagem_sem_horario(app, _db, aluno, circuito, motorista):
    _db.session.add(RotaAluno(rota_id=circuito.id, aluno_id=aluno.user.id))
    _db.session.commit()
    # No departure time: the jobs skip them even when AGENDADA.
    amanha = _viagem_sem_horario(
        _db, circuito, motorista, StatusViagem.AGENDADA, date.today() + timedelta(days=1)
    )
    hoje = _viagem_sem_horario(_db, circuito, motorista, StatusViagem.AGENDADA)

    verificar_viagens_24h(app)
    verificar_viagens_10min(app)

    _db.session.refresh(amanha)
    _db.session.refresh(hoje)
    assert amanha.aviso_24h_enviado is False
    assert hoje.aviso_10min_enviado is False
    assert Notificacao.query.count() == 0


def test_finalizar_viagem_sem_horario_grava_fim_real(motorista, circuito, _db):
    v = _viagem_sem_horario(_db, circuito, motorista, StatusViagem.EM_ANDAMENTO)

    r = motorista.client.put(f"/v1/viagens/{v.id}/acao", json={"acao": "FINALIZAR"})
    assert r.status_code == 200, r.get_data(as_text=True)
    _db.session.refresh(v)
    assert v.status == StatusViagem.FINALIZADA
    assert v.fim_real is not None


def test_post_viagem_fixa_responde_201_com_a_viagem(gestor, rota, dia_operacao, relogio):
    r = gestor.client.post("/v1/viagens/", json={"rota_id": str(rota.id), "data": "2026-11-02"})
    assert r.status_code == 201, r.get_data(as_text=True)
    body = r.get_json()
    assert body["rota_id"] == str(rota.id)
    assert body["status"] == "AGENDADA"


def test_gestor_de_outra_organizacao_nao_cancela_viagem(other_gestor, viagem_sem_horario, _db):
    r = other_gestor.client.put(f"/v1/viagens/{viagem_sem_horario.id}/cancelar")
    assert r.status_code == 404, r.get_data(as_text=True)
    _db.session.refresh(viagem_sem_horario)
    assert viagem_sem_horario.status == StatusViagem.AGENDADA


def test_cancelar_viagem_iniciada_grava_fim_real(gestor, viagem_sem_horario, _db):
    viagem_sem_horario.status = StatusViagem.EM_ANDAMENTO
    viagem_sem_horario.inicio_real = datetime(2026, 11, 2, 13, 5, tzinfo=UTC)
    _db.session.commit()

    r = gestor.client.put(f"/v1/viagens/{viagem_sem_horario.id}/cancelar")
    assert r.status_code == 200, r.get_data(as_text=True)
    _db.session.refresh(viagem_sem_horario)
    assert viagem_sem_horario.status == StatusViagem.CANCELADA
    assert viagem_sem_horario.fim_real is not None


def test_cancelar_viagem_nao_iniciada_nao_grava_fim_real(gestor, viagem_sem_horario, _db):
    r = gestor.client.put(f"/v1/viagens/{viagem_sem_horario.id}/cancelar")
    assert r.status_code == 200, r.get_data(as_text=True)
    _db.session.refresh(viagem_sem_horario)
    assert viagem_sem_horario.fim_real is None
