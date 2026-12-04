# -*- coding: utf-8 -*-
"""动作后回看闸门。

名字不能叫 review.py：NVDA 自带一个 review.py（审查光标），打包在
library.zip 里且排在插件目录前面，import review 会拿到 NVDA 那个模块，
整个插件会在 import 阶段就因为找不到 MUTATING_TOOLS 而加载失败。

日志里反复出现同一种坏习惯：点一下没反应，不重新截图，直接拿同一个哈希、
同一组坐标再点一遍；验证码输入完也不看结果，按"应该成功了"直接结束。
提示词写了"动作后重新截图"，模型照样凭惯性重放——所以真正管用的只有执行器拦。

这里只回答两个问题，不碰任何验证码策略：

1. 这个动作之前，"动作后的回看"补齐了吗？需要两样证据：
   capture_scene（或 screenshot）拿到的截图，和 read_tree / get_focus 拿到的控件树。
2. 这次要点的哈希，是这一轮自己截的图（或它的派生图）吗？动作之前、上一轮的
   截图一律不许直接点。

与 NVDA 解耦，可以单独单元测试。
"""

from __future__ import annotations

from typing import Callable, Iterable

# 会改变屏幕状态的动作。点击类全都在里面，包括一次点多个的 click_sequence：
# 它在 0.1.15 里漏了，所以验证码点完根本不会触发"操作后截图"。
MUTATING_TOOLS = frozenset(
    {
        "click",
        "click_scene",
        "click_mark",
        "click_sequence",
        "drag_scene",
        "scroll_scene",
        "type_text",
        "press_keys",
        "focus_node",
        "invoke_node",
        "minimize_window",
        "restore_chat",
        "run_powershell",
        "windows_action",
    }
)

CLICK_TOOLS = frozenset(
    {"click_scene", "click_mark", "click_sequence", "drag_scene", "scroll_scene"}
)

# 只移动焦点不算"动作"：它不改内容，但填表、输入前都要先聚焦。
# 如果连它也要回看，日常输入会变成"聚焦→截图→读树→输入"，慢到没法用。
RESET_TOOLS = MUTATING_TOOLS - {"focus_node"}

SHOT_TOOLS = frozenset({"capture_scene", "screenshot"})
TREE_TOOLS = frozenset({"read_tree", "get_focus"})

REVIEW_ERROR = (
    '{"ok": false, "error": "这一步没有执行：动作之后的回看还没做。'
    "请先调用 capture_scene 拿一张新截图，再调用 read_tree 或 get_focus 拿控件树，"
    "两样都拿到之后再做下一个动作（两样可以放在同一个回复里一起调用）。"
    '不要用动作前的截图、坐标或聊天记录里的旧结论代替现在的屏幕。还缺：{missing}"}'
)

STALE_ERROR_EMPTY = (
    '{"ok": false, "error": "这一轮还没有截图，不能按哈希点击。'
    '请先 capture_scene，再点新截图本身或它的派生图。"}'
)

STALE_ERROR_OLD = (
    '{"ok": false, "error": "这个哈希是动作之前（或上一轮）的截图，屏幕可能已经变了，'
    "不能直接点。请先 capture_scene 重新截图，旧的编号和坐标全部作废。"
    '如果是想重复上次的动作：先看新截图确认上次到底发生了什么，再决定要不要重试。"}'
)


class ActionReview:
    """记录"动作之后有没有回看"，并给出拦截文案。"""

    def __init__(self) -> None:
        self.reset_turn()

    def reset_turn(self) -> None:
        """新回合：不要求先看（第一个动作不额外加一轮），但旧哈希一律作废。"""
        self.shot = True
        self.tree = True
        self.fresh_hash = ""

    def mark_shot(self) -> None:
        """截图额度已经用完时，别再逼它截图（否则会和验证码限额互相锁死）。"""
        self.shot = True

    def blocking(self, name: str) -> str:
        """动作类工具缺少回看时返回错误文本；空串表示放行。"""
        if name not in MUTATING_TOOLS:
            return ""
        missing = []
        if not self.shot:
            missing.append("capture_scene")
        if not self.tree:
            missing.append("read_tree 或 get_focus")
        if not missing:
            return ""
        return REVIEW_ERROR.replace("{missing}", "、".join(missing))

    def stale(self, hash_value: str, ancestors: Callable[[str], Iterable[str]]) -> str:
        """哈希必须来自本回合的截图或它的派生图。"""
        if not self.fresh_hash or not hash_value:
            return STALE_ERROR_EMPTY
        try:
            chain = {str(item) for item in ancestors(str(hash_value))}
        except Exception:  # noqa: BLE001
            chain = set()
        if self.fresh_hash in chain:
            return ""
        return STALE_ERROR_OLD

    def note(self, name: str, ok: bool, hash_value: str = "") -> None:
        """工具执行完之后更新状态。失败的动作没发生，不改变回看标记。"""
        if not ok:
            return
        if name == "capture_scene":
            self.shot = True
            # 截图工具现在会顺带返回一份控件树：一次调用就补齐两样证据，
            # 模型不用再单独 read_tree，也就不会“只截图不看树”。
            self.tree = True
            if hash_value:
                self.fresh_hash = str(hash_value)
        elif name in SHOT_TOOLS:
            self.shot = True
        elif name in TREE_TOOLS:
            self.tree = True
        if name in RESET_TOOLS:
            self.shot = False
            self.tree = False
