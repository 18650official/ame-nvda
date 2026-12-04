"""回归：截图类工具必须能返回 (json, jpeg)，不能再漏 `self.` 变成 NameError。

tools.py 在 NVDA 里运行，直接导入会拉进 wx/api 等模块，所以这里先把依赖
替换成桩模块，只为验证工具方法本身的调用链。
"""

import sys
import types
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

_saved_modules = {_name: sys.modules.get(_name) for _name in ("actions", "screen", "tree")}
try:
    for _name in ("actions", "screen", "tree"):
        _module = types.ModuleType(_name)
        _module.__getattr__ = lambda attr: (lambda *a, **k: None)  # type: ignore[attr-defined]
        sys.modules[_name] = _module
    import tools  # noqa: E402
finally:
    # 别把桩模块留在 sys.modules 里，否则会污染同一进程里的其它测试。
    for _name, _module in _saved_modules.items():
        if _module is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _module


class FakeScene:
    """只实现被调用的方法，返回和真实场景同形状的字典。"""

    def mark(self, hash, boxes, scale_up=2):
        return {
            "hash": "h-mark",
            "width": 120,
            "height": 60,
            "marks": [{"n": 1, "x": 10, "y": 12}],
            "ops": ["som_boxes"],
        }

    def candidates(self, hash, max_n=6):
        return {"hash": "h-cand", "width": 120, "height": 60, "marks": []}

    def crop(self, hash, x1, y1, x2, y2):
        return {"hash": "h-crop", "width": x2 - x1, "height": y2 - y1}

    def process(self, hash, ops):
        return {
            "hash": "h-proc",
            "width": 240,
            "height": 120,
            "screen_rect": [0, 0, 100, 50],
            "ops": ["scale"],
        }


class FakePlugin:
    captcha_mode = False

    def __init__(self):
        self.scene_marks = {}


def _check(name, output, image):
    assert isinstance(output, str), (name, output)
    assert '"ok": true' in output, (name, output)
    assert image is None or isinstance(image, bytes), (name, type(image))


def test_captcha_tools_return_payload():
    runner = tools.ToolRunner(FakePlugin(), FakeScene())

    _check("mark_scene", *runner.tool_mark_scene({"hash": "h", "boxes": [[0, 0, 10, 10]]}))
    _check("captcha_candidates", *runner.tool_captcha_candidates({"hash": "h", "max_n": 4}))
    _check(
        "captcha_zoom",
        *runner.tool_captcha_zoom(
            {"hash": "h", "x1": 0, "y1": 0, "x2": 40, "y2": 20, "factor": 3}
        ),
    )
    _check(
        "process_scene",
        *runner.tool_process_scene({"hash": "h", "ops": [{"op": "scale", "factor": 2}]}),
    )


def test_mark_scene_records_marks_on_plugin():
    """mark_scene 写进 plugin.scene_marks，click_mark 才能按编号点。"""
    plugin = FakePlugin()
    runner = tools.ToolRunner(plugin, FakeScene())
    runner.tool_mark_scene({"hash": "h2", "boxes": [[0, 0, 10, 10]]})
    assert "h-mark" in plugin.scene_marks, plugin.scene_marks
    assert plugin.scene_marks["h-mark"][0]["x"] == 10


class ClickScene(FakeScene):
    """点击类工具用：记下换算后的图片坐标。"""

    def __init__(self):
        self.clicks = []
        self.tree = types.SimpleNamespace(nodes={})

    def _node(self, hash):
        return types.SimpleNamespace(
            hash=hash, image_width=1280, image_height=720, left=0, top=0, width=1920, height=1080
        )

    def _check_point(self, node, x, y):
        return None

    def click(self, hash, x, y, **kwargs):
        self.clicks.append((x, y))
        return {"ok": True, "screen": [int(round(x * 1.5)), int(round(y * 1.5))], "hash": hash}

    def capture(self, scope="screen"):
        return {"hash": "h-cap", "width": 1280, "height": 720, "screen_rect": [0, 0, 1920, 1080]}


