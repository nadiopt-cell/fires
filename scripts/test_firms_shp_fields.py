"""Проверка имён полей SHP для точек FIRMS."""

import io
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import zipfile

from pyfires.shapefile import zip_shapefile

features = [
    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [129.75, 62.01]},
     "properties": {
         "acq_date": "2026-08-01", "acq_time": "0123", "satellite": "NOAA-20",
         "instrument": "VIIRS", "confidence_raw": "n", "confidence": 50.0,
         "confidence_label": "nominal", "frp": 8.2, "brightness": 340.5,
         "daynight": "D", "source": "viirs_noaa20", "source_title": "VIIRS NOAA-20 375 м",
     }},
]

data = zip_shapefile(features, "fires_test")
with zipfile.ZipFile(io.BytesIO(data)) as zf:
    dbf = zf.read("fires_test.dbf")

header_len = int.from_bytes(dbf[8:10], "little")
record_len = int.from_bytes(dbf[10:12], "little")
pos = 32
fields = []
while dbf[pos] != 0x0D:
    name = dbf[pos:pos + 11].split(b"\x00")[0].decode("ascii")
    fields.append(name)
    pos += 32
print("fields:", fields)
print("record:", dbf[header_len:header_len + record_len].decode("utf-8", "replace"))
assert "conf" in fields and "conf_lbl" in fields and "conf_raw" in fields
assert not any(name.startswith("confiden") for name in fields)
print("FIRMS SHP FIELDS OK")