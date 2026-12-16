"""Two gestors booking the same driver at the same instant (RF-05)."""

from datetime import date, time

import pytest

from app.models.enum import DiaDaSemana, SentidoViagem
from app.models.rota import DiasOperacao, HorarioRota
from app.models.viagem import Viagem
from tests.factories.onibus_factory import OnibusFactory
from tests.factories.rota_factory import RotaFactory
from tests.integration.concurrency.conftest import ao_mesmo_tempo, status_de

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]


def _rota_com_saida(_db, organizacao, saida):
    onibus = OnibusFactory(organizacao_id=organizacao.id)
    _db.session.add(onibus)
    rota = RotaFactory(
        organizacao_id=organizacao.id, motorista_padrao_id=None, veiculo_padrao_id=onibus.id
    )
    _db.session.add(rota)
    _db.session.flush()
    horario = HorarioRota(rota_id=rota.id, horario_saida=saida, sentido=SentidoViagem.IDA)
    _db.session.add(horario)
    _db.session.flush()
    _db.session.add(DiasOperacao(horario_rota_id=horario.id, dia=DiaDaSemana.SEG))
    _db.session.commit()
    return rota


def test_duas_viagens_sobrepostas_do_mesmo_motorista_ao_mesmo_tempo(
    app, _db, organizacao, gestor, motorista, relogio
):
    rota_8h = _rota_com_saida(_db, organizacao, time(8, 0))
    rota_8h10 = _rota_com_saida(_db, organizacao, time(8, 10))

    def gerar(rota):
        corpo = {
            "rota_id": str(rota.id),
            "data": str(date(2026, 11, 2)),
            "motorista_id": str(motorista.user.id),
        }
        return lambda: app.test_client().post("/v1/viagens/", json=corpo, headers=gestor.headers)

    respostas = ao_mesmo_tempo(app, [gerar(rota_8h), gerar(rota_8h10)])

    assert status_de(respostas) == [201, 409]
    _db.session.expire_all()
    assert _db.session.query(Viagem).filter_by(motorista_id=motorista.user.id).count() == 1
