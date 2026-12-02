"""Диагностика MPC: порядок и описания каналов в bbox-кропе."""
import io
from urllib.parse import urlencode

import rasterio
import requests

S2 = "S2B_MSIL2A_20260831T025519_R032_T52VEP_20260831T050505"
base = "https://planetarycomputer.microsoft.com/api/data/v1/item/bbox"
bbox = "129.60,61.95,129.90,62.10"

params = [
    ("collection", "sentinel-2-l2a"),
    ("item", S2),
    ("coord_crs", "EPSG:4326"),
    ("dst_crs", "EPSG:32652"),
    ("assets", "B04"),
    ("assets", "B03"),
    ("assets", "B02"),
    ("asset_as_band", "true"),
    ("width", "512"),
    ("height", "256"),
]
r = requests.get(f"{base}/{bbox}.tif?{urlencode(params)}", timeout=120)
r.raise_for_status()
with rasterio.MemoryFile(r.content) as mem:
    with mem.open() as ds:
        print("count", ds.count, "dtypes", ds.dtypes)
        print("descriptions", ds.descriptions)
        print("tags", ds.tags())
        for i in ds.indexes:
            arr = ds.read(i)
            print(i, "min", arr.min(), "max", arr.max(), "mean", round(float(arr.mean()), 1))