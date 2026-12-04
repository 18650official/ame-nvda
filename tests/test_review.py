"""动作后回看闸门的单元测试。

守三件事：
1. 动作之后必须补 capture_scene + read_tree/get_focus，否则下一个动作被拦；
2. 截图（screenshot）算"看过"，但不能提供可点击的新哈希；
3. 动作之前、上一轮的哈希不能直接点。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon" / "globalPlugins" / "aleAI"))

import action_review as review

def _parents(mapping):
    """把 {hash: parent} 转成"自己加全部祖先"的函数。"""

    def chain(hash_value):
        out = []
        while hash_value and hash_value not in out:
            out.append(hash_value)
            hash_value = mapping.get(hash_value, "")
        return out

    return chain


def test_click_sequence_and_click_mark_are_mutating():
    assert "click_sequence" in review.MUTATING_TOOLS
    assert "click_mark" in review.MUTATING_TOOLS


def test_first_action_of_a_turn_passes():
    gate = review.ActionReview()
    assert gate.blocking("click_scene") == ""


def test_action_needs_both_screenshot_and_tree():
    gate = review.ActionReview()
    gate.note("click_sequence", True)
    error = gate.blocking("click_scene")
    assert "capture_scene" in error
    assert "read_tree" in error or "get_focus" in error

    # capture_scene 现在自带控件树，一次调用就补齐两样证据。
    gate.note("capture_scene", True, "new")
    assert gate.blocking("click_scene") == ""


def test_plain_screenshot_alone_still_needs_the_tree():
    gate = review.ActionReview()
    gate.note("click_sequence", True)
    gate.note("screenshot", True)
    assert gate.blocking("click_scene") != "", "截图（不带树）不能当成回看"
    gate.note("read_tree", True)
    assert gate.blocking("click_scene") == ""


def test_screenshot_counts_as_looking_but_gives_no_hash():
    gate = review.ActionReview()
    gate.note("type_text", True)
    gate.note("screenshot", True)
    gate.note("read_tree", True)
    assert gate.blocking("press_keys") == ""
    assert gate.stale("anything", _parents({})) != ""

def test_only_capture_lineage_is_clickable():
    gate = review.ActionReview()
    gate.note("capture_scene", True, "cap")
    chain = _parents({"cap": "", "crop": "cap", "mark": "crop"})
    assert gate.stale("cap", chain) == ""
    assert gate.stale("mark", chain) == ""
    assert gate.stale("older", _parents({"older": ""})) != ""


def test_new_turn_invalidates_previous_hashes():
    gate = review.ActionReview()
    gate.note("capture_scene", True, "cap")
    gate.reset_turn()
    assert gate.stale("cap", _parents({"cap": ""})) != ""


def test_failed_action_does_not_ask_for_another_review():
    gate = review.ActionReview()
    gate.note("capture_scene", True, "cap")
    gate.note("read_tree", True)
    gate.note("click_scene", False)
    assert gate.blocking("click_scene") == ""


def test_focus_node_alone_does_not_force_a_review():
    gate = review.ActionReview()
    gate.note("focus_node", True)
    assert gate.blocking("type_text") == "", "聚焦之后立刻输入不该被拦"
    gate.note("type_text", True)
    assert gate.blocking("press_keys") != "", "输入之后要提交，必须先回看"


if __name__ == "__main__":
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
    print("ok")

