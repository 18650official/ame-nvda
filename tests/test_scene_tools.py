# -*- coding: utf-8 -*-
"""场景工具测试：不需要 wx/NVDA。

运行：python tests\\test_scene_tools.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"
sys.path.insert(0, str(PKG))

from scene_tools import SceneSession  # noqa: E402


def fake_jpeg(width: int, height: int, tag: str = "img") -> bytes:
    return f"JPEG:{int(width)}x{int(height)}:{tag}".encode("ascii")


def jpeg_size(jpeg: bytes) -> tuple[int, int]:
    value = jpeg.decode("ascii").split(":")[1]
    width, height = value.split("x")
    return int(width), int(height)


class FakeOps:
    """用字符串头模拟 JPEG 尺寸，避免依赖 wx/Pillow。"""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def size(self, jpeg: bytes) -> tuple[int, int]:
        self.calls.append(("size",))
        return jpeg_size(jpeg)

    def scale_to_height(self, jpeg: bytes, height: int) -> tuple[bytes, tuple[int, int]]:
        width, current = jpeg_size(jpeg)
        new_width = max(1, int(round(width * height / current)))
        self.calls.append(("scale", new_width, int(height)))
        return fake_jpeg(new_width, height, "scaled"), (new_width, int(height))

    def crop(
        self, jpeg: bytes, x1: int, y1: int, x2: int, y2: int
    ) -> tuple[bytes, tuple[int, int]]:
        self.calls.append(("crop", x1, y1, x2, y2))
        width, height = x2 - x1, y2 - y1
        return fake_jpeg(width, height, "crop"), (width, height)


class FakeActions:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def mouse_click(self, x, y, button="left", count=1, hold_ms=0) -> None:
        self.calls.append(("click", x, y, button, count, hold_ms))

    def mouse_drag(self, x1, y1, x2, y2, duration_ms=500) -> None:
        self.calls.append(("drag", x1, y1, x2, y2, duration_ms))

    def mouse_scroll(self, x, y, clicks) -> None:
        self.calls.append(("scroll", x, y, clicks))


class FakeCapture:
    def __init__(self, jpeg=None, rect=(0, 0, 1920, 1080), size=(1280, 720)) -> None:
        self.jpeg = jpeg or fake_jpeg(size[0], size[1])
        self.rect = rect
        self.size = size
        self.scopes: list[str] = []

    def __call__(self, scope="screen"):
        self.scopes.append(scope)
        return self.jpeg, self.rect, self.size


class SceneSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ops = FakeOps()
        self.actions = FakeActions()
        self.capture = FakeCapture()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make(self, max_depth=3, target_height=720, max_nodes=None, capture=None):
        return SceneSession(
            self.dir,
            max_depth=max_depth,
            target_height=target_height,
            max_nodes=max_nodes,
            capture=capture or self.capture,
            ops=self.ops,
            actions=self.actions,
        )

    # ------------------------------------------------------------------

    def test_capture_crop_point_two_levels(self):
        session = self.make()
        master = session.capture()
        self.assertEqual((master["width"], master["height"]), (1280, 720))
        self.assertEqual(master["screen_rect"], [0, 0, 1920, 1080])
        self.assertEqual(master["depth"], 1)
        self.assertTrue(master["jpeg"].startswith(b"JPEG:1280x720"))
        self.assertEqual(session.point(master["hash"], 640, 360), (960, 540))

        first = session.crop(master["hash"], 100, 100, 300, 200)
        self.assertEqual((first["width"], first["height"]), (200, 100))
        self.assertEqual(first["screen_rect"], [150, 150, 299, 149])
        self.assertEqual(session.point(first["hash"], 0, 0), (150, 150))
        self.assertEqual(session.point(first["hash"], 10, 10), (165, 165))

        second = session.crop(first["hash"], 10, 10, 60, 40)
        self.assertEqual((second["width"], second["height"]), (50, 30))
        self.assertEqual(second["screen_rect"], [165, 165, 74, 44])
        self.assertEqual(session.point(second["hash"], 0, 0), (165, 165))
        self.assertEqual(session.point(second["hash"], 25, 15), (202, 187))
        self.assertEqual(session.point(second["hash"], 49, 29), (238, 208))

        self.assertTrue((self.dir / "scene.json").is_file())
        self.assertEqual(len(list((self.dir / "shots").glob("*.jpg"))), 3)

    def test_depth_limit(self):
        session = self.make(max_depth=2)
        master = session.capture()
        first = session.crop(master["hash"], 0, 0, 100, 100)
        with self.assertRaises(RuntimeError):
            session.crop(first["hash"], 0, 0, 10, 10)
        self.assertEqual(len(list(session.shots_dir.glob("*.jpg"))), 2)

    def test_revert(self):
        session = self.make()
        master = session.capture()
        first = session.crop(master["hash"], 0, 0, 100, 100)
        second = session.crop(first["hash"], 0, 0, 50, 50)
        self.assertEqual(session.tree.current, second["hash"])

        back = session.revert()
        self.assertEqual(back["hash"], first["hash"])
        back = session.revert()
        self.assertEqual(back["hash"], master["hash"])
        again = session.revert(second["hash"])
        self.assertEqual(again["hash"], second["hash"])
        self.assertTrue(again["jpeg"])
        with self.assertRaises(RuntimeError):
            session.revert("missing")

    def test_file_cleanup_after_eviction(self):
        session = self.make(max_nodes=2)
        captured: list[str] = []
        for _ in range(4):
            data = session.capture()
            captured.append(data["hash"])
            files = {path.name for path in session.shots_dir.glob("*.jpg")}
            referenced = {node.file for node in session.tree.nodes.values() if node.file}
            self.assertEqual(files, referenced)
            self.assertLessEqual(len(files), 2)
        remaining = {path.name for path in session.shots_dir.glob("*.jpg")}
        self.assertNotIn(f"{captured[0]}.jpg", remaining)
        self.assertIn(f"{captured[-1]}.jpg", remaining)

    def test_click_mapping_resets_to_master_and_persists(self):
        session = self.make()
        master = session.capture()
        first = session.crop(master["hash"], 100, 100, 300, 200)

        result = session.click(first["hash"], 10, 10)
        self.assertEqual(self.actions.calls, [("click", 165, 165, "left", 1, 0)])
        self.assertEqual(result["screen"], [165, 165])
        self.assertEqual(session.tree.current, master["hash"])
        self.assertIn(first["hash"], session.stale)
        self.assertTrue(result["stale"])

        reloaded = self.make()
        self.assertEqual(reloaded.tree.current, master["hash"])
        self.assertIn(first["hash"], reloaded.stale)

    def test_click_options_and_limits(self):
        session = self.make()
        master = session.capture()
        session.click(master["hash"], 0, 0, button="right", count=3, hold_ms=1200)
        session.click(master["hash"], 100, 100, button="middle", count=2)
        self.assertEqual(self.actions.calls[0], ("click", 0, 0, "right", 3, 1200))
        self.assertEqual(self.actions.calls[1], ("click", 150, 150, "middle", 2, 0))
        for kwargs in ({"count": 4}, {"count": 0}, {"button": "wheel"}, {"hold_ms": 10001}):
            with self.assertRaises(RuntimeError):
                session.click(master["hash"], 0, 0, **kwargs)

    def test_drag_and_scroll_mapping(self):
        session = self.make()
        master = session.capture()
        first = session.crop(master["hash"], 100, 100, 300, 200)

        session.drag(first["hash"], 0, 0, 50, 30, duration_ms=300)
        self.assertEqual(self.actions.calls[0], ("drag", 150, 150, 225, 195, 300))

        session.scroll(first["hash"], 10, 10, -3)
        self.assertEqual(self.actions.calls[1], ("scroll", 165, 165, -3))

        with self.assertRaises(RuntimeError):
            session.scroll(first["hash"], 0, 0, 0)
        with self.assertRaises(RuntimeError):
            session.scroll(first["hash"], 0, 0, 21)

    def test_capture_scales_to_target_height(self):
        big = FakeCapture(jpeg=fake_jpeg(1920, 1080), size=(1920, 1080))
        session = self.make(target_height=720, capture=big)
        data = session.capture()
        self.assertEqual((data["width"], data["height"]), (1280, 720))
        self.assertIn("scaled", data["jpeg"].decode("ascii"))
        self.assertEqual(data["screen_rect"], [0, 0, 1920, 1080])
        self.assertEqual(session.point(data["hash"], 640, 360), (960, 540))

        small = FakeCapture(jpeg=fake_jpeg(400, 200), size=(400, 200))
        session._capture_callable = small
        kept = session.capture()
        self.assertEqual((kept["width"], kept["height"]), (400, 200))

    def test_loads_existing_scene(self):
        session = self.make()
        master = session.capture()
        first = session.crop(master["hash"], 10, 10, 110, 110)

        loaded = self.make()
        self.assertEqual(loaded.tree.master, master["hash"])
        self.assertEqual(loaded.tree.current, first["hash"])
        back = loaded.revert()
        self.assertEqual(back["hash"], master["hash"])
        self.assertTrue(back["jpeg"])
        self.assertEqual(loaded.point(master["hash"], 0, 0), (0, 0))

    def test_invalid_hash_and_bounds(self):
        session = self.make()
        with self.assertRaises(RuntimeError):
            session.crop("missing", 0, 0, 10, 10)
        master = session.capture()
        with self.assertRaises(RuntimeError):
            session.crop(master["hash"], 0, 0, 99999, 10)
        with self.assertRaises(RuntimeError):
            session.click("missing", 0, 0)

    def test_configure_updates_depth(self):
        session = self.make(max_depth=2)
        session.configure(max_depth=3, target_height=480)
        self.assertEqual(session.max_depth, 3)
        self.assertEqual(session.tree.max_depth, 3)
        self.assertEqual(session.target_height, 480)


class MousePrimitiveTests(unittest.TestCase):
    """用桩替换 SendInput，只验证标志位和参数，不移动真实鼠标。"""

    def setUp(self) -> None:
        import actions

        self.actions = actions
        self.events: list[tuple] = []
        self._original_mouse = actions._mouse
        self._original_move = actions.move_mouse
        actions._mouse = lambda dx, dy, flags, data=0: self.events.append(
            ("mouse", dx, dy, flags, data)
        )
        actions.move_mouse = lambda x, y: self.events.append(("move", x, y))

    def tearDown(self) -> None:
        self.actions._mouse = self._original_mouse
        self.actions.move_mouse = self._original_move

    def test_mouse_click_flags_and_limits(self):
        actions = self.actions
        actions.mouse_click(10, 20, button="right", count=2)
        self.assertEqual(self.events[0], ("move", 10, 20))
        flags = [event[3] for event in self.events if event[0] == "mouse"]
        self.assertEqual(
            flags,
            [
                actions.MOUSEEVENTF_RIGHTDOWN,
                actions.MOUSEEVENTF_RIGHTUP,
                actions.MOUSEEVENTF_RIGHTDOWN,
                actions.MOUSEEVENTF_RIGHTUP,
            ],
        )
        for kwargs in ({"count": 4}, {"count": 0}, {"hold_ms": 10001}):
            with self.assertRaises(ValueError):
                actions.mouse_click(0, 0, **kwargs)

    def test_mouse_click_hold_keeps_button_down(self):
        self.actions.mouse_click(0, 0, hold_ms=5)
        self.assertEqual([event[0] for event in self.events], ["move", "mouse", "mouse"])

    def test_mouse_drag_presses_and_releases_once(self):
        actions = self.actions
        actions.mouse_drag(0, 0, 100, 50, duration_ms=50)
        downs = [e for e in self.events if e[0] == "mouse" and e[3] == actions.MOUSEEVENTF_LEFTDOWN]
        ups = [e for e in self.events if e[0] == "mouse" and e[3] == actions.MOUSEEVENTF_LEFTUP]
        moves = [
            e for e in self.events if e[0] == "mouse" and e[3] & actions.MOUSEEVENTF_MOVE
        ]
        self.assertEqual(len(downs), 1)
        self.assertEqual(len(ups), 1)
        self.assertGreaterEqual(len(moves), 2)
        with self.assertRaises(ValueError):
            actions.mouse_drag(0, 0, 1, 1, duration_ms=10)

    def test_mouse_scroll_uses_wheel_delta(self):
        actions = self.actions
        actions.mouse_scroll(3, 4, 2)
        wheels = [e for e in self.events if e[0] == "mouse" and e[3] == actions.MOUSEEVENTF_WHEEL]
        self.assertEqual([event[4] for event in wheels], [120, 120])
        self.events.clear()
        actions.mouse_scroll(3, 4, -1)
        self.assertEqual(self.events[-1][4], -120)
        with self.assertRaises(ValueError):
            actions.mouse_scroll(0, 0, 21)


if __name__ == "__main__":
    unittest.main(verbosity=2)
