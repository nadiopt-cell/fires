"""Проверка формата запросов FIRMS (NRT и SP) с заведомо неверным ключом."""

import time

import requests

BASE = "http://127.0.0.1:8765"
AOI = {"type": "Polygon", "coordinates": [[
    [129.70, 61.98], [129.80, 61.98], [129.80, 62.04], [129.70, 62.04], [129.70, 61.98]
]]}

time.sleep(0.5)
requests.post(BASE + "/api/config", json={"firms_map_key": "BAD_KEY"}, timeout=10)

for label, start, end in (("recent NRT", "2026-11-25", "2026-11-30"),
                          ("old SP", "2025-11-25", "2025-11-30")):
    r = requests.post(BASE + "/api/firms", json={
        "aoi": AOI, "start": start, "end": end,
        "sources": ["viirs_noaa20", "modis"], "min_confidence": "nominal",
    }, timeout=120)
    print(label, r.status_code, r.text[:240])

requests.post(BASE + "/api/config", json={"firms_map_key": ""}, timeout=10)
print("key cleared")