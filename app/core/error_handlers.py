"""Repo-specific additions on top of buska_core.error_handlers: the JSON 429,
masking of AppError 500s, and the token check against the account status.
"""

import logging
from typing import Any

from buska_core.error_handlers import (
    _error_payload,
    register_error_handlers as register_core_error_handlers,
    register_jwt_handlers as register_core_jwt_handlers,
)
from buska_core.exceptions import AppError
from flask import jsonify
from flask_jwt_extended import JWTManager
from flask_limiter.errors import RateLimitExceeded
from flask_restx import Api

from app.models.base import db
from app.models.enum import UserStatus
from app.models.user import User

logger = logging.getLogger(__name__)

# Same statuses the login rejects: a token cannot do what a fresh login would not.
STATUS_SEM_ACESSO = (UserStatus.DELETED, UserStatus.DISABLED, UserStatus.PENDING_APPROVAL)


def _handle_rate_limited(err: RateLimitExceeded) -> tuple[dict[str, Any], int]:
    # Flask-Limiter adds Retry-After later, in after_request.
    payload = _error_payload(
        code="RATE_LIMITED",
        message="Muitas requisições. Tente novamente em instantes.",
        details={"limit": err.description},
    )
    # flask-restx uses err.data as the body when present and puts a "message" at the
    # top of the returned dict; the copy keeps err.data intact and the 429 in one shape.
    err.data = payload  # type: ignore[attr-defined, unused-ignore]
    return dict(payload), 429


def register_api_error_handlers(api: Api) -> None:
    """flask_restx answers HTTPExceptions raised inside Resources itself, so the
    per-route 429 must be registered on it too.
    """
    api.errorhandler(RateLimitExceeded)(_handle_rate_limited)


def register_error_handlers(app) -> None:
    register_core_error_handlers(app)
    handle_core_app_error = app.error_handler_spec[None][None][AppError]

    # Replaces the core AppError handler: many services build a 500 from str(e),
    # which may hold SQL or other internals.
    @app.errorhandler(AppError)
    def handle_app_error(err: AppError):
        if err.status_code == 500:
            logger.exception("Internal application error: %s", err.message)
            return (
                jsonify(_error_payload(code=err.code, message="Erro interno do servidor")),
                500,
            )
        return handle_core_app_error(err)

    app.errorhandler(RateLimitExceeded)(_handle_rate_limited)


def register_jwt_handlers(jwt: JWTManager) -> None:
    register_core_jwt_handlers(jwt)

    @jwt.token_in_blocklist_loader
    def conta_sem_acesso(jwt_header, jwt_payload) -> bool:
        # One primary-key lookup per authenticated request.
        user = db.session.get(User, jwt_payload["sub"])
        if user is None:
            return True
        return user.status in STATUS_SEM_ACESSO
