"""A driver and a vehicle are only put on a trip they can actually run (RF-05, RF-06)."""

from datetime import UTC, date, datetime, time

import pytest

from app.models.enum import DiaDaSemana, SentidoViagem, StatusViagem, TipoViagem
from app.models.rota import HorarioRota
from tests.factories.onibus_factory import OnibusFactory
from tests.factories.rota_factory import RotaFactory
from tests.factories.user_factory import MotoristaFactory
from tests.factories.viagem_factory import ViagemFactory

SEGUNDA = date(2026, 11, 2)  # the day `relogio` pins

pytestmark = pytest.mark.usefixtures("relogio")


def _gerar(gestor, rota, data=SEGUNDA, motorista=None):
    corpo = {"rota_id": str(rota.id), "data": str(data)}
    if motorista is not None:
        corpo["motorista_id"] = str(motorista.user.id)
    return gestor.client.post("/v1/viagens/", json=corpo)


@pytest.fixture()
def saida_8h(_db, horario_rota, dia_operacao):
    horario_rota.horario_saida = time(8, 0)
    _db.session.commit()
    return horario_rota


@pytest.fixture()
def outra_rota_8h(_db, organizacao):
    """Another route, with its own vehicle and a schedule leaving at 08:00."""
    onibus = OnibusFactory(organizacao_id=organizacao.id)
    _db.session.add(onibus)
    rota = RotaFactory(
        organizacao_id=organizacao.id, motorista_padrao_id=None, veiculo_padrao_id=onibus.id
    )
    _db.session.add(rota)
    _db.session.flush()
    horario = HorarioRota(rota_id=rota.id, horario_saida=time(8, 0), sentido=SentidoViagem.IDA)
    _db.session.add(horario)
    _db.session.commit()
    return horario


def _viagem_na_outra_rota(_db, horario, **campos):
    viagem = ViagemFactory(
        horario_rota_id=horario.id,
        rota_id=horario.rota_id,
        data=SEGUNDA,
        status=StatusViagem.AGENDADA,
        **campos,
    )
    _db.session.add(viagem)
    _db.session.commit()
    return viagem


def test_motorista_com_outra_viagem_no_mesmo_horario_e_rejeitado(
    _db, gestor, rota, motorista, saida_8h, outra_rota_8h
):
    _viagem_na_outra_rota(_db, outra_rota_8h, motorista_id=motorista.user.id)

    r = _gerar(gestor, rota, motorista=motorista)

    assert r.status_code == 409, r.get_data(as_text=True)
    assert (
        "O motorista já tem outra viagem que se sobrepõe à de 02/11/2026 às 08:00"
        in r.get_json()["error"]["message"]
    )


def test_veiculo_com_outra_viagem_no_mesmo_horario_e_rejeitado(
    _db, gestor, rota, onibus, saida_8h, outra_rota_8h
):
    _viagem_na_outra_rota(_db, outra_rota_8h, veiculo_id=onibus.id)

    r = _gerar(gestor, rota)

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "O veículo já tem outra viagem que se sobrepõe" in r.get_json()["error"]["message"]


def test_viagem_cancelada_no_mesmo_horario_nao_bloqueia(
    _db, gestor, rota, motorista, saida_8h, outra_rota_8h
):
    viagem = _viagem_na_outra_rota(_db, outra_rota_8h, motorista_id=motorista.user.id)
    viagem.status = StatusViagem.CANCELADA
    _db.session.commit()

    assert _gerar(gestor, rota, motorista=motorista).status_code == 201


def test_viagem_que_ainda_nao_acabou_bloqueia_saida_10_min_depois(
    _db, gestor, rota, motorista, saida_8h, outra_rota_8h
):
    # Default duration (60 min): the 08:00 trip still runs at 08:10.
    _viagem_na_outra_rota(_db, outra_rota_8h, motorista_id=motorista.user.id)
    saida_8h.horario_saida = time(8, 10)
    _db.session.commit()

    r = _gerar(gestor, rota, motorista=motorista)

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "se sobrepõe" in r.get_json()["error"]["message"]


def test_saida_quando_a_outra_termina_e_aceita(
    _db, gestor, rota, motorista, saida_8h, outra_rota_8h
):
    outra_rota_8h.rota.duracao_estimada_minutos = 30
    _viagem_na_outra_rota(_db, outra_rota_8h, motorista_id=motorista.user.id)
    saida_8h.horario_saida = time(8, 30)
    _db.session.commit()

    assert _gerar(gestor, rota, motorista=motorista).status_code == 201


def test_duracao_da_nova_viagem_vale_para_frente(
    _db, gestor, rota, onibus, saida_8h, outra_rota_8h
):
    rota.duracao_estimada_minutos = 90
    _viagem_na_outra_rota(_db, outra_rota_8h, veiculo_id=onibus.id)
    outra_rota_8h.horario_saida = time(9, 15)
    _db.session.commit()

    r = _gerar(gestor, rota)

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "se sobrepõe" in r.get_json()["error"]["message"]