def _click_runner():
    plugin = FakePlugin()
    # 编号图是放大过的：图片坐标 100,200 对应的屏幕坐标是 150,300
    plugin.scene_marks["m"] = [
        {"n": 1, "x": 100, "y": 200, "screen": [150, 300]},
        {"n": 2, "x": 400, "y": 200, "screen": [600, 300]},
    ]
    scene = ClickScene()
    return tools.ToolRunner(plugin, scene), scene


def test_click_sequence_accepts_mark_numbers():
    runner, scene = _click_runner()
    runner.tool_click_sequence({"hash": "m", "points": [2, 1], "delay_ms": 150})
    assert scene.clicks == [(400.0, 200.0), (100.0, 200.0)], scene.clicks


def test_click_sequence_accepts_mark_screen_coordinates():
    """规则 58 让模型拿 marks 的 screen 坐标去点：不能当成图片像素直接换算。"""
    runner, scene = _click_runner()
    runner.tool_click_sequence({"hash": "m", "points": [[150, 300]], "delay_ms": 150})
    assert scene.clicks == [(100.0, 200.0)], scene.clicks


def test_click_sequence_keeps_plain_image_points():
    runner, scene = _click_runner()
    runner.tool_click_sequence({"hash": "m", "points": [[11, 22]], "delay_ms": 150})
    assert scene.clicks == [(11.0, 22.0)], scene.clicks


def test_process_scene_refuses_crop():
    """裁切会把图改小、屏幕矩形没变，坐标会被放大好几倍，必须在工具层拦住。"""
    runner = tools.ToolRunner(FakePlugin(), FakeScene())
    try:
        runner.tool_process_scene(
            {"hash": "h", "ops": [{"op": "crop", "x1": 0, "y1": 0, "x2": 10, "y2": 10}]}
        )
    except Exception as exc:  # noqa: BLE001
        assert "crop_scene" in str(exc), str(exc)
    else:
        raise AssertionError("process_scene 不应该接受 crop")


def test_capture_scene_brings_the_tree_with_it():
    """截图和控件树必须一起给：按钮位置从树里拿，比在图上估靠谱。"""
    runner = tools.ToolRunner(FakePlugin(), ClickScene())
    runner.tool_read_tree = lambda args: "按钮 确定 [960,700,80,32]"
    output, image = runner.tool_capture_scene({"scope": "screen"})
    assert '"tree"' in output, output
    assert "确定" in output, output
    assert image is None or isinstance(image, bytes)


class CaptchaScene:
    """read_captcha 用：记下裁切参数，图片处理直接返回假数据。"""

    def __init__(self):
        self.crops = []
        self.tree = types.SimpleNamespace(nodes={})

    def image(self, hash):
        return {"jpeg": b"img", "width": 200, "height": 100}

    def crop(self, hash, x1, y1, x2, y2):
        self.crops.append((x1, y1, x2, y2))
        return {"jpeg": b"img", "width": x2 - x1, "height": y2 - y1}

    def image_size(self, hash):
        return (200, 100)

    def apply_image(self, jpeg, ops):
        return b"processed", {}


def _captcha_runner(reads):
    scene = CaptchaScene()
    runner = tools.ToolRunner(FakePlugin(), scene)
    queue = list(reads)

    def fake_vision(jpeg, prompt, max_tokens=40):
        item = queue.pop(0)
        if isinstance(item, tuple) and len(item) == 4:
            return item
        if isinstance(item, tuple):
            return item[0], item[1], [], "fake-vision"
        return item, 0, [], "fake-vision"

    runner._vision_text = fake_vision
    return runner, scene


def test_read_captcha_pads_the_box_before_reading():
    runner, scene = _captcha_runner(["3FC6", "3FC6", "3FC6", "3FC6"])
    runner.tool_read_captcha({"hash": "h", "x1": 40, "y1": 10, "x2": 80, "y2": 30, "count": 4})
    x1, y1, x2, y2 = scene.crops[0]
    # 左右各留 30%（至少 24），上下各留 30%（至少 18）
    assert x1 == 16 and x2 == 104, scene.crops
    assert y1 == 0 and y2 == 48, scene.crops


