"""Минимальная запись ESRI Shapefile (.shp/.shx/.dbf/.prj/.cpg) в zip.

Без pyshp/GDAL: формат простой, зато не нужно ничего устанавливать.
Кодировка атрибутов — UTF-8 (.cpg), координаты — WGS84.
"""

from __future__ import annotations

import datetime as dt
import io
import math
import struct
import zipfile

from .errors import UserError
from .geometry import area_perimeter

WGS84_WKT = (
    'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",'
    'SPHEROID["WGS_1984",6378137.0,298.257223563]],'
    'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'
)

POINT = 1
POLYGON = 5


def _record_header(record_number: int, content: bytes) -> bytes:
    return struct.pack(">ii", record_number, len(content) // 2) + content


def _header(file_length_words: int, shape_type: int, bounds: tuple) -> bytes:
    return (
        struct.pack(">7i", 9994, 0, 0, 0, 0, 0, file_length_words)
        + struct.pack("<ii", 1000, shape_type)
        + struct.pack("<4d", *bounds)
        + struct.pack("<4d", 0.0, 0.0, 0.0, 0.0)
    )


def _point_content(x: float, y: float) -> bytes:
    return struct.pack("<i2d", POINT, x, y)


def _polygon_content(rings: list) -> bytes:
    parts = []
    points = []
    xs = []
    ys = []
    for ring in rings:
        parts.append(len(points))
        for lon, lat in ring:
            points.append((lon, lat))
            xs.append(lon)
            ys.append(lat)

    bounds = (min(xs), min(ys), max(xs), max(ys))
    content = struct.pack("<i4d2i", POLYGON, *bounds, len(parts), len(points))
    content += struct.pack(f"<{len(parts)}i", *parts)
    for lon, lat in points:
        content += struct.pack("<2d", lon, lat)
    return content


def _dbf_header(fields: list, record_count: int) -> tuple:
    today = dt.date.today()
    header_len = 32 + 32 * len(fields) + 1
    record_len = 1 + sum(field[2] for field in fields)

    header = struct.pack(
        "<BBBBIHH",
        0x03,
        today.year - 1900,
        today.month,
        today.day,
        record_count,
        header_len,
        record_len,
    ) + b"\x00" * 20

    descriptors = b""
    for name, kind, length, decimals in fields:
        raw_name = name.encode("ascii", "replace")[:10].ljust(11, b"\x00")
        descriptors += raw_name
        descriptors += kind.encode("ascii")
        descriptors += b"\x00" * 4
        descriptors += struct.pack("<BB", length, decimals)
        descriptors += b"\x00" * 14

    return header + descriptors + b"\r", record_len


def _dbf_value(value, kind: str, length: int, decimals: int) -> bytes:
    if value is None:
        return b" " * length
    if kind == "N":
        try:
            number = float(value)
        except (TypeError, ValueError):
            return b" " * length
        if math.isnan(number) or math.isinf(number):
            return b" " * length
        text = f"{number:.{decimals}f}" if decimals else str(int(round(number)))
        if len(text) > length:
            text = text[:length]
        return text.rjust(length).encode("ascii")
    text = str(value).replace("\r", " ").replace("\n", " ")
    raw = text.encode("utf-8")
    if len(raw) > length:
        raw = raw[:length].decode("utf-8", "ignore").encode("utf-8")
    return raw.ljust(length, b" ")


def _dbf_body(fields: list, rows: list, record_len: int) -> bytes:
    body = bytearray()
    for row in rows:
        record = bytearray(b"\x20")
        for name, kind, length, decimals in fields:
            record += _dbf_value(row.get(name), kind, length, decimals)
        if len(record) != record_len:
            raise UserError("Внутренняя ошибка DBF: не совпала длина записи.")
        body += record
    body += b"\x1a"
    return bytes(body)


def _field_plan(rows: list) -> list:
    keys = []
    for row in rows:
        for key, value in row.items():
            if key not in keys and value is not None and not isinstance(value, (dict, list)):
                keys.append(key)

    fields = []
    for key in keys:
        name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in str(key))[:10] or "field"
        values = [row.get(key) for row in rows if row.get(key) is not None]
        is_number = bool(values) and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in values
        )
        if is_number:
            has_float = any(isinstance(v, float) and not float(v).is_integer() for v in values)
            fields.append((name, "N", 18 if has_float else 12, 6 if has_float else 0))
        else:
            longest = max((len(str(v).encode("utf-8")) for v in values), default=1)
            fields.append((name, "C", max(1, min(254, longest)), 0))

    seen = {}
    unique = []
    for name, kind, length, decimals in fields:
        if name in seen:
            seen[name] += 1
            base = name[:8]
            name = f"{base}{seen[name]}"
        else:
            seen[name] = 0
        unique.append((name, kind, length, decimals))
    return unique


