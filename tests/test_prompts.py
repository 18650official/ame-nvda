"""验证码提示词的回归测试。

这里守两件容易被"简化"掉的事：
1. 图标点选类验证码必须走图像工程（contrast / quantize / colorblind / som_grid），
   否则模型只会反复截屏放大，最后凭感觉乱点。
2. 催点话术只能要求"点已有映射"，不能鼓动"看不清也要点"。
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"))

import prompts


def _rule(number):
    """规则 50 是多行文本，按“行首编号”切段而不是只看第一行。"""
    pattern = re.compile(r"^(\d{1,2}[a-z]?)\.(.*?)(?=^\d{1,2}[a-z]?\.|\Z)", re.S | re.M)
    for match in pattern.finditer(prompts.SYSTEM_PROMPT):
        if match.group(1) == str(number):
            return match.group(0)
    raise AssertionError(f"缺少规则 {number}")


def test_rule50_keeps_the_image_engineering_pipeline():
    rule = _rule(50)
    for op in ("quantize", "colorblind", "som_grid", "process_scene"):
        assert op in rule, f"规则 50 丢了图像工程步骤：{op}"
    # 顺序必须先用文字记下来，因为截图会被清理
    assert "文字" in rule


def test_rule58_forbids_guessed_coordinates():
    rule = _rule(58)
    assert "禁止目测" in rule
    assert "marks" in rule


def test_urge_messages_do_not_encourage_blind_clicking():
    for text in (prompts.CAPTCHA_URGE_20, prompts.CAPTCHA_URGE_8, prompts.CAPTCHA_FORCE_NOW):
        assert "看不清也要点" not in text
        assert "宁可点错" not in text
        assert "marks" in text


def test_force_message_lists_only_click_tools():
    assert "click_sequence" in prompts.CAPTCHA_FORCE_NOW
    assert "click_mark" in prompts.CAPTCHA_FORCE_NOW


def test_rule67_forbids_clicking_extra_icons():
    rule = _rule(67)
    # 主图上的图标常常比题目多，多点一个就是错
    assert "干扰" in rule
    assert "全点一遍" in rule
    assert "points" in rule


def test_rule68_covers_disabled_submit_button():
    rule = _rule(68)
    assert "灰" in rule
    assert "重复点" in rule


if __name__ == "__main__":
    test_rule50_keeps_the_image_engineering_pipeline()
    test_rule58_forbids_guessed_coordinates()
    test_urge_messages_do_not_encourage_blind_clicking()
    test_force_message_lists_only_click_tools()
    test_rule67_forbids_clicking_extra_icons()
    test_rule68_covers_disabled_submit_button()
    print("ok")
