# -*- coding: utf-8 -*-
"""键盘、鼠标、焦点操作。全部走 Windows SendInput，不依赖第三方库。"""

from __future__ import annotations

import ctypes
import math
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

WHEEL_DELTA = 120
MAX_CLICK_HOLD_MS = 10000
MAX_DRAG_MS = 10000
MAX_SCROLL_CLICKS = 20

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
    # 标点也能用名字写：模型常写 ctrl+minus / ctrl+plus，而不是 ctrl+- / ctrl+=
    "minus": 0xBD,
    "dash": 0xBD,
    "hyphen": 0xBD,
    "equals": 0xBB,
    "equal": 0xBB,
    "plus": 0xBB,
    "add": 0x6B,
    "subtract": 0x6D,
    "comma": 0xBC,
    "period": 0xBE,
    "dot": 0xBE,
    "slash": 0xBF,
    "backslash": 0xDC,
    "semicolon": 0xBA,
    "quote": 0xDE,
    "apostrophe": 0xDE,
    "backtick": 0xC0,
    "grave": 0xC0,
    "leftbracket": 0xDB,
    "rightbracket": 0xDD,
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


def _button_flags(button: str) -> tuple[int, int]:
    return {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }.get(str(button).lower(), (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))



_HELD_KEYS: set[int] = set()
_HELD_MOUSE: set[str] = set()


def _check_button(button: str) -> str:
    name = str(button or "left").lower()
    if name not in ("left", "right", "middle"):
        raise ValueError("按钮只能是 left、right 或 middle")
    return name


def mouse_hold(x: int, y: int, button: str = "left") -> None:
    """把鼠标移到 (x,y)、按下指定键并保持按住（用 mouse_release 释放）。"""
    name = _check_button(button)
    down, _up = _button_flags(name)
    move_mouse(int(x), int(y))
    time.sleep(0.03)
    _mouse(0, 0, down)
    _HELD_MOUSE.add(name)


def mouse_release(button: str = "left") -> None:
    """释放 mouse_hold 按住的鼠标键。"""
    name = _check_button(button)
    _down, up = _button_flags(name)
    try:
        _mouse(0, 0, up)
    finally:
        _HELD_MOUSE.discard(name)


def bezier_points(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    control_offset: int = -40,
    steps: int = 24,
) -> list[tuple[int, int]]:
    """返回一条二次贝塞尔曲线的点：起点/终点精确，控制点带一点垂直弧度。"""
    start_x, start_y = int(x1), int(y1)
    end_x, end_y = int(x2), int(y2)
    steps = max(1, min(240, int(steps)))
    control_x = (start_x + end_x) / 2.0
    control_y = (start_y + end_y) / 2.0 + float(control_offset)
    points: list[tuple[int, int]] = []
    for index in range(steps + 1):
        if index == 0:
            points.append((start_x, start_y))
            continue
        if index == steps:
            points.append((end_x, end_y))
            continue
        ratio = index / steps
        inverse = 1.0 - ratio
        x = inverse * inverse * start_x + 2 * inverse * ratio * control_x + ratio * ratio * end_x
        y = inverse * inverse * start_y + 2 * inverse * ratio * control_y + ratio * ratio * end_y
        points.append((int(round(x)), int(round(y))))
    return points


