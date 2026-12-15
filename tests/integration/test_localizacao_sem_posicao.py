"""RF-07: with ?sem_erro=1, a trip not in progress answers 200 with a null position."""

import pytest

from app.models.viagem import AlunosConfirmados


@pytest.mark.integration
def test_viagem_agendada_com_sem_erro_responde_posicao_nula(
    _db, viagem_futura_agendada_com_motorista, aluno, other_gestor
):
    viagem = viagem_futura_agendada_com_motorista
    _db.session.add(
        AlunosConfirmados(viagem_id=viagem.id, aluno_id=aluno.user.id, confirmacao=True)
    )
    _db.session.commit()
    url = f"/v1/viagens/{viagem.id}/localizacao"

    r = aluno.client.get(f"{url}?sem_erro=1")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json() == {"latitude": None, "longitude": None, "atualizado_em": None}

    # Without the opt-in old apps keep getting the 400.
    assert aluno.client.get(url).status_code == 400
    # The access check still runs first.
    assert other_gestor.client.get(f"{url}?sem_erro=1").status_code == 404
