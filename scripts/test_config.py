"""Проверка сохранения ключа: запись, отсутствие утечки в API, очистка."""

import json
import pathlib
import time

import requests

BASE = "http://127.0.0.1:8765"
time.sleep(1)


def show(label, r):
    print(label, r.status_code, r.text[:160])


r = requests.post(BASE + "/api/config", json={"firms_map_key": "TEST_KEY_123"}, timeout=10)
show("save", r)
assert r.json()["has_firms_key"] is True

r = requests.get(BASE + "/api/config", timeout=10)
show("read", r)
assert "TEST_KEY_123" not in r.text, "ключ утёк в ответ API"

path = pathlib.Path("config.local.json")
data = json.loads(path.read_text(encoding="utf-8"))
print("file:", data)
assert data["firms_map_key"] == "TEST_KEY_123"

r = requests.post(BASE + "/api/config", json={"firms_map_key": ""}, timeout=10)
show("cleared", r)
assert r.json()["has_firms_key"] is False

r = requests.post(BASE + "/api/aoi", json={"aoi": {"type": "Polygon", "coordinates": [[
    [129.7, 61.9], [129.8, 61.9], [129.8, 62.0], [129.7, 62.0], [129.7, 61.9]]]}}, timeout=10)
print("aoi after restart:", r.status_code, r.text[:120])

print("\nCONFIG FLOW OK")