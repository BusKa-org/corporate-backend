"""First-time ticket spends racing for the same balance row."""

from datetime import UTC, datetime

import pytest

from app.models.base import db
from app.models.enum import TipoPoliticaTicket
from app.models.ticket import PoliticaTicket, SaldoTicket
from app.services.ticket_service import _saldo_atual
from tests.integration.concurrency.conftest import ao_mesmo_tempo

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]


def test_dois_primeiros_gastos_ao_mesmo_tempo_criam_uma_linha_so(app, _db, organizacao, aluno):
    politica = PoliticaTicket(
        organizacao_id=organizacao.id, nome="Corrida", tipo=TipoPoliticaTicket.RECARGA, teto=5
    )
    _db.session.add(politica)
    _db.session.commit()

    def gastar():
        saldo = _saldo_atual(aluno.user.id, politica, datetime.now(UTC))
        saldo.quantidade -= 1
        db.session.commit()
        return True

    resultados = ao_mesmo_tempo(app, [gastar, gastar])

    assert resultados == [True, True], resultados
    _db.session.expire_all()
    saldo = _db.session.get(SaldoTicket, (aluno.user.id, politica.id))
    assert saldo.quantidade == 3
