"""Диагностика MPC: подбор rescale для превью Landsat (raw DN vs unscale)."""
import io
from urllib.parse import urlencode

import requests
from PIL import Image

DATA = "https://planetarycomputer.microsoft.com/api/data/v1/item/bbox"
BBOX = "129.60,61.95,129.90,62.10"
LS = "LC08_L2SP_120017_20260831_02_T1"


def probe(extra):
    params = [("collection", "landsat-c2-l2"), ("item", LS), ("coord_crs", "EPSG:4326")] + list(extra.items())
    for a in ("red", "green", "blue"):
        params.append(("assets", a))
    params += [("asset_as_band", "true"), ("width", "384"), ("height", "192"), ("return_mask", "false")]
    r = requests.get(f"{DATA}/{BBOX}.png?{urlencode(params)}", timeout=120)
    r.raise_for_status()
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    px = list(img.getdata())
    mean = tuple(round(sum(c[i] for c in px) / len(px), 1) for i in range(3))
    white = sum(1 for c in px if min(c) > 250) / len(px) * 100
    black = sum(1 for c in px if max(c) < 5) / len(px) * 100
    print(extra, "-> mean", mean, "white%", round(white, 1), "black%", round(black, 1))


probe({"rescale": "7000,20000"})
probe({"rescale": "0,30000"})
probe({"rescale": "0,0.3", "unscale": "true"})