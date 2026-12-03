import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"))
from scene import SceneTree

t = SceneTree(max_nodes=50, max_depth=3, max_variant_depth=8)
root = t.add_root()
master = t.add_master((0, 0, 1920, 1080), (1280, 720))
assert t.image_to_screen(master, 0, 0) == (0, 0)
assert t.image_to_screen(master, 640, 360) == (960, 540)
assert t.image_to_screen(master, 1279, 719) == (1918, 1078)

crop = t.crop(master.hash, (200, 100, 600, 400))
assert crop.screen_rect() if hasattr(crop, "screen_rect") else True
assert (crop.left, crop.top) == (300, 150)
assert t.image_to_screen(crop, 0, 0) == (300, 150)
assert t.image_to_screen(crop, crop.image_width - 1, crop.image_height - 1) == (crop.left + crop.width - 1, crop.top + crop.height - 1)

variant = t.add_variant(crop.hash, (800, 600), "v.jpg", ["scale"])
assert (variant.width, variant.height) == (crop.width, crop.height)
assert t.image_to_screen(variant, 0, 0) == (300, 150)
assert t.image_to_screen(variant, variant.image_width - 1, variant.image_height - 1) == (variant.left + variant.width - 1, variant.top + variant.height - 1)
# mark 中心：裁切框中心 * 放大 2
cx, cy = (200 + 600) / 2 * 2, (100 + 400) / 2 * 2
assert t.image_to_screen(variant, cx, cy) == t.image_to_screen(crop, 400, 250)

# 深度：裁切受 max_depth，变体不受
for i in range(5):
    variant = t.add_variant(variant.hash, (800, 600), f"v{i}.jpg", ["scale"])
try:
    t.add_variant(variant.hash, (800, 600), "vx.jpg", ["scale"])
    raise SystemExit("variant depth not enforced")
except RuntimeError:
    pass

t.save(Path(r"D:\Dev\Rust\ALE\.analysis\mapping.json"))
loaded = SceneTree.load(Path(r"D:\Dev\Rust\ALE\.analysis\mapping.json"))
assert len(loaded.nodes) == len(t.nodes)
print("mapping tests OK", len(t.nodes), "nodes")
