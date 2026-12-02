"""Unit tests for the notification business rules."""

from unittest.mock import MagicMock, patch

import pytest
from buska_core.exceptions import ForbiddenError, NotFoundError

from app.models.enum import UserRole
from app.services.notificacao_service import NotificacaoService


def test_notificar_por_gestor_sucesso(app):
    """Checks the manager can send bulk notifications."""
    with app.app_context():

        with (
            patch("app.services.notificacao_service.db.session.get") as mock_get,
            patch("app.services.notificacao_service.RotaAluno.query") as mock_rota_query,
            patch("app.services.notificacao_service.db.session.commit") as mock_commit,
            patch("app.services.notificacao_service.audit_logger") as mock_audit,
            patch.object(NotificacaoService, "_criar_notificacao_interna") as mock_criar,
        ):

            mock_gestor = MagicMock()
            mock_gestor.role = UserRole.GESTOR
            mock_get.return_value = mock_gestor

            mock_aluno_1 = MagicMock()
            mock_aluno_1.aluno_id = "aluno-1"
            mock_aluno_2 = MagicMock()
            mock_aluno_2.aluno_id = "aluno-2"
            mock_rota_query.filter_by.return_value.all.return_value = [mock_aluno_1, mock_aluno_2]

            dados = {
                "titulo": "Aviso",
                "mensagem": "Teste de mensagem",
                "rota_id": "1b6f7a3e-2c4d-4e5f-8a9b-0c1d2e3f4a5b",
            }

            resultado = NotificacaoService.notificar_por_gestor("user_gestor_id", dados)

            assert resultado["message"] == "Notificação enviada para 2 usuário(s) com sucesso."
            assert mock_criar.call_count == 2
            mock_commit.assert_called_once()
            mock_audit.log_user_action.assert_called_once()


def test_notificar_por_gestor_falha_nao_eh_gestor(app):
    """Checks the service blocks notifications sent by a non-manager."""
    with app.app_context():

        with patch("app.services.notificacao_service.db.session.get") as mock_get:

            mock_aluno = MagicMock()
            mock_aluno.role = UserRole.ALUNO
            mock_get.return_value = mock_aluno

            dados = {
                "titulo": "Aviso",
                "mensagem": "Teste",
                "rota_id": "1b6f7a3e-2c4d-4e5f-8a9b-0c1d2e3f4a5b",
            }

            with pytest.raises(ForbiddenError) as excinfo:
                NotificacaoService.notificar_por_gestor("user_aluno_id", dados)

            assert "Apenas gestores" in str(excinfo.value)


def test_notificar_por_gestor_falha_sem_alunos(app):
    """Checks the service fails when notifying an empty route/trip."""
    with app.app_context():

        with (
            patch("app.services.notificacao_service.db.session.get") as mock_get,
            patch("app.services.notificacao_service.RotaAluno.query") as mock_rota_query,
        ):

            mock_gestor = MagicMock()
            mock_gestor.role = UserRole.GESTOR
            mock_get.return_value = mock_gestor

            mock_rota_query.filter_by.return_value.all.return_value = []
            dados = {
                "titulo": "Aviso",
                "mensagem": "Teste",
                "rota_id": "1b6f7a3e-2c4d-4e5f-8a9b-0c1d2e3f4a5b",
            }

            with pytest.raises(NotFoundError) as excinfo:
                NotificacaoService.notificar_por_gestor("user_gestor_id", dados)

            assert "Nenhum usuário encontrado" in str(excinfo.value)
