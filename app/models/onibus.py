import uuid

from buska_core.models import OnibusMixin
from sqlalchemy.dialects.postgresql import UUID

from .base import db


class Onibus(OnibusMixin, db.Model):
    __tablename__ = "onibus"

    id = db.Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=db.text("uuid_generate_v4()"),
    )

    organizacao_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("organizacao.id", ondelete="CASCADE"), nullable=False
    )

    def __repr__(self):
        return f"<Onibus {self.placa}>"
