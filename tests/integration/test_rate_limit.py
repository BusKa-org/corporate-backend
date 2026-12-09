import os
import uuid

import pytest
from flask_jwt_extended import create_access_token

from app import create_app
from app.core.config import ConfigurationError, Settings
from app.extensions import limiter
from app.models.enum import UserStatus

PIN_VALIDAR = "/v1/convites/pin/validar"
LOGIN = "/v1/auth/login"


def _app_com_limite(app, **extra):
    """Own app with tiny limits; the suite's app has the limiter off."""
    config = {
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": app.config["SQLALCHEMY_DATABASE_URI"],
        "JWT_SECRET_KEY": app.config["JWT_SECRET_KEY"],
        "RATELIMIT_ENABLED": True,
        "RATELIMIT_STORAGE_URI": "memory://",
        "RATELIMIT_DEFAULT": "3 per minute",
        "RATELIMIT_AUTH": "2 per minute",
        "RATELIMIT_SENSITIVE": "1 per minute",
        "RATELIMIT_REALTIME": "2 per minute",
    }
    config.update(extra)
    novo_app = create_app(config_overrides=config, plugins=[])
    # The Limiter is global: without this, the Redis-down test leaves the next ones in memory.
    # flask-limiter has no public API for this; the assert fails loudly if the name changes.
    assert hasattr(limiter, "_storage_dead")
    limiter._storage_dead = False
    return novo_app


@pytest.fixture()
def limitado(app):
    return _app_com_limite(app).test_client()


def _corpo_do_429(r):
    assert r.status_code == 429
    corpo = r.get_json()
    # One shape only: no "message" at the top (flask-restx adds it if allowed).
    assert set(corpo) == {"error"}
    assert corpo["error"]["code"] == "RATE_LIMITED"
    assert corpo["error"]["details"]["limit"]
    assert int(r.headers["Retry-After"]) > 0


@pytest.mark.integration
def test_limite_estourado_devolve_429_no_formato_padrao(limitado):
    primeira = limitado.post(PIN_VALIDAR, json={})
    assert primeira.status_code == 400

    _corpo_do_429(limitado.post(PIN_VALIDAR, json={}))


@pytest.mark.integration
def test_limite_padrao_devolve_o_mesmo_429(limitado):
    # /v1/users/me has no limit of its own: falls into RATELIMIT_DEFAULT (3 per minute).
    for _ in range(3):
        assert limitado.get("/v1/users/me").status_code == 401

    _corpo_do_429(limitado.get("/v1/users/me"))


@pytest.mark.integration
def test_login_conta_por_email_e_nao_por_ip(limitado):
    for ip in ("10.0.0.1", "10.0.0.2"):
        limitado.post(
            LOGIN, json={"email": "A@x.com", "password": "e"}, environ_base={"REMOTE_ADDR": ip}
        )
    # Same (normalized) e-mail from a third IP: already over the limit.
    bloqueado = limitado.post(
        LOGIN,
        json={"email": " a@X.com ", "password": "e"},
        environ_base={"REMOTE_ADDR": "10.0.0.3"},
    )
    # Another student behind the same IP (campus Wi-Fi) still gets in.
    outro_email = limitado.post(
        LOGIN, json={"email": "b@x.com", "password": "e"}, environ_base={"REMOTE_ADDR": "10.0.0.1"}
    )

    assert bloqueado.status_code == 429
    assert outro_email.status_code != 429


@pytest.mark.integration
def test_aceite_conta_por_token_e_por_metodo(limitado):
    url = f"/v1/convites/aceite/{uuid.uuid4()}"
    limitado.get(url)
    limitado.get(url)
    assert limitado.get(url).status_code == 429

    # POST on the same path has its own counter, and so does another token.
    assert limitado.post(url, json={}).status_code != 429
    assert limitado.get(f"/v1/convites/aceite/{uuid.uuid4()}").status_code != 429


@pytest.mark.integration
def test_rotas_diferentes_nao_dividem_contagem(limitado):
    limitado.post(LOGIN, json={})
    limitado.post(LOGIN, json={})
    assert limitado.post(LOGIN, json={}).status_code == 429

    assert limitado.post("/v1/convites/pin", json={}).status_code == 400


@pytest.mark.integration
def test_preflight_do_cors_nao_conta(limitado):
    preflight = {
        "Origin": "http://front.example",
        "Access-Control-Request-Method": "GET",
    }
    # /v1/users/me falls into the default limit (3 per minute), checked before the view.
    for _ in range(5):
        assert limitado.options("/v1/users/me", headers=preflight).status_code == 200

    assert limitado.get("/v1/users/me").status_code == 401


@pytest.mark.integration
def test_cors_expoe_os_headers_do_limite(limitado):
    r = limitado.post(PIN_VALIDAR, json={}, headers={"Origin": "http://front.example"})

    expostos = r.headers["Access-Control-Expose-Headers"]
    for nome in ("Retry-After", "X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset"):
        assert nome in expostos


