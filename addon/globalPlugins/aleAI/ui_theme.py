# -*- coding: utf-8 -*-
"""深色界面。

两层：
1. **系统层**：wxWidgets 3.3 自带 MSW 非官方深色模式支持（``wx.App.MSWEnableDarkMode``），
   它会把标题栏、滚动条、原生按钮这些“不由我们绘制”的部分一起变深——这是标题栏
   看起来像有两层、白框闪烁的根因，靠 SetBackgroundColour 是修不掉的。
   必须在创建任何窗口之前调用。
2. **控件层**：显式给面板/文本框/列表上深色，避免个别控件没进主题时闪浅色。

系统开高对比度时一律不动，交给用户的主题。
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import byref, c_int

import wx

LOG = logging.getLogger("AleAI")

BG = wx.Colour(24, 26, 30)
BG_ALT = wx.Colour(32, 35, 41)
FG = wx.Colour(232, 234, 238)
MUTED = wx.Colour(165, 170, 180)
ACCENT = wx.Colour(79, 156, 249)
BORDER = wx.Colour(62, 66, 74)

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_CAPTION_COLOR = 35
DWMWA_BORDER_COLOR = 34
DWMWA_TEXT_COLOR = 36

_enabled = False


def _colorref(colour: wx.Colour) -> int:
    """wx.Colour → Win32 COLORREF（0x00BBGGRR）。"""
    return colour.Red() | (colour.Green() << 8) | (colour.Blue() << 16)


def _dwm_set(hwnd: int, attribute: int, value: int) -> bool:
    try:
        data = c_int(value)
        result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, attribute, byref(data), ctypes.sizeof(data)
        )
        return result == 0
    except Exception:  # noqa: BLE001
        return False


def _set_window_theme(hwnd: int, theme: str = "DarkMode_Explorer") -> None:
    try:
        if hwnd:
            ctypes.windll.uxtheme.SetWindowTheme(hwnd, theme, None)
    except Exception:  # noqa: BLE001
        pass


def enable_dark(app: wx.App | None) -> bool:
    """在创建任何窗口之前调用，打开系统级深色模式。"""
    global _enabled
    if _high_contrast():
        LOG.info("系统已开高对比度，跳过深色模式")
        return False
    if app is None:
        app = wx.GetApp()
    if app is not None:
        try:
            ok = bool(app.MSWEnableDarkMode(wx.App.DarkMode_Always))
            LOG.info("系统深色模式：%s", "已开启" if ok else "未生效")
            _enabled = ok
        except Exception:  # noqa: BLE001
            LOG.exception("开启系统深色模式失败")
        try:
            app.SetAppearance(wx.App.DarkMode_Always)
        except Exception:  # noqa: BLE001
            pass
    return _enabled


def apply_dark(window: wx.Window, *, recursive: bool = True) -> None:
    """给窗口和子控件上深色；系统高对比度时什么都不做。"""
    if _high_contrast():
        return
    try:
        window.SetBackgroundColour(BG)
        window.SetForegroundColour(FG)
    except Exception:  # noqa: BLE001
        pass
    hwnd = 0
    try:
        hwnd = int(window.GetHandle())
    except Exception:  # noqa: BLE001
        hwnd = 0
    if hwnd:
        # 只有顶层窗口才改 DWM（标题栏/边框/文字），子控件改了没有意义。
        if isinstance(window, (wx.TopLevelWindow, wx.Dialog)):
            _dwm_set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
            _dwm_set(hwnd, DWMWA_CAPTION_COLOR, _colorref(BG))
            _dwm_set(hwnd, DWMWA_BORDER_COLOR, _colorref(BORDER))
            _dwm_set(hwnd, DWMWA_TEXT_COLOR, _colorref(FG))
        else:
            _set_window_theme(hwnd)
    if recursive:
        for child in window.GetChildren():
            style_child(child)


def style_child(child: wx.Window) -> None:
    try:
        if isinstance(child, (wx.TextCtrl, wx.ListBox, wx.ListCtrl, wx.TreeCtrl)):
            child.SetBackgroundColour(BG_ALT)
            child.SetForegroundColour(FG)
            _set_window_theme(child.GetHandle())
        elif isinstance(child, (wx.StaticText, wx.CheckBox, wx.RadioButton)):
            child.SetForegroundColour(FG)
            child.SetBackgroundColour(BG)
        elif isinstance(child, wx.Panel):
            child.SetBackgroundColour(BG)
            child.SetForegroundColour(FG)
            _set_window_theme(child.GetHandle())
            for grandchild in child.GetChildren():
                style_child(grandchild)
    except Exception:  # noqa: BLE001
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
    except Exception:  # noqa: BLE001
        pass
    return False
