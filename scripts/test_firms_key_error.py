"""Неверный MAP_KEY должен давать явную ошибку 400."""

import time

import requests

BASE = "http://127.0.0.1:8765"
AOI = {"type": "Polygon", "coordinates": [[
    [129.70, 61.98], [129.80, 61.98], [129.80, 62.04], [129.70, 62.04], [129.70, 61.98]
]]}

time.sleep(1)
requests.post(BASE + "/api/config", json={"firms_map_key": "BAD_KEY"}, timeout=10)
r = requests.post(BASE + "/api/firms", json={
    "aoi": AOI, "start": "2026-11-25", "end": "2026-11-30",
    "sources": ["viirs_noaa20"], "min_confidence": "nominal",
}, timeout=120)
print(r.status_code, r.text[:220])
assert r.status_code == 400 and "MAP_KEY" in r.text
requests.post(BASE + "/api/config", json={"firms_map_key": ""}, timeout=10)
print("key cleared — OK")