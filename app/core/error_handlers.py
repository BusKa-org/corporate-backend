from typing import Any

from buska_core import error_handlers as core
from flask import g
from flask_jwt_extended import JWTManager
from flask_limiter.errors import RateLimitExceeded
from flask_restx import Api

from app.core.exceptions import RateLimitError
from app.models.base import db
from app.models.enum import UserStatus
from app.models.user import User

# Same statuses the login rejects: a token cannot do what a fresh login would not.
STATUS_SEM_ACESSO = (UserStatus.DELETED, UserStatus.DISABLED, UserStatus.PENDING_APPROVAL)


def _handle_rate_limited(err: RateLimitExceeded) -> tuple[dict[str, Any], int]:
    # Flask-Limiter adds Retry-After later, in after_request.
    payload = {
        "error": {
            "code": "RATE_LIMITED",
            "message": "Muitas requisições. Tente novamente em instantes.",
            "request_id": getattr(g, "request_id", None),
            "details": {"limit": err.description},
        }
    }
    # flask-restx uses err.data as the body when present and puts a "message" at the
    # top of the returned dict; the copy keeps err.data intact and the 429 in one shape.
    err.data = payload  # type: ignore[attr-defined, unused-ignore]
    return dict(payload), 429


def register_api_error_handlers(api: Api) -> None:
    """flask_restx answers HTTPExceptions raised inside Resources itself, so the
    per-route 429 must be registered on it too.
    """
    api.errorhandler(RateLimitExceeded)(_handle_rate_limited)


def _um_codigo_para_429(payload: dict[str, Any], err: Exception, status: int) -> dict[str, Any]:
    # Core's RateLimitError (password-change lock) answers with the same code as Flask-Limiter.
    if isinstance(err, RateLimitError):
        payload["error"]["code"] = "RATE_LIMITED"
    return payload


def register_error_handlers(app) -> None:
    core.register_error_handlers(app, payload_hook=_um_codigo_para_429)
    app.errorhandler(RateLimitExceeded)(_handle_rate_limited)


def _senha_alterada_em(user_id: str):
    # _token_revogado already loaded the user: this hits the identity map, not the DB.
    user = db.session.get(User, user_id)
    return user.senha_alterada_em if user else None


_emitido_antes_da_troca = core.issued_before_password_change(_senha_alterada_em)


def _token_revogado(jwt_header: dict[str, Any], jwt_payload: dict[str, Any]) -> bool:
    # One primary-key lookup per authenticated request.
    user = db.session.get(User, jwt_payload["sub"])
    if user is None or user.status in STATUS_SEM_ACESSO:
        return True
    return bool(_emitido_antes_da_troca(jwt_header, jwt_payload))


def register_jwt_handlers(jwt: JWTManager) -> None:
    core.register_jwt_handlers(jwt, is_revoked=_token_revogado)
