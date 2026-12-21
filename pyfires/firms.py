"""NASA FIRMS Area API: активные пожары (MODIS Terra/Aqua + VIIRS) точками."""

from __future__ import annotations

import csv
import datetime as dt
import io

from . import net
from .errors import UserError
from .geometry import bbox, point_in_geom

AREA_API = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"

MAX_DAYS_PER_REQUEST = 5

SOURCES = {
    "modis": {
        "title": "MODIS 1 км",
        "nrt": "MODIS_NRT",
        "sp": "MODIS_SP",
    },
    "viirs_snpp": {
        "title": "VIIRS Suomi-NPP 375 м",
        "nrt": "VIIRS_SNPP_NRT",
        "sp": "VIIRS_SNPP_SP",
        "ends": "2026-11-02",
    },
    "viirs_noaa20": {
        "title": "VIIRS NOAA-20 375 м",
        "nrt": "VIIRS_NOAA20_NRT",
        "sp": "VIIRS_NOAA20_SP",
    },
    "viirs_noaa21": {
        "title": "VIIRS NOAA-21 375 м",
        "nrt": "VIIRS_NOAA21_NRT",
        "sp": "VIIRS_NOAA21_SP",
    },
}

DEFAULT_SOURCES = ["viirs_noaa20", "viirs_noaa21"]


class FirmsKeyError(UserError):
    """Неверный или отозванный MAP_KEY — показываем сразу, без предупреждений."""

CONFIDENCE_THRESHOLDS = {"low": 0.0, "nominal": 40.0, "high": 80.0}

_VIIRS_CONFIDENCE = {"l": (10.0, "low"), "n": (50.0, "nominal"), "h": (90.0, "high")}


def _chunks(start: dt.date, end: dt.date):
    current = start
    while current <= end:
        span = min(MAX_DAYS_PER_REQUEST, (end - current).days + 1)
        yield current, span
        current += dt.timedelta(days=span)


def _parse_csv(text: str, source_key: str) -> list:
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for raw in reader:
        try:
            lat = float(raw.get("latitude") or "")
            lon = float(raw.get("longitude") or "")
        except ValueError:
            continue

        confidence_raw = (raw.get("confidence") or "").strip()
        if confidence_raw.lower() in _VIIRS_CONFIDENCE:
            confidence_num, confidence_label = _VIIRS_CONFIDENCE[confidence_raw.lower()]
        else:
            try:
                confidence_num = float(confidence_raw)
            except ValueError:
                confidence_num = 0.0
            if confidence_num >= 80:
                confidence_label = "high"
            elif confidence_num >= 40:
                confidence_label = "nominal"
            else:
                confidence_label = "low"

        brightness = None
        for key in ("bright_ti4", "brightness", "bright_t31"):
            if raw.get(key):
                try:
                    brightness = float(raw[key])
                except ValueError:
                    pass
                break

        frp = None
        if raw.get("frp"):
            try:
                frp = float(raw["frp"])
            except ValueError:
                pass

        satellite = (raw.get("satellite") or "").strip()
        source_title = SOURCES[source_key]["title"]
        if source_key == "modis" and satellite in ("Terra", "Aqua"):
            source_title = f"MODIS {satellite} 1 км"

        rows.append({
            "lat": lat,
            "lon": lon,
            "acq_date": (raw.get("acq_date") or "").strip(),
            "acq_time": (raw.get("acq_time") or "").strip().zfill(4),
            "satellite": satellite,
            "instrument": (raw.get("instrument") or "").strip(),
            "confidence_raw": confidence_raw,
            "confidence": confidence_num,
            "confidence_label": confidence_label,
            "frp": frp,
            "brightness": brightness,
            "daynight": (raw.get("daynight") or "").strip(),
            "source": source_key,
            "source_title": source_title,
        })
    return rows