class CropScene(CaptchaScene):
    """模型先 crop_scene 再 read_captcha 的情形：应从父图重新裁一圈。"""

    def __init__(self):
        super().__init__()
        parent = types.SimpleNamespace(
            hash="cap", parent="root", kind="capture",
            left=0, top=0, width=1920, height=1080, image_width=1280, image_height=720,
        )
        node = types.SimpleNamespace(
            hash="crop", parent="cap", kind="crop",
            left=1422, top=692, width=167, height=55, image_width=112, image_height=37,
        )
        self.tree = types.SimpleNamespace(nodes={"cap": parent, "crop": node})

    def _node(self, hash):
        return self.tree.nodes[hash]


def test_read_captcha_recrops_a_tight_crop_with_margin():
    scene = CropScene()
    runner = tools.ToolRunner(FakePlugin(), scene)
    queue = ["3FC6", "3FC6", "3FC6", "3FC6"]
    runner._vision_text = lambda jpeg, prompt, max_tokens=40: (queue.pop(0), 3, [], "fake-vision")
    runner.tool_read_captcha({"hash": "crop", "count": 4})
    assert scene.crops, "应该从父图重新裁，而不是直接用切窄的 crop"
    x1, y1, x2, y2 = scene.crops[0]
    assert (x1, y1) < (948, 461), (x1, y1)
    assert (x2, y2) > (1059, 498), (x2, y2)


def test_read_captcha_tie_uses_the_original_read():
    """平票时不要刷新：用原图那一票补齐（用户 2026-12-04 的要求）。"""
    runner, _scene = _captcha_runner(["3FC6", "3FCG", "3FC6", "3FCG"])
    data = runner.tool_read_captcha({"hash": "h", "count": 4})
    assert data["text"] == "3FC6", data
    assert data["tie"] is True
    assert data["conflict"] is False


def test_read_captcha_majority_needs_no_review():
    runner, _scene = _captcha_runner(["3FC6", "3FC6", "3AC6", "3FC6"])
    data = runner.tool_read_captcha({"hash": "h", "count": 4})
    assert data["text"] == "3FC6", data
    assert data["conflict"] is False


def test_read_captcha_prefers_the_most_confident_channel():
    """每个通道都报 1-5 的把握时，按把握分最高的一票，不按票数。"""
    runner, _scene = _captcha_runner(
        [("3AC6", 5), ("3FC6", 2), ("3FC6", 3), ("3AC6", 4)]
    )
    data = runner.tool_read_captcha({"hash": "h", "count": 4})
    assert data["text"] == "3AC6", data
    assert data["scores"]["原图"] == 5


def test_read_captcha_confidence_tie_uses_the_original():
    runner, _scene = _captcha_runner(
        [("3FC6", 5), ("3AC6", 5), ("3AC6", 4), ("3AC6", 4)]
    )
    data = runner.tool_read_captcha({"hash": "h", "count": 4})
    assert data["text"] == "3FC6", data
    assert data["tie"] is True


def test_parse_captcha_answer():
    assert tools.parse_captcha_answer("3AC6 4")[0:2] == ("3AC6", 4)
    assert tools.parse_captcha_answer("3AC6（置信度：5）")[0:2] == ("3AC6", 5)
    assert tools.parse_captcha_answer("3AC6")[0:2] == ("3AC6", 0)
    text, conf, chips = tools.parse_captcha_answer("3 5\nA 4\nC 4\n6 4")
    assert text == "3AC6"
    assert conf == 4
    assert chips[1] == ("A", 4)


def test_read_captcha_per_character_confidence():
    """逐字把握：第二个字 4+4 打平，回原图的 A，最终 3AC6。"""
    runner, _scene = _captcha_runner(
        [
            ("3AC6", 4, [("3", 4), ("A", 4), ("C", 4), ("6", 4)], "m"),
            ("3FC6", 4, [("3", 4), ("F", 4), ("C", 5), ("6", 5)], "m"),
            ("3FC6", 5, [("3", 5), ("F", 4), ("C", 5), ("6", 5)], "m"),
            ("3AC6", 4, [("3", 4), ("A", 4), ("C", 4), ("6", 4)], "m"),
        ]
    )
    data = runner.tool_read_captcha({"hash": "h", "count": 4})
    assert data["text"] == "3AC6", data
    assert data["tie"] is True