@pytest.mark.integration
def test_usuarios_diferentes_nao_dividem_contagem(app, limitado, aluno, other_aluno):
    with app.app_context():
        token_a = create_access_token(identity=str(aluno.user.id))
        token_b = create_access_token(identity=str(other_aluno.user.id))
    url = f"/v1/viagens/{uuid.uuid4()}/localizacao"

    for _ in range(2):
        limitado.get(url, headers={"Authorization": f"Bearer {token_a}"})
    bloqueado = limitado.get(url, headers={"Authorization": f"Bearer {token_a}"})
    outro_usuario = limitado.get(url, headers={"Authorization": f"Bearer {token_b}"})

    assert bloqueado.status_code == 429
    assert outro_usuario.status_code != 429


@pytest.mark.integration
@pytest.mark.parametrize(
    "status", [UserStatus.DELETED, UserStatus.DISABLED, UserStatus.PENDING_APPROVAL]
)
def test_token_revogado_conta_pelo_ip(app, aluno, _db, status):
    aluno.user.status = status
    _db.session.commit()
    with app.test_request_context(
        "/v1/users/me", headers=aluno.headers, environ_base={"REMOTE_ADDR": "10.0.0.9"}
    ):
        assert limiter._key_func().startswith("ip:")


@pytest.mark.integration
def test_token_valido_conta_pelo_usuario(app, aluno, _db):
    with app.test_request_context("/v1/users/me", headers=aluno.headers):
        assert limiter._key_func() == f"user:{aluno.user.id}"


@pytest.mark.integration
def test_health_e_ready_ficam_fora_do_limite(limitado):
    for _ in range(5):
        assert limitado.get("/health").status_code == 200
        assert limitado.get("/ready").status_code != 429


@pytest.mark.integration
def test_limitador_desligado_na_suite(client):
    for _ in range(5):
        assert client.post(PIN_VALIDAR, json={}).status_code == 400


@pytest.mark.integration
def test_storage_fora_do_ar_nao_derruba_a_api(app):
    # Port 1 refuses connections right away: simulates Redis being down.
    cliente = _app_com_limite(app, RATELIMIT_STORAGE_URI="redis://127.0.0.1:1/0").test_client()

    assert cliente.post(PIN_VALIDAR, json={}).status_code == 400
    assert cliente.post(PIN_VALIDAR, json={}).status_code == 429


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="REDIS_URL não definido")
def test_contagem_fica_no_redis(app, _db):
    import redis

    redis_url = os.environ["REDIS_URL"]
    conexao = redis.from_url(redis_url)
    conexao.flushdb()
    cliente = _app_com_limite(app, RATELIMIT_STORAGE_URI=redis_url).test_client()

    cliente.post(PIN_VALIDAR, json={})
    r = cliente.post(PIN_VALIDAR, json={})

    assert r.status_code == 429
    # The Redis key is what makes all gunicorn workers see the same count.
    assert conexao.keys("LIMITS:*")

    token = str(uuid.uuid4())
    cliente.get(f"/v1/convites/aceite/{token}")
    cliente.post(LOGIN, json={"email": "segredo@x.com", "password": "e"})
    # Anonymous route with no limit of its own: counts by IP on the default limit.
    cliente.get("/v1/users/me")
    chaves = conexao.keys("*")
    # Without these keys the loop below would pass without checking anything.
    for prefixo in (b"token:", b"email:", b"ip:"):
        assert any(prefixo in chave for chave in chaves), prefixo
    for chave in chaves:
        assert token.encode() not in chave
        assert b"segredo@x.com" not in chave
        assert b"127.0.0.1" not in chave


@pytest.mark.integration
def test_producao_recusa_storage_em_memoria(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 40)
    monkeypatch.setenv("RATELIMIT_STORAGE_URI", "memory://")

    with pytest.raises(ConfigurationError, match="RATELIMIT_STORAGE_URI"):
        Settings.load()


@pytest.mark.integration
def test_limite_zero_e_recusado(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 40)
    monkeypatch.setenv("RATELIMIT_STORAGE_URI", "redis://localhost:6379/0")
    monkeypatch.setenv("RATELIMIT_AUTH", "0 per minute")

    with pytest.raises(ConfigurationError, match="RATELIMIT_AUTH"):
        Settings.load()


@pytest.mark.integration
@pytest.mark.parametrize("valor", ["1", "yes", "on", "TRUE"])
def test_ratelimit_enabled_aceita_valores_verdadeiros(monkeypatch, valor):
    monkeypatch.setenv("RATELIMIT_ENABLED", valor)

    assert Settings.load().RATELIMIT_ENABLED is True


@pytest.mark.integration
def test_opcoes_do_redis_so_vao_para_o_redis(app, monkeypatch):
    # memcached/mongodb clients reject redis-py kwargs such as socket_timeout.
    for uri, esperado in (("memory://", False), ("redis://127.0.0.1:1/0", True)):
        monkeypatch.setenv("RATELIMIT_STORAGE_URI", uri)
        config = _app_com_limite(app, RATELIMIT_STORAGE_URI=uri).config
        assert ("RATELIMIT_STORAGE_OPTIONS" in config) is esperado
