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

    def click_human(self, x, y, jitter=2, duration_ms=180) -> None:
        self.calls.append(("click", x, y, "left", 1, 0))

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


class FakeImageProcess:
    """模拟本地 sidecar 的 image 命令，返回同尺寸“处理后”图片。"""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, jpeg: bytes, ops: list[dict]) -> tuple[bytes, dict]:
        self.calls.append((jpeg, ops))
        width, height = jpeg_size(jpeg)
        names = [str(op.get("op", "")) for op in ops]
        for op in ops:
            name = str(op.get("op", ""))
            if name == "scale":
                factor = float(op.get("factor", 1.0))
                width = max(1, int(round(width * factor)))
                height = max(1, int(round(height * factor)))
            elif name == "som_boxes":
                up = int(op.get("scale_up", 2))
                width, height = width * up, height * up
            elif name == "montage":
                # 拼接图故意用和屏幕不同的宽高比，模拟 candidates 的对照图
                width, height = 600, 440
        return fake_jpeg(width, height, "processed"), {
            "width": width,
            "height": height,
            "ops": names,
        }


class SceneSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ops = FakeOps()
        self.actions = FakeActions()
        self.capture = FakeCapture()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make(
        self,
        max_depth=3,
        target_height=720,
        max_nodes=None,
        capture=None,
        max_variant_depth=8,
        image=None,
        image_port=37660,
    ):
        return SceneSession(
            self.dir,
            max_depth=max_depth,
            target_height=target_height,
            max_nodes=max_nodes,
            max_variant_depth=max_variant_depth,
            capture=capture or self.capture,
            ops=self.ops,
            actions=self.actions,
            image=image,
            image_port=image_port,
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

    def test_derived_depth_limit(self):
        # 裁切和放大共用 max_variant_depth；capture 本身算第 1 层。
        session = self.make(max_variant_depth=2)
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
        session.configure(max_depth=3, max_variant_depth=9, target_height=480)
        self.assertEqual(session.max_depth, 3)
        self.assertEqual(session.tree.max_depth, 3)
        self.assertEqual(session.max_variant_depth, 9)
        self.assertEqual(session.tree.max_variant_depth, 9)
        self.assertEqual(session.target_height, 480)

    def test_process_creates_variant_with_same_screen_rect(self):
        image = FakeImageProcess()
        session = self.make(image=image)
        master = session.capture()
        first = session.crop(master["hash"], 100, 100, 300, 200)

        data = session.process(first["hash"], [{"op": "canny", "low": 40}, {"op": "threshold"}])
        self.assertEqual(data["kind"], "variant")
        self.assertEqual(data["ops"], ["canny", "threshold"])
        self.assertEqual(data["depth"], first["depth"] + 1)
        self.assertEqual(data["screen_rect"], first["screen_rect"])
        self.assertEqual((data["width"], data["height"]), (200, 100))
        self.assertIn("processed", data["jpeg"].decode("ascii"))
        self.assertEqual(image.calls[0][1][0]["op"], "canny")
        self.assertEqual(session.tree.current, data["hash"])
        node = session.tree.nodes[data["hash"]]
        self.assertEqual(node.kind, "variant")
        self.assertEqual(node.ops, ["canny", "threshold"])
        self.assertEqual(session.tree.master, master["hash"])
        self.assertTrue((session.shots_dir / f"{data['hash']}.jpg").is_file())

        # 变体共享父图的屏幕映射
        self.assertEqual(
            session.point(data["hash"], 0, 0),
            session.point(first["hash"], 0, 0),
        )
        self.assertEqual(
            session.point(data["hash"], 199, 99),
            session.point(first["hash"], 199, 99),
        )

        # 变体持久化后 kind/ops 仍在
        reloaded = self.make(image=image)
        node = reloaded.tree.nodes[data["hash"]]
        self.assertEqual(node.kind, "variant")
        self.assertEqual(node.ops, ["canny", "threshold"])

    def test_crop_and_process_share_variant_limit(self):
        image = FakeImageProcess()
        session = self.make(max_depth=2, max_variant_depth=4, image=image)
        master = session.capture()
        first = session.crop(master["hash"], 0, 0, 200, 150)
        self.assertEqual(first["depth"], 2)
        variant = session.process(first["hash"], [{"op": "gray"}])
        self.assertEqual(variant["depth"], 3)
        variant = session.process(variant["hash"], [{"op": "invert"}])
        self.assertEqual(variant["depth"], 4)
        with self.assertRaises(RuntimeError):
            session.process(variant["hash"], [{"op": "gray"}])

        # 裁切走同一个上限，不再被更小的 max_depth 卡住
        with self.assertRaises(RuntimeError):
            session.crop(variant["hash"], 0, 0, 10, 10)
        self.assertEqual(session.crop(first["hash"], 0, 0, 10, 10)["depth"], 3)

    def test_crop_after_enlarging_is_allowed(self):
        """放大/增强过的图还能继续裁——这就是“截图深度超过上限 3”卡住的地方。"""
        session = self.make(max_depth=3, max_variant_depth=8, image=FakeImageProcess())
        master = session.capture()
        zoomed = session.crop(master["hash"], 0, 0, 400, 300)
        self.assertEqual(zoomed["depth"], 2)
        bigger = session.process(zoomed["hash"], [{"op": "scale", "factor": 3}])
        self.assertEqual(bigger["depth"], 3)
        hint = session.crop(bigger["hash"], 10, 10, 200, 80)
        self.assertEqual(hint["depth"], 4)
        self.assertEqual(session.crop(hint["hash"], 5, 5, 100, 40)["depth"], 5)

    def test_process_uses_local_sidecar_socket(self):
        import base64
        import json
        import socket
        import threading

        received: dict = {}
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = int(server.getsockname()[1])

        def handle() -> None:
            conn, _addr = server.accept()
            try:
                buffer = b""
                while b"\n" not in buffer:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buffer += chunk
                request = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
                received["request"] = request
                width, height = jpeg_size(base64.b64decode(request["image_b64"]))
                reply = {
                    "ok": True,
                    "image_b64": base64.b64encode(fake_jpeg(width, height, "socket")).decode(),
                    "meta": {
                        "width": width,
                        "height": height,
                        "ops": [op.get("op") for op in request["ops"]],
                    },
                }
                conn.sendall(json.dumps(reply).encode("utf-8") + b"\n")
            finally:
                conn.close()

        thread = threading.Thread(target=handle, daemon=True)
        thread.start()
        try:
            session = self.make(image_port=port)
            master = session.capture()
            data = session.process(master["hash"], [{"op": "gray"}])
        finally:
            thread.join(timeout=3)
            server.close()

        self.assertEqual(received["request"]["cmd"], "image")
        self.assertEqual(received["request"]["ops"], [{"op": "gray"}])
        self.assertEqual(
            jpeg_size(base64.b64decode(received["request"]["image_b64"])), (1280, 720)
        )
        self.assertEqual(data["kind"], "variant")
        self.assertEqual(data["ops"], ["gray"])
        self.assertIn("socket", data["jpeg"].decode("ascii"))

    def test_process_rejects_bad_ops(self):
        session = self.make(image=FakeImageProcess())
        master = session.capture()
        for value in ([], "gray", [{}], [{"name": "gray"}]):
            with self.assertRaises(RuntimeError):
                session.process(master["hash"], value)
        with self.assertRaises(RuntimeError):
            session.process("missing", [{"op": "gray"}])

    def test_loads_legacy_scene_without_kind_and_ops(self):
        import json

        session = self.make()
        master = session.capture()
        first = session.crop(master["hash"], 10, 10, 110, 110)
        data = json.loads((self.dir / "scene.json").read_text(encoding="utf-8"))
        for node_data in data["nodes"].values():
            node_data.pop("kind", None)
            node_data.pop("ops", None)
        data.pop("max_variant_depth", None)
        (self.dir / "scene.json").write_text(json.dumps(data), encoding="utf-8")

        reloaded = self.make(max_variant_depth=8)
        self.assertEqual(reloaded.tree.nodes[master["hash"]].kind, "capture")
        self.assertEqual(reloaded.tree.nodes[first["hash"]].kind, "capture")
        self.assertEqual(reloaded.tree.nodes[first["hash"]].ops, [])
        self.assertEqual(reloaded.tree.max_variant_depth, 8)


class MousePrimitiveTests(unittest.TestCase):
    """用桩替换 SendInput，只验证标志位和参数，不移动真实鼠标。"""

    def setUp(self) -> None:
        import actions

        self.actions = actions
        self.events: list[tuple] = []
        self._original_mouse = actions._mouse
        self._original_move = actions.move_mouse
        self._original_absolute = actions._absolute
        actions._mouse = lambda dx, dy, flags, data=0: self.events.append(
            ("mouse", dx, dy, flags, data)
        )
        actions.move_mouse = lambda x, y: self.events.append(("move", x, y))
        actions._absolute = lambda x, y: (int(x), int(y))
        actions._HELD_MOUSE.clear()

    def tearDown(self) -> None:
        self.actions._mouse = self._original_mouse
        self.actions.move_mouse = self._original_move
        self.actions._absolute = self._original_absolute
        self.actions._HELD_MOUSE.clear()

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

    def test_drag_path_presses_once_and_ends_exactly(self):
        actions = self.actions
        points = [(10, 10), (50, 20), (90, 60)]
        actions.drag_path(points, duration_ms=100)
        downs = [e for e in self.events if e[0] == "mouse" and e[3] == actions.MOUSEEVENTF_LEFTDOWN]
        ups = [e for e in self.events if e[0] == "mouse" and e[3] == actions.MOUSEEVENTF_LEFTUP]
        moves = [e[1:] for e in self.events if e[0] == "move"]
        self.assertEqual(len(downs), 1)
        self.assertEqual(len(ups), 1)
        self.assertGreaterEqual(len(moves), 3)
        self.assertEqual(moves[0], (10, 10))
        self.assertEqual(moves[-1], (90, 60))
        self.assertTrue(any(x > 50 and y > 10 for x, y in moves), moves)
        with self.assertRaises(ValueError):
            actions.drag_path([(0, 0)])
        with self.assertRaises(ValueError):
            actions.drag_path([(0, 0), (1, 1)], duration_ms=10)

    def test_bezier_points_start_end_and_arc(self):
        actions = self.actions
        points = actions.bezier_points(0, 0, 100, 0, control_offset=-40, steps=10)
        self.assertEqual(points[0], (0, 0))
        self.assertEqual(points[-1], (100, 0))
        self.assertEqual(len(points), 11)
        middle = points[5]
        self.assertNotEqual(middle[1], 0)
        self.assertLess(middle[1], 0)
        self.assertEqual(actions.bezier_points(3, 7, 3, 7, steps=1), [(3, 7), (3, 7)])

    def test_drag_smooth_overshoots_then_returns(self):
        actions = self.actions
        actions.drag_smooth(0, 0, 100, 0, duration_ms=100, overshoot_px=30)
        moves = [e[1:] for e in self.events if e[0] == "move"]
        downs = [e for e in self.events if e[0] == "mouse" and e[3] == actions.MOUSEEVENTF_LEFTDOWN]
        ups = [e for e in self.events if e[0] == "mouse" and e[3] == actions.MOUSEEVENTF_LEFTUP]
        self.assertEqual(len(downs), 1)
        self.assertEqual(len(ups), 1)
        self.assertTrue(any(x > 100 for x, _y in moves), moves)
        self.assertEqual(moves[-1], (100, 0))

    def test_mouse_hold_and_release_flags(self):
        actions = self.actions
        actions.mouse_hold(11, 22, button="right")
        self.assertIn(("move", 11, 22), self.events)
        self.assertEqual(self.events[-1][3], actions.MOUSEEVENTF_RIGHTDOWN)
        self.assertIn("right", actions._HELD_MOUSE)

        self.events.clear()
        actions.mouse_release("right")
        self.assertEqual(self.events, [("mouse", 0, 0, actions.MOUSEEVENTF_RIGHTUP, 0)])
        self.assertNotIn("right", actions._HELD_MOUSE)
        with self.assertRaises(ValueError):
            actions.mouse_hold(0, 0, button="wheel")
        with self.assertRaises(ValueError):
            actions.mouse_release("wheel")


class CoordinateGuardTests(unittest.TestCase):
    """坐标换算的两道护栏：变形图不许点、算出屏幕外的坐标不许点。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.session = SceneSession(
            self.dir,
            max_depth=3,
            target_height=720,
            max_variant_depth=8,
            capture=FakeCapture(),
            ops=FakeOps(),
            actions=FakeActions(),
            image=FakeImageProcess(),
            image_port=37660,
        )
        self.master = self.session.capture()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_click_rejects_distorted_variant(self):
        node = self.session.tree.nodes[self.master["hash"]]
        # 模拟 candidates 那种拼接图：图片宽高比和屏幕矩形不一致
        node.image_width, node.image_height = 600, 440
        with self.assertRaises(RuntimeError) as ctx:
            self.session.click(self.master["hash"], 10, 10)
        self.assertIn("拼接", str(ctx.exception))

    def test_click_rejects_off_screen_point(self):
        original = SceneSession.__dict__["_virtual_screen"]
        SceneSession._virtual_screen = staticmethod(lambda: (0, 0, 10, 10))
        try:
            with self.assertRaises(RuntimeError) as ctx:
                self.session.click(self.master["hash"], 640, 360)
        finally:
            SceneSession._virtual_screen = original
        self.assertIn("不在屏幕范围", str(ctx.exception))

    def test_normal_click_still_works(self):
        result = self.session.click(self.master["hash"], 640, 360)
        self.assertEqual(list(result["screen"]), [960, 540])

    def test_mark_rejects_distorted_variant(self):
        # montage 这类拼接图的宽高比和屏幕矩形不一致，在它上面编号等于乱点
        montage = self.session.process(self.master["hash"], [{"op": "montage"}])
        with self.assertRaises(RuntimeError) as ctx:
            self.session.mark(montage["hash"], [[10, 10, 40, 40]])
        self.assertIn("拼接", str(ctx.exception))
        self.assertIn("编号", str(ctx.exception))

    def test_mark_center_maps_to_screen(self):
        data = self.session.mark(self.master["hash"], [[100, 100, 140, 140]])
        marks = data["marks"]
        self.assertEqual(len(marks), 1)
        # som_boxes 把图放大两倍再编号，中心点 240,240 对 1920x1080 屏幕就是 180,180
        self.assertEqual(marks[0]["screen"], [180, 180])
        self.assertEqual(marks[0]["n"], 1)
        self.assertEqual(marks[0]["box"], [100, 100, 140, 140])

    def test_mark_never_sends_an_oversized_image(self):
        # 3 倍编号图是 3840x2160；模型会按 1920x1080 读数，坐标点到一半的位置
        data = self.session.mark(self.master["hash"], [[100, 100, 140, 140]], scale_up=3)
        self.assertLessEqual(max(data["width"], data["height"]), 1280)
        # 压回 1280 之后，编号中心对应的屏幕点不能变
        self.assertEqual(data["marks"][0]["screen"], [180, 180])

    def test_process_caps_oversized_variants(self):
        data = self.session.process(self.master["hash"], [{"op": "scale", "factor": 3}])
        self.assertLessEqual(max(data["width"], data["height"]), 1280)


if __name__ == "__main__":
    unittest.main(verbosity=2)
