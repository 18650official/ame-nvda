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
