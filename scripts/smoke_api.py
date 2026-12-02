"""Дымовой тест API: поиск, мозаика, превью-тайл, SHP, GeoTIFF."""

import io
import json
import math
import struct
import time
import zipfile

import rasterio
import requests

BASE = "http://127.0.0.1:8765"
AOI = {
    "type": "Polygon",
    "coordinates": [[
        [129.70, 61.98], [129.80, 61.98], [129.80, 62.04], [129.70, 62.04], [129.70, 61.98]
    ]],
}
SMALL = {
    "type": "Polygon",
    "coordinates": [[
        [129.740, 62.000], [129.760, 62.000], [129.760, 62.012], [129.740, 62.012], [129.740, 62.000]
    ]],
}


def post(path, payload, timeout=180):
    r = requests.post(BASE + path, json=payload, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"{path}: {r.status_code} {r.text[:500]}")
    return r


def check(name, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + name + (f" - {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


time.sleep(1.0)

r = requests.get(BASE + "/api/health", timeout=10)
check("health", r.ok and r.json().get("ok"), r.text[:80])

r = requests.get(BASE + "/api/config", timeout=10)
check("config", r.ok and "has_firms_key" in r.json(), json.dumps(r.json()))

r = post("/api/aoi", {"aoi": AOI})
aoi_info = r.json()
check("aoi", aoi_info["area_ha"] > 0, json.dumps(aoi_info))

r = post("/api/search", {"aoi": AOI, "sensor": "sentinel2", "start": "2026-08-01", "end": "2026-09-05", "max_cloud": 40})
search = r.json()
check("search", len(search["dates"]) > 0, f"{len(search['dates'])} дат, коллекция {search['collection']}")

date = search["dates"][0]["date"]
r = post("/api/mosaic", {"aoi": AOI, "sensor": "sentinel2", "date": date, "max_cloud": 40})
mosaic = r.json()
check("mosaic", bool(mosaic["layers"]), f"дата {date}, сцен {mosaic['scenes']}")

layer = mosaic["layers"][0]
z, lon, lat = 12, 129.75, 62.01
n = 2 ** z
x = int((lon + 180) / 360 * n)
rad = lat * math.pi / 180
y = int((1 - math.log(math.tan(rad) + 1 / math.cos(rad)) / math.pi) / 2 * n)
url = layer["url"].replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
tile = requests.get(url, timeout=60)
check("preview tile", tile.ok and tile.headers.get("content-type", "").startswith("image/"),
      f"{tile.status_code}, {len(tile.content)} байт")

features = [
    {"type": "Feature", "geometry": AOI, "properties": {"name": "Тестовый контур", "source": "operator"}},
    {"type": "Feature", "geometry": SMALL, "properties": {"name": "Второй", "source": "operator"}},
]
r = post("/api/export/shp", {"features": features, "name": "test_contour"})
check("shp content-type", r.headers.get("content-type") == "application/zip", r.headers.get("content-type"))
with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
    names = sorted(zf.namelist())
    shp = zf.read("test_contour.shp")
    dbf = zf.read("test_contour.dbf")
    prj = zf.read("test_contour.prj")
shape_type = struct.unpack("<i", shp[32:36])[0]
record_count = struct.unpack("<I", dbf[4:8])[0]
check("shp files", set(n.rsplit(".", 1)[-1] for n in names) == {"shp", "shx", "dbf", "prj", "cpg"}, ", ".join(names))
check("shp polygon", shape_type == 5 and record_count == 2, f"type={shape_type}, records={record_count}, prj={len(prj)}b")

r = post("/api/export/geojson", {"features": features, "name": "test_contour"})
parsed = json.loads(r.content.decode("utf-8"))
check("geojson", parsed["type"] == "FeatureCollection" and len(parsed["features"]) == 2)

r = post("/api/export/kml", {"features": features, "name": "test_contour"})
check("kml", b"<kml" in r.content and b"Polygon" in r.content, f"{len(r.content)} байт")

r = post("/api/export/geotiff", {"aoi": SMALL, "sensor": "sentinel2", "date": date, "mode": "channels",
                                 "resolution": 10, "mask_clouds": True, "max_cloud": 40}, timeout=300)
with open("tmp/test_s2.tif", "wb") as fh:
    fh.write(r.content)
with rasterio.open("tmp/test_s2.tif") as ds:
    stats = []
    for i in ds.indexes:
        arr = ds.read(i, masked=True)
        stats.append((ds.descriptions[i - 1], round(float(arr.min()), 3), round(float(arr.max()), 3)))
    check("geotiff channels", ds.count == 7 and ds.crs is not None,
          f"{ds.count} каналов, {ds.width}x{ds.height}, {ds.dtypes[0]}, {stats[:3]}")

r = post("/api/export/geotiff", {"aoi": SMALL, "sensor": "sentinel2", "date": date, "mode": "rgb",
                                 "resolution": 10, "max_cloud": 40}, timeout=300)
with open("tmp/test_s2_rgb.tif", "wb") as fh:
    fh.write(r.content)
with rasterio.open("tmp/test_s2_rgb.tif") as ds:
    check("geotiff rgb", ds.count == 3 and ds.dtypes[0] == "uint8",
          f"{ds.width}x{ds.height}, {ds.dtypes[0]}, photometric={ds.photometric}")

print("\nALL CHECKS PASSED")