# -*- coding: utf-8 -*-
"""深色主题辅助：只改颜色，不替换控件，保证 NVDA 能读出角色和名称。"""

from __future__ import annotations

import ctypes
from ctypes import byref, c_int

import wx

BG = wx.Colour(30, 30, 30)
BG_ALT = wx.Colour(38, 38, 38)
FG = wx.Colour(232, 232, 232)
MUTED = wx.Colour(170, 170, 170)
ACCENT = wx.Colour(79, 156, 249)
BORDER = wx.Colour(64, 64, 64)

DWMWA_USE_IMMERSIVE_DARK_MODE = 20


def _dwm_dark(hwnd: int) -> None:
    try:
        value = c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass


def _set_window_theme(hwnd: int, theme: str = "DarkMode_Explorer") -> None:
    try:
        ctypes.windll.uxtheme.SetWindowTheme(hwnd, theme, None)
    except Exception:
        pass


def apply_dark(window: wx.Window, *, recursive: bool = True) -> None:
    """给窗口和子控件上深色。系统高对比度开启时不做任何事。"""
    if _high_contrast():
        return
    try:
        window.SetBackgroundColour(BG)
        window.SetForegroundColour(FG)
    except Exception:
        pass
    hwnd = window.GetHandle()
    _dwm_dark(hwnd)
    _set_window_theme(hwnd)
    if recursive:
        for child in window.GetChildren():
            style_child(child)


def style_child(child: wx.Window) -> None:
    try:
        if isinstance(child, (wx.TextCtrl, wx.ListBox, wx.ListCtrl)):
            child.SetBackgroundColour(BG_ALT)
            child.SetForegroundColour(FG)
            _set_window_theme(child.GetHandle())
        elif isinstance(child, (wx.StaticText, wx.CheckBox, wx.RadioButton)):
            child.SetForegroundColour(FG)
            child.SetBackgroundColour(BG)
        elif isinstance(child, wx.Panel):
            child.SetBackgroundColour(BG)
            child.SetForegroundColour(FG)
            for grandchild in child.GetChildren():
                style_child(grandchild)
    except Exception:
        pass


def _high_contrast() -> bool:
    try:
        class HIGHCONTRAST(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("dwFlags", ctypes.c_uint),
                ("lpszDefaultScheme", ctypes.c_wchar_p),
            ]

        hc = HIGHCONTRAST()
        hc.cbSize = ctypes.sizeof(HIGHCONTRAST)
        if ctypes.windll.user32.SystemParametersInfoW(0x0042, hc.cbSize, byref(hc), 0):
            return bool(hc.dwFlags & 0x00000001)
    except Exception:
        pass
    return False
