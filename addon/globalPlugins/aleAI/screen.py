# -*- coding: utf-8 -*-
"""屏幕截图：GDI 抓取 + wx 编码 JPEG。必须在 NVDA 主线程调用。"""

from __future__ import annotations

import ctypes
import os
import tempfile
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import wx

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


@dataclass
class Shot:
    jpeg: bytes
    left: int
    top: int
    width: int
    height: int


def virtual_screen() -> tuple[int, int, int, int]:
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def capture_rgb(rect: tuple[int, int, int, int] | None = None) -> tuple[bytes, int, int, int, int]:
    vx, vy, vw, vh = virtual_screen()
    if rect is None:
        x, y, w, h = vx, vy, vw, vh
    else:
        x, y, w, h = rect
        w = max(1, min(w, vx + vw - x))
        h = max(1, min(h, vy + vh - y))
    screen_dc = user32.GetDC(0)
    if not screen_dc:
        raise OSError("无法获取屏幕 DC")
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bitmap = gdi32.CreateCompatibleBitmap(screen_dc, w, h)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        if not gdi32.BitBlt(mem_dc, 0, 0, w, h, screen_dc, x, y, SRCCOPY):
            raise OSError("BitBlt 失败")
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = w
        info.bmiHeader.biHeight = -h  # 自上而下
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0
        buffer = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(
            mem_dc, bitmap, 0, h, buffer, ctypes.byref(info), DIB_RGB_COLORS
        ):
            raise OSError("GetDIBits 失败")
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, screen_dc)
    return buffer.raw, x, y, w, h


def _encode(rgb: bytes, width: int, height: int, max_width: int = 1600) -> bytes:
    image = wx.Image(width, height, rgb)
    if width > max_width:
        image = image.Scale(max_width, int(height * max_width / width), wx.IMAGE_QUALITY_HIGH)
    image.SetOption(wx.IMAGE_OPTION_QUALITY, "85")
    fd, path = tempfile.mkstemp(suffix=".jpg", prefix="ale-shot-")
    os.close(fd)
    try:
        image.SaveFile(path, wx.BITMAP_TYPE_JPEG)
        with open(path, "rb") as handle:
            return handle.read()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def capture(rect: tuple[int, int, int, int] | None = None, max_width: int = 1600) -> Shot:
    """截整个虚拟屏幕或指定矩形（物理像素）。"""
    raw, x, y, w, h = capture_rgb(rect)
    rgb = _bgra_to_rgb(raw, w, h)
    jpeg = _encode(rgb, w, h, max_width=max_width)
    return Shot(jpeg=jpeg, left=x, top=y, width=w, height=h)


def _bgra_to_rgb(data: bytes, width: int, height: int) -> bytes:
    out = bytearray(width * height * 3)
    step = width * 4
    index = 0
    for row in range(height):
        base = row * step
        for col in range(0, step, 4):
            b = data[base + col]
            g = data[base + col + 1]
            r = data[base + col + 2]
            out[index] = r
            out[index + 1] = g
            out[index + 2] = b
            index += 3
    return bytes(out)


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    rect = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    if width <= 0 or height <= 0:
        return None
    return int(rect.left), int(rect.top), width, height


def rect_for_object(obj: Any, padding: int = 8) -> tuple[int, int, int, int] | None:
    try:
        loc = getattr(obj, "location", None)
    except Exception:
        return None
    if not loc:
        return None
    left = int(getattr(loc, "left", 0)) - padding
    top = int(getattr(loc, "top", 0)) - padding
    right = int(getattr(loc, "right", left)) + padding
    bottom = int(getattr(loc, "bottom", top)) + padding
    width = max(1, right - left)
    height = max(1, bottom - top)
    return left, top, width, height
