"""Диагностика MPC: проверяет, как bbox-кроп отдаёт GeoTIFF при явных width/height."""
import io
import sys
from urllib.parse import urlencode

import rasterio
import requests

S2 = "S2B_MSIL2A_20260831T025519_R032_T52VEP_20260831T050505"
base = "https://planetarycomputer.microsoft.com/api/data/v1/item/bbox"
bbox = "129.60,61.95,129.90,62.10"

for extra in (
    {"width": 512, "height": 256},
    {"max_size": 512},
    {"width": 512, "height": 256, "dst_crs": "EPSG:32652"},
):
    params = [
        ("collection", "sentinel-2-l2a"),
        ("item", S2),
        ("coord_crs", "EPSG:4326"),
        ("assets", "B04"),
        ("assets", "B03"),
        ("assets", "B02"),
        ("asset_as_band", "true"),
    ]
    params += list(extra.items())
    url = f"{base}/{bbox}.tif?{urlencode(params)}"
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    with rasterio.MemoryFile(r.content) as mem:
        with mem.open() as ds:
            print(extra, "->", ds.count, ds.dtypes[0], ds.width, ds.height, ds.crs)
            print("   transform:", tuple(round(v, 2) for v in ds.transform[:6]))