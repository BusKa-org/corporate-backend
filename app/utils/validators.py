"""Input validation utilities for enhanced security."""

import re
from typing import Any

from buska_core.validation import (  # noqa: F401 - re-exported for the services
    validate_cpf,
    validate_email,
    validate_password,
    validate_uuid,
)

from app.core.exceptions import ValidationError


def validate_phone(phone: str) -> str:
    """Validate a Brazilian phone number and return it as digits only."""
    raw_phone = re.sub(r"[^\d]", "", phone)

    if len(raw_phone) not in [10, 11]:
        raise ValidationError("Telefone deve conter 10 ou 11 dígitos (com DDD)")

    area_code = int(raw_phone[:2])
    if area_code < 11 or area_code > 99:
        raise ValidationError("DDD inválido (deve estar entre 11 e 99)")

    return raw_phone


def validate_cnh(cnh: str) -> str:
    """Validate a Brazilian CNH (driver's license) and return it as digits only."""
    raw_cnh = re.sub(r"[^\d]", "", cnh)

    if len(raw_cnh) != 11:
        raise ValidationError("CNH deve conter 11 dígitos")

    if raw_cnh == raw_cnh[0] * 11:
        raise ValidationError("CNH inválida")

    return raw_cnh


def validate_pagination(page: Any, per_page: Any, max_per_page: int = 100) -> tuple[int, int]:
    """Validate pagination parameters and return (page, per_page) as integers."""
    try:
        page_int = int(page) if page else 1
        per_page_int = int(per_page) if per_page else 20
    except (ValueError, TypeError):
        raise ValidationError("Parâmetros de paginação devem ser números inteiros")

    if page_int < 1:
        raise ValidationError("Número da página deve ser maior ou igual a 1")

    if per_page_int < 1:
        raise ValidationError("Items por página deve ser maior ou igual a 1")

    if per_page_int > max_per_page:
        raise ValidationError(f"Items por página não pode exceder {max_per_page}")

    return page_int, per_page_int


def sanitize_string(value: str, max_length: int | None = None) -> str:
    """Remove control characters from a string and enforce max_length."""
    if not isinstance(value, str):
        raise ValidationError("Valor deve ser uma string")

    sanitized = value.strip()

    sanitized = re.sub(r"[\x00-\x1f\x7f]", "", sanitized)

    if max_length and len(sanitized) > max_length:
        raise ValidationError(f"Texto não pode exceder {max_length} caracteres")

    return sanitized
