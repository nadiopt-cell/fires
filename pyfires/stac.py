"""Поиск сцен в STAC Microsoft Planetary Computer."""

from __future__ import annotations

import datetime as dt

from . import net
from .errors import UserError
from .geometry import bbox, point_in_geom

STAC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"

COLLECTIONS = {
    "sentinel2": "sentinel-2-l2a",
    "landsat": "landsat-c2-l2",
}

SENSOR_TITLES = {
    "sentinel2": "Sentinel-2 L2A",
    "landsat": "Landsat 8/9 C2 L2",
}


def collection_for(sensor: str) -> str:
    try:
        return COLLECTIONS[sensor]
    except KeyError:
        raise UserError("Неизвестный спутник. Доступны: Sentinel-2 и Landsat 8/9.")


def search_items(sensor: str, aoi: dict, start: str, end: str, max_cloud: float = 100.0) -> list:
    """Возвращает STAC items за период, отсортированные по дате."""
    collection = collection_for(sensor)
    body = {
        "collections": [collection],
        "intersects": aoi,
        "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
        "limit": 200,
    }
    if max_cloud < 100:
        body["query"] = {"eo:cloud_cover": {"lt": float(max_cloud)}}

    features: list = []
    url = STAC_SEARCH
    payload = body
    for _ in range(4):
        response = net.post_json(url, payload)
        data = response.json()
        features.extend(data.get("features") or [])

        next_link = None
        for link in data.get("links") or []:
            if link.get("rel") == "next":
                next_link = link
                break
        if not next_link or not next_link.get("href"):
            break

        url = next_link["href"]
        payload = next_link.get("body") or payload

    features.sort(key=lambda f: (f.get("properties", {}).get("datetime") or ""))
    return features


def item_cloud(feature: dict):
    value = feature.get("properties", {}).get("eo:cloud_cover")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def item_date(feature: dict) -> str | None:
    value = feature.get("properties", {}).get("datetime") or ""
    return value[:10] or None


def group_by_date(features: list) -> list:
    """Группирует сцены по дате съёмки и считает облачность."""
    groups: dict = {}
    for feature in features:
        date = item_date(feature)
        if not date:
            continue
        group = groups.setdefault(date, {"date": date, "scenes": 0, "clouds": [], "ids": []})
        group["scenes"] += 1
        group["ids"].append(feature.get("id"))
        cloud = item_cloud(feature)
        if cloud is not None:
            group["clouds"].append(cloud)

    result = []
    for group in groups.values():
        clouds = group.pop("clouds")
        group["cloud_min"] = round(min(clouds), 1) if clouds else None
        group["cloud_mean"] = round(sum(clouds) / len(clouds), 1) if clouds else None
        result.append(group)

    result.sort(key=lambda g: g["date"], reverse=True)
    return result


def coverage_fraction(features: list, aoi: dict, steps: int = 24) -> float:
    """Какая доля AOI покрыта объединением футпринтов сцен (0..1)."""
    west, south, east, north = bbox(aoi)
    samples = []
    for i in range(steps):
        lon = west + (east - west) * (i + 0.5) / steps
        for j in range(steps):
            lat = south + (north - south) * (j + 0.5) / steps
            if point_in_geom(lon, lat, aoi):
                samples.append((lon, lat))
    if not samples:
        return 0.0

    covered = 0
    for lon, lat in samples:
        for feature in features:
            geometry = feature.get("geometry")
            if geometry and point_in_geom(lon, lat, geometry):
                covered += 1
                break
    return covered / len(samples)


def select_items_for_aoi(features: list, aoi: dict, max_items: int = 6) -> list:
    """Жадно набирает наименее облачные сцены, пока не покроют AOI.

    Покрытие оценивается сеткой точек внутри AOI: полноценный геометрический
    dissolve не нужен и не тянет shapely.
    """
    if not features:
        return []

    ranked = sorted(
        features,
        key=lambda f: (item_cloud(f) if item_cloud(f) is not None else 999.0),
    )

    west, south, east, north = bbox(aoi)
    samples = []
    steps = 24
    for i in range(steps):
        lon = west + (east - west) * (i + 0.5) / steps
        for j in range(steps):
            lat = south + (north - south) * (j + 0.5) / steps
            if point_in_geom(lon, lat, aoi):
                samples.append((lon, lat))

    if not samples:
        return ranked[:1]

    selected = []
    covered = [False] * len(samples)
    for feature in ranked:
        geometry = feature.get("geometry")
        if not geometry:
            continue
        newly = 0
        local = []
        for index, (lon, lat) in enumerate(samples):
            if covered[index]:
                continue
            if point_in_geom(lon, lat, geometry):
                local.append(index)
                newly += 1
        if newly:
            selected.append(feature)
            for index in local:
                covered[index] = True
            if sum(covered) / len(covered) >= 0.995:
                break
        if len(selected) >= max_items:
            break

    return selected or ranked[:1]


def date_bounds(date: str) -> tuple:
    try:
        day = dt.date.fromisoformat(date)
    except ValueError:
        raise UserError("Дата должна быть в формате ГГГГ-ММ-ДД.")
    return day.isoformat(), day.isoformat()