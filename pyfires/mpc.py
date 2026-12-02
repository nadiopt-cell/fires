"""Работа с Data API Microsoft Planetary Computer (titiler)."""

from __future__ import annotations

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
        {"id": "rgb", "title": "Естественные цвета", "assets": ["red", "green", "blue"], "rescale": "7000,20000", "gamma": 1.3},
        {"id": "fire", "title": "Пожары (SWIR2-SWIR1-NIR)", "assets": ["swir22", "swir16", "nir08"], "rescale": "7000,30000", "gamma": 1.2},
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