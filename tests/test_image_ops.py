import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "stt"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

from PIL import Image, ImageDraw
import image_ops


def make() -> bytes:
    img = Image.new("RGB", (120, 80), (40, 90, 160))
    d = ImageDraw.Draw(img)
    d.rectangle([10, 10, 50, 40], fill=(220, 60, 60))
    d.text((70, 50), "A", fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


raw = make()

data, meta = image_ops.apply(raw, [{"op": "crop", "x1": 5, "y1": 5, "x2": 65, "y2": 55}])
assert meta["width"] == 60 and meta["height"] == 50, meta

data, meta = image_ops.apply(data, [{"op": "gray"}])
assert Image.open(io.BytesIO(data)).mode == "RGB"

data, meta = image_ops.apply(raw, [{"op": "scale", "factor": 2.0}])
assert meta["width"] == 240 and meta["height"] == 160, meta

data, meta = image_ops.apply(raw, [{"op": "channel", "space": "hsv", "index": 1, "equalize": True}])
assert meta["width"] == 120

data, meta = image_ops.apply(raw, [{"op": "edges", "mode": "sobel", "threshold": 40}])
assert meta["width"] == 120

data, meta = image_ops.apply(raw, [{"op": "threshold", "value": 100}])
assert meta["width"] == 120

data, meta = image_ops.apply(raw, [{"op": "som_grid", "rows": 2, "cols": 3}])
assert meta["width"] == 240 and meta["height"] == 160, meta
pixels = Image.open(io.BytesIO(data)).convert("RGB")
import numpy as np
arr = np.asarray(pixels)
reds = int(((arr[:,:,0] > 200) & (arr[:,:,1] < 80) & (arr[:,:,2] < 80)).sum())
assert reds > 50, reds

data, meta = image_ops.apply(raw, [{"op": "som_boxes", "boxes": [[10, 10, 50, 40]], "scale_up": 2}])
assert meta["width"] == 240

try:
    image_ops.apply(raw, [{"op": "nope"}])
    raise SystemExit("bad op accepted")
except ValueError:
    pass

print("image_ops tests OK")