def _fetch(key: str, source_key: str, variant: str, west: float, south: float,
           east: float, north: float, day: dt.date, days: int) -> list:
    code = SOURCES[source_key][variant]
    area = f"{west:.5f},{south:.5f},{east:.5f},{north:.5f}"
    url = f"{AREA_API}/{key}/{code}/{area}/{days}/{day.isoformat()}"
    try:
        response = net.get(url, timeout=120)
    except UserError as exc:
        if "Invalid MAP_KEY" in exc.message:
            raise FirmsKeyError("NASA FIRMS отклонил MAP_KEY. Проверьте ключ в настройках.")
        raise
    text = response.text.lstrip("\ufeff").strip()

    if not text:
        return []
    if "Invalid MAP_KEY" in text:
        raise FirmsKeyError("NASA FIRMS отклонил MAP_KEY. Проверьте ключ в настройках.")
    if text.lower().startswith("error"):
        raise UserError(f"NASA FIRMS: {text[:200]}")

    return _parse_csv(text, source_key)


def fetch_points(aoi: dict, start: str, end: str, key: str,
                 sources: list | None = None,
                 min_confidence: str = "low") -> tuple:
    """Возвращает (features, stats, warnings) за период [start, end]."""
    if not key:
        raise UserError(
            "Не задан MAP_KEY NASA FIRMS. Получите бесплатный ключ на "
            "https://firms.modaps.eosdis.nasa.gov/api/map_key/ и вставьте его в настройках."
        )

    try:
        start_date = dt.date.fromisoformat(start)
        end_date = dt.date.fromisoformat(end)
    except ValueError:
        raise UserError("Даты FIRMS должны быть в формате ГГГГ-ММ-ДД.")

    if end_date < start_date:
        raise UserError("Конец периода FIRMS раньше начала.")
    if (end_date - start_date).days > 60:
        raise UserError("За один раз можно запросить не больше 60 дней FIRMS.")

    sources = [s for s in (sources or DEFAULT_SOURCES) if s in SOURCES]
    if not sources:
        raise UserError("Не выбран ни один источник FIRMS.")

    threshold = CONFIDENCE_THRESHOLDS.get(min_confidence, 0.0)
    west, south, east, north = bbox(aoi)

    features: list = []
    warnings: list = []
    total_raw = 0

    for source_key in sources:
        source = SOURCES[source_key]
        source_rows: list = []

        ends = source.get("ends")
        if ends and end_date.isoformat() > ends:
            warnings.append(
                f"{source['title']}: данные заканчиваются {ends}. "
                "Для более поздних дат используйте VIIRS NOAA-20/21."
            )

        for day, days in _chunks(start_date, end_date):

            old_data = (dt.date.today() - day).days > 60
            variants = ["sp", "nrt"] if old_data else ["nrt", "sp"]
            rows = []
            last_error = None
            for variant in variants:
                try:
                    rows = _fetch(key, source_key, variant, west, south, east, north, day, days)
                except FirmsKeyError:
                    raise
                except UserError as exc:
                    last_error = exc
                    continue
                if rows:
                    break

            if not rows and last_error is not None:
                message = f"{source['title']}: {last_error.message}"
                if message not in warnings:
                    warnings.append(message)
                if "MAP_KEY" in last_error.message:
                    break
                continue

            source_rows.extend(rows)

        total_raw += len(source_rows)
        for row in source_rows:
            if row["confidence"] < threshold:
                continue
            if not point_in_geom(row["lon"], row["lat"], aoi):
                continue
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [row["lon"], row["lat"]]},
                "properties": {k: v for k, v in row.items() if k not in ("lat", "lon")},
            })

    if total_raw and not features:
        warnings.append(
            "Точки есть, но ни одна не попала в контур AOI или под фильтр уверенности."
        )

    features.sort(key=lambda f: (f["properties"]["acq_date"], f["properties"]["acq_time"]))

    by_source: dict = {}
    for feature in features:
        title = feature["properties"]["source_title"]
        by_source[title] = by_source.get(title, 0) + 1
    frp_values = [f["properties"]["frp"] for f in features if f["properties"].get("frp") is not None]

    stats = {
        "total": len(features),
        "by_source": by_source,
        "max_frp": round(max(frp_values), 1) if frp_values else None,
        "first_date": features[0]["properties"]["acq_date"] if features else None,
        "last_date": features[-1]["properties"]["acq_date"] if features else None,
        "min_confidence": min_confidence,
    }

    return features, stats, warnings