# Длинные имена полей FIRMS не влезают в DBF (10 символов) — сокращаем заранее,
# иначе confidence/confidence_raw/confidence_label станут confiden1/2.
FIELD_RENAMES = {
    "confidence": "conf",
    "confidence_label": "conf_lbl",
    "confidence_raw": "conf_raw",
    "source_title": "source_nm",
    "brightness": "bright",
}


def _rows_from_features(features: list) -> list:
    rows = []
    for feature in features:
        properties = feature.get("properties") or {}
        row = {FIELD_RENAMES.get(key, key): value for key, value in properties.items()}
        geometry = feature.get("geometry")
        if geometry and geometry.get("type") in ("Polygon", "MultiPolygon"):
            area_ha, perimeter_km, _ = area_perimeter(geometry)
            row.setdefault("area_ha", round(area_ha, 3))
            row.setdefault("perim_km", round(perimeter_km, 3))
            row.setdefault("vertices", sum(len(ring) for ring in _rings(geometry)))
        rows.append(row)
    return rows


def _rings(geometry: dict) -> list:
    if geometry["type"] == "Polygon":
        return geometry["coordinates"]
    rings = []
    for polygon in geometry["coordinates"]:
        rings.extend(polygon)
    return rings


def _polygon_parts(geometry: dict) -> list:
    """Один Polygon -> один набор колец; MultiPolygon -> список наборов."""
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    return geometry["coordinates"]


def zip_shapefile(features: list, basename: str) -> bytes:
    features = [f for f in features if f.get("geometry")]
    if not features:
        raise UserError("Нет объектов для экспорта в SHP.")

    geometry_type = features[0]["geometry"].get("type")
    if geometry_type not in ("Polygon", "MultiPolygon", "Point"):
        raise UserError("В SHP можно выгрузить только полигоны или точки.")
    if any(f["geometry"].get("type") != geometry_type for f in features):
        raise UserError("Нельзя смешивать в одном SHP полигоны и точки.")

    rows = _rows_from_features(features)
    fields = _field_plan(rows)

    shp_records = []
    all_x = []
    all_y = []

    if geometry_type == "Point":
        records_geometry = []
        for feature in features:
            lon, lat = feature["geometry"]["coordinates"][:2]
            records_geometry.append(("point", (lon, lat)))
            all_x.append(lon)
            all_y.append(lat)
    else:
        records_geometry = []
        rows_expanded = []
        for feature, row in zip(features, rows):
            for polygon in _polygon_parts(feature["geometry"]):
                rings = [list(reversed(ring)) for ring in polygon]
                records_geometry.append(("polygon", rings))
                rows_expanded.append(row)
                for ring in rings:
                    for lon, lat in ring:
                        all_x.append(lon)
                        all_y.append(lat)
        rows = rows_expanded

    shp_body = bytearray()
    shx_body = bytearray()
    offset_words = 50

    for index, (kind, data) in enumerate(records_geometry, start=1):
        content = _point_content(*data) if kind == "point" else _polygon_content(data)
        record = _record_header(index, content)
        shp_body += record
        shx_body += struct.pack(">ii", offset_words, len(content) // 2)
        offset_words += len(content) // 2 + 4

    bounds = (min(all_x), min(all_y), max(all_x), max(all_y))
    shp_len_words = 50 + len(shp_body) // 2
    shx_len_words = 50 + len(shx_body) // 2
    shape_type = POINT if geometry_type == "Point" else POLYGON

    shp = _header(shp_len_words, shape_type, bounds) + bytes(shp_body)
    shx = _header(shx_len_words, shape_type, bounds) + bytes(shx_body)

    dbf_header, record_len = _dbf_header(fields, len(records_geometry))
    dbf = dbf_header + _dbf_body(fields, rows, record_len)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{basename}.shp", shp)
        archive.writestr(f"{basename}.shx", shx)
        archive.writestr(f"{basename}.dbf", dbf)
        archive.writestr(f"{basename}.prj", WGS84_WKT)
        archive.writestr(f"{basename}.cpg", "UTF-8")

    return buffer.getvalue()