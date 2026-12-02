"""Скачивание сцен MPC и сборка GeoTIFF, обрезанного по контуру AOI."""

from __future__ import annotations

import io
import math

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.warp import transform_bounds, transform_geom

from . import mpc
from .errors import UserError
from .geometry import bbox, centroid, utm_epsg
from .stac import COLLECTIONS, SENSOR_TITLES

# Порядок каналов и подписи для выгрузки.
BANDS = {
    "sentinel2": [
        ("B02", "blue"),
        ("B03", "green"),
        ("B04", "red"),
        ("B08", "nir"),
        ("B8A", "nir08"),
        ("B11", "swir16"),
        ("B12", "swir22"),
    ],
    "landsat": [
        ("blue", "blue"),
        ("green", "green"),
        ("red", "red"),
        ("nir08", "nir08"),
        ("swir16", "swir16"),
        ("swir22", "swir22"),
    ],
}

RGB_INDEX = {"sentinel2": (2, 1, 0), "landsat": (2, 1, 0)}

DEFAULT_RESOLUTION = {"sentinel2": 10, "landsat": 30}
ALLOWED_RESOLUTION = {
    "sentinel2": {10, 20, 30, 60},
    "landsat": {30, 60, 120},
}

S2_REFLECTANCE_SCALE = 10000.0
LANDSAT_SCALE = 0.0000275
LANDSAT_OFFSET = -0.2


def _scaled(raw: np.ndarray, sensor: str) -> np.ndarray:
    data = raw.astype("float32")
    if sensor == "sentinel2":
        data /= S2_REFLECTANCE_SCALE
    else:
        data = data * LANDSAT_SCALE + LANDSAT_OFFSET
    return data


def _cloud_mask(raw_qa: np.ndarray, sensor: str) -> np.ndarray:
    if sensor == "sentinel2":
        classes = np.isin(raw_qa.astype("int32"), [0, 1, 3, 8, 9, 10, 11])
        return classes
    qa = raw_qa.astype("uint16")
    return (qa & 0b111111) != 0


def _grid(bbox_wgs84: tuple, dst_crs: str, resolution: float) -> tuple:
    left, bottom, right, top = transform_bounds(
        "EPSG:4326", dst_crs, *bbox_wgs84, densify_pts=21
    )
    width = max(1, int(round((right - left) / resolution)))
    height = max(1, int(round((top - bottom) / resolution)))
    return left, bottom, right, top, width, height


def build_geotiff(aoi: dict, sensor: str, items: list, mode: str = "channels",
                  resolution: float | None = None, mask_clouds: bool = False,
                  max_pixels: int = 30_000_000) -> tuple:
    if sensor not in BANDS:
        raise UserError("Неизвестный спутник для выгрузки GeoTIFF.")
    if not items:
        raise UserError("Не выбрано ни одной сцены для выгрузки.")

    if resolution is None:
        resolution = DEFAULT_RESOLUTION[sensor]
    if float(resolution) not in {float(v) for v in ALLOWED_RESOLUTION[sensor]}:
        allowed = ", ".join(str(v) for v in sorted(ALLOWED_RESOLUTION[sensor]))
        raise UserError(f"Недопустимое разрешение. Доступны: {allowed} м.")

    west, south, east, north = bbox(aoi)
    lon, lat = centroid(aoi)
    epsg = utm_epsg(lon, lat)
    dst_crs = f"EPSG:{epsg}"

    left, bottom, right, top, width, height = _grid((west, south, east, north), dst_crs, resolution)
    pixels = width * height
    if pixels > max_pixels:
        needed = resolution * math.sqrt(pixels / max_pixels)
        choices = sorted(ALLOWED_RESOLUTION[sensor])
        suggested = next((value for value in choices if value >= needed), choices[-1])
        raise UserError(
            f"Область слишком большая для {resolution:g} м: {width}×{height} px "
            f"({pixels / 1e6:.1f} млн). Уменьшите AOI или выберите {suggested:g} м."
        )
    if width > 20000 or height > 20000:
        raise UserError("Слишком большая сетка. Уменьшите AOI или разрешение.")

    band_assets = [asset for asset, _ in BANDS[sensor]]
    labels = [label for _, label in BANDS[sensor]]
    assets = list(band_assets)
    if mask_clouds:
        assets.append(mpc.MASK_ASSET[sensor])

    collection = COLLECTIONS[sensor]
    transform = None
    merged = None
    used_items = []

    for feature in items:
        item_id = feature.get("id")
        if not item_id:
            continue

        content = mpc.crop_item(
            collection, item_id, (west, south, east, north), assets, dst_crs, width, height
        )
        with MemoryFile(content) as mem:
            with mem.open() as src:
                if src.width != width or src.height != height:
                    raise UserError(
                        "MPC вернул неожиданный размер сетки "
                        f"({src.width}×{src.height} вместо {width}×{height})."
                    )
                raw = src.read()
                if transform is None:
                    transform = src.transform

        expected = len(assets)
        if raw.shape[0] < expected:
            raise UserError(
                f"MPC вернул {raw.shape[0]} каналов вместо {expected} для сцены {item_id}."
            )

        spectral_raw = raw[: len(band_assets)]
        valid = spectral_raw[0] > 0
        if mask_clouds:
            valid &= ~_cloud_mask(raw[len(band_assets)], sensor)

        data = _scaled(spectral_raw, sensor)
        data[:, ~valid] = np.nan

        if merged is None:
            merged = np.full(data.shape, np.nan, dtype="float32")
        fill = np.isnan(merged[0]) & valid
        if fill.any():
            merged[:, fill] = data[:, fill]
        used_items.append(item_id)

    if merged is None or transform is None:
        raise UserError("Не удалось получить данные сцен.")

    aoi_dst = transform_geom("EPSG:4326", dst_crs, aoi)
    inside = geometry_mask(
        [aoi_dst],
        out_shape=(height, width),
        transform=transform,
        invert=True,
        all_touched=True,
    )
    merged[:, ~inside] = np.nan

    if not np.isfinite(merged[0]).any():
        raise UserError("Внутри контура нет данных: выберите другую сцену или период.")

    date = (items[0].get("properties", {}).get("datetime") or "")[:10] or "scene"
    basename = f"{sensor}_{date}_aoi"

    if mode == "rgb":
        return _write_rgb(merged, transform, dst_crs, sensor, basename)
    if mode != "channels":
        raise UserError("Неизвестный режим выгрузки GeoTIFF.")
    return _write_channels(merged, transform, dst_crs, sensor, labels, basename, used_items)


