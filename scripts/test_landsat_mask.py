"""Проверка маски облаков Landsat (qa_pixel) и итогового покрытия."""

import numpy as np
import rasterio
import requests

BASE = "http://127.0.0.1:8765"
SMALL = {"type": "Polygon", "coordinates": [[
    [129.700, 61.980], [129.800, 61.980], [129.800, 62.040], [129.700, 62.040], [129.700, 61.980]
]]}

for masked in (False, True):
    r = requests.post(BASE + "/api/export/geotiff", json={
        "aoi": SMALL, "sensor": "landsat", "date": "2026-08-31", "mode": "channels",
        "resolution": 60, "mask_clouds": masked, "max_cloud": 60,
    }, timeout=240)
    if r.status_code >= 400:
        raise SystemExit(r.text)
    path = f"tmp/landsat_mask_{masked}.tif"
    open(path, "wb").write(r.content)
    with rasterio.open(path) as ds:
        data = ds.read(1, masked=True)
        valid = float(data.count()) / data.size * 100
        print(f"mask_clouds={masked}: {ds.width}x{ds.height}, valid={valid:.1f}%, "
              f"min={float(data.min()):.3f}, max={float(data.max()):.3f}")