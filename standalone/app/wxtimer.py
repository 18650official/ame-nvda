# -*- coding: utf-8 -*-
"""把 ``core.callLater`` 安全地落到 wx 上。

wx.Timer 只能在有事件循环的主线程创建；插件的工具层在工作线程里跑
（``call_main`` → ``core.callLater(0, wrapper)``），如果直接在那边建
``wx.CallLater``，wx 会抛 C++ 断言：

    wxThread::IsMain() failed ... timer can only be started from the main thread

结果读控件树、截图、读焦点这些工具全部失败。这里分两条路：主线程直接建，
其它线程先 ``wx.CallAfter`` 回主线程再建，并返回一个带 ``Stop()`` 的句柄。
"""

from __future__ import annotations

import threading
from typing import Any, Callable

import wx


class Later:
    """和 wx.CallLater 同形（Stop/Restart/Start），只是可能还没真正建出来。"""

    def __init__(self) -> None:
        self._inner: Any = None
        self._stopped = False

    def Start(self, millis: int | None = None, owner: Any = None) -> None:
        if self._inner is not None:
            self._inner.Start(millis, owner)

    def Stop(self) -> None:
        self._stopped = True
        if self._inner is not None:
            try:
                self._inner.Stop()
            except Exception:  # noqa: BLE001
                pass

    def Restart(self, millis: int | None = None, owner: Any = None) -> None:
        if self._inner is not None:
            self._inner.Restart(millis, owner)


def call_later(delay: float, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Later:
    delay = max(0, int(delay))
    handle = Later()
    if threading.current_thread() is threading.main_thread():
        handle._inner = wx.CallLater(delay, func, *args, **kwargs)
        return handle

    def start() -> None:
        if not handle._stopped:
            handle._inner = wx.CallLater(delay, func, *args, **kwargs)

    wx.CallAfter(start)
    return handle
