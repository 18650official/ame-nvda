# -*- coding: utf-8 -*-
"""随插件分发的知识库：NVDA 常用按键 + 本模块按键。

目的：用户问“这个键干什么/怎么开某某功能”时，AI 能给出准确对应，
而不是凭训练数据猜。
"""

from __future__ import annotations

from typing import Any

import captcha_knowledge
import skills

NVDA_BASICS = [
    ("NVDA+空格", "在浏览模式和焦点模式之间切换（网页蓝框/应用橙框）"),
    ("NVDA+Q", "退出 NVDA"),
    ("NVDA+N", "打开 NVDA 菜单"),
    ("NVDA+1", "输入帮助：按任意键，NVDA 说出它的作用"),
    ("NVDA+T", "朗读当前窗口标题"),
    ("NVDA+B", "朗读整个前台窗口的内容"),
    ("NVDA+上箭头", "朗读当前行"),
    ("NVDA+Ctrl+上箭头", "朗读光标所在段落"),
    ("NVDA+下箭头", "从当前位置开始连续朗读"),
    ("NVDA+Shift+上箭头", "按行选择文本"),
    ("NVDA+Tab", "朗读当前焦点控件"),
    ("NVDA+小键盘减号", "把当前对象设为导航对象"),
    ("NVDA+Ctrl+Z", "打开 NVDA Python 控制台（调试用）"),
]


def build(settings: Any) -> str:
    hotkeys = settings.hotkeys
    behavior = settings.behavior
    lines = ["【NVDA 与 Ale AI 的按键知识库】", "NVDA 默认用 Insert 或 CapsLock 作为 NVDA 键。"]
    lines.append("NVDA 常用按键：")
    for keys, desc in NVDA_BASICS:
        lines.append(f"- {keys}：{desc}")

    lines.append("Ale AI 自己的按键：")
    labels = {
        "settings": "打开 Ale AI 设置",
        "chat": "打开 Ale AI 对话窗口（打字）",
        "voice": "语音对 AI 说话",
        "read_screen": "让 AI 读当前屏幕",
        "reread": "重读上一条 AI 回答",
        "stop": "停止 AI 正在做的事",
        "toggle_speech": "开关 AI 朗读",
    }
    for key, label in labels.items():
        gesture = str(hotkeys.get(key, "") or "")
        if gesture:
            lines.append(f"- {_pretty(gesture)}：{label}")

    lines.append("浏览模式快速导航键（NVDA 默认）：")
    for keys, desc in (
        ("H", "下一个标题"),
        ("1 到 6", "对应级别的标题"),
        ("K", "下一个链接"),
        ("B", "下一个按钮"),
        ("E", "下一个编辑框"),
        ("F", "下一个表单"),
        ("L", "下一个列表"),
        ("T", "下一个表格"),
        ("N", "下一段正文"),
        ("NVDA+F7", "元素列表"),
        ("NVDA+空格", "浏览/焦点模式切换"),
    ):
        lines.append(f"- {keys}：{desc}")

    lines.append("Ale AI 的界面规则：")
    lines.append("- 对话窗是一个消息列表，上下键选消息，Tab 到“当前消息”里用左右键逐字读，Tab 可以离开。")
    lines.append("- Esc 一次停止 AI，空闲时连按两次收起对话窗并把焦点还给原来的窗口。")
    lines.append("- AI 在浏览模式（网页/文档，蓝框）不能直接移动焦点；需要操作控件时先让用户按 NVDA+空格 切到焦点模式。")
    lines.append(
        "- AI 能读控件树、查找控件、移动焦点、执行默认动作、输入文字、按组合键、截图。"
    )
    if behavior.get("confirm_risky", True):
        lines.append("- 会改变状态的操作，AI 会先用一句话确认再做。")
    lines.append("")
    lines.append(
        "回答按键问题时，必须从上表里找；找不到就直说不知道，不要编造快捷键。"
    )
    lines.append(skills.as_text())
    lines.append(captcha_knowledge.as_text())
    lines.append("Electron 应用（QQ 9.7+、微信等）经验：")
    lines.append("- 先用 read_tree(scope=window) 看整体；地标键 D 切换地标，E 找输入框，B 找按钮。")
    lines.append("- 联系人或会话列表：先把焦点放到整个列表，按 Enter 进入内部，再用上下键选具体项。")
    lines.append("- 聊天记录：先选中整个聊天记录框，按 Enter 让光标进入，再逐条读。")
    lines.append("- 读不到就用 screenshot(scope=window) 看界面，再决定按键还是鼠标。")
    return "\n".join(lines)


def _pretty(gesture: str) -> str:
    text = gesture
    if text.startswith("kb:"):
        text = text[3:]
    return (
        text.replace("NVDA+", "NVDA+")
        .replace("control", "Ctrl")
        .replace("alt", "Alt")
        .replace("shift", "Shift")
        .replace("+", "+")
    )
