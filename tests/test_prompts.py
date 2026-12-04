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


def test_user_supplied_code_is_typed_without_reading():
    rule = _rule(60)
    assert "type_text" in rule
    assert "read_captcha" in rule and "禁止" in rule


def test_text_captcha_prompt_drops_the_vote_flags():
    """标志位会让模型在单个字形上自我辩论，规则里不能再出现。"""
    for flag in ("agree", "conflict", "diff_positions"):
        assert flag not in prompts.SYSTEM_PROMPT
    assert "verify_char" in _rule(61)


def test_reader_returns_values_only():
    """read_captcha 的工具实现也不能再把标志位塞回去。"""
    source = (Path(__file__).resolve().parents[1]
              / "addon" / "globalPlugins" / "aleAI" / "tools.py").read_text(encoding="utf-8")
    start = source.index("def tool_read_captcha")
    end = source.index("def _focus_value", start)
    body = source[start:end]
    for flag in ('"agree"', '"conflict"', '"diff_positions"', '"votes"'):
        assert flag not in body, f"read_captcha 又把 {flag} 加回来了"


if __name__ == "__main__":
    test_rule50_keeps_the_image_engineering_pipeline()
    test_rule58_forbids_guessed_coordinates()
    test_urge_messages_do_not_encourage_blind_clicking()
    test_force_message_lists_only_click_tools()
    print("ok")
