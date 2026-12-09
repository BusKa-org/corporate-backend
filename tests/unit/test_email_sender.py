import logging
from unittest.mock import patch

from buska_core.notifications import send_email
from flask import Flask


def test_senha_e_destinatario_nao_vao_para_o_log(caplog):
    app = Flask(__name__)
    app.config.update(
        MAIL_SERVER="smtp.exemplo.test",
        MAIL_PORT=587,
        MAIL_USERNAME="envio@exemplo.test",
        MAIL_PASSWORD="senha-secreta-do-smtp",
        MAIL_USE_TLS=True,
    )

    with app.app_context(), patch("buska_core.notifications.smtplib.SMTP") as smtp:
        with caplog.at_level(logging.DEBUG):
            send_email(to="aluno@exemplo.test", subject="Teste", body_plain="Oi")

    # Ensures the send went through login, and did not exit earlier on "e-mail not configured".
    smtp.return_value.__enter__.return_value.login.assert_called_once()
    assert "senha-secreta-do-smtp" not in caplog.text
    assert "aluno@exemplo.test" not in caplog.text