def _write_channels(merged: np.ndarray, transform, dst_crs: str, sensor: str,
                    labels: list, basename: str, item_ids: list) -> tuple:
    count, height, width = merged.shape
    data = np.where(np.isnan(merged), -9999.0, merged).astype("float32")

    profile = {
        "driver": "GTiff",
        "height": height,
        "width": width,
        "count": count,
        "dtype": "float32",
        "crs": dst_crs,
        "transform": transform,
        "compress": "deflate",
        "nodata": -9999.0,
        "tiled": width >= 256 and height >= 256,
        "blockxsize": 256,
        "blockysize": 256,
    }
    if not profile["tiled"]:
        profile.pop("blockxsize")
        profile.pop("blockysize")

    with MemoryFile() as mem:
        with mem.open(**profile) as dst:
            dst.write(data)
            for index, label in enumerate(labels, start=1):
                dst.set_band_description(index, label)
            dst.update_tags(
                SENSOR=sensor,
                SOURCE="Microsoft Planetary Computer",
                ITEMS=",".join(item_ids),
                UNITS="reflectance",
            )
        content = mem.read()

    return content, f"{basename}_bands.tif"


def _write_rgb(merged: np.ndarray, transform, dst_crs: str, sensor: str,
               basename: str) -> tuple:
    red_index, green_index, blue_index = RGB_INDEX[sensor]
    rgb = merged[[red_index, green_index, blue_index]]
    rgb = np.nan_to_num(rgb, nan=0.0)
    rgb = np.clip(rgb / 0.3, 0.0, 1.0) ** (1.0 / 1.3)
    data = (rgb * 255.0).astype("uint8")

    height, width = data.shape[1], data.shape[2]
    profile = {
        "driver": "GTiff",
        "height": height,
        "width": width,
        "count": 3,
        "dtype": "uint8",
        "crs": dst_crs,
        "transform": transform,
        "compress": "deflate",
        "photometric": "RGB",
        "nodata": 0,
        "tiled": width >= 256 and height >= 256,
        "blockxsize": 256,
        "blockysize": 256,
    }
    if not profile["tiled"]:
        profile.pop("blockxsize")
        profile.pop("blockysize")

    with MemoryFile() as mem:
        with mem.open(**profile) as dst:
            dst.write(data)
            dst.set_band_description(1, "red")
            dst.set_band_description(2, "green")
            dst.set_band_description(3, "blue")
            dst.update_tags(SENSOR=sensor, SOURCE="Microsoft Planetary Computer")
        content = mem.read()

    return content, f"{basename}_rgb.tif"