# -*- coding: utf-8 -*-
"""全局快捷键：ctypes RegisterHotKey + 独立消息循环线程。

这条路径是实测能收到 WM_HOTKEY 的：隐藏窗口 + wx.EVT_HOTKEY 收不到事件，
而线程消息循环里的 RegisterHotKey 可以。注册失败会记日志、设置里也能看到。
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
WM_HOTKEY = 0x0312

NAMED_KEYS = {
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "escape": 0x1B, "esc": 0x1B,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "insert": 0x2D, "delete": 0x2E,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def parse_chord(text: str) -> tuple[int, int] | None:
    if not text:
        return None
    parts = [part.strip().lower() for part in str(text).split("+") if part.strip()]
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
    if not key or not mods:
        return None
    return mods, key


class HotkeyManager:
    def __init__(self, dispatch: Callable[[Callable[[], None]], None] | None = None) -> None:
        self.dispatch = dispatch or (lambda callback: callback())
        self.bindings: dict[int, Callable[[], None]] = {}
        self.registered: dict[int, str] = {}
        self.failed: dict[str, int] = {}
        self._pending: list[tuple[int, int, int, str]] = []
        self._next_id = 0xB000
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop = False

    def bind(self, chord: str, callback: Callable[[], None]) -> bool:
        parsed = parse_chord(chord)
        if not parsed:
            self.failed[chord] = 87
            return False
        mods, vk = parsed
        self._next_id += 1
        hotkey_id = self._next_id
        self.bindings[hotkey_id] = callback
        self._pending.append((hotkey_id, mods, vk, chord))
        return True

    def clear(self) -> None:
        self.bindings.clear()
        self.registered.clear()
        self._pending.clear()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="aleai-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)

    def stop(self) -> None:
        self._stop = True

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        for hotkey_id, mods, vk, chord in list(self._pending):
            if user32.RegisterHotKey(None, hotkey_id, mods, vk):
                self.registered[hotkey_id] = chord
            else:
                self.failed[chord] = ctypes.windll.kernel32.GetLastError()
        self._pending.clear()
        self._ready.set()
        msg = wintypes.MSG()
        while not self._stop:
            result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result in (0, -1):
                break
            if msg.message == WM_HOTKEY:
                callback = self.bindings.get(int(msg.wParam))
                if callback is not None:
                    try:
                        self.dispatch(callback)
                    except Exception:  # noqa: BLE001
                        pass
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for hotkey_id in list(self.registered):
            try:
                user32.UnregisterHotKey(None, hotkey_id)
            except Exception:  # noqa: BLE001
                pass
