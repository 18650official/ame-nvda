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

# crop 也要接受 x/y/width/height 和 region 列表，模型经常这样写。
data, meta = image_ops.apply(raw, [{"op": "crop", "x": 5, "y": 5, "width": 60, "height": 50}])
assert meta["width"] == 60 and meta["height"] == 50, meta

data, meta = image_ops.apply(raw, [{"op": "crop", "region": [5, 5, 65, 55]}])
assert meta["width"] == 60 and meta["height"] == 50, meta

data, meta = image_ops.apply(raw, [{"op": "crop", "region": {"x": 5, "y": 5, "width": 60, "height": 50}}])
assert meta["width"] == 60 and meta["height"] == 50, meta

try:
    image_ops.apply(raw, [{"op": "crop"}])
except ValueError as exc:
    assert "x1" in str(exc), exc
else:
    raise AssertionError("空的 crop 参数应当报错")

# candidates 必须把候选框坐标回传，否则编号只看得见、点不到。
data, meta = image_ops.apply(raw, [{"op": "candidates", "max_n": 3}])
result = (meta.get("results") or [{}])[0]
assert result.get("op") == "candidates", meta
assert isinstance(result.get("boxes"), list), meta
assert result["boxes"], "这张测试图至少应该检测到一个候选框"
assert all(len(box) == 4 for box in result["boxes"]), result["boxes"]
for x1, y1, x2, y2 in result["boxes"]:
    assert 0 <= x1 < x2 <= 120, (x1, x2)
    assert 0 <= y1 < y2 <= 80, (y1, y2)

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

# ---------------------------------------------------------------------------
# Canny
# ---------------------------------------------------------------------------

rect = Image.new("L", (120, 90), 0)
ImageDraw.Draw(rect).rectangle([20, 20, 80, 60], fill=255)
edges = image_ops.canny(rect)
assert edges.mode == "L", edges.mode
edge_arr = np.asarray(edges)
white = int((edge_arr > 200).sum())
dark = int((edge_arr < 20).sum())
assert white > 50, white
assert white < edge_arr.size * 0.25, (white, edge_arr.size)
assert dark > edge_arr.size * 0.7, (dark, edge_arr.size)

# ---------------------------------------------------------------------------
# 模板匹配：从原图裁出的 20x20 小块必须回到原坐标
# ---------------------------------------------------------------------------

rng = np.random.default_rng(20261203)
haystack = Image.new("L", (160, 120))
haystack.putdata(rng.integers(0, 256, 160 * 120, dtype=np.uint8).tolist())
needle = haystack.crop((53, 31, 73, 51))
hay_buf, needle_buf = io.BytesIO(), io.BytesIO()
haystack.save(hay_buf, format="PNG")
needle.save(needle_buf, format="PNG")
hay_png, needle_png = hay_buf.getvalue(), needle_buf.getvalue()

match = image_ops.template_match(hay_png, needle_png)
assert match["x"] == 53 and match["y"] == 31, match
assert match["score"] > 0.99, match
match_pil = image_ops.template_match(haystack, needle)
assert match_pil["x"] == 53 and match_pil["y"] == 31, match_pil
in_region = image_ops.template_match(hay_png, needle_png, region=(40, 20, 100, 70))
assert in_region["x"] == 53 and in_region["y"] == 31, in_region
try:
    image_ops.template_match(needle_png, hay_png)
    raise SystemExit("larger needle accepted")
except ValueError:
    pass

# ---------------------------------------------------------------------------
# 拼图：同高、分列、红字标签
# ---------------------------------------------------------------------------

tile_a = Image.new("RGB", (120, 80), (40, 90, 160))
tile_b = Image.new("RGB", (60, 40), (200, 120, 40))
tile_c = Image.new("RGB", (40, 40), (30, 160, 90))
grid = image_ops.montage([tile_a, tile_b, tile_c], labels=["A", "B", "C"], cols=2)
assert grid.mode == "RGB"
assert grid.size == (720, 528), grid.size
grid_arr = np.asarray(grid)
red_label = int(
    ((grid_arr[:, :, 0] > 200) & (grid_arr[:, :, 1] < 90) & (grid_arr[:, :, 2] < 90)).sum()
)
assert red_label > 40, red_label
assert image_ops.montage([tile_a]).size == (360, 240)

# ---------------------------------------------------------------------------
# 覆盖框：图像尺寸不变，像素只在框内变化
# ---------------------------------------------------------------------------

base = Image.new("RGB", (100, 80), (10, 20, 30))
boxed = image_ops.overlay_boxes(base, [[20, 20, 60, 50]], color=(255, 0, 0), labels=["X"])
assert boxed.size == base.size
changed = np.any(np.asarray(base) != np.asarray(boxed), axis=2)
ys, xs = np.nonzero(changed)
assert len(xs) > 0
assert xs.min() >= 20 and xs.max() <= 60, (xs.min(), xs.max())
assert ys.min() >= 20 and ys.max() <= 50, (ys.min(), ys.max())

# ---------------------------------------------------------------------------
# OPS 注册与参数解析
# ---------------------------------------------------------------------------

for op_name in ("canny", "template_match", "montage", "overlay_boxes"):
    assert op_name in image_ops.OPS, op_name

data, meta = image_ops.apply(raw, [{"op": "canny", "low": 40, "high": 120, "sigma": 1.0}])
assert (meta["width"], meta["height"]) == (120, 80), meta

import base64

needle_b64 = base64.b64encode(needle_png).decode("ascii")
data, meta = image_ops.apply(
    hay_png, [{"op": "template_match", "needle_b64": needle_b64, "region": [0, 0, 160, 120]}]
)
assert meta["results"][0]["x"] == 53 and meta["results"][0]["y"] == 31, meta
assert meta["results"][0]["score"] > 0.99, meta

data, meta = image_ops.apply(
    raw,
    [
        {
            "op": "overlay_boxes",
            "boxes": [[10, 10, 50, 40]],
            "color": [255, 0, 0],
            "labels": ["A"],
        }
    ],
)
assert (meta["width"], meta["height"]) == (120, 80), meta

print("image_ops tests OK")
