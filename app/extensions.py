"""Flask extensions module to prevent circular imports."""

from buska_core.ratelimit import (
    RateLimiter,
    config_limit,
    email_key,
    email_or_token_key,
    token_key,
)
from flask_apscheduler import APScheduler

from app.core.error_handlers import token_revogado

scheduler = APScheduler()

# A revoked token keys by IP, so a leaked one cannot drain its real user's bucket.
limiter = RateLimiter(is_revoked=token_revogado)

limite_auth_por_email = limiter.limit(
    config_limit("RATELIMIT_AUTH"), key_func=email_key, per_method=True
)
limite_auth_por_token = limiter.limit(
    config_limit("RATELIMIT_AUTH"), key_func=token_key, per_method=True
)
limite_sensivel_por_email = limiter.limit(
    config_limit("RATELIMIT_SENSITIVE"), key_func=email_key, per_method=True
)
limite_sensivel_por_email_ou_token = limiter.limit(
    config_limit("RATELIMIT_SENSITIVE"), key_func=email_or_token_key, per_method=True
)
# Authenticated routes: count by JWT identity.
limite_sensivel = limiter.limit(config_limit("RATELIMIT_SENSITIVE"), per_method=True)
limite_tempo_real = limiter.limit(config_limit("RATELIMIT_REALTIME"), per_method=True)
