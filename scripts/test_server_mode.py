"""Проверка серверного режима: ключ только из env, 403, кэш, rate limit."""

import time

import requests

BASE = "http://127.0.0.1:8766"
SMALL = {"type": "Polygon", "coordinates": [[
    [129.740, 62.000], [129.760, 62.000], [129.760, 62.012], [129.740, 62.012], [129.740, 62.000]
]]}
OTHER = {"type": "Polygon", "coordinates": [[
    [129.700, 61.980], [129.720, 61.980], [129.720, 61.992], [129.700, 61.992], [129.700, 61.980]
]]}

time.sleep(1)

cfg = requests.get(BASE + "/api/config", timeout=10).json()
print("config:", cfg)
assert cfg["server_mode"] is True and cfg["has_firms_key"] is True

r = requests.post(BASE + "/api/config", json={"firms_map_key": "HACK"}, timeout=10)
print("config POST:", r.status_code, r.text[:120])
assert r.status_code == 403

payload = {"aoi": SMALL, "sensor": "sentinel2", "date": "2026-09-05", "mode": "channels",
           "resolution": 20, "mask_clouds": True, "max_cloud": 40}

start = time.time()
r1 = requests.post(BASE + "/api/export/geotiff", json=payload, timeout=300)
t1 = time.time() - start
print("first:", r1.status_code, f"{t1:.1f}s", len(r1.content), "байт")
assert r1.status_code == 200

start = time.time()
r2 = requests.post(BASE + "/api/export/geotiff", json=payload, timeout=300)
t2 = time.time() - start
print("cached:", r2.status_code, f"{t2:.2f}s", len(r2.content), "байт")
assert r2.status_code == 200 and r2.content == r1.content
assert t2 < t1 / 2

r3 = requests.post(BASE + "/api/export/geotiff", json={**payload, "aoi": OTHER}, timeout=60)
print("rate limit:", r3.status_code, r3.text[:150])
assert r3.status_code == 429

import pathlib
cache = list(pathlib.Path("output/cache").glob("*.tif"))
print("cache files:", len(cache))
assert cache

print("\nSERVER MODE OK")