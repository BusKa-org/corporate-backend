"""Extension points in `app.core.providers`, as a client plugin would use them."""

import inspect

import pytest

from app.core import providers
from app.models.user import Aluno
from app.services import aluno_service, dashboard_service, notificacao_service


def _filtrar_por_matricula(query, gestor, args):
    matricula = args.get("matricula")
    if matricula:
        query = query.filter(Aluno.matricula == matricula)
    return query


def _rotulo(aluno):
    return {"rotulo": f"M-{aluno.matricula}"}


@pytest.mark.integration
def test_plugin_adiciona_filtro_e_campo_na_lista_de_alunos(
    gestor, aluno, aluno_pending, _db, monkeypatch
):
    aluno.user.matricula = "111"
    aluno_pending.user.matricula = "222"
    _db.session.commit()
    monkeypatch.setitem(providers.passenger_list_filters, "teste", _filtrar_por_matricula)
    monkeypatch.setitem(providers.passenger_fields, "teste", _rotulo)

    body = gestor.client.get("/v1/alunos/?matricula=111").get_json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == str(aluno.user.id)
    assert body["items"][0]["rotulo"] == "M-111"

    assert gestor.client.get("/v1/alunos/").get_json()["total"] == 2


def test_app_registra_os_providers_sob_demanda(app):
    assert "negacoes_por_ponto" in providers.dashboard_indicators
    assert "sob_demanda" in providers.dropout_sources
    assert "solicitantes" in providers.trip_recipients
    assert "sob_demanda" in providers.driver_passenger_checks


def test_servicos_genericos_nao_consultam_solicitacoes():
    for modulo in (aluno_service, dashboard_service, notificacao_service):
        assert "SolicitacaoViagem" not in inspect.getsource(modulo)