def test_viagem_da_vespera_que_cruza_a_meia_noite_bloqueia(
    _db, gestor, rota, onibus, saida_8h, outra_rota_8h
):
    outra_rota_8h.horario_saida = time(23, 30)
    viagem = _viagem_na_outra_rota(_db, outra_rota_8h, veiculo_id=onibus.id)
    viagem.data = date(2026, 11, 8)  # Sunday
    saida_8h.horario_saida = time(0, 15)
    _db.session.commit()

    r = _gerar(gestor, rota, data=date(2026, 11, 9))

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "se sobrepõe" in r.get_json()["error"]["message"]


def test_viagem_finalizada_nao_bloqueia(_db, gestor, rota, motorista, saida_8h, outra_rota_8h):
    viagem = _viagem_na_outra_rota(_db, outra_rota_8h, motorista_id=motorista.user.id)
    viagem.status = StatusViagem.FINALIZADA
    _db.session.commit()

    assert _gerar(gestor, rota, motorista=motorista).status_code == 201


def test_rodada_sob_demanda_em_andamento_bloqueia_o_motorista(
    _db, gestor, organizacao, rota, motorista, saida_8h, relogio
):
    outra = RotaFactory(
        organizacao_id=organizacao.id,
        tipo=TipoViagem.SOB_DEMANDA,
        buffer_minutos=5,
        prazo_inicio_minutos=10,
        motorista_padrao_id=None,
        veiculo_padrao_id=None,
    )
    _db.session.add(outra)
    _db.session.flush()
    rodada = ViagemFactory(
        rota_id=outra.id,
        data=SEGUNDA,
        motorista_id=motorista.user.id,
        status=StatusViagem.EM_ANDAMENTO,
        inicio_real=relogio.agora,  # 10:00 local
    )
    _db.session.add(rodada)
    saida_8h.horario_saida = time(10, 30)
    _db.session.commit()

    r = _gerar(gestor, rota, motorista=motorista)

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "se sobrepõe" in r.get_json()["error"]["message"]


def test_viagem_garantida_ve_a_viagem_fixa_em_curso(
    _db, gestor, rota_sob_demanda, motorista, saida_8h, relogio
):
    # rota_sob_demanda and `rota` share the vehicle; the fixed 09:30 trip still runs at 10:00.
    saida_8h.horario_saida = time(9, 30)
    viagem = ViagemFactory(
        horario_rota_id=saida_8h.id,
        rota_id=saida_8h.rota_id,
        data=SEGUNDA,
        motorista_id=motorista.user.id,
    )
    _db.session.add(viagem)
    _db.session.commit()

    r = gestor.client.post(
        "/v1/viagens/",
        json={
            "rota_id": str(rota_sob_demanda.id),
            "data": str(SEGUNDA),
            "motorista_id": str(motorista.user.id),
        },
    )

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "se sobrepõe" in r.get_json()["error"]["message"]


def test_iniciar_com_o_veiculo_em_outra_viagem_e_rejeitado(
    _db, gestor, organizacao, rota, onibus, motorista, saida_8h, relogio
):
    outro_motorista = MotoristaFactory(organizacao_id=organizacao.id)
    _db.session.add(outro_motorista)
    _db.session.flush()
    em_curso = ViagemFactory(
        horario_rota_id=saida_8h.id,
        rota_id=rota.id,
        data=SEGUNDA,
        motorista_id=outro_motorista.id,
        veiculo_id=onibus.id,
        status=StatusViagem.EM_ANDAMENTO,
        inicio_real=datetime(2026, 11, 2, 11, 0, tzinfo=UTC),
    )
    agendada = ViagemFactory(
        horario_rota_id=saida_8h.id,
        rota_id=rota.id,
        data=SEGUNDA,
        motorista_id=motorista.user.id,
        veiculo_id=onibus.id,
    )
    _db.session.add_all([em_curso, agendada])
    _db.session.commit()

    r = gestor.client.put(f"/v1/viagens/{agendada.id}/acao", json={"acao": "INICIAR"})

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "veículo já está em outra viagem" in r.get_json()["error"]["message"]


def test_gestor_define_e_limpa_a_duracao_da_rota(_db, gestor, rota):
    assert (
        gestor.client.put(f"/v1/rotas/{rota.id}", json={"duracao_estimada_minutos": 0}).status_code
        == 400
    )

    r = gestor.client.put(f"/v1/rotas/{rota.id}", json={"duracao_estimada_minutos": 45})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["duracao_estimada_minutos"] == 45

    r = gestor.client.put(f"/v1/rotas/{rota.id}", json={"duracao_estimada_minutos": None})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["duracao_estimada_minutos"] is None


