"""Тест Landsat-ветки и разбор полученного Shapefile."""

import io
import json
import math
import struct
import zipfile

import rasterio
import requests

BASE = "http://127.0.0.1:8765"
SMALL = {"type": "Polygon", "coordinates": [[
    [129.740, 62.000], [129.760, 62.000], [129.760, 62.012], [129.740, 62.012], [129.740, 62.000]
]]}


def post(path, payload, timeout=240):
    r = requests.post(BASE + path, json=payload, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"{path}: {r.status_code} {r.text[:400]}")
    return r


def check(name, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


search = post("/api/search", {"aoi": SMALL, "sensor": "landsat", "start": "2026-08-01",
                              "end": "2026-09-05", "max_cloud": 60}).json()
check("landsat search", len(search["dates"]) > 0, f"{len(search['dates'])} дат")

date = search["dates"][0]["date"]
mosaic = post("/api/mosaic", {"aoi": SMALL, "sensor": "landsat", "date": date, "max_cloud": 60}).json()
check("landsat mosaic", len(mosaic["layers"]) == 2, f"{date}, {mosaic['scenes']} сцен")

z, lon, lat = 12, 129.75, 62.006
n = 2 ** z
x = int((lon + 180) / 360 * n)
rad = math.radians(lat)
y = int((1 - math.log(math.tan(rad) + 1 / math.cos(rad)) / math.pi) / 2 * n)
url = mosaic["layers"][0]["url"].replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
tile = requests.get(url, timeout=60)
check("landsat preview", tile.ok and tile.headers.get("content-type", "").startswith("image/"),
      f"{len(tile.content)} байт")

r = post("/api/export/geotiff", {"aoi": SMALL, "sensor": "landsat", "date": date,
                                 "mode": "channels", "resolution": 30, "mask_clouds": False})
with open("tmp/test_landsat.tif", "wb") as fh:
    fh.write(r.content)
with rasterio.open("tmp/test_landsat.tif") as ds:
    values = [round(float(ds.read(i, masked=True).max()), 3) for i in ds.indexes]
    check("landsat geotiff", ds.count == 6 and max(values) < 2.0,
          f"{ds.count} каналов, max={values}, descr={ds.descriptions}")

r = post("/api/export/shp", {"features": [{"type": "Feature", "geometry": SMALL,
                                           "properties": {"name": "Тестовый контур", "source": "operator"}}],
                             "name": "shp_probe"})
with open("tmp/shp_probe.zip", "wb") as fh:
    fh.write(r.content)

with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
    shp = zf.read("shp_probe.shp")
    shx = zf.read("shp_probe.shx")
    dbf = zf.read("shp_probe.dbf")

shape_type = struct.unpack("<i", shp[32:36])[0]
file_words = struct.unpack(">i", shp[24:28])[0]
check("shp header", shape_type == 5 and file_words * 2 == len(shp),
      f"type={shape_type}, len={file_words * 2}/{len(shp)}")
check("shx size", len(shx) == 108, f"{len(shx)} байт")

# Разбор единственной записи
record_no, content_words = struct.unpack(">ii", shp[100:108])
content = shp[108:108 + content_words * 2]
rtype = struct.unpack("<i", content[:4])[0]
nparts, npoints = struct.unpack("<ii", content[36:44])
parts = struct.unpack(f"<{nparts}i", content[44:44 + 4 * nparts])
points_offset = 44 + 4 * nparts
points = [struct.unpack("<2d", content[points_offset + 16 * i: points_offset + 16 * (i + 1)]) for i in range(npoints)]
check("shp record", rtype == 5 and record_no == 1 and nparts == 1 and npoints == 5,
      f"parts={parts}, points={npoints}, first={points[0]}")

# Ориентация внешнего кольца в ESRI — по часовой стрелке (отрицательная площадь)
area = 0.0
for i in range(len(points) - 1):
    area += points[i][0] * points[i + 1][1] - points[i + 1][0] * points[i][1]
check("shp ring orientation", area < 0, f"signed area={area:.10f}")

# DBF
record_count = struct.unpack("<I", dbf[4:8])[0]
header_len = struct.unpack("<H", dbf[8:10])[0]
record_len = struct.unpack("<H", dbf[10:12])[0]
fields = []
pos = 32
while dbf[pos] != 0x0D:
    name = dbf[pos:pos + 11].split(b"\x00")[0].decode("ascii")
    ftype = chr(dbf[pos + 11])
    length = dbf[pos + 16]
    fields.append((name, ftype, length))
    pos += 32
record = dbf[header_len:header_len + record_len]
check("dbf structure", record_count == 1 and record[0:1] == b"\x20" and len(fields) >= 4,
      f"fields={fields}, record={record_len}")

values = {}
offset = 1
for name, ftype, length in fields:
    raw = record[offset:offset + length]
    values[name] = raw.decode("utf-8").strip()
    offset += length
check("dbf values", values.get("name") == "Тестовый контур" and float(values.get("area_ha", "0")) > 0,
      str(values))

print("\nLANDSAT + SHP CHECKS PASSED")