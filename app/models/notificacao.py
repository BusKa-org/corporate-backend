import uuid

from buska_core.models import NotificacaoMixin
from sqlalchemy.dialects.postgresql import UUID

from .base import db


class Notificacao(NotificacaoMixin, db.Model):
    __tablename__ = "notificacoes"

    id = db.Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=db.text("uuid_generate_v4()"),
    )
