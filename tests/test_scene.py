import sys
import tempfile
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"))

from scene import SceneNode, SceneTree

t = SceneTree(max_nodes=4, max_depth=2, max_variant_depth=2)
root = t.add_root()
master = t.add_master((0, 0, 1920, 1080), (1280, 720))
assert root.depth == 0 and master.depth == 1 and t.current == master.hash
assert t.image_to_screen(master, 640, 360) == (960, 540)

crop = t.crop(master.hash, (100, 100, 300, 200))
assert crop.depth == 2 and crop.parent == master.hash
x, y = t.point_to_screen(crop.hash, 0, 0)
assert (x, y) == (150, 150), (x, y)
x, y = t.point_to_screen(crop.hash, crop.image_width - 1, crop.image_height - 1)
assert (x, y) == (448, 298), (x, y)

try:
    t.crop(crop.hash, (0, 0, 10, 10))
    raise SystemExit("depth limit not enforced")
except RuntimeError:
    pass

r = t.revert(master.hash)
assert r.hash == master.hash
r = t.revert()
assert r.hash == master.hash

for i in range(5):
    t.add_master((0, 0, 1920, 1080), (1280, 720))
assert len(t.nodes) <= 5, len(t.nodes)

path = Path(r"D:\Dev\Rust\ALE\.analysis\scene-test.json")
t.save(path)
loaded = SceneTree.load(path)
assert loaded.current == t.current and len(loaded.nodes) == len(t.nodes)
for node in loaded.nodes.values():
    assert node.kind in ("capture", "crop", "variant")
    assert isinstance(node.ops, list)

# ---------------------------------------------------------------------------
# 变体节点：同屏幕矩形、独立深度上限、旧 scene.json 兼容
# ---------------------------------------------------------------------------

v = SceneTree(max_nodes=50, max_depth=2, max_variant_depth=8)
v_root = v.add_root()
v_master = v.add_master((100, 200, 400, 300), (200, 150))
v_crop = v.crop(v_master.hash, (20, 10, 120, 70))
v_variant = v.add_variant(v_crop.hash, (100, 60), "v1.jpg", ["canny", "threshold"])
assert v_variant.kind == "variant"
assert v_variant.depth == v_crop.depth + 1
assert v_variant.parent == v_crop.hash
assert (v_variant.left, v_variant.top, v_variant.width, v_variant.height) == (
    v_crop.left,
    v_crop.top,
    v_crop.width,
    v_crop.height,
)
assert v_variant.image_width == 100 and v_variant.image_height == 60
assert v_variant.ops == ["canny", "threshold"]
assert v.point_to_screen(v_variant.hash, 0, 0) == v.point_to_screen(v_crop.hash, 0, 0)
assert v.point_to_screen(v_variant.hash, 99, 59) == v.point_to_screen(
    v_crop.hash, v_crop.image_width - 1, v_crop.image_height - 1
)
assert v.master == v_master.hash
assert v.current == v_variant.hash

chain = v_variant
for _ in range(5):
    chain = v.add_variant(chain.hash, (50, 30), "", ["gray"])
assert chain.depth == v.max_variant_depth, (chain.depth, v.max_variant_depth)
try:
    v.add_variant(chain.hash, (10, 10), "", ["gray"])
    raise SystemExit("variant depth limit not enforced")
except RuntimeError:
    pass

limited = SceneTree(max_nodes=10, max_depth=3, max_variant_depth=2)
limited_master = limited.add_master((0, 0, 100, 100), (100, 100))
limited_variant = limited.add_variant(limited_master.hash, (100, 100), "", ["gray"])
assert limited_variant.depth == 2
try:
    limited.add_variant(limited_variant.hash, (100, 100), "", ["gray"])
    raise SystemExit("variant max depth 2 not enforced")
except RuntimeError:
    pass

# 裁切和变体共用 max_variant_depth；放大过的图仍然可以再裁
crop_limited = SceneTree(max_depth=1, max_variant_depth=2)
crop_master = crop_limited.add_master((0, 0, 100, 100), (100, 100))
crop_child = crop_limited.crop(crop_master.hash, (0, 0, 50, 50))
assert crop_child.depth == 2
try:
    crop_limited.crop(crop_child.hash, (0, 0, 10, 10))
    raise SystemExit("crop depth 3 accepted with max_variant_depth 2")
except RuntimeError:
    pass

# 旧版 scene.json 没有 kind/ops 字段
with tempfile.TemporaryDirectory() as tmp:
    legacy_path = Path(tmp) / "scene.json"
    legacy = v.to_dict()
    for node_data in legacy["nodes"].values():
        node_data.pop("kind", None)
        node_data.pop("ops", None)
    legacy.pop("max_variant_depth", None)
    legacy_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    legacy_tree = SceneTree.load(legacy_path)
    assert legacy_tree.nodes, "legacy nodes lost"
    assert all(node.kind == "capture" for node in legacy_tree.nodes.values())
    assert all(node.ops == [] for node in legacy_tree.nodes.values())
    assert legacy_tree.max_variant_depth == 8
    assert SceneNode.from_dict(
        {
            "hash": "old",
            "parent": "",
            "left": 0,
            "top": 0,
            "width": 10,
            "height": 10,
            "image_width": 10,
            "image_height": 10,
            "depth": 1,
            "created": 0.0,
        }
    ).kind == "capture"

print("scene tests OK", len(t.nodes), "nodes")
