"""Routing service: driving routes via the app's buska-core OsrmClient."""

from typing import Any

from flask import current_app


def get_route(
    origin_lat: float, origin_lng: float, dest_lat: float, dest_lng: float
) -> dict[str, Any]:
    return current_app.extensions["osrm"].get_route(origin_lat, origin_lng, dest_lat, dest_lng)