def test_aumentar_a_duracao_que_sobrepoe_viagem_ja_gerada_e_rejeitado(
    _db, gestor, rota, motorista, saida_8h, outra_rota_8h
):
    _viagem_na_outra_rota(_db, outra_rota_8h, motorista_id=motorista.user.id)  # 08:00
    saida_8h.horario_saida = time(9, 30)
    _db.session.commit()
    assert _gerar(gestor, rota, motorista=motorista).status_code == 201  # 08:00-09:00 is free

    r = gestor.client.put(
        f"/v1/rotas/{outra_rota_8h.rota_id}", json={"duracao_estimada_minutos": 120}
    )

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "nova duração" in r.get_json()["error"]["message"]


def test_data_passada_e_rejeitada(gestor, rota, dia_operacao):
    r = _gerar(gestor, rota, data=date(2026, 10, 26))  # the Monday before

    assert r.status_code == 400, r.get_data(as_text=True)
    assert "data passada" in r.get_json()["error"]["message"]


def test_rota_sem_veiculo_padrao_e_rejeitada(_db, gestor, rota, dia_operacao):
    rota.veiculo_padrao_id = None
    _db.session.commit()

    r = _gerar(gestor, rota)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["error"]["message"] == "Rota sem veículo padrão definido"


def test_saida_fora_da_janela_do_veiculo_e_rejeitada(_db, gestor, rota, saida_8h, janela):
    # janela: Monday 08:00-12:00; move it so 08:00 falls outside.
    janela.hora_inicio = time(9, 0)
    _db.session.commit()

    r = _gerar(gestor, rota)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert "fora da janela de disponibilidade" in r.get_json()["error"]["message"]


def test_saida_dentro_da_janela_do_veiculo_e_aceita(gestor, rota, saida_8h, janela):
    assert _gerar(gestor, rota).status_code == 201


def test_jornada_que_deixa_viagem_agendada_de_fora_e_rejeitada(
    _db, gestor, motorista, rota, saida_8h
):
    viagem = ViagemFactory(
        horario_rota_id=saida_8h.id,
        rota_id=rota.id,
        data=date(2026, 11, 9),
        status=StatusViagem.AGENDADA,
        motorista_id=motorista.user.id,
    )
    _db.session.add(viagem)
    _db.session.commit()

    r = gestor.client.patch(
        f"/v1/users/motoristas/{motorista.user.id}",
        json={"horario_inicio": "13:00", "horario_fim": "18:00"},
    )

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "09/11/2026 08:00" in r.get_json()["error"]["message"]
    _db.session.refresh(motorista.user)
    assert motorista.user.horario_inicio is None


def test_editar_so_o_telefone_nao_confere_a_jornada(_db, gestor, motorista, rota, saida_8h):
    motorista.user.horario_inicio = time(13, 0)
    motorista.user.horario_fim = time(18, 0)
    viagem = ViagemFactory(
        horario_rota_id=saida_8h.id,
        rota_id=rota.id,
        data=date(2026, 11, 9),
        status=StatusViagem.AGENDADA,
        motorista_id=motorista.user.id,
    )
    _db.session.add(viagem)
    _db.session.commit()

    r = gestor.client.patch(
        f"/v1/users/motoristas/{motorista.user.id}", json={"telefone": "83999990000"}
    )

    assert r.status_code == 200, r.get_data(as_text=True)


def test_motorista_padrao_que_nao_cobre_a_grade_e_rejeitado(
    _db, gestor, organizacao, rota, saida_8h
):
    so_terca = MotoristaFactory(organizacao_id=organizacao.id, dias_trabalho=["TER"])
    _db.session.add(so_terca)
    _db.session.commit()

    r = gestor.client.put(f"/v1/rotas/{rota.id}", json={"motorista_padrao_id": str(so_terca.id)})

    assert r.status_code == 400, r.get_data(as_text=True)
    assert "SEG não é dia de trabalho" in r.get_json()["error"]["message"]


def test_horario_fora_da_jornada_do_motorista_padrao_e_rejeitado(_db, gestor, rota, motorista):
    motorista.user.horario_inicio = time(13, 0)
    motorista.user.horario_fim = time(18, 0)
    _db.session.commit()

    r = gestor.client.post(
        f"/v1/rotas/{rota.id}/horarios",
        json={"horario_saida": "08:00", "sentido": "IDA", "dias": [DiaDaSemana.SEG.value]},
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    assert "Fora do horário de trabalho" in r.get_json()["error"]["message"]


def test_jornada_que_deixa_a_grade_da_rota_de_fora_e_rejeitada(
    _db, gestor, motorista, rota, saida_8h
):
    r = gestor.client.patch(
        f"/v1/users/motoristas/{motorista.user.id}",
        json={"horario_inicio": "13:00", "horario_fim": "18:00"},
    )

    assert r.status_code == 409, r.get_data(as_text=True)
    assert "motorista padrão" in r.get_json()["error"]["message"]
