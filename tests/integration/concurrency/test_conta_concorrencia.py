"""Sign-up and account under concurrency: invite, PIN, deletion, photo and password change."""

import io
import os
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.convite import PENDENTE, Convite
from app.models.enum import TipoInstituicao
from app.models.geo import Instituicao
from app.models.password_reset import PasswordResetToken
from app.models.retencao_legal import RetencaoLegal
from app.models.user import Aluno, User
from app.services import convite_service
from tests.factories.user_factory import SENHA_PADRAO
from tests.helpers import imagens
from tests.integration.concurrency.conftest import ao_mesmo_tempo, status_de

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]

CPF = "52998224725"
SENHA = "StrongPass123!"


@pytest.fixture()
def convite(_db, organizacao, gestor):
    instituicao = Instituicao(
        fonte="MANUAL",
        codigo_externo="UNIV-1",
        nome="Universidade Exemplo",
        sigla="UNIV",
        tipo=TipoInstituicao.UNIVERSIDADE_PUBLICA,
        uf="PB",
        organizacao_id=organizacao.id,
    )
    _db.session.add(instituicao)
    _db.session.flush()
    c = Convite(
        email="corrida@exemplo.test",
        estado=PENDENTE,
        organizacao_id=organizacao.id,
        criado_por_id=gestor.user.id,
        nome="Ana Corrida",
        cpf=CPF,
        instituicao_id=instituicao.id,
        token="token-da-corrida",
        expira_em=datetime.now(UTC) + timedelta(days=7),
    )
    _db.session.add(c)
    _db.session.commit()
    return c


# ---------- invite ----------


def test_aceite_duplo_do_convite_cria_uma_conta_so(app, _db, convite):
    def aceitar():
        return app.test_client().post(f"/v1/convites/aceite/{convite.token}", json={"senha": SENHA})

    respostas = ao_mesmo_tempo(app, [aceitar, aceitar])

    assert status_de(respostas) == [201, 409]
    _db.session.expire_all()
    assert _db.session.query(Aluno).filter_by(email=convite.email).count() == 1


def _com_pin(_db, convite, pin: str) -> None:
    convite.pin_hash = convite_service._hash_do_pin(convite, pin)
    convite.pin_expira_em = datetime.now(UTC) + timedelta(minutes=10)
    convite.pin_tentativas = 0
    _db.session.commit()


def _validar_pin(app, email, pin):
    return lambda: app.test_client().post(
        "/v1/convites/pin/validar", json={"email": email, "pin": pin}
    )


def test_palpites_de_pin_em_paralelo_nao_furam_o_limite_de_tentativas(app, _db, convite):
    """Ten wrong guesses at once count as ten attempts, and the PIN dies at the fifth."""
    _com_pin(_db, convite, "12345678")

    tarefas = []
    for palpite in range(10):
        tarefas.append(_validar_pin(app, convite.email, f"{palpite:08d}"))
    respostas = ao_mesmo_tempo(app, tarefas)

    assert status_de(respostas) == [400] * 10
    _db.session.expire_all()
    recarregado = _db.session.get(Convite, convite.id)
    assert recarregado.pin_hash is None
    assert recarregado.pin_erros_total == 5
    # And the right PIN no longer works either.
    assert _validar_pin(app, convite.email, "12345678")().status_code == 400


def test_palpites_em_paralelo_contam_cada_um_no_total_do_convite(app, _db, convite, monkeypatch):
    """With 2 errors left before the invite limit, ten guesses together stop exactly at it."""
    monkeypatch.setitem(app.config, "CONVITE_PIN_MAX_ERROS_TOTAL", 20)
    convite.pin_erros_total = 18
    _com_pin(_db, convite, "12345678")

    tarefas = []
    for palpite in range(10):
        tarefas.append(_validar_pin(app, convite.email, f"{palpite:08d}"))
    respostas = ao_mesmo_tempo(app, tarefas)

    assert status_de(respostas) == [400] * 10
    _db.session.expire_all()
    recarregado = _db.session.get(Convite, convite.id)
    assert recarregado.pin_erros_total == 20
    assert recarregado.pin_hash is None
    assert recarregado.pin_bloqueado_ate is not None


