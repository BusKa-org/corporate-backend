from buska_core.schemas import BaseSchema
from marshmallow import fields
from marshmallow.validate import Range

__all__ = ["BaseSchema", "PaginacaoQuerySchema"]


class PaginacaoQuerySchema(BaseSchema):
    """Shared ?page=&per_page= query params."""

    page = fields.Integer(required=False, load_default=1, validate=Range(min=1))
    per_page = fields.Integer(required=False, load_default=20, validate=Range(min=1, max=100))
