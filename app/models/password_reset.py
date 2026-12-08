"""Password reset token for "forgot password" flow."""

from buska_core.models import PasswordResetTokenMixin

from .base import db


class PasswordResetToken(PasswordResetTokenMixin, db.Model):
    __tablename__ = "password_reset_token"
