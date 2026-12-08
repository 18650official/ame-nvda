# -*- coding: utf-8 -*-
"""全局快捷键：用 `` ` `` 当 leader，避开 NVDA 键。

语义（按需求确认过）：
- `` ` `` 本身**照常输入**，不会因为这里的存在而失效；
- 按下 `` ` `` 后 900 毫秒内，如果按下的是已注册的组合键，就吃掉这一对按键、触发动作；
- 否则原样放行（系统照常收到 `` ` `` 和后面的键）。

实现：低层键盘钩子（WH_KEYBOARD_LL）+ 独立消息循环线程。
副作用：**对管理员权限的窗口无效**（UIPI 决定，任何非提权程序都一样）。
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from typing import Any, Callable

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
VK_OEM_3 = 0xC0  # `
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

_windows = set()

# 修饰键：按下时只放行，不打断“引导键已按下”的状态
_MODIFIER_VKS = {
    0x10, 0x11, 0x12,  # Shift / Ctrl / Alt
    0x5B, 0x5C,        # Win
    0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5,  # 左右 Shift/Ctrl/Alt
}

# 形如 "ctrl+alt+space" / "alt+v" / "ctrl+shift+d"
NAMED_KEYS = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "escape": 0x1B,
    "esc": 0x1B,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "delete": 0x2E,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}


def parse_chord(text: str) -> tuple[int, int] | None:
    """把 'ctrl+alt+space' 解析成 (修饰位, 虚拟键)。"""
    if not text:
        return None
    parts = [part.strip().lower() for part in str(text).split("+") if part.strip()]
    if not parts:
        return None
    mods = 0
    key = 0
    for part in parts:
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "windows"):
            mods |= MOD_WIN
        elif part in NAMED_KEYS:
            key = NAMED_KEYS[part]
        elif len(part) == 1:
            key = ord(part.upper())
        else:
            return None
    if not key:
        return None
    return mods, key


class HotkeyManager:
    """leader 键 + 组合键表。回调在钩子线程里执行，调用方自己切主线程。"""

    def __init__(self, leader_vk: int = VK_OEM_3, window: float = 0.9) -> None:
        self.leader_vk = leader_vk
        self.window = window
        self.bindings: dict[tuple[int, int], Callable[[], None]] = {}
        self._armed_at = 0.0
        self.on_ctrl = None
        self._thread: threading.Thread | None = None
        self._hook = None
        self._running = False

    # -- 注册 -------------------------------------------------------------
    def bind(self, chord: str, callback: Callable[[], None]) -> bool:
        parsed = parse_chord(chord)
        if not parsed:
            return False
        self.bindings[parsed] = callback
        return True

    def clear(self) -> None:
        self.bindings.clear()

    # -- 生命周期 ---------------------------------------------------------
    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._hook:
            try:
                ctypes.windll.user32.UnhookWindowsHookEx(self._hook)
            except Exception:  # noqa: BLE001
                pass
            self._hook = None

    # -- 钩子 -------------------------------------------------------------
    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        HOOKPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
        )

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p),
            ]

        def low_level(nCode: int, wParam: int, lParam: int) -> int:
            if nCode == 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = int(info.vkCode)
                if vk in (0x11, 0xA2, 0xA3) and self.on_ctrl is not None:
                    try:
                        self.on_ctrl()
                    except Exception:  # noqa: BLE001
                        pass
                if vk == self.leader_vk:
                    self._armed_at = time.monotonic()
                    return user32.CallNextHookEx(None, nCode, wParam, lParam)
                # 修饰键（Ctrl/Alt/Shift/Win）按下时不清引导状态：
                # 用户很可能先按了  再按 Alt，再按 Space。
                if vk in _MODIFIER_VKS:
                    return user32.CallNextHookEx(None, nCode, wParam, lParam)
                if self._armed_at and (time.monotonic() - self._armed_at) <= self.window:
                    mods = 0
                    if user32.GetAsyncKeyState(0x11) & 0x8000:
                        mods |= MOD_CONTROL
                    if user32.GetAsyncKeyState(0x12) & 0x8000:
                        mods |= MOD_ALT
                    if user32.GetAsyncKeyState(0x10) & 0x8000:
                        mods |= MOD_SHIFT
                    if (user32.GetAsyncKeyState(0x5B) | user32.GetAsyncKeyState(0x5C)) & 0x8000:
                        mods |= MOD_WIN
                    self._armed_at = 0.0
                    action = self.bindings.get((mods, vk))
                    if action is not None:
                        try:
                            import logging

                            logging.getLogger("AleAI").info(
                                "快捷键命中：mods=%d vk=0x%02X", mods, vk
                            )
                        except Exception:  # noqa: BLE001
                            pass
                        try:
                            action()
                        except Exception:  # noqa: BLE001
                            pass
                        return 1  # 吃掉这一下
                else:
                    self._armed_at = 0.0
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._proc = HOOKPROC(low_level)
        self._hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        msg = wintypes.MSG()
        while self._running:
            result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result in (0, -1):
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
