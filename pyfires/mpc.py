"""Работа с Data API Microsoft Planetary Computer (titiler)."""

from __future__ import annotations

import datetime as dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from . import config, net
from .errors import UserError
from .stac import COLLECTIONS

DATA_API = "https://planetarycomputer.microsoft.com/api/data/v1"

# Композиты для превью. rescale — по сырым DN, как их хранит MPC.
PREVIEW_LAYERS = {
    "sentinel2": [
        {"id": "rgb", "title": "Естественные цвета", "assets": ["B04", "B03", "B02"], "rescale": "0,3000", "gamma": 1.3},
        {"id": "fire", "title": "Пожары (B12-B8A-B4)", "assets": ["B12", "B8A", "B04"], "rescale": "0,5000", "gamma": 1.2},
        {"id": "urban", "title": "Город (B12-B11-B4)", "assets": ["B12", "B11", "B04"], "rescale": "0,5000", "gamma": 1.2},
        {"id": "geology", "title": "Геология / гари (B11-B8A-B4)", "assets": ["B11", "B8A", "B04"], "rescale": "0,4000", "gamma": 1.2},
    ],
    "landsat": [
        {"id": "rgb", "title": "Естественные цвета", "assets": ["red", "green", "blue"], "rescale": "7273,18182", "gamma": 1.3},
        {"id": "fire", "title": "Пожары (SWIR2-SWIR1-NIR)", "assets": ["swir22", "swir16", "nir08"], "rescale": "7273,25455", "gamma": 1.2},
        {"id": "burn", "title": "Гари (SWIR2-NIR-Red)", "assets": ["swir22", "nir08", "red"], "rescale": "7273,25455", "gamma": 1.2},
    ],
}

# Каналы для скачивания: (asset, подпись, разрешение м)
DOWNLOAD_BANDS = {
    "sentinel2": [
        ("B02", "Blue", 10),
        ("B03", "Green", 10),
        ("B04", "Red", 10),
        ("B08", "NIR", 10),
        ("B8A", "Narrow NIR", 20),
        ("B11", "SWIR1", 20),
        ("B12", "SWIR2", 20),
    ],
    "landsat": [
        ("blue", "Blue", 30),
        ("green", "Green", 30),
        ("red", "Red", 30),
        ("nir08", "NIR", 30),
        ("swir16", "SWIR1", 30),
        ("swir22", "SWIR2", 30),
    ],
}

MASK_ASSET = {"sentinel2": "SCL", "landsat": "qa_pixel"}

SAS_API = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"

# Оригинальные COG-файлы сцены (полный тайл, без обрезки по AOI).
ORIGINAL_ASSETS = {
    "sentinel2": [
        ("B02", "B02 синий", 10),
        ("B03", "B03 зелёный", 10),
        ("B04", "B04 красный", 10),
        ("B08", "B08 NIR", 10),
        ("B8A", "B8A узкий NIR", 20),
        ("B11", "B11 SWIR1", 20),
        ("B12", "B12 SWIR2", 20),
        ("SCL", "SCL (маска облаков)", 20),
        ("visual", "RGB (TCI)", 10),
    ],
    "landsat": [
        ("blue", "Blue (SR_B2)", 30),
        ("green", "Green (SR_B3)", 30),
        ("red", "Red (SR_B4)", 30),
        ("nir08", "NIR (SR_B5)", 30),
        ("swir16", "SWIR1 (SR_B6)", 30),
        ("swir22", "SWIR2 (SR_B7)", 30),
        ("lwir11", "TIRS (ST_B10)", 30),
        ("qa_pixel", "QA_PIXEL", 30),
    ],
}

_SIGN_CACHE: dict = {}
_SIGN_LOCK = threading.Lock()


