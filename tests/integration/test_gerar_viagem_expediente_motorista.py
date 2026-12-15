"""Generating a trip respects the driver's working days and hours (RF-05)."""

from datetime import time

import pytest

HOJE = "2026-11-02"  # a Monday, the day `relogio` pins

pytestmark = pytest.mark.usefixtures("relogio")


def _gerar(gestor, rota, motorista):
    return gestor.client.post(
        "/v1/viagens/",
        json={"rota_id": str(rota.id), "data": HOJE, "motorista_id": str(motorista.user.id)},
    )


def _expediente(_db, motorista, dias=None, inicio=None, fim=None):
    motorista.user.dias_trabalho = dias
    motorista.user.horario_inicio = inicio
    motorista.user.horario_fim = fim
    _db.session.commit()


def test_dia_fora_dos_dias_de_trabalho_e_rejeitado(_db, gestor, rota, motorista, dia_operacao):
    _expediente(_db, motorista, dias=["TER", "QUA"])

    r = _gerar(gestor, rota, motorista)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert "SEG não é dia de trabalho" in r.get_json()["error"]["message"]


def test_saida_fora_do_horario_de_trabalho_e_rejeitada(
    _db, gestor, rota, motorista, horario_rota, dia_operacao
):
    horario_rota.horario_saida = time(8, 0)
    _expediente(_db, motorista, inicio=time(9, 0), fim=time(17, 0))

    r = _gerar(gestor, rota, motorista)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert "Fora do horário de trabalho" in r.get_json()["error"]["message"]


def test_saida_dentro_do_expediente_e_aceita(
    _db, gestor, rota, motorista, horario_rota, dia_operacao
):
    horario_rota.horario_saida = time(8, 0)
    _expediente(_db, motorista, dias=["SEG"], inicio=time(7, 0), fim=time(17, 0))

    assert _gerar(gestor, rota, motorista).status_code == 201


def test_motorista_sem_expediente_definido_e_aceito(_db, gestor, rota, motorista, dia_operacao):
    assert _gerar(gestor, rota, motorista).status_code == 201


def test_viagem_garantida_fora_do_horario_de_trabalho_e_rejeitada(
    _db, gestor, rota_sob_demanda, motorista
):
    # relogio pins Monday 10:00 local.
    _expediente(_db, motorista, inicio=time(12, 0), fim=time(18, 0))

    r = _gerar(gestor, rota_sob_demanda, motorista)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert "Fora do horário de trabalho" in r.get_json()["error"]["message"]
