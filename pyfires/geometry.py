"""Геометрия GeoJSON: валидация, bbox, площади, попадание точки.

Внешние GIS-пакеты не используются: перепроецирование в UTM делает GDAL
через rasterio.warp, а площади считаются формулой шнуровки.
"""

from __future__ import annotations

import math

from rasterio.warp import transform as _warp_transform

from .errors import UserError


def validate_aoi(geom) -> dict:
    """Проверяет и нормализует Polygon/MultiPolygon (Feature тоже принимается)."""
    if not isinstance(geom, dict):
        raise UserError("Область интереса должна быть GeoJSON-объектом.")

    if geom.get("type") == "Feature":
        return validate_aoi(geom.get("geometry"))

    kind = geom.get("type")
    if kind not in ("Polygon", "MultiPolygon"):
        raise UserError("Поддерживаются только Polygon и MultiPolygon.")

    coords = geom.get("coordinates")
    if not coords:
        raise UserError("Пустая геометрия области интереса.")

    if kind == "Polygon":
        polygons = [coords]
    else:
        polygons = coords

    normalized = []
    for polygon in polygons:
        rings = [_close_ring(ring) for ring in polygon if ring]
        if not rings:
            raise UserError("В геометрии нет колец.")
        normalized.append(rings)

    return {"type": kind, "coordinates": normalized[0] if kind == "Polygon" else normalized}


def _close_ring(ring) -> list:
    points = []
    for point in ring:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            raise UserError("Некорректная координата в контуре.")
        lon = float(point[0])
        lat = float(point[1])
        if not (-180.0 <= lon <= 180.0) or not (-90.0 <= lat <= 90.0):
            raise UserError("Координаты должны быть в градусах WGS84 (долгота/широта).")
        points.append([lon, lat])

    if points[0] != points[-1]:
        points.append(points[0][:])
    if len(points) < 4:
        raise UserError("В контуре должно быть не меньше трёх различных точек.")
    return points


def polygons(geom: dict) -> list:
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    return geom["coordinates"]


def bbox(geom: dict) -> tuple:
    xs: list[float] = []
    ys: list[float] = []
    for polygon in polygons(geom):
        for ring in polygon:
            for lon, lat in ring:
                xs.append(lon)
                ys.append(lat)
    return min(xs), min(ys), max(xs), max(ys)


def centroid(geom: dict) -> tuple:
    west, south, east, north = bbox(geom)
    return (west + east) / 2.0, (south + north) / 2.0


def utm_epsg(lon: float, lat: float) -> int:
    zone = int(math.floor((lon + 180.0) / 6.0)) + 1
    zone = max(1, min(60, zone))
    return (32600 if lat >= 0 else 32700) + zone


def _point_in_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    count = len(ring)
    for i in range(count - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_cross:
                inside = not inside
    return inside


def point_in_geom(lon: float, lat: float, geom: dict) -> bool:
    for polygon in polygons(geom):
        if not polygon:
            continue
        if _point_in_ring(lon, lat, polygon[0]):
            if not any(_point_in_ring(lon, lat, hole) for hole in polygon[1:]):
                return True
    return False


def _to_utm(ring: list, epsg: int) -> list:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    ux, uy = _warp_transform("EPSG:4326", f"EPSG:{epsg}", xs, ys)
    return list(zip(ux, uy))


def _signed_area(ring: list) -> float:
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _ring_perimeter(ring: list) -> float:
    total = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def area_perimeter(geom: dict) -> tuple:
    """Возвращает (площадь в га, периметр в км, EPSG UTM)."""
    lon, lat = centroid(geom)
    epsg = utm_epsg(lon, lat)

    area_m2 = 0.0
    perimeter_m = 0.0
    for polygon in polygons(geom):
        for index, ring in enumerate(polygon):
            projected = _to_utm(ring, epsg)
            value = abs(_signed_area(projected))
            if index == 0:
                area_m2 += value
            else:
                area_m2 -= value
            perimeter_m += _ring_perimeter(projected)

    return area_m2 / 10000.0, perimeter_m / 1000.0, epsg