def _drag_polyline(
    points: list[tuple[int, int]], duration_ms: int = 500, button: str = "left"
) -> None:
    """按住指定键沿折线移动，按总时长分配步数，最后精确落到终点。"""
    duration_ms = int(duration_ms)
    if duration_ms < 50 or duration_ms > MAX_DRAG_MS:
        raise ValueError(f"拖动时长必须在 50 到 {MAX_DRAG_MS} 毫秒之间")
    name = _check_button(button)
    down, up = _button_flags(name)
    path = [(int(x), int(y)) for x, y in points]
    if len(path) < 2:
        raise ValueError("拖动至少需要两个点")
    start_x, start_y = path[0]
    end_x, end_y = path[-1]
    lengths: list[float] = []
    total = 0.0
    for index in range(1, len(path)):
        previous_x, previous_y = path[index - 1]
        current_x, current_y = path[index]
        length = math.hypot(current_x - previous_x, current_y - previous_y)
        lengths.append(length)
        total += length
    if total <= 0:
        total = 0.0

    move_mouse(start_x, start_y)
    time.sleep(0.03)
    _mouse(0, 0, down)
    _HELD_MOUSE.add(name)
    try:
        steps = max(2, min(120, duration_ms // 20))
        delay = duration_ms / 1000.0 / steps
        for step in range(1, steps + 1):
            if total <= 0:
                move_mouse(end_x, end_y)
            else:
                distance = total * step / steps
                walked = 0.0
                current_x, current_y = end_x, end_y
                for index, length in enumerate(lengths, start=1):
                    if distance <= walked + length or index == len(lengths):
                        ratio = 0.0 if length <= 0 else (distance - walked) / length
                        ratio = max(0.0, min(1.0, ratio))
                        previous_x, previous_y = path[index - 1]
                        segment_end_x, segment_end_y = path[index]
                        current_x = int(round(previous_x + (segment_end_x - previous_x) * ratio))
                        current_y = int(round(previous_y + (segment_end_y - previous_y) * ratio))
                        break
                    walked += length
                move_mouse(current_x, current_y)
            time.sleep(delay)
        # 浮点步进可能差一个像素，补一次精确终点。
        move_mouse(end_x, end_y)
    finally:
        _mouse(0, 0, up)
        _HELD_MOUSE.discard(name)


def drag_path(
    points: list[tuple[int, int]], duration_ms: int = 500, button: str = "left"
) -> None:
    """按住鼠标沿给定屏幕坐标点拖动，中间按折线插值，最后在 finally 释放。"""
    if not isinstance(points, (list, tuple)) or len(points) < 2:
        raise ValueError("拖动路径至少需要两个点")
    normalized: list[tuple[int, int]] = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError("每个拖动点必须是 (x, y)")
        normalized.append((int(point[0]), int(point[1])))
    _drag_polyline(normalized, duration_ms, button)


def drag_smooth(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    duration_ms: int = 600,
    overshoot_px: int = 0,
) -> None:
    """沿贝塞尔弧线拖动；overshoot_px > 0 时先冲过终点再回到终点后释放。"""
    start_x, start_y = int(x1), int(y1)
    end_x, end_y = int(x2), int(y2)
    overshoot = max(0, int(overshoot_px))
    points = bezier_points(start_x, start_y, end_x, end_y)
    if overshoot > 0:
        dx, dy = end_x - start_x, end_y - start_y
        distance = math.hypot(dx, dy)
        if distance > 0:
            unit_x, unit_y = dx / distance, dy / distance
        else:
            unit_x, unit_y = 1.0, 0.0
        beyond = (
            int(round(end_x + unit_x * overshoot)),
            int(round(end_y + unit_y * overshoot)),
        )
        points = points + [beyond, (end_x, end_y)]
    _drag_polyline(points, duration_ms, "left")


def release_all_input() -> list[str]:
    """只释放本轮真正按下且仍未抬起的键和鼠标键。"""
    released: list[str] = []
    for name, up in (("left", MOUSEEVENTF_LEFTUP), ("right", MOUSEEVENTF_RIGHTUP), ("middle", MOUSEEVENTF_MIDDLEUP)):
        if name in _HELD_MOUSE:
            try:
                _mouse(0, 0, up)
                released.append("mouse:" + name)
            except Exception:
                pass
            _HELD_MOUSE.discard(name)
    for vk in list(_HELD_KEYS):
        try:
            _key_event(vk, KEYEVENTF_KEYUP)
            released.append("key:" + str(vk))
        except Exception:
            pass
    _HELD_KEYS.clear()
    try:
        ctypes.windll.user32.BlockInput(False)
    except Exception:
        pass
    return released


def mouse_click(x: int, y: int, button: str = "left", count: int = 1, hold_ms: int = 0) -> None:
    """在屏幕坐标点击。count 为 1/2/3 表示单击/双击/三连击，hold_ms 是每次按住的时长。"""
    count = int(count)
    if count < 1 or count > 3:
        raise ValueError("点击次数只能是 1、2 或 3")
    hold_ms = int(hold_ms)
    if hold_ms < 0 or hold_ms > MAX_CLICK_HOLD_MS:
        raise ValueError(f"按住时长必须在 0 到 {MAX_CLICK_HOLD_MS} 毫秒之间")
    move_mouse(int(x), int(y))
    time.sleep(0.03)
    down, up = _button_flags(button)
    pressed = False
    try:
        for index in range(count):
            _mouse(0, 0, down)
            pressed = True
            if hold_ms:
                time.sleep(hold_ms / 1000.0)
            _mouse(0, 0, up)
            pressed = False
            if index + 1 < count:
                time.sleep(0.06)
    finally:
        if pressed:
            _mouse(0, 0, up)
        _HELD_MOUSE.discard(str(button).lower())


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    mouse_click(x, y, button=button, count=2 if double else 1)


def click_human(x: int, y: int, jitter: int = 2, duration_ms: int = 180) -> None:
    """像人一样先把指针沿贝塞尔曲线移到目标，再按下/抬起。"""
    import random
    start = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(start))
    tx = int(x) + random.randint(-jitter, jitter)
    ty = int(y) + random.randint(-jitter, jitter)
    points = bezier_points(start.x, start.y, tx, ty, steps=max(8, duration_ms // 15))
    delay = duration_ms / 1000.0 / max(1, len(points))
    for px, py in points:
        move_mouse(px, py)
        time.sleep(delay)
    time.sleep(random.uniform(0.04, 0.09))
    down, up = _button_flags("left")
    _HELD_MOUSE.add("left")
    try:
        _mouse(0, 0, down)
        time.sleep(random.uniform(0.05, 0.12))
    finally:
        _mouse(0, 0, up)
        _HELD_MOUSE.discard("left")


def mouse_drag(x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None:
    """按住左键从 (x1,y1) 拖到 (x2,y2)，中间分多步移动。"""
    duration_ms = int(duration_ms)
    if duration_ms < 50 or duration_ms > MAX_DRAG_MS:
        raise ValueError(f"拖动时长必须在 50 到 {MAX_DRAG_MS} 毫秒之间")
    start_x, start_y = int(x1), int(y1)
    end_x, end_y = int(x2), int(y2)
    move_mouse(start_x, start_y)
    time.sleep(0.05)
    _mouse(0, 0, MOUSEEVENTF_LEFTDOWN)
    steps = max(2, min(60, duration_ms // 25))
    delay = duration_ms / 1000.0 / steps
    try:
        for index in range(1, steps + 1):
            ratio = index / steps
            current_x = int(round(start_x + (end_x - start_x) * ratio))
            current_y = int(round(start_y + (end_y - start_y) * ratio))
            nx, ny = _absolute(current_x, current_y)
            _mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
            time.sleep(delay)
    finally:
        _mouse(0, 0, MOUSEEVENTF_LEFTUP)
        _HELD_MOUSE.discard("left")


def mouse_scroll(x: int, y: int, clicks: int) -> None:
    """把鼠标移到 (x,y) 后滚动滚轮，clicks 正数向上、负数向下。"""
    clicks = int(clicks)
    if clicks < -MAX_SCROLL_CLICKS or clicks > MAX_SCROLL_CLICKS:
        raise ValueError(f"滚动格数必须在 -{MAX_SCROLL_CLICKS} 到 {MAX_SCROLL_CLICKS} 之间")
    if clicks == 0:
        return
    move_mouse(int(x), int(y))
    time.sleep(0.05)
    delta = WHEEL_DELTA if clicks > 0 else -WHEEL_DELTA
    for _ in range(abs(clicks)):
        _mouse(0, 0, MOUSEEVENTF_WHEEL, data=delta)
        time.sleep(0.03)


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
    pressed: list[int] = []
    try:
        for mod in modifiers:
            vk = VK.get(mod)
            if vk is None:
                raise ValueError(f"不认识的修饰键：{mod}")
            _key_event(vk)
            pressed.append(vk)
            _HELD_KEYS.add(vk)
        vk = VK.get(main)
        if vk is None:
            if len(main) == 1:
                vk = ord(main.upper())
            else:
                raise ValueError(f"不认识的按键：{main}")
        _key_event(vk)
        pressed.append(vk)
        _HELD_KEYS.add(vk)
    finally:
        for vk in reversed(pressed):
            try:
                _key_event(vk, KEYEVENTF_KEYUP)
            except Exception:
                pass
            _HELD_KEYS.discard(vk)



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
