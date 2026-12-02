"""HTTP-сервер приложения: статика + JSON API + скачивание файлов.

В серверном режиме рассчитан на работу за обратным прокси (Caddy):
порт наружу не публикуется, авторизация — на прокси.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import sys
import threading
import time
import traceback
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import config, exports, firms, geotiff, mpc, shapefile, stac
from .errors import UserError
from .geometry import area_perimeter, validate_aoi

MAX_BODY = 20 * 1024 * 1024
CACHE_VERSION = "v2"
APP_VERSION = "1.1"


def _json_bytes(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _safe_name(value: str, default: str = "export") -> str:
    value = re.sub(r"[^0-9A-Za-z._-]+", "_", str(value or "")).strip("._-")
    return value[:80] or default


def _feature_collection(features: list) -> dict:
    return {"type": "FeatureCollection", "features": features}


def _round_geometry(value):
    """Округляет координаты для стабильного ключа кэша."""
    if isinstance(value, list):
        return [_round_geometry(item) for item in value]
    if isinstance(value, float):
        return round(value, 6)
    return value


class RateLimiter:
    """Простое окно на N запросов в минуту на IP (в памяти процесса)."""

    def __init__(self, limit: int, window: float = 60.0):
        self.limit = max(1, int(limit))
        self.window = float(window)
        self._hits: dict = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            return True


# ---------- кэш готовых GeoTIFF ----------

def _cache_key(aoi: dict, sensor: str, date: str, mode: str,
               resolution, mask_clouds: bool, max_cloud: float,
               layer: str = "") -> str:
    material = {
        "v": CACHE_VERSION,
        "aoi": _round_geometry(aoi),
        "sensor": sensor,
        "date": date,
        "mode": mode,
        "resolution": resolution,
        "mask": bool(mask_clouds),
        "cloud": max_cloud,
        "layer": layer,
    }
    raw = json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _cache_pair(key: str):
    return config.CACHE_DIR / f"{key}.tif", config.CACHE_DIR / f"{key}.json"


def _cache_read(key: str):
    tif, meta = _cache_pair(key)
    if not tif.is_file() or not meta.is_file():
        return None
    ttl = int(config.load().get("cache_ttl_days") or 30) * 86400
    if time.time() - tif.stat().st_mtime > ttl:
        return None
    try:
        filename = json.loads(meta.read_text(encoding="utf-8")).get("filename")
    except (OSError, ValueError):
        filename = None
    return tif.read_bytes(), (filename or "scene.tif")


def _trim_cache(max_gb: float) -> None:
    if not config.CACHE_DIR.exists():
        return
    files = sorted(config.CACHE_DIR.glob("*.tif"), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    limit = float(max_gb) * 1024 ** 3
    for path in files:
        if total <= limit:
            break
        size = path.stat().st_size
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)
        total -= size


def _cache_write(key: str, body: bytes, filename: str) -> None:
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tif, meta = _cache_pair(key)
    part = tif.with_suffix(".part")
    part.write_bytes(body)
    part.replace(tif)
    meta.write_text(json.dumps({"filename": filename}, ensure_ascii=False), encoding="utf-8")
    _trim_cache(float(config.load().get("cache_max_gb") or 10))


def _cleanup_cache(ttl_days: int, max_gb: float) -> None:
    if not config.CACHE_DIR.exists():
        return
    deadline = time.time() - ttl_days * 86400
    for path in config.CACHE_DIR.glob("*.tif"):
        try:
            if path.stat().st_mtime < deadline:
                path.unlink(missing_ok=True)
                path.with_suffix(".json").unlink(missing_ok=True)
        except OSError:
            pass
    _trim_cache(max_gb)


class Handler(BaseHTTPRequestHandler):
    server_version = "FireViewer/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---------- helpers ----------

    def _client_ip(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return self.client_address[0]

    def _send(self, status: int, body: bytes, content_type: str,
              filename: str | None = None, cache: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if filename:
            self.send_header(
                "Content-Disposition", f'attachment; filename="{filename}"'
            )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, status: int = 200):
        self._send(status, _json_bytes(payload), "application/json; charset=utf-8")

    def _error(self, exc: Exception):
        if isinstance(exc, UserError):
            self._json({"error": exc.message}, exc.status)
        else:
            traceback.print_exc()
            self._json({"error": f"Внутренняя ошибка: {exc}"}, 500)

    def _body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise UserError("Слишком большой запрос.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise UserError("Некорректный JSON в запросе.")
        if not isinstance(data, dict):
            raise UserError("Ожидался JSON-объект.")
        return data

    def _static(self, path: str):
        if path in ("", "/"):
            path = "/index.html"
        relative = path.lstrip("/").replace("\\", "/")
        if ".." in relative.split("/"):
            raise UserError("Недопустимый путь.", 404)

        target = (config.WEB_DIR / relative).resolve()
        if not target.is_relative_to(config.WEB_DIR.resolve()):
            raise UserError("Недопустимый путь.", 404)
        if not target.is_file():
            raise UserError("Файл не найден.", 404)

        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript", "application/json"
        ):
            content_type += "; charset=utf-8"
        cache = "no-cache" if relative in ("index.html", "app.js", "style.css") else "public, max-age=3600"
        self._send(200, target.read_bytes(), content_type, cache=cache)

    def _rate(self, attr: str, message: str) -> None:
        limiter = getattr(self.server, attr, None)
        if limiter is not None and not limiter.allow(self._client_ip()):
            raise UserError(message, 429)

    # ---------- routes ----------

    def do_GET(self):
        try:
            path = urlparse(self.path).path
            if path == "/api/health":
                self._json({
                    "ok": True,
                    "version": APP_VERSION,
                    "server_mode": config.SERVER_MODE,
                })
            elif path == "/api/config":
                self._json(config.public_config())
            elif path.startswith("/api/"):
                raise UserError("Неизвестный метод API.", 404)
            else:
                self._static(path)
        except Exception as exc:  # noqa: BLE001
            self._error(exc)

    def do_POST(self):
        try:
            path = urlparse(self.path).path
            payload = self._body_json()

            if path == "/api/config":
                config.save_settings(payload)
                self._json(config.public_config())
            elif path == "/api/aoi":
                aoi = validate_aoi(payload.get("aoi"))
                area_ha, perimeter_km, epsg = area_perimeter(aoi)
                self._json({
                    "area_ha": round(area_ha, 3),
                    "perimeter_km": round(perimeter_km, 3),
                    "utm_epsg": epsg,
                })
            elif path == "/api/search":
                self._handle_search(payload)
            elif path == "/api/mosaic":
                self._handle_mosaic(payload)
            elif path == "/api/firms":
                self._handle_firms(payload)
            elif path == "/api/scene/assets":
                self._handle_scene_assets(payload)
            elif path == "/api/export/shp":
                self._handle_shp(payload)
            elif path == "/api/export/geojson":
                self._handle_geojson(payload)
            elif path == "/api/export/kml":
                self._handle_kml(payload)
            elif path == "/api/export/geotiff":
                self._handle_geotiff(payload)
            else:
                raise UserError("Неизвестный метод API.", 404)
        except Exception as exc:  # noqa: BLE001
            self._error(exc)

    # ---------- handlers ----------

    def _handle_search(self, payload: dict):
        aoi = validate_aoi(payload.get("aoi"))
        sensor = payload.get("sensor") or "sentinel2"
        start = payload.get("start") or ""
        end = payload.get("end") or start
        max_cloud = float(payload.get("max_cloud", 100))

        features = stac.search_items(sensor, aoi, start, end, max_cloud)
        dates = stac.group_by_date(features)
        area_ha, perimeter_km, epsg = area_perimeter(aoi)

        self._json({
            "sensor": sensor,
            "collection": stac.collection_for(sensor),
            "dates": dates,
            "aoi": {
                "area_ha": round(area_ha, 3),
                "perimeter_km": round(perimeter_km, 3),
                "utm_epsg": epsg,
            },
        })

    def _handle_mosaic(self, payload: dict):
        aoi = validate_aoi(payload.get("aoi"))
        sensor = payload.get("sensor") or "sentinel2"
        date = payload.get("date") or ""
        max_cloud = float(payload.get("max_cloud", 100))

        features = stac.search_items(sensor, aoi, date, date, 100)
        if not features:
            raise UserError("За выбранную дату сцен не найдено.")

        selected = stac.select_items_for_aoi(features, aoi)
        ids = [f["id"] for f in selected]
        search_id = mpc.register_mosaic(sensor, ids, aoi, date)
        coverage = stac.coverage_fraction(selected, aoi)

        self._json({
            "searchid": search_id,
            "collection": stac.collection_for(sensor),
            "scenes": len(selected),
            "coverage": round(coverage, 3),
            "ids": ids,
            "layers": mpc.preview_layers(sensor, search_id),
        })

    def _handle_firms(self, payload: dict):
        self._rate("firms_rate", "Слишком много запросов FIRMS. Подождите минуту.")
        aoi = validate_aoi(payload.get("aoi"))
        start = payload.get("start") or ""
        end = payload.get("end") or start
        sources = payload.get("sources") or firms.DEFAULT_SOURCES
        min_confidence = payload.get("min_confidence") or "low"
        key = str(config.load().get("firms_map_key") or "")

        features, stats, warnings = firms.fetch_points(
            aoi, start, end, key, sources=sources, min_confidence=min_confidence
        )
        self._json({
            "type": "FeatureCollection",
            "features": features,
            "stats": stats,
            "warnings": warnings,
        })

    def _handle_scene_assets(self, payload: dict):
        self._rate("assets_rate", "Слишком много запросов ссылок. Подождите минуту.")
        aoi = validate_aoi(payload.get("aoi"))
        sensor = payload.get("sensor") or "sentinel2"
        date = payload.get("date") or ""

        features = stac.search_items(sensor, aoi, date, date, 100)
        if not features:
            raise UserError("За выбранную дату сцен не найдено.")

        selected = stac.select_items_for_aoi(features, aoi)
        self._json({"items": mpc.scene_assets(sensor, selected)})

    def _handle_shp(self, payload: dict):
        features = payload.get("features") or []
        name = _safe_name(payload.get("name") or "contour")
        body = shapefile.zip_shapefile(features, name)
        self._send(200, body, "application/zip", f"{name}.zip")

    def _handle_geojson(self, payload: dict):
        features = payload.get("features") or []
        name = _safe_name(payload.get("name") or "contour")
        body = exports.geojson_bytes(_feature_collection(features))
        self._send(200, body, "application/geo+json", f"{name}.geojson")

    def _handle_kml(self, payload: dict):
        features = payload.get("features") or []
        name = _safe_name(payload.get("name") or "contour")
        body = exports.kml_bytes(features, name)
        self._send(200, body, "application/vnd.google-earth.kml+xml", f"{name}.kml")

    def _handle_geotiff(self, payload: dict):
        aoi = validate_aoi(payload.get("aoi"))
        sensor = payload.get("sensor") or "sentinel2"
        date = payload.get("date") or ""
        max_cloud = float(payload.get("max_cloud", 100))
        mode = payload.get("mode") or "channels"
        layer = payload.get("layer") or ""
        resolution = payload.get("resolution")
        resolution = float(resolution) if resolution else None
        mask_clouds = bool(payload.get("mask_clouds"))

        key = _cache_key(aoi, sensor, date, mode, resolution, mask_clouds, max_cloud, layer)
        cached = _cache_read(key)
        if cached:
            body, filename = cached
            self._send(200, body, "image/tiff", filename, cache="private, max-age=300")
            return

        self._rate("export_rate", "Слишком много выгрузок. Подождите минуту.")

        slots = getattr(self.server, "export_slots", None)
        acquired = True
        if slots is not None:
            acquired = slots.acquire(timeout=30)
        if not acquired:
            raise UserError(
                "Сервер занят обработкой других выгрузок. Попробуйте через минуту.", 429
            )

        try:
            cached = _cache_read(key)
            if cached:
                body, filename = cached
            else:
                features = stac.search_items(sensor, aoi, date, date, 100)
                if not features:
                    raise UserError("За выбранную дату сцен не найдено.")

                selected = stac.select_items_for_aoi(features, aoi)
                settings = config.load()
                body, filename = geotiff.build_geotiff(
                    aoi,
                    sensor,
                    selected,
                    mode=mode,
                    resolution=resolution,
                    mask_clouds=mask_clouds,
                    max_pixels=int(settings.get("max_output_pixels") or 30_000_000),
                    layer=layer,
                )
                _cache_write(key, body, filename)
        finally:
            if slots is not None and acquired:
                slots.release()

        self._send(200, body, "image/tiff", filename, cache="private, max-age=300")


def serve(host: str = "", port: int = 0):
    cfg = config.load()
    host = host or str(cfg.get("host") or "127.0.0.1")
    port = int(port or cfg.get("port") or 8765)

    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    _cleanup_cache(
        int(cfg.get("cache_ttl_days") or 30),
        float(cfg.get("cache_max_gb") or 10),
    )

    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    httpd.export_slots = threading.BoundedSemaphore(int(cfg.get("max_concurrent_exports") or 2))
    httpd.export_rate = RateLimiter(int(cfg.get("export_rate_limit") or 6))
    httpd.firms_rate = RateLimiter(int(cfg.get("firms_rate_limit") or 30))
    httpd.assets_rate = RateLimiter(10)

    mode = "server" if cfg.get("server_mode") else "local"
    print(f"Просмотрщик пожаров ({mode}): http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")
    finally:
        httpd.server_close()