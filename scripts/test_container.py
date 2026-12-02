"""Проверка контейнера: GeoTIFF, SHP и запрет правки ключа."""

import io
import zipfile

import requests

BASE = "http://127.0.0.1:18080"
SMALL = {"type": "Polygon", "coordinates": [[
    [129.740, 62.000], [129.760, 62.000], [129.760, 62.012], [129.740, 62.012], [129.740, 62.000]
]]}

r = requests.post(BASE + "/api/config", json={"firms_map_key": "HACK"}, timeout=10)
print("config POST:", r.status_code)
assert r.status_code == 403

r = requests.post(BASE + "/api/export/geotiff", json={
    "aoi": SMALL, "sensor": "sentinel2", "date": "2026-09-05",
    "mode": "channels", "resolution": 20, "mask_clouds": True, "max_cloud": 40,
}, timeout=300)
print("geotiff:", r.status_code, len(r.content), "байт, magic", list(r.content[:2]))
assert r.status_code == 200 and r.content[:2] == b"II"

r = requests.post(BASE + "/api/export/shp", json={
    "features": [{"type": "Feature", "geometry": SMALL, "properties": {"name": "test"}}],
    "name": "contour_test",
}, timeout=60)
print("shp:", r.status_code, len(r.content), "байт")
with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
    print("files:", sorted(zf.namelist()))
assert r.status_code == 200

print("\nCONTAINER OK")