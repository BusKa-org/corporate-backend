"""Flask-RESTX models for Swagger documentation only.

Actual validation is handled by the Marshmallow schemas in app/schemas/.
"""

import copy
from typing import Any

from flask_restx import Model

from app.core import providers


class EntityModel(Model):
    """Model that also documents the plugin fields of its entity (`providers.entity_fields`).

    Read at render time, since models are built at import, before plugins load.
    `role` is the `EntityField` slot a field must set to show here.
    """

    def __init__(
        self, name: str, fields: dict[str, Any], entity: str, role: str, **kwargs: Any
    ) -> None:
        super().__init__(name, fields, **kwargs)
        self.entity = entity
        self.role = role

    def __deepcopy__(self, memo: dict[int, Any]) -> "EntityModel":
        # flask-restx deep-copies models into each operation's doc; keep the entity and role.
        fields: dict[str, Any] = {}
        own_fields: list[tuple[str, Any]] = list(dict.items(self))
        for name, field in own_fields:
            fields[name] = copy.deepcopy(field, memo)
        model = EntityModel(
            self.name, fields, self.entity, self.role, mask=self.__mask__, strict=self.__strict__
        )
        model.__parents__ = self.__parents__
        return model

    def items(self) -> Any:
        merged = dict(super().items())
        for name, entity_field in providers.entity_fields[self.entity].items():
            if entity_field.doc is not None and getattr(entity_field, self.role) is not None:
                merged[name] = entity_field.doc
        return merged.items()


def entity_model(api: Any, name: str, fields: dict[str, Any], entity: str, role: str) -> Model:
    return api.add_model(name, EntityModel(name, fields, entity, role))
