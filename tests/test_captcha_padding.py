"""验证码裁剪留边距的回归测试。

2026-12-04 那次 `YCDS`（实际是 `WCD5`）不是模型看错，是裁图把首尾字母各切掉了一角：
裁的是屏幕 1423..1570，而验证码实际到 1418..1587。W 少一条左臂就读成 Y，
5 少了右边的碗就读成 S，中间的 CD 因为没碰到边缘所以读对了。
"""

import sys
import types
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

_saved = {name: sys.modules.get(name) for name in ("actions", "screen", "tree")}
try:
    for _name in ("actions", "screen", "tree"):
        _module = types.ModuleType(_name)
        _module.__getattr__ = lambda attr: (lambda *a, **k: None)  # type: ignore[attr-defined]
        sys.modules[_name] = _module
    from tools import pad_region, merge_ocr_reading  # noqa: E402
finally:
    for _name, _module in _saved.items():
        if _module is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _module


def test_pads_both_sides_and_keeps_inside_the_image():
    left, top, right, bottom = pad_region(100, 50, 200, 100, 800, 600)
    assert left == 95 and right == 205
    # 高 50 的 5% 是 2.5，round 取偶后是 2
    assert top == 48 and bottom == 102


def test_clamps_at_the_image_edges():
    left, top, right, bottom = pad_region(2, 2, 198, 148, 200, 150)
    assert (left, top, right, bottom) == (0, 0, 200, 150)


def test_degenerate_box_still_moves():
    left, top, right, bottom = pad_region(10, 10, 10, 10, 100, 100)
    assert left < right and top < bottom


def test_zero_size_image_is_passed_through():
    assert pad_region(10, 20, 30, 40, 0, 0) == (10, 20, 30, 40)


def test_the_crop_that_read_ycds_would_have_widened():
    """真实那一次的几何：父图 1271x720 对应屏幕 1937x1097 起点 -17,-17。"""
    scale_x = 1271 / 1937
    scale_y = 720 / 1097
    x1 = (1423 - -17) * scale_x
    y1 = (687 - -17) * scale_y
    x2 = x1 + 147 * scale_x
    y2 = y1 + 69 * scale_y
    left, top, right, bottom = pad_region(x1, y1, x2, y2, 1271, 720)
    assert left < x1 and right > x2
    assert top < y1 and bottom > y2
    # 左右各补回约 5 像素，正好覆盖被切掉的那几像素
    assert 3 <= x1 - left <= 8
    assert 3 <= right - x2 <= 8


def _cells(*pairs):
    return [{"i": index + 1, "text": text, "score": score} for index, (text, score) in enumerate(pairs)]


def test_ocr_overrides_vision_only_when_confident():
    # 实测：视觉四路读成 Y7GX，本地 OCR 给出 Y / F / 6 / 工
    vision = "Y7GX"
    merged = merge_ocr_reading(vision, _cells(("Y", 0.92), ("F", 0.907), ("6", 0.99), ("工", 0.93)))
    assert merged == "YF6X"


def test_low_confidence_ocr_does_not_override():
    assert merge_ocr_reading("ABCD", _cells(("A", 0.99), ("X", 0.40))) == "ABCD"


def test_short_ocr_reading_leaves_the_rest_alone():
    assert merge_ocr_reading("ABCD", _cells(("A", 0.99))) == "ABCD"


def test_empty_inputs_are_safe():
    assert merge_ocr_reading("", _cells(("A", 0.99))) == ""
    assert merge_ocr_reading("ABCD", []) == "ABCD"


if __name__ == "__main__":
    test_pads_both_sides_and_keeps_inside_the_image()
    test_clamps_at_the_image_edges()
    test_degenerate_box_still_moves()
    test_zero_size_image_is_passed_through()
    test_the_crop_that_read_ycds_would_have_widened()
    print("ok")
