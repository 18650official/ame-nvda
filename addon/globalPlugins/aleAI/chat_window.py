# -*- coding: utf-8 -*-
"""右侧对话窗：消息列表 + 当前消息，像普通聊天应用一样用上下键浏览。"""

from __future__ import annotations

from typing import Callable

import wx

import ui_theme

WIDTH = 480
MAX_ITEMS = 300


class ChatWindow(wx.Frame):
    def __init__(
        self,
        on_submit: Callable[[str], None],
        on_stop: Callable[[], None],
        on_escape: Callable[[], None],
        on_hide: Callable[[], None],
        history: list[str] | None = None,
        on_history: Callable[[list[str]], None] | None = None,
    ) -> None:
        style = wx.CAPTION | wx.RESIZE_BORDER | wx.FRAME_NO_TASKBAR
        super().__init__(None, title="Ale AI", style=style)
        self.on_submit = on_submit
        self.on_stop = on_stop
        self.on_escape = on_escape
        self.on_hide = on_hide
        self.last_assistant = ""
        self.busy = False
        self.messages: list[tuple[str, str]] = []
        self.history = list(history or [])[-30:]
        self.history_index = len(self.history)
        self.history_draft = ""
        self._navigating = False
        self.on_history = on_history

        panel = wx.Panel(self)
        panel.SetName("Ale AI 面板")

        self.header = wx.StaticText(panel, label="Ale AI")
        self.header.SetName("标题")

        self.list_label = wx.StaticText(panel, label="消息列表")
        self.list_label.SetName("消息列表标签")
        self.message_list = wx.ListBox(panel, style=wx.LB_SINGLE)
        self.message_list.SetName("消息列表")
        self.message_list.SetToolTip("上下键选择消息")

        self.detail_label = wx.StaticText(panel, label="当前消息")
        self.detail_label.SetName("当前消息标签")
        self.detail = wx.TextCtrl(
            panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.BORDER_SIMPLE
        )
        self.detail.SetName("当前消息")
        self.detail.SetToolTip("左右键逐字读，上下键逐行读")

        self.input_label = wx.StaticText(panel, label="输入")
        self.input_label.SetName("输入标签")
        self.input = wx.TextCtrl(panel, style=wx.TE_PROCESS_ENTER)
        self.input.SetName("输入")
        self.input.SetHint("输入指令，回车发送")

        self.send_button = wx.Button(panel, label="发送")
        self.send_button.SetName("发送")
        self.stop_button = wx.Button(panel, label="停止")
        self.stop_button.SetName("停止")
        self.hide_button = wx.Button(panel, label="收起")
        self.hide_button.SetName("收起")

        self.status = wx.StaticText(panel, label="就绪")
        self.status.SetName("状态")

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        buttons.Add(self.send_button, 0, wx.RIGHT, 6)
        buttons.Add(self.stop_button, 0, wx.RIGHT, 6)
        buttons.Add(self.hide_button, 0)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.header, 0, wx.ALL | wx.EXPAND, 8)
        sizer.Add(self.list_label, 0, wx.LEFT | wx.RIGHT, 10)
        sizer.Add(self.message_list, 3, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 10)
        sizer.Add(self.detail_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        sizer.Add(self.detail, 4, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 10)
        sizer.Add(self.input_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        sizer.Add(self.input, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 10)
        sizer.Add(buttons, 0, wx.ALL, 10)
        sizer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        panel.SetSizer(sizer)

        self.SetMinSize((380, 520))
        self._place_on_right()

        self.input.Bind(wx.EVT_TEXT_ENTER, self._submit)
        self.input.Bind(wx.EVT_KEY_DOWN, self._on_input_key)
        self.input.Bind(wx.EVT_TEXT, self._on_input_text)
        self.send_button.Bind(wx.EVT_BUTTON, self._submit)
        self.stop_button.Bind(wx.EVT_BUTTON, lambda _e: self.on_stop())
        self.hide_button.Bind(wx.EVT_BUTTON, lambda _e: self.on_hide())
        self.message_list.Bind(wx.EVT_LISTBOX, self._on_select)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        for window in (self, self.input, self.detail, self.message_list):
            window.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

        ui_theme.apply_dark(self)
        self.set_busy(False)

    # ---------- 布局 ----------

    def _place_on_right(self) -> None:
        # 用 Win32 工作区（物理像素）定位，避免高 DPI / 远程桌面下窗口被推到屏幕外。
        import ctypes
        from ctypes import wintypes

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            ]

        user32 = ctypes.windll.user32
        rect = RECT()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            self.SetSize(800, 600, 480, 800)
            return
        hwnd = int(self.GetHandle())
        dpi = user32.GetDpiForWindow(hwnd) or 96
        width = int(WIDTH * dpi / 96)
        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)
        # 居中偏右放，保证整块都可见；用户仍然可以拖动。
        x = max(0, (screen_w - width) // 2)
        user32.SetWindowPos(hwnd, wintypes.HWND(0), x, 0, width, screen_h, 0x0040)

    def show_strip(self) -> None:
        try:
            if self.IsIconized():
                self.Restore()
        except Exception:
            pass
        self.Show()
        self.Raise()
        self._place_on_right()
        self.bring_to_front()
        self.focus_input()

    def bring_to_front(self) -> None:
        import ctypes

        try:
            hwnd = int(self.GetHandle())
            ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def hide_strip(self) -> None:
        self.Hide()

    # ---------- 内容 ----------

    def append(self, role: str, text: str) -> None:
        prefix = {"user": "你", "assistant": "AI", "system": "系统"}.get(role, role)
        self.messages.append((role, text))
        if len(self.messages) > MAX_ITEMS:
            self.messages = self.messages[-MAX_ITEMS:]
            self.message_list.Clear()
            for old_role, old_text in self.messages:
                self.message_list.Append(self._label(old_role, old_text))
        one_line = " ".join(text.split())
        if len(one_line) > 60:
            one_line = one_line[:60] + "…"
        self.message_list.Append(f"{prefix}：{one_line}")
        last = self.message_list.GetCount() - 1
        self.message_list.SetSelection(last)
        self.detail.SetValue(text)
        self.detail.SetInsertionPoint(0)
        if role == "assistant":
            self.last_assistant = text

    @staticmethod
    def _label(role: str, text: str) -> str:
        prefix = {"user": "你", "assistant": "AI", "system": "系统"}.get(role, role)
        one_line = " ".join(text.split())
        if len(one_line) > 60:
            one_line = one_line[:60] + "…"
        return f"{prefix}：{one_line}"

    def _on_select(self, event: wx.CommandEvent) -> None:
        index = event.GetSelection()
        if 0 <= index < len(self.messages):
            self.detail.SetValue(self.messages[index][1])
            self.detail.SetInsertionPoint(0)
        event.Skip()

    def set_status(self, text: str) -> None:
        self.status.SetLabel(text)

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.send_button.Enable(not busy)
        self.stop_button.Enable(busy)
        self.input.Enable(True)

    def focus_input(self) -> None:
        self.input.SetFocus()

    # ---------- 事件 ----------

    def _on_input_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key in (wx.WXK_UP, wx.WXK_DOWN) and not (
            event.ControlDown() or event.AltDown() or event.ShiftDown()
        ):
            if key == wx.WXK_UP:
                if self.history_index == len(self.history):
                    self.history_draft = self.input.GetValue()
                if self.history_index > 0:
                    self.history_index -= 1
                    self._set_input(self.history[self.history_index])
            else:
                if self.history_index < len(self.history) - 1:
                    self.history_index += 1
                    self._set_input(self.history[self.history_index])
                elif self.history_index == len(self.history) - 1:
                    self.history_index = len(self.history)
                    self._set_input(self.history_draft)
            return
        event.Skip()

    def _set_input(self, text: str) -> None:
        self._navigating = True
        try:
            self.input.SetValue(text)
            self.input.SetInsertionPointEnd()
        finally:
            self._navigating = False

    def _on_input_text(self, event: wx.CommandEvent) -> None:
        if not self._navigating:
            self.history_index = len(self.history)
            self.history_draft = self.input.GetValue()
        event.Skip()

    def _submit(self, _event: wx.CommandEvent) -> None:
        text = self.input.GetValue().strip()
        if not text:
            return
        if self.busy:
            self.set_status("正在处理，按 Esc 可停止")
            return
        self.input.SetValue("")
        if not self.history or self.history[-1] != text:
            self.history.append(text)
            self.history = self.history[-30:]
        self.history_index = len(self.history)
        self.history_draft = ""
        if self.on_history:
            try:
                self.on_history(list(self.history))
            except Exception:
                pass
        self.append("user", text)
        self.on_submit(text)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.on_escape()
            return
        event.Skip()

    def _on_close(self, event: wx.CloseEvent) -> None:
        event.Veto()
        self.on_hide()
