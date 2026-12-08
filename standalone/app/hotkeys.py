# -*- coding: utf-8 -*-
"""全局快捷键：Windows 原生 RegisterHotKey + 自己的消息循环线程。

为什么不用 wx.RegisterHotKey / EVT_HOTKEY：wx 的隐藏窗口收不到 WM_HOTKEY，
实测事件永远不来（这是 wxMSW 的老问题）。NVDA 自己的做法是“手势 → 脚本”映射，
由输入层统一分发脚本；独立版没有 NVDA 的输入层，所以这里只留系统级热键，
但保持同样的语义：绑的是脚本函数，调用时把 gesture 作为参数传进去。

几个必须踩住的点：
* RegisterHotKey 认的是“调用它的那个线程”，WM_HOTKEY 只投递到该线程的消息队列。
  所以注册/注销都必须发生在这条线程里；别的线程注册会把消息投到别处，注销也会失败。
* 注册失败会得到 1409（ERROR_HOTKEY_ALREADY_REGISTERED，被别的程序占了），
  必须记日志、进 failed 表，不能静默。
* 回调一律经 dispatch（wx.CallAfter）回到主线程，异常必须写日志。
"""

from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

#: 注册了这些修饰键才算“系统级快捷键”，单独 Shift 太容易误触。
MOD_REAL = MOD_ALT | MOD_CONTROL | MOD_WIN

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP = 0x8000
WM_WAKE = WM_APP + 1

