import copy
import threading
from typing import Any

from buska_core.schemas import BaseSchema
from marshmallow import fields
from marshmallow.validate import Range

from app.core import providers

__all__ = ["BaseSchema", "EntitySchema", "PaginacaoQuerySchema"]


class PaginacaoQuerySchema(BaseSchema):
    """Shared ?page=&per_page= query params."""

    page = fields.Integer(required=False, load_default=1, validate=Range(min=1))
    per_page = fields.Integer(required=False, load_default=20, validate=Range(min=1, max=100))


# Schema instances are shared by request threads; one rebuild at a time.
_plugin_fields_lock = threading.Lock()


class EntitySchema(BaseSchema):
    """Also carries the fields plugins registered for `entity` in `providers.entity_fields`.

    `role` names the `EntityField` slot this schema uses: "output", "create" or "update".
    Instances are module-level and built before plugins load, so the fields are added on use.
    """

    entity = ""
    role = "output"
    _plugin_fields: dict[str, fields.Field] = {}

    def _add_plugin_fields(self) -> None:
        extras: dict[str, fields.Field] = {}
        for name, entity_field in providers.entity_fields[self.entity].items():
            field = getattr(entity_field, self.role)
            if field is not None:
                extras[name] = field
        if extras == self._plugin_fields:
            return
        with _plugin_fields_lock:
            if extras == self._plugin_fields:
                return
            self.declared_fields = copy.deepcopy(self._declared_fields)
            for name, field in extras.items():
                self.declared_fields[name] = copy.deepcopy(field)
            # shortcut: private marshmallow API (stable in 3.x and 4.x), redo if a release drops it.
            self._init_fields()
            # Set last: a thread that sees the new value also sees the rebuilt fields.
            self._plugin_fields = extras

    def dump(self, obj: Any, *, many: bool | None = None) -> Any:
        self._add_plugin_fields()
        return super().dump(obj, many=many)

    def load(self, data: Any, *, many: bool | None = None, **kwargs: Any) -> Any:
        self._add_plugin_fields()
        return super().load(data, many=many, **kwargs)
