"""RF-04: management of the circuit's ordered stops."""

from app.models.rota import RotaPonto
from tests.factories.geo_factory import PontoFactory


def _ordens(client, rota_id):
    r = client.get(f"/v1/rotas/{rota_id}/pontos")
    assert r.status_code == 200, r.get_data(as_text=True)
    return [p["ordem"] for p in r.get_json()["items"]]


def test_gestor_define_sequencia_gap_free(gestor, circuito, pontos_circuito):
    """The order sent is only a preference: what persists is 1..n with no gaps."""
    payload = {
        "pontos": [
            {"ponto_id": str(pontos_circuito[2].id), "ordem": 50},
            {"ponto_id": str(pontos_circuito[0].id), "ordem": 10},
            {"ponto_id": str(pontos_circuito[1].id), "ordem": 30},
        ]
    }
    r = gestor.client.post(f"/v1/rotas/{circuito.id}/pontos", json=payload)
    assert r.status_code == 200, r.get_data(as_text=True)

    itens = gestor.client.get(f"/v1/rotas/{circuito.id}/pontos").get_json()["items"]
    assert [p["ordem"] for p in itens] == [1, 2, 3]
    assert [p["id"] for p in itens] == [
        str(pontos_circuito[0].id),
        str(pontos_circuito[1].id),
        str(pontos_circuito[2].id),
    ]


def test_remover_ponto_renumera_a_sequencia(gestor, _db, circuito, pontos_circuito):
    alvo = pontos_circuito[1]

    r = gestor.client.delete(f"/v1/rotas/{circuito.id}/pontos/{alvo.id}")
    assert r.status_code == 200, r.get_data(as_text=True)

    assert _ordens(gestor.client, circuito.id) == [1, 2, 3]
    assert _db.session.get(RotaPonto, (circuito.id, alvo.id)) is None


def test_remover_ponto_inexistente_na_rota_da_404(gestor, circuito, ponto):
    r = gestor.client.delete(f"/v1/rotas/{circuito.id}/pontos/{ponto.id}")
    assert r.status_code == 404


def test_gestor_de_outra_organizacao_nao_remove_ponto(other_gestor, circuito, pontos_circuito):
    r = other_gestor.client.delete(f"/v1/rotas/{circuito.id}/pontos/{pontos_circuito[0].id}")
    assert r.status_code == 403


def test_viagem_ativa_bloqueia_remocao_do_ponto(
    gestor, circuito, pontos_circuito, viagem_buffer_aberto
):
    """Secondary flow 1: the change waits for the trip in progress to end."""
    r = gestor.client.delete(f"/v1/rotas/{circuito.id}/pontos/{pontos_circuito[0].id}")
    assert r.status_code == 409

    assert _ordens(gestor.client, circuito.id) == [1, 2, 3, 4]


def test_viagem_ativa_bloqueia_resequenciar_o_circuito(
    gestor, circuito, pontos_circuito, viagem_buffer_aberto
):
    payload = {"pontos": [{"ponto_id": str(pontos_circuito[0].id), "ordem": 1}]}
    r = gestor.client.post(f"/v1/rotas/{circuito.id}/pontos", json=payload)
    assert r.status_code == 409

    assert _ordens(gestor.client, circuito.id) == [1, 2, 3, 4]


def test_viagem_ativa_bloqueia_edicao_do_ponto(gestor, pontos_circuito, viagem_buffer_aberto):
    r = gestor.client.put(f"/v1/pontos/{pontos_circuito[0].id}", json={"apelido": "Novo apelido"})
    assert r.status_code == 409


def test_viagem_ativa_bloqueia_exclusao_do_ponto(gestor, pontos_circuito, viagem_buffer_aberto):
    r = gestor.client.delete(f"/v1/pontos/{pontos_circuito[0].id}")
    assert r.status_code == 409


def test_ponto_fora_de_viagem_ativa_pode_ser_editado(gestor, ponto):
    r = gestor.client.put(f"/v1/pontos/{ponto.id}", json={"apelido": "Portaria"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["apelido"] == "Portaria"


def _pontos_da_rota(_db, rota_id):
    ids = []
    for rp in _db.session.query(RotaPonto).filter_by(rota_id=rota_id).all():
        ids.append(rp.ponto_id)
    return ids


def test_criar_rota_ignora_ponto_de_outra_organizacao(gestor, _db, ponto, other_organizacao):
    """Same as POST /rotas/<id>/pontos: a foreign stop is skipped, never linked."""
    ponto_alheio = PontoFactory(organizacao_id=other_organizacao.id)
    _db.session.add(ponto_alheio)
    _db.session.commit()

    payload = {
        "nome": "Rota com ponto alheio",
        "pontos": [
            {"ponto_id": str(ponto_alheio.id), "ordem": 1},
            {"ponto_id": str(ponto.id), "ordem": 2},
        ],
    }
    r = gestor.client.post("/v1/rotas/", json=payload)
    assert r.status_code == 201, r.get_data(as_text=True)

    assert _pontos_da_rota(_db, r.get_json()["id"]) == [ponto.id]
    assert _db.session.query(RotaPonto).filter_by(ponto_id=ponto_alheio.id).count() == 0
    assert _ordens(gestor.client, r.get_json()["id"]) == [1]


def test_criar_rota_com_pontos_da_organizacao(gestor, _db, pontos_circuito):
    payload = {"nome": "Rota própria", "pontos": []}
    for ordem, p in enumerate(pontos_circuito, start=1):
        payload["pontos"].append({"ponto_id": str(p.id), "ordem": ordem})

    r = gestor.client.post("/v1/rotas/", json=payload)
    assert r.status_code == 201, r.get_data(as_text=True)

    esperado = []
    for p in pontos_circuito:
        esperado.append(p.id)
    assert sorted(_pontos_da_rota(_db, r.get_json()["id"])) == sorted(esperado)