NAMED_KEYS = {
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "escape": 0x1B, "esc": 0x1B,
    "backspace": 0x08, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "insert": 0x2D, "delete": 0x2E,
    "pageup": 0x21, "pagedown": 0x22,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def parse_chord(text: str) -> tuple[int, int] | None:
    """'ctrl+alt+p' / 'kb:ctrl+shift+space' → (mods, vk)；解析不了返回 None。"""
    if not text:
        return None
    body = str(text).strip()
    if body.lower().startswith("kb:"):
        body = body[3:]
    parts = [part.strip().lower() for part in body.split("+") if part.strip()]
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


def pretty_chord(text: str) -> str:
    """'ctrl+alt+p' → 'Ctrl+Alt+P'，给朗读用。"""
    body = str(text or "").strip()
    if body.lower().startswith("kb:"):
        body = body[3:]
    names = {
        "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift",
        "win": "Win", "windows": "Win", "space": "空格", "escape": "Esc",
        "esc": "Esc", "enter": "回车", "tab": "Tab", "up": "上箭头",
        "down": "下箭头", "left": "左箭头", "right": "右箭头",
    }
    out = []
    for part in [p for p in body.split("+") if p.strip()]:
        key = part.strip()
        lowered = key.lower()
        if lowered in names:
            out.append(names[lowered])
        elif len(key) == 1:
            out.append(key.upper())
        else:
            out.append(key)
    return "+".join(out)


class HotkeyManager:
    """系统级热键管理器：绑定是“键 → 回调”，回调在主线程跑。"""

    def __init__(
        self,
        dispatch: Callable[[Callable[[], None]], None] | None = None,
        log: logging.Logger | None = None,
    ) -> None:
        self.dispatch = dispatch or (lambda callback: callback())
        self.log = log or logging.getLogger("AleAI")
        self._bindings: dict[int, tuple[str, Callable[..., None]]] = {}
        self.registered: dict[int, str] = {}
        self.failed: dict[str, int] = {}
        self._commands: list[tuple] = []
        self._lock = threading.Lock()
        self._next_id = 0xB000
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._stopping = False

    # ---------- 对外 ----------

    def bind(self, chord: str, callback: Callable[..., None], owner: str = "plugin") -> bool:
        """把 chord 绑到回调。可以在 start() 之前调用（先排队）。

        owner 用来区分“插件脚本”和“应用自己的键”（例如退出）：插件保存设置时会
        清空自己的绑定再重建，不能顺手把退出键也清掉。
        """
        parsed = parse_chord(chord)
        if not parsed:
            self.failed[chord] = 87  # ERROR_INVALID_PARAMETER
            self.log.warning("热键无效，跳过：%s", chord)
            return False
        mods, vk = parsed
        if not mods & MOD_REAL:
            self.log.warning("热键 %s 没有 Ctrl/Alt/Win 修饰键，跳过（会抢普通按键）", chord)
            return False
        with self._lock:
            self._next_id += 1
            hotkey_id = self._next_id
            # 只入队，不动 _bindings：否则“先 clear 再 bind”时，clear 会看到还没
            # 注册的条目并把它删掉，而随后的 bind 命令照样注册成功——结果是这个键
            # 被吞掉、回调永远不触发（保存设置后所有热键失灵就是这个原因）。
            self._commands.append(("bind", hotkey_id, mods, vk, chord, callback, owner))
        self._wake()
        return True

    def clear(self, owner: str | None = "plugin") -> None:
        """注销热键：默认只清插件绑的，owner=None 时全清。"""
        with self._lock:
            self._commands.append(("clear", owner))
        self._wake()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="aleai-hotkeys", daemon=True)
        self._thread.start()
        if not self._ready.wait(3.0):
            self.log.error("热键线程没有按时启动")

    def stop(self) -> None:
        self._stopping = True
        if self._thread is None:
            return
        if self._tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:  # noqa: BLE001
                pass
        self._thread.join(timeout=2.0)
        self._thread = None

    # ---------- 内部 ----------

    def _wake(self) -> None:
        tid = self._tid
        if not tid:
            return
        try:
            ctypes.windll.user32.PostThreadMessageW(tid, WM_WAKE, 0, 0)
        except Exception:  # noqa: BLE001
            pass

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        msg = wintypes.MSG()
        # PeekMessage 会强制给本线程建一个消息队列，否则 PostThreadMessage 会丢。
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._tid = int(kernel32.GetCurrentThreadId())
        # 先把 start() 之前排队的绑定处理完，再放行 start()，这样调用方拿到的
        # registered/failed 是最新结果，不会出现“日志说没注册上、其实成功了”。
        self._drain()
        self._ready.set()
        while not self._stopping:
            result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result in (0, -1):
                break
            if msg.message == WM_HOTKEY:
                self._fire(int(msg.wParam))
            elif msg.message == WM_WAKE:
                self._drain()
        for hotkey_id in list(self.registered):
            user32.UnregisterHotKey(None, hotkey_id)
        self.registered.clear()

    def _drain(self) -> None:
        with self._lock:
            commands = self._commands
            self._commands = []
        user32 = ctypes.windll.user32
        for command in commands:
            if command[0] == "bind":
                _, hotkey_id, mods, vk, chord, callback, owner = command
                if user32.RegisterHotKey(None, hotkey_id, mods, vk):
                    self.registered[hotkey_id] = chord
                    self.failed.pop(chord, None)
                    self._bindings[hotkey_id] = (chord, callback, owner)
                    self.log.info("热键已注册：%s", chord)
                else:
                    code = int(ctypes.windll.kernel32.GetLastError())
                    self.failed[chord] = code
                    self._bindings.pop(hotkey_id, None)
                    self.log.warning("热键注册失败（被占用？）：%s，错误码 %s", chord, code)
            elif command[0] == "clear":
                owner = command[1]
                for hotkey_id, (chord, _callback, who) in list(self._bindings.items()):
                    if owner is not None and who != owner:
                        continue
                    user32.UnregisterHotKey(None, hotkey_id)
                    self.registered.pop(hotkey_id, None)
                    self._bindings.pop(hotkey_id, None)
                self.log.info("热键已注销（owner=%s），准备重绑", owner or "全部")

    def _fire(self, hotkey_id: int) -> None:
        item = self._bindings.get(hotkey_id)
        if item is None:
            return
        chord, callback, _owner = item
        self.log.info("热键触发：%s", chord)
        try:
            self.dispatch(callback)
        except Exception:  # noqa: BLE001
            self.log.exception("热键 %s 分发失败", chord)
