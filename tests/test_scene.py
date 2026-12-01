import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"))

from scene import SceneTree

t = SceneTree(max_nodes=4, max_depth=2)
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
print("scene tests OK", len(t.nodes), "nodes")