def test_pin_certo_enviado_duas_vezes_vale_uma_vez(app, _db, convite):
    _com_pin(_db, convite, "12345678")

    respostas = ao_mesmo_tempo(
        app,
        [
            _validar_pin(app, convite.email, "12345678"),
            _validar_pin(app, convite.email, "12345678"),
        ],
    )

    assert status_de(respostas) == [200, 400]


def test_dois_pedidos_de_pin_juntos_mandam_um_e_mail_com_pin_valido(app, _db, convite, monkeypatch):
    monkeypatch.setitem(app.config, "MAIL_SERVER", "smtp.teste")
    monkeypatch.setitem(app.config, "MAIL_USERNAME", "app@teste")
    monkeypatch.setitem(app.config, "MAIL_PASSWORD", "segredo")
    enviados = []
    monkeypatch.setattr(
        convite_service, "send_email", lambda to, subject, body_plain: enviados.append(body_plain)
    )
    monkeypatch.setattr(
        convite_service, "_envios_de_pin", SimpleNamespace(submit=lambda fn, *args: fn(*args))
    )

    def pedir():
        return app.test_client().post("/v1/convites/pin", json={"email": convite.email})

    respostas = ao_mesmo_tempo(app, [pedir, pedir])

    assert status_de(respostas) == [200, 200]
    assert len(enviados) == 1
    pin = re.search(r"\d{8}", enviados[0]).group()
    assert _validar_pin(app, convite.email, pin)().status_code == 200


# ---------- account deletion (LGPD) ----------


def test_exclusao_dupla_da_conta_anonimiza_uma_vez(app, _db, aluno):
    email = aluno.user.email

    def excluir():
        return app.test_client().delete(
            "/v1/users/me", json={"email": email, "senha": SENHA_PADRAO}, headers=aluno.headers
        )

    respostas = ao_mesmo_tempo(app, [excluir, excluir])

    codigos = status_de(respostas)
    assert codigos[0] == 200
    # The second sees the account deleted (404), or its token is already refused (401).
    assert codigos[1] in (401, 404)
    _db.session.expire_all()
    retencao = _db.session.get(RetencaoLegal, aluno.user.id)
    assert retencao.email == email


# ---------- photo ----------


def test_envios_simultaneos_de_foto_deixam_um_arquivo_so(app, _db, aluno, tmp_path, monkeypatch):
    """PNG and JPEG at the same time: without a lock, each upload deleted the other's file."""
    monkeypatch.setitem(app.config, "FOTOS_ALUNO_DIR", str(tmp_path))

    def enviar(conteudo, nome):
        return lambda: app.test_client().put(
            "/v1/alunos/me/foto",
            data={"foto": (io.BytesIO(conteudo), nome)},
            content_type="multipart/form-data",
            headers=aluno.headers,
        )

    # Several rounds: the window between saving and deleting the other extension is short.
    for _ in range(10):
        respostas = ao_mesmo_tempo(
            app, [enviar(imagens.png(), "foto.png"), enviar(imagens.jpeg(), "foto.jpg")]
        )
        assert status_de(respostas) == [200, 200]
        arquivos = os.listdir(tmp_path)
        assert len(arquivos) == 1, arquivos


# ---------- password change via link ----------


def test_link_de_troca_de_senha_usado_duas_vezes_ao_mesmo_tempo(app, _db, aluno):
    registro = PasswordResetToken(
        user_id=aluno.user.id,
        token_hash=PasswordResetToken.hash_token("link-da-corrida"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    _db.session.add(registro)
    _db.session.commit()

    def trocar(senha):
        return lambda: app.test_client().post(
            "/v1/auth/reset-password",
            json={"token": "link-da-corrida", "new_password": senha, "confirm_password": senha},
        )

    respostas = ao_mesmo_tempo(app, [trocar("PrimeiraSenha1!"), trocar("SegundaSenha2!")])

    assert status_de(respostas) == [200, 400]
    _db.session.expire_all()
    assert _db.session.query(PasswordResetToken).count() == 0
    assert _db.session.get(User, aluno.user.id) is not None
