from datetime import UTC, date, datetime, timedelta

import pytest

from app.models.enum import UserStatus
from tests.factories.user_factory import SENHA_PADRAO, AlunoFactory


@pytest.mark.integration
def test_login_missing_fields_returns_400(client):
    r = client.post("/v1/auth/login", json={})
    assert r.status_code == 400, r.get_data(as_text=True)
    data = r.get_json() or {}
    assert "error" in data


@pytest.mark.integration
def test_login_invalid_credentials_returns_401(client):
    r = client.post("/v1/auth/login", json={"email": "nope@buska.test", "password": "wrong"})
    assert r.status_code == 401, r.get_data(as_text=True)


@pytest.mark.integration
def test_login_success_returns_token(client, gestor):
    r = client.post(
        "/v1/auth/login", json={"email": gestor.user.email, "password": "StrongPass123!"}
    )
    assert r.status_code == 200, r.get_data(as_text=True)
    data = r.get_json() or {}
    assert data.get("token"), f"Token not found in response: {data}"
    assert data.get("user"), f"User not found in response: {data}"
    assert data.get("user").get("id") == str(
        gestor.user.id
    ), f"User ID mismatch: {data.get('user')}"
    assert (
        data.get("user").get("email") == gestor.user.email
    ), f"User email mismatch: {data.get('user')}"
    assert (
        data.get("user").get("nome") == gestor.user.nome
    ), f"User name mismatch: {data.get('user')}"
    assert data["user"]["role"] == gestor.user.role.value, f"User role mismatch: {data.get('user')}"


@pytest.mark.integration
def test_login_minor_pending_signup_is_not_blocked(client, _db, organizacao):
    # Before, a minor in PENDING_SIGNUP with a guardian e-mail and no consent was
    # stuck at login forever: no flow records that consent anymore. The columns
    # were dropped (migration e4f5a6b7c8d9); this is the same scenario without them.
    aluno = AlunoFactory(
        organizacao_id=organizacao.id,
        status=UserStatus.PENDING_SIGNUP,
        data_nascimento=date(date.today().year - 15, 1, 1),
    )
    _db.session.add(aluno)
    _db.session.commit()

    r = client.post("/v1/auth/login", json={"email": aluno.email, "password": SENHA_PADRAO})
    assert r.status_code == 200, r.get_data(as_text=True)


@pytest.mark.integration
def test_troca_de_senha_devolve_token_novo_e_revoga_os_antigos(client, gestor, _db):
    r = gestor.client.post(
        "/v1/users/change-password",
        json={"current_password": SENHA_PADRAO, "new_password": "OutraSenha456!"},
    )
    assert r.status_code == 200, r.get_data(as_text=True)
    novo = {"Authorization": f"Bearer {r.get_json()['token']}"}
    assert client.get("/v1/users/me", headers=novo).status_code == 200

    # A change later than the token's iat: the old token is rejected, as on another device.
    gestor.user.senha_alterada_em = datetime.now(UTC) + timedelta(minutes=1)
    _db.session.commit()
    r = gestor.client.get("/v1/users/me")
    assert r.status_code == 401
    assert r.get_json()["error"]["code"] == "TOKEN_REVOKED"


@pytest.mark.integration
def test_troca_de_senha_bloqueia_apos_erros_seguidos(gestor):
    for _ in range(5):
        r = gestor.client.post(
            "/v1/users/change-password",
            json={"current_password": "errada-123", "new_password": "OutraSenha456!"},
        )
        assert r.status_code == 400

    r = gestor.client.post(
        "/v1/users/change-password",
        json={"current_password": SENHA_PADRAO, "new_password": "OutraSenha456!"},
    )
    assert r.status_code == 429
    assert r.get_json()["error"]["code"] == "RATE_LIMITED"


@pytest.mark.integration
def test_login_aceita_senha_com_espacos_de_antes_do_buska_core(client, gestor):
    # Old hashes came from the stripped password, and the old login stripped it too.
    r = client.post(
        "/v1/auth/login", json={"email": gestor.user.email, "password": f" {SENHA_PADRAO} "}
    )
    assert r.status_code == 200, r.get_data(as_text=True)


@pytest.mark.integration
def test_troca_de_senha_aceita_senha_atual_com_espacos(gestor):
    r = gestor.client.post(
        "/v1/users/change-password",
        json={"current_password": f"{SENHA_PADRAO} ", "new_password": "OutraSenha456!"},
    )
    assert r.status_code == 200, r.get_data(as_text=True)


@pytest.mark.integration
def test_troca_de_senha_com_espacos_nao_repete_a_senha_atual(gestor):
    r = gestor.client.post(
        "/v1/users/change-password",
        json={"current_password": f" {SENHA_PADRAO} ", "new_password": f" {SENHA_PADRAO} "},
    )
    assert r.status_code == 400
