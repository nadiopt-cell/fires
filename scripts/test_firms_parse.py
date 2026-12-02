"""Юнит-тест разбора CSV FIRMS и вспомогательных функций."""

import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from pyfires import firms

MODIS = """latitude,longitude,brightness,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_t31,frp,daynight
62.01000,129.75000,330.1,1.0,1.0,2026-08-01,0123,Terra,MODIS,73,6.1,290.1,12.5,D
62.02000,129.76000,305.0,1.0,1.0,2026-08-01,0124,Aqua,MODIS,12,6.1,285.0,0.0,N
"""

VIIRS = """latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_ti5,frp,daynight
62.01500,129.74500,340.5,0.5,0.5,2026-08-02,0230,NOAA-20,VIIRS,n,2.0NRT,290.0,8.2,D
62.01600,129.74600,360.0,0.5,0.5,2026-08-02,0231,NOAA-20,VIIRS,h,2.0NRT,295.0,20.1,D
62.01700,129.74700,320.0,0.5,0.5,2026-08-02,0232,NOAA-20,VIIRS,l,2.0NRT,288.0,1.0,D
"""

modis = firms._parse_csv(MODIS, "modis")
check = lambda name, ok, detail="": print(("OK   " if ok else "FAIL ") + name + (f" — {detail}" if detail else "")) or (ok or exit(1))

check("modis rows", len(modis) == 2, str(len(modis)))
check("modis nominal", modis[0]["confidence"] == 73.0 and modis[0]["confidence_label"] == "nominal", str(modis[0]))
check("modis low", modis[1]["confidence_label"] == "low")
check("modis brightness", modis[0]["brightness"] == 330.1 and modis[0]["frp"] == 12.5)
check("modis time", modis[0]["acq_time"] == "0123")

viirs = firms._parse_csv(VIIRS, "viirs_noaa20")
check("viirs rows", len(viirs) == 3)
check("viirs n", viirs[0]["confidence"] == 50.0 and viirs[0]["confidence_label"] == "nominal")
check("viirs h", viirs[1]["confidence"] == 90.0 and viirs[1]["confidence_label"] == "high")
check("viirs l", viirs[2]["confidence"] == 10.0 and viirs[2]["confidence_label"] == "low")
check("viirs brightness", viirs[0]["brightness"] == 340.5)

chunks = list(firms._chunks(dt.date(2026, 8, 1), dt.date(2026, 8, 12)))
check("chunks", [(str(d), n) for d, n in chunks] == [("2026-08-01", 5), ("2026-08-06", 5), ("2026-08-11", 2)],
      str([(str(d), n) for d, n in chunks]))

check("sources", all(key in firms.SOURCES for key in ("modis", "viirs_snpp", "viirs_noaa20", "viirs_noaa21")))
check("codes", firms.SOURCES["modis"]["sp"] == "MODIS_SP" and firms.SOURCES["viirs_noaa21"]["nrt"] == "VIIRS_NOAA21_NRT")

print("\nFIRMS PARSER OK")

# Заодно проверим colorinterp у RGB GeoTIFF, если файл есть
import os
import rasterio

path = "tmp/test_s2_rgb.tif"
if os.path.exists(path):
    with rasterio.open(path) as ds:
        print("RGB colorinterp:", ds.colorinterp, "photometric:", ds.photometric)