# -*- coding: utf-8 -*-
"""兼容模式下的播报：不自己发声，把内容放进对话窗的状态行并让它可被读屏读到。

说明：UIA 的 Notification 事件只有"控件提供方"能发，我们的界面是原生 Win32
控件（wx），没有自己的 UIA Provider，所以用最稳的老办法——更新状态文本并
把焦点移到它上面，任何读屏都会念出来。
"""

from __future__ import annotations

from typing import Callable

_SINK: Callable[[str], None] | None = None


def set_sink(sink: Callable[[str], None] | None) -> None:
    global _SINK
    _SINK = sink


def post(text: str) -> None:
    if not text:
        return
    if _SINK is not None:
        try:
            _SINK(str(text))
            return
        except Exception:  # noqa: BLE001
            pass
