"""Gestor edits and removes a passenger: PUT and DELETE /v1/alunos/<id>."""

import pytest

from app.models.enum import UserStatus
from app.models.retencao_legal import RetencaoLegal
from app.models.user import Aluno
from app.services import conta_service


@pytest.mark.integration
def test_gestor_edita_passageiro(gestor, aluno, _db):
    nome_antes = aluno.user.nome

    r = gestor.client.put(f"/v1/alunos/{aluno.user.id}", json={"telefone": "83999999999"})

    assert r.status_code == 200, r.get_data(as_text=True)
    _db.session.refresh(aluno.user)
    assert aluno.user.telefone == "83999999999"
    assert aluno.user.nome == nome_antes


@pytest.mark.integration
def test_gestor_remove_passageiro_como_na_autoexclusao(gestor, aluno, _db, monkeypatch):
    emails_enviados = []
    monkeypatch.setattr(
        conta_service, "send_email", lambda to, subject, body_plain: emails_enviados.append(to)
    )
    aluno_id = aluno.user.id
    email_original = aluno.user.email

    r = gestor.client.delete(f"/v1/alunos/{aluno_id}")

    assert r.status_code == 200, r.get_data(as_text=True)
    _db.session.expire_all()
    removido = _db.session.get(Aluno, aluno_id)
    assert removido.status == UserStatus.DELETED
    assert removido.email != email_original
    assert _db.session.get(RetencaoLegal, aluno_id).email == email_original
    assert emails_enviados == [email_original]
    assert gestor.client.delete(f"/v1/alunos/{aluno_id}").status_code == 404


@pytest.mark.integration
def test_somente_gestor_edita_ou_remove_passageiro(motorista, aluno, other_gestor, _db):
    url = f"/v1/alunos/{aluno.user.id}"
    assert motorista.client.put(url, json={"telefone": "83999999999"}).status_code == 403
    assert motorista.client.delete(url).status_code == 403
    assert other_gestor.client.delete(url).status_code == 403

    _db.session.refresh(aluno.user)
    assert aluno.user.status == UserStatus.ACTIVE
