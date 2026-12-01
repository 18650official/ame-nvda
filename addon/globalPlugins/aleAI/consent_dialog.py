# -*- coding: utf-8 -*-
"""首次使用协议对话框，以及设置里的隐私编辑对话框。"""

from __future__ import annotations

from typing import Callable

import wx

import consent as consent_mod
import ui_theme

INTRO = """Ale AI 是运行在 NVDA 里的助手，默认只在本机工作。

- 语音识别在本机完成，音频不会上传。
- 截图和问题只在你要求时发给你配置的模型服务商，用于生成回答。
- 插件不会主动上传任何数据。

下面三项是可选的匿名信息，默认全部关闭。你可以随时在设置里修改或撤回。"""

RIGHTS = """你的权利：
- 随时在设置里关闭任何一项，或撤回全部同意；撤回后重启 NVDA 生效。
- 卸载插件会删除本机保存的同意记录。
- 不同意本协议也可以卸载插件；同意前插件不会启动。"""


class ConsentDialog(wx.Dialog):
    def __init__(
        self,
        parent: wx.Window | None,
        store: consent_mod.ConsentStore,
        mode: str,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        title = "Ale AI 使用协议" if mode == "first" else "Ale AI 隐私设置"
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store
        self.mode = mode
        self.on_done = on_done
        self.telemetry_boxes: dict[str, wx.CheckBox] = {}
        self.agreement: wx.CheckBox | None = None
        self._build()
        self.SetSize((720, 680))
        self.SetMinSize((560, 480))
        ui_theme.apply_dark(self)
        self.Centre()

    def _build(self) -> None:
        outer = wx.BoxSizer(wx.VERTICAL)
        text = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.BORDER_SIMPLE)
        text.SetName("协议内容")
        body = INTRO + "\n\n" + RIGHTS
        text.SetValue(body)
        text.SetInsertionPoint(0)
        outer.Add(text, 1, wx.EXPAND | wx.ALL, 10)

        heading = wx.StaticText(self, label="可选的信息收集（默认全部关闭）")
        heading.SetName("信息收集标题")
        outer.Add(heading, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        for key, label, reason in consent_mod.TELEMETRY_ITEMS:
            box = wx.CheckBox(self, label=label)
            box.SetName(label)
            box.SetValue(bool(self.store.data.get("telemetry", {}).get(key, False)))
            box.SetToolTip(reason)
            self.telemetry_boxes[key] = box
            outer.Add(box, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            note = wx.StaticText(self, label=reason)
            note.SetName(label + "说明")
            note.Wrap(640)
            outer.Add(note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        if self.mode == "first":
            self.agreement = wx.CheckBox(self, label="我已阅读并同意上述协议")
            self.agreement.SetName("同意协议")
            self.agreement.Bind(wx.EVT_CHECKBOX, lambda _e: self._update_buttons())
            outer.Add(self.agreement, 0, wx.ALL, 10)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        if self.mode == "first":
            self.ok_button = wx.Button(self, label="同意并继续")
            self.ok_button.SetName("同意并继续")
            self.cancel_button = wx.Button(self, label="不同意并退出")
            self.cancel_button.SetName("不同意并退出")
            buttons.Add(self.ok_button, 0, wx.RIGHT, 8)
            buttons.Add(self.cancel_button, 0)
        else:
            self.ok_button = wx.Button(self, label="保存")
            self.ok_button.SetName("保存")
            self.withdraw_button = wx.Button(self, label="撤回全部同意")
            self.withdraw_button.SetName("撤回全部同意")
            self.cancel_button = wx.Button(self, label="取消")
            self.cancel_button.SetName("取消")
            buttons.Add(self.ok_button, 0, wx.RIGHT, 8)
            buttons.Add(self.withdraw_button, 0, wx.RIGHT, 8)
            buttons.Add(self.cancel_button, 0)
            self.withdraw_button.Bind(wx.EVT_BUTTON, self._on_withdraw)
        outer.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 10)

        self.SetSizer(outer)
        self.ok_button.Bind(wx.EVT_BUTTON, self._on_ok)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        self._update_buttons()

    def _update_buttons(self) -> None:
        if self.mode == "first" and self.agreement is not None:
            self.ok_button.Enable(bool(self.agreement.GetValue()))

    def _selected(self) -> dict:
        return {key: bool(box.GetValue()) for key, box in self.telemetry_boxes.items()}

    def _on_ok(self, _event: wx.CommandEvent) -> None:
        if self.mode == "first" and not (self.agreement and self.agreement.GetValue()):
            return
        self.store.save(self._selected())
        if self.on_done:
            self.on_done()
        self.EndModal(wx.ID_OK)

    def _on_withdraw(self, _event: wx.CommandEvent) -> None:
        self.store.withdraw()
        if self.on_done:
            self.on_done()
        self.EndModal(wx.ID_OK)
