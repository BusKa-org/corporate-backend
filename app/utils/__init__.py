"""Utility modules for the application."""

from buska_core.logging import AuditLogger

from .validators import (
    sanitize_string,
    validate_cnh,
    validate_cpf,
    validate_email,
    validate_pagination,
    validate_password,
    validate_phone,
    validate_uuid,
)

audit_logger = AuditLogger()

__all__ = [
    "audit_logger",
    "validate_uuid",
    "validate_cpf",
    "validate_email",
    "validate_password",
    "validate_phone",
    "validate_cnh",
    "validate_pagination",
    "sanitize_string",
]