def sign_asset(href: str) -> tuple:
    """Возвращает (подписанный URL, срок действия) для ассета MPC."""
    now = time.time()
    with _SIGN_LOCK:
        cached = _SIGN_CACHE.get(href)
        if cached and cached[0] > now:
            return cached[1], cached[2]

    response = net.get(SAS_API, params={"href": href}, timeout=30)
    data = response.json()
    signed = data.get("href")
    if not signed:
        raise UserError("MPC не вернул подписанную ссылку на ассет.")

    expires = data.get("msft:expiry")
    ttl = 3000.0
    if expires:
        try:
            expiration = dt.datetime.fromisoformat(expires.replace("Z", "+00:00"))
            ttl = max(60.0, (expiration - dt.datetime.now(dt.timezone.utc)).total_seconds() - 300)
        except ValueError:
            pass

    with _SIGN_LOCK:
        _SIGN_CACHE[href] = (time.time() + ttl, signed, expires)
    return signed, expires


def scene_assets(sensor: str, items: list) -> list:
    """Ссылки на оригинальные COG-файлы выбранных сцен."""
    specs = ORIGINAL_ASSETS.get(sensor)
    if not specs:
        raise UserError("Для этого спутника нет списка оригинальных ассетов.")

    def build(item: dict) -> dict:
        available = item.get("assets") or {}
        assets = []
        for key, title, gsd in specs:
            asset = available.get(key)
            if not asset or not asset.get("href"):
                continue
            signed, expires = sign_asset(asset["href"])
            size = None
            try:
                head = net.request("HEAD", signed, timeout=20)
                length = head.headers.get("Content-Length")
                if length:
                    size = int(length)
            except UserError:
                pass
            assets.append({
                "key": key,
                "title": title,
                "gsd": gsd,
                "href": signed,
                "size": size,
                "expires": expires,
            })

        properties = item.get("properties") or {}
        return {
            "id": item.get("id"),
            "date": (properties.get("datetime") or "")[:10],
            "cloud": properties.get("eo:cloud_cover"),
            "platform": properties.get("platform"),
            "assets": assets,
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(build, items))


def register_mosaic(sensor: str, ids: list, aoi: dict, date: str) -> str:
    collection = COLLECTIONS[sensor]
    body = {
        "collections": [collection],
        "ids": list(ids),
        "intersects": aoi,
        "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
    }
    response = net.post_json(f"{DATA_API}/mosaic/register", body)
    data = response.json()
    search_id = data.get("searchid") or data.get("id")
    if not search_id:
        raise UserError("MPC не вернул идентификатор мозаики.")
    return search_id


def preview_layers(sensor: str, search_id: str) -> list:
    collection = COLLECTIONS[sensor]
    base = "/mpc/api/data/v1" if config.SERVER_MODE else DATA_API
    url_base = f"{base}/mosaic/{search_id}/tiles/WebMercatorQuad/{{z}}/{{x}}/{{y}}.png"
    result = []
    for layer in PREVIEW_LAYERS[sensor]:
        params = [("collection", collection), ("asset_as_band", "true"),
                  ("pixel_selection", "first"), ("return_mask", "false"),
                  ("rescale", layer["rescale"])]
        params += [("assets", asset) for asset in layer["assets"]]
        if layer.get("gamma"):
            params.append(("color_formula", f"gamma RGB {layer['gamma']}"))
        result.append({
            "id": layer["id"],
            "title": layer["title"],
            "url": f"{url_base}?{urlencode(params)}",
        })
    return result


def crop_item(collection: str, item_id: str, bbox: tuple, assets: list,
              dst_crs: str, width: int, height: int) -> bytes:
    """Скачивает GeoTIFF одного item, обрезанный по bbox, в заданной сетке."""
    west, south, east, north = bbox
    bbox_text = f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}"
    params = [
        ("collection", collection),
        ("item", item_id),
        ("coord_crs", "EPSG:4326"),
        ("dst_crs", dst_crs),
        ("asset_as_band", "true"),
        ("return_mask", "false"),
        ("width", str(int(width))),
        ("height", str(int(height))),
    ]
    params += [("assets", asset) for asset in assets]
    url = f"{DATA_API}/item/bbox/{bbox_text}.tif?{urlencode(params)}"
    response = net.get(url, timeout=180)
    return response.content