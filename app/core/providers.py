"""Extension points that generic services call instead of querying optional modules.

Each registry maps a name to a callable. A client plugin adds entries at startup;
registering the same name again replaces the entry. `create_app` clears them first, so apps never share plugin entries.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from flask_restx.fields import Raw
from marshmallow.fields import Field

# RF-21 dashboard: `fn(viagens_subquery) -> value`, the name becomes the response key.
dashboard_indicators: dict[str, Callable[[Any], Any]] = {}

# Dropouts for the absence list: `fn() -> subquery` with columns
# `viagem_id`, `aluno_id`, `registrado_em`, at most one row per (trip, student).
dropout_sources: dict[str, Callable[[], Any]] = {}

# Trip notice audience: `fn(viagem_id: str) -> iterable of user ids`.
trip_recipients: dict[str, Callable[[str], Iterable[Any]]] = {}

# Whether a student counts as a driver's passenger: `fn(aluno_id, motorista_id) -> bool`.
driver_passenger_checks: dict[str, Callable[[Any, Any], bool]] = {}

# Manager passenger listing: `fn(query, gestor, args: Mapping[str, str]) -> query`,
# `args` being the request's query string.
passenger_list_filters: dict[str, Callable[[Any, Any, Mapping[str, str]], Any]] = {}

# Extra fields in every serialized student: `fn(aluno) -> dict` merged into the output.
passenger_fields: dict[str, Callable[[Any], dict[str, Any]]] = {}


@dataclass
class EntityField:
    """A column a plugin maps on a product model, shown in that entity's API.

    Each slot left None keeps the field out of that role.
    """

    output: Field | None = None  # response schemas
    create: Field | None = None  # create input (horario: also the update, same schema)
    update: Field | None = None  # update input
    doc: Raw | None = None  # OpenAPI field, on the models of every role that is set


# Plugin fields of "rota", "horario" and "viagem", by column name. Schemas and contracts
# read them at call time. Accepted horario input is copied onto the model; rota input
# goes through the type's `hooks.TipoViagemHandler.validar_parametros_rota`.
entity_fields: dict[str, dict[str, EntityField]] = {"rota": {}, "horario": {}, "viagem": {}}


def clear() -> None:
    """Empty every registry, so a new app never inherits another app's plugin entries."""
    dashboard_indicators.clear()
    dropout_sources.clear()
    trip_recipients.clear()
    driver_passenger_checks.clear()
    passenger_list_filters.clear()
    passenger_fields.clear()
    for fields_by_name in entity_fields.values():
        fields_by_name.clear()
