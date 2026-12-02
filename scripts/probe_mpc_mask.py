"""Диагностика MPC: маска/альфа-бэнд и unscale для Landsat."""
from urllib.parse import urlencode

import rasterio
import requests

DATA = "https://planetarycomputer.microsoft.com/api/data/v1/item/bbox"
BBOX = "129.60,61.95,129.90,62.10"
S2 = "S2B_MSIL2A_20260831T025519_R032_T52VEP_20260831T050505"
LS = "LC08_L2SP_120017_20260831_02_T1"


def probe(collection, item, assets, extra):
    params = [("collection", collection), ("item", item), ("coord_crs", "EPSG:4326")]
    for a in assets:
        params.append(("assets", a))
    params.append(("asset_as_band", "true"))
    params += list(extra.items())
    r = requests.get(f"{DATA}/{BBOX}.tif?{urlencode(params)}", timeout=120)
    r.raise_for_status()
    with rasterio.MemoryFile(r.content) as mem, mem.open() as ds:
        stats = []
        for i in ds.indexes:
            arr = ds.read(i)
            stats.append((i, str(ds.dtypes[i - 1]), int(arr.min()), int(arr.max())))
        print(collection, assets, extra, "-> count", ds.count, stats)


probe("sentinel-2-l2a", S2, ["B04"], {"width": 128, "height": 64})
probe("sentinel-2-l2a", S2, ["B04"], {"width": 128, "height": 64, "return_mask": "false"})
probe("landsat-c2-l2", LS, ["red", "green", "blue"], {"width": 128, "height": 64, "unscale": "true", "rescale": "0,0.3"})