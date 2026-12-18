"""Plugin fields (`providers.entity_fields`): columns a plugin maps on product models."""

import pytest
from flask_restx import fields as doc_fields
from marshmallow import fields

from app import create_app
from app.core import hooks, providers
from app.models.enum import TipoViagem
from app.models.rota import HorarioRota, Rota

CAMPOS_DO_PAQTCPB = {
    "rota": ["buffer_minutos", "prazo_inicio_minutos"],
    "horario": ["custo_tickets"],
    "viagem": ["custo_tickets", "buffer_fim", "garantida"],
}
HORARIO = {"horario_saida": "08:00", "sentido": "IDA", "dias": ["SEG"]}


def _plugin_de_teste(app, api):
    """Maps existing columns the product API does not show, as a plugin maps its own."""
    providers.entity_fields["rota"]["ativa"] = providers.EntityField(
        output=fields.Boolean(),
        create=fields.Boolean(load_default=None),
        update=fields.Boolean(),
        doc=doc_fields.Boolean(description="Campo de teste"),
    )
    providers.entity_fields["horario"]["ativo"] = providers.EntityField(
        output=fields.Boolean(), create=fields.Boolean()
    )
    providers.entity_fields["viagem"]["aviso_24h_enviado"] = providers.EntityField(
        output=fields.Boolean(), doc=doc_fields.Boolean(description="Campo de teste")
    )


@pytest.fixture()
def campos_de_teste(monkeypatch):
    monkeypatch.setattr(providers, "entity_fields", {"rota": {}, "horario": {}, "viagem": {}})
    _plugin_de_teste(None, None)


def _rota_fixa_aceita_ativa(data, rota):
    if data.get("ativa") is None:
        return {}
    return {"ativa": data["ativa"]}


@pytest.mark.integration
def test_sem_plugin_os_campos_nao_sao_aceitos_nem_devolvidos(client, gestor, viagem_sem_horario):
    corpo = {
        "nome": "Linha",
        "buffer_minutos": 5,
        "prazo_inicio_minutos": 10,
        "horarios": [{**HORARIO, "custo_tickets": 3}],
    }
    r = gestor.client.post("/v1/rotas/", json=corpo)
    assert r.status_code == 201, r.get_json()
    rota_id = r.get_json()["id"]

    rota = gestor.client.get(f"/v1/rotas/{rota_id}").get_json()
    viagem = gestor.client.get("/v1/viagens/").get_json()["items"][0]
    for campo in CAMPOS_DO_PAQTCPB["rota"]:
        assert campo not in rota
        assert not hasattr(Rota, campo)
    for campo in CAMPOS_DO_PAQTCPB["horario"]:
        assert campo not in rota["horarios"][0]
        assert not hasattr(HorarioRota, campo)
    for campo in CAMPOS_DO_PAQTCPB["viagem"]:
        assert campo not in viagem

    definicoes = client.get("/openapi.json").get_json()["definitions"]
    for modelo in ("RotaCreateRequest", "RotaUpdateRequest", "RotaResponse", "RotaDetailResponse"):
        for campo in CAMPOS_DO_PAQTCPB["rota"]:
            assert campo not in definicoes[modelo]["properties"]
    for campo in CAMPOS_DO_PAQTCPB["viagem"]:
        assert campo not in definicoes["ViagemResponse"]["properties"]


@pytest.mark.integration
def test_campo_de_rota_sem_handler_do_tipo_e_recusado(_db, campos_de_teste, monkeypatch, gestor):
    monkeypatch.setattr(hooks, "tipos_de_viagem", {})

    r = gestor.client.post("/v1/rotas/", json={"nome": "Linha", "ativa": False})
    assert r.status_code == 400, r.get_json()
    assert r.get_json()["error"]["message"] == "O campo ativa não se aplica a este tipo de rota"
    # An explicit null is what the create field defaults to: not a value.
    r = gestor.client.post("/v1/rotas/", json={"nome": "Linha", "ativa": None})
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["ativa"] is True

    r = gestor.client.put(f"/v1/rotas/{r.get_json()['id']}", json={"ativa": False})
    assert r.status_code == 400, r.get_json()


@pytest.mark.integration
def test_campo_de_rota_passa_pelo_handler_do_tipo(_db, campos_de_teste, monkeypatch, gestor):
    handler = hooks.TipoViagemHandler(validar_parametros_rota=_rota_fixa_aceita_ativa)
    monkeypatch.setattr(hooks, "tipos_de_viagem", {TipoViagem.FIXA: handler})

    r = gestor.client.post("/v1/rotas/", json={"nome": "Linha", "ativa": "talvez"})
    assert r.status_code == 400, r.get_json()

    r = gestor.client.post("/v1/rotas/", json={"nome": "Linha", "ativa": False})
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["ativa"] is False
    assert _db.session.get(Rota, r.get_json()["id"]).ativa is False


@pytest.mark.integration
def test_campo_de_horario_e_gravado_e_devolvido(_db, campos_de_teste, gestor, rota):
    r = gestor.client.post(f"/v1/rotas/{rota.id}/horarios", json={**HORARIO, "ativo": False})
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["ativo"] is False
    assert _db.session.get(HorarioRota, r.get_json()["id"]).ativo is False


@pytest.mark.integration
def test_campo_de_viagem_e_devolvido(_db, campos_de_teste, gestor, viagem_sem_horario):
    viagem_sem_horario.aviso_24h_enviado = True
    _db.session.commit()

    item = gestor.client.get("/v1/viagens/").get_json()["items"][0]
    assert item["aviso_24h_enviado"] is True


@pytest.mark.integration
def test_campos_de_plugin_entram_no_openapi(app, monkeypatch):
    monkeypatch.setattr(providers, "entity_fields", {"rota": {}, "horario": {}, "viagem": {}})
    config = {
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": app.config["SQLALCHEMY_DATABASE_URI"],
        "JWT_SECRET_KEY": app.config["JWT_SECRET_KEY"],
        "RATELIMIT_ENABLED": False,
        "SCHEDULER_JOBSTORES": app.config["SCHEDULER_JOBSTORES"],
    }
    app_do_cliente = create_app(config_overrides=config, plugins=[_plugin_de_teste])

    definicoes = app_do_cliente.test_client().get("/openapi.json").get_json()["definitions"]
    for modelo in ("RotaCreateRequest", "RotaUpdateRequest", "RotaResponse", "RotaDetailResponse"):
        assert definicoes[modelo]["properties"]["ativa"] == {
            "type": "boolean",
            "description": "Campo de teste",
        }
    assert "aviso_24h_enviado" in definicoes["ViagemResponse"]["properties"]
    # No doc field: the horario field stays out of the OpenAPI models.
    assert "ativo" not in definicoes["RotaHorarioResponse"]["properties"]
