"""Repo-specific settings on top of buska_core.config.Settings.

Construct via Settings.load(), which validates once every field is set.
"""

import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from buska_core.config import ConfigurationError, Settings as CoreSettings
from limits import parse_many

__all__ = ["ConfigurationError", "Settings"]

# Allowed ranges of the on-demand operation parameters (env defaults and the gestor's PUT).
OPERACAO_MINIMO_ALUNOS_MIN = 1
OPERACAO_MINIMO_ALUNOS_MAX = 1000
OPERACAO_MINUTOS_MAX = 1440


class Settings(CoreSettings):
    def __init__(self) -> None:
        super().__init__()

        # Frontend URL (used for links in invitation and password reset e-mails).
        # Required in production: an empty value would build relative, broken links.
        self.FRONTEND_URL = self._get_required("FRONTEND_URL", default="http://localhost:8081")

        # App download link, included in the invite e-mail (optional)
        self.APP_DOWNLOAD_URL = os.getenv("APP_DOWNLOAD_URL", "")

        # Organization time zone: local time of the availability windows (RF-05) and of
        # the driver's working hours.
        self.TIMEZONE = os.getenv("TIMEZONE", "America/Sao_Paulo")
        try:
            ZoneInfo(self.TIMEZONE)
        except (ZoneInfoNotFoundError, ValueError):
            self._errors.append(f"TIMEZONE is not a valid IANA timezone: '{self.TIMEZONE}'")
            self.TIMEZONE = "UTC"

        # Intervals of the on-demand trip jobs: close expired buffers and alert the
        # manager when the driver misses the start deadline (RF-11)
        self.JOB_BUFFER_INTERVALO_SEGUNDOS = self._get_int(
            "JOB_BUFFER_INTERVALO_SEGUNDOS", default=30, min_val=5, max_val=3600
        )
        self.JOB_PRAZO_INICIO_INTERVALO_SEGUNDOS = self._get_int(
            "JOB_PRAZO_INICIO_INTERVALO_SEGUNDOS", default=60, min_val=5, max_val=3600
        )

        # On-demand routes (RF-11): buffer length and driver start deadline, in minutes.
        # The default applies when the manager creates the route without a value.
        self.ROTA_BUFFER_MINUTOS_MAX = self._get_int(
            "ROTA_BUFFER_MINUTOS_MAX", default=30, min_val=1, max_val=1440
        )
        self.ROTA_BUFFER_MINUTOS_PADRAO = self._get_int(
            "ROTA_BUFFER_MINUTOS_PADRAO", default=5, min_val=1, max_val=self.ROTA_BUFFER_MINUTOS_MAX
        )
        self.ROTA_PRAZO_INICIO_MINUTOS_MAX = self._get_int(
            "ROTA_PRAZO_INICIO_MINUTOS_MAX", default=120, min_val=1, max_val=1440
        )
        self.ROTA_PRAZO_INICIO_MINUTOS_PADRAO = self._get_int(
            "ROTA_PRAZO_INICIO_MINUTOS_PADRAO",
            default=10,
            min_val=1,
            max_val=self.ROTA_PRAZO_INICIO_MINUTOS_MAX,
        )

        # On-demand operation parameters, per organization: used until the manager saves them.
        self.OPERACAO_MINIMO_ALUNOS_PADRAO = self._get_int(
            "OPERACAO_MINIMO_ALUNOS_PADRAO",
            default=1,
            min_val=OPERACAO_MINIMO_ALUNOS_MIN,
            max_val=OPERACAO_MINIMO_ALUNOS_MAX,
        )
        self.OPERACAO_PAUSA_ENTRE_VIAGENS_MINUTOS_PADRAO = self._get_int(
            "OPERACAO_PAUSA_ENTRE_VIAGENS_MINUTOS_PADRAO",
            default=0,
            min_val=0,
            max_val=OPERACAO_MINUTOS_MAX,
        )
        self.OPERACAO_ANTECEDENCIA_MOTORISTA_MINUTOS_PADRAO = self._get_int(
            "OPERACAO_ANTECEDENCIA_MOTORISTA_MINUTOS_PADRAO",
            default=0,
            min_val=0,
            max_val=OPERACAO_MINUTOS_MAX,
        )

        # Driver working hours. CTB (Law 9.503/97) art. 67-C §1-A, added by Law
        # 13.103/2015: in passenger transport, 30 min rest every 4 h of driving (may be split).
        self.MOTORISTA_HORAS_MAX_DIRECAO = self._get_int(
            "MOTORISTA_HORAS_MAX_DIRECAO", default=4, min_val=1, max_val=24
        )
        self.MOTORISTA_DESCANSO_MINUTOS = self._get_int(
            "MOTORISTA_DESCANSO_MINUTOS", default=30, min_val=1, max_val=1440
        )
        # Student photos (RF-15/RF-17). Empty = <instance_path>/fotos_aluno.
        self.FOTOS_ALUNO_DIR = os.getenv("FOTOS_ALUNO_DIR", "")
        self.FOTO_ALUNO_MAX_BYTES = self._get_int(
            "FOTO_ALUNO_MAX_BYTES", default=5 * 1024 * 1024, min_val=1024
        )
        # Width x height. 25 MP covers phone photos and blocks images small in bytes
        # that take gigabytes of memory once opened (decompression bomb).
        self.FOTO_ALUNO_MAX_PIXELS = self._get_int(
            "FOTO_ALUNO_MAX_PIXELS", default=25_000_000, min_val=1
        )

        # Dynamic boarding QR (RF-15): TOTP code (RFC 6238) that changes every step.
        # The window accepts up to N steps before or after the server clock.
        self.QR_PASSO_SEGUNDOS = self._get_int(
            "QR_PASSO_SEGUNDOS", default=30, min_val=5, max_val=300
        )
        self.QR_DIGITOS = self._get_int("QR_DIGITOS", default=6, min_val=6, max_val=8)
        self.QR_JANELA_PASSOS = self._get_int("QR_JANELA_PASSOS", default=1, min_val=0, max_val=10)
        # Offline queue (RF-18): how far ahead the driver app's clock may be.
        self.SYNC_TOLERANCIA_SEGUNDOS = self._get_int(
            "SYNC_TOLERANCIA_SEGUNDOS", default=120, min_val=0, max_val=3600
        )

        # Manager's reply to an incident (ocorrencia).
        self.OCORRENCIA_RESPOSTA_MAX_CARACTERES = self._get_int(
            "OCORRENCIA_RESPOSTA_MAX_CARACTERES", default=2000, min_val=1, max_val=100_000
        )

        # Invite PIN: errors summed across all PINs before the PIN is locked.
        self.CONVITE_PIN_MAX_ERROS_TOTAL = self._get_int(
            "CONVITE_PIN_MAX_ERROS_TOTAL", default=20, min_val=5, max_val=1000
        )
        # Minutes the PIN stays locked after that limit; errors reset when it ends.
        self.CONVITE_PIN_BLOQUEIO_MINUTOS = self._get_int(
            "CONVITE_PIN_BLOQUEIO_MINUTOS", default=60, min_val=1, max_val=1440
        )

        # Rate limit (Flask-Limiter). Limit format: "10 per minute", "2000 per hour".
        self.RATELIMIT_ENABLED = os.getenv("RATELIMIT_ENABLED", "true").lower() == "true"
        # memory:// counts separately in each gunicorn worker; production uses Redis.
        self.RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
        self.RATELIMIT_DEFAULT = self._get_rate_limit("RATELIMIT_DEFAULT", "2000 per hour")
        self.RATELIMIT_AUTH = self._get_rate_limit("RATELIMIT_AUTH", "10 per minute")
        self.RATELIMIT_SENSITIVE = self._get_rate_limit("RATELIMIT_SENSITIVE", "5 per minute")
        # GPS, telemetry and boarding send many requests in a row from the same user.
        self.RATELIMIT_REALTIME = self._get_rate_limit("RATELIMIT_REALTIME", "120 per minute")
        if (
            not self.DEBUG
            and self.RATELIMIT_ENABLED
            and self.RATELIMIT_STORAGE_URI.startswith("memory://")
        ):
            self._errors.append(
                "RATELIMIT_STORAGE_URI cannot be memory:// in production "
                "(each gunicorn worker would count separately); use redis://"
            )

    # Overrides of the core helpers; super().__init__() already uses these versions.
    def _get_required(self, key: str, default: str | None = None) -> str:
        """Get a required string value.

        Outside production, an unset or empty value falls back to the default.
        """
        value = os.getenv(key, "")
        if value:
            return value
        if self.DEBUG and default:
            return default
        self._errors.append(f"{key} is required")
        return ""

    def _get_int(
        self, key: str, default: int, min_val: int | None = None, max_val: int | None = None
    ) -> int:
        """Get an integer value with optional range validation."""
        # The fallback stays in range: max_val can come from another setting
        # (e.g. ROTA_BUFFER_MINUTOS_MAX=3 with the default PADRAO of 5).
        fallback = default
        if max_val is not None and fallback > max_val:
            fallback = max_val
        if min_val is not None and fallback < min_val:
            fallback = min_val

        raw = os.getenv(key, str(default))
        try:
            value = int(raw)
        except ValueError:
            self._errors.append(f"{key} must be an integer, got '{raw}'")
            return fallback

        if min_val is not None and value < min_val:
            self._errors.append(f"{key} must be >= {min_val}, got {value}")
            return fallback
        if max_val is not None and value > max_val:
            self._errors.append(f"{key} must be <= {max_val}, got {value}")
            return fallback

        return value

    def _get_rate_limit(self, key: str, default: str) -> str:
        """Get a rate limit string such as "10 per minute"."""
        value = os.getenv(key, default)
        try:
            parse_many(value)
        except ValueError:
            self._errors.append(f"{key} is not a valid rate limit, got '{value}'")
            return default
        return value
