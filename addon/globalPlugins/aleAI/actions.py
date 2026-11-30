# -*- coding: utf-8 -*-
"""键盘、鼠标、焦点操作。全部走 Windows SendInput，不依赖第三方库。"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import Any

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


VK = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": 0x5B,
    "apps": 0x5D,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "num0": 0x60, "num1": 0x61, "num2": 0x62, "num3": 0x63, "num4": 0x64,
    "num5": 0x65, "num6": 0x66, "num7": 0x67, "num8": 0x68, "num9": 0x69,
}

for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK[_ch] = ord(_ch.upper())
for _ch in "0123456789":
    VK[_ch] = ord(_ch)


def virtual_screen() -> tuple[int, int, int, int]:
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def _send(*inputs: INPUT) -> None:
    array = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), ctypes.byref(array), ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise OSError(ctypes.get_last_error(), "SendInput 失败")


def _mouse(dx: int, dy: int, flags: int, data: int = 0) -> None:
    item = INPUT(
        type=INPUT_MOUSE,
        u=_INPUTUNION(
            mi=MOUSEINPUT(
                dx=dx,
                dy=dy,
                mouseData=data,
                dwFlags=flags,
                time=0,
                dwExtraInfo=None,
            )
        ),
    )
    _send(item)


def _absolute(x: int, y: int) -> tuple[int, int]:
    vx, vy, vw, vh = virtual_screen()
    if vw <= 1 or vh <= 1:
        return 0, 0
    nx = int(round((x - vx) * 65535 / (vw - 1)))
    ny = int(round((y - vy) * 65535 / (vh - 1)))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def move_mouse(x: int, y: int) -> None:
    nx, ny = _absolute(int(x), int(y))
    _mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    move_mouse(x, y)
    time.sleep(0.03)
    down, up = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }.get(button, (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))
    _mouse(0, 0, down)
    _mouse(0, 0, up)
    if double:
        time.sleep(0.05)
        _mouse(0, 0, down)
        _mouse(0, 0, up)


def scroll(delta: int) -> None:
    _mouse(0, 0, MOUSEEVENTF_WHEEL, data=int(delta))


def _key_event(vk: int, flags: int = 0) -> None:
    item = INPUT(
        type=INPUT_KEYBOARD,
        u=_INPUTUNION(
            ki=KEYBDINPUT(
                wVk=vk,
                wScan=0,
                dwFlags=flags,
                time=0,
                dwExtraInfo=None,
            )
        ),
    )
    _send(item)


def press_keys(combo: str) -> None:
    """支持 "ctrl+shift+s"、"enter"、"alt+f4"。"""
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return
    modifiers = parts[:-1]
    main = parts[-1]
    for mod in modifiers:
        vk = VK.get(mod)
        if vk is None:
            raise ValueError(f"不认识的修饰键：{mod}")
        _key_event(vk)
    vk = VK.get(main)
    if vk is None:
        if len(main) == 1:
            vk = ord(main.upper())
        else:
            raise ValueError(f"不认识的按键：{main}")
    _key_event(vk)
    _key_event(vk, KEYEVENTF_KEYUP)
    for mod in reversed(modifiers):
        _key_event(VK[mod], KEYEVENTF_KEYUP)


def type_text(text: str) -> None:
    """逐字符用 Unicode 注入，中文、emoji 都能进大多数编辑框。"""
    for ch in text:
        if ch == "\n":
            _key_event(VK["enter"])
            _key_event(VK["enter"], KEYEVENTF_KEYUP)
            continue
        if ch == "\t":
            _key_event(VK["tab"])
            _key_event(VK["tab"], KEYEVENTF_KEYUP)
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = units[i] | (units[i + 1] << 8)
            item = INPUT(
                type=INPUT_KEYBOARD,
                u=_INPUTUNION(
                    ki=KEYBDINPUT(
                        wVk=0,
                        wScan=code,
                        dwFlags=KEYEVENTF_UNICODE,
                        time=0,
                        dwExtraInfo=None,
                    )
                ),
            )
            _send(item)
            item.u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
            _send(item)
        time.sleep(0.005)


def set_focus(obj: Any) -> str:
    """把焦点移到 NVDA 对象上，返回结果说明。"""
    if obj is None:
        raise ValueError("目标对象不存在")
    name = getattr(obj, "name", "") or ""
    role = getattr(getattr(obj, "role", None), "name", "")
    try:
        hwnd = getattr(obj, "windowHandle", 0)
        if hwnd:
            root = user32.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT
            user32.SetForegroundWindow(root)
            user32.BringWindowToTop(root)
            time.sleep(0.08)
        obj.setFocus()
        time.sleep(0.12)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"无法聚焦：{exc}") from exc
    return f"已聚焦：{name or role or '目标'}"


def do_action(obj: Any) -> str:
    if obj is None:
        raise ValueError("目标对象不存在")
    try:
        obj.doAction()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"无法执行默认动作：{exc}") from exc
    return "已执行默认动作"
