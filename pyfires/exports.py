"""Экспорт GeoJSON/KML без внешних зависимостей."""

from __future__ import annotations

import json
from xml.sax.saxutils import escape

from .errors import UserError


def geojson_bytes(features: list) -> bytes:
    payload = {"type": "FeatureCollection", "features": features}
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _kml_coords(ring: list) -> str:
    return " ".join(f"{lon:.8f},{lat:.8f},0" for lon, lat in ring)


def _kml_geometry(geometry: dict) -> str:
    kind = geometry.get("type")
    if kind == "Point":
        lon, lat = geometry["coordinates"][:2]
        return f"<Point><coordinates>{lon:.8f},{lat:.8f},0</coordinates></Point>"
    if kind == "Polygon":
        return _kml_polygon(geometry["coordinates"])
    if kind == "MultiPolygon":
        return "".join(_kml_polygon(polygon) for polygon in geometry["coordinates"])
    raise UserError("В KML можно выгрузить только точки и полигоны.")


def _kml_polygon(rings: list) -> str:
    outer = rings[0]
    parts = [
        "<Polygon><outerBoundaryIs><LinearRing><coordinates>"
        + _kml_coords(outer)
        + "</coordinates></LinearRing></outerBoundaryIs>"
    ]
    for hole in rings[1:]:
        parts.append(
            "<innerBoundaryIs><LinearRing><coordinates>"
            + _kml_coords(hole)
            + "</coordinates></LinearRing></innerBoundaryIs>"
        )
    parts.append("</Polygon>")
    return "".join(parts)


def kml_bytes(features: list, name: str) -> bytes:
    placemarks = []
    for feature in features:
        geometry = feature.get("geometry")
        if not geometry:
            continue
        properties = feature.get("properties") or {}
        title = str(properties.get("name") or name)
        description = " | ".join(
            f"{key}: {value}" for key, value in properties.items() if value not in (None, "")
        )
        placemarks.append(
            f"<Placemark><name>{escape(title)}</name>"
            f"<description>{escape(description)}</description>"
            f"{_kml_geometry(geometry)}</Placemark>"
        )

    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        f"<name>{escape(name)}</name>"
        + "".join(placemarks)
        + "</Document></kml>"
    )
    return document.encode("utf-8")