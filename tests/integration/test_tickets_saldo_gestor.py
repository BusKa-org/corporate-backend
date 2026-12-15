from app.models.enum import TipoPoliticaTicket
from app.models.ticket import PoliticaTicket


def _politica_com_concessao(_db, gestor, aluno, organizacao):
    politica = PoliticaTicket(
        organizacao_id=organizacao.id, nome="Padrão", tipo=TipoPoliticaTicket.RECARGA, teto=2
    )
    _db.session.add(politica)
    _db.session.commit()
    gestor.client.post(
        "/v1/tickets/concessoes",
        json={"politica_id": str(politica.id), "usuario_id": str(aluno.user.id), "quantidade": 3},
    )


def test_gestor_ve_o_saldo_do_passageiro(_db, gestor, aluno, organizacao):
    _politica_com_concessao(_db, gestor, aluno, organizacao)

    r = gestor.client.get(f"/v1/alunos/{aluno.user.id}/tickets")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json() == aluno.client.get("/v1/alunos/me/tickets").get_json()
    item = r.get_json()["items"][0]
    assert (item["nome"], item["quantidade"], item["bonus"]) == ("Padrão", 2, 3)


def test_gestor_ve_o_historico_do_passageiro(_db, gestor, aluno, organizacao):
    _politica_com_concessao(_db, gestor, aluno, organizacao)

    r = gestor.client.get(f"/v1/alunos/{aluno.user.id}/tickets/movimentos")

    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["total"] == 1
    assert r.get_json()["items"][0]["tipo"] == "CONCESSAO"


def test_so_gestor_da_organizacao_ve_os_tickets(gestor, other_gestor, aluno, other_aluno):
    for sufixo in ("tickets", "tickets/movimentos"):
        passageiro = aluno.client.get(f"/v1/alunos/{other_aluno.user.id}/{sufixo}")
        de_outra_organizacao = other_gestor.client.get(f"/v1/alunos/{aluno.user.id}/{sufixo}")
        inexistente = gestor.client.get(f"/v1/alunos/00000000-0000-0000-0000-000000000001/{sufixo}")

        assert passageiro.status_code == 403
        assert de_outra_organizacao.status_code == 404
        assert inexistente.status_code == 404
