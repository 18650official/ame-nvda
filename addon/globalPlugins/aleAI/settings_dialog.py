# -*- coding: utf-8 -*-
"""设置窗口：深色、标准控件、每个控件都有名字，NVDA 可以正常朗读。"""

from __future__ import annotations

import os
import threading
from typing import Any, Callable

import wx

import ui_theme
from settings import Settings

FIELDS: list[tuple[str, str, str, str, Any]] = [
    # section, key, label, kind, extra
    ("api", "base_url", "API 地址", "text", None),
    ("api", "api_key", "API Key", "password", None),
    ("api", "model", "对话模型", "text", None),
    ("api", "vision_model", "视觉模型", "text", None),
    ("api", "temperature", "温度（0 到 2）", "float", None),
    ("api", "max_tokens", "最大输出 Token", "int", None),
    ("api", "timeout", "超时（秒）", "int", None),
    ("api", "proxy", "代理（可空，例如 http://127.0.0.1:7897）", "text", None),
    ("context", "budget_tokens", "上下文预算 Token", "int", None),
    ("context", "compress_at", "压缩阈值（0.5 到 0.95）", "float", None),
    ("context", "target", "压缩目标水位（0.1 到 0.5）", "float", None),
    ("context", "retention_days", "归档保留天数", "int", None),
    ("context", "archive_dir", "归档目录（可空）", "text", None),
    ("context", "clear_on_request", "说“清空上下文”时自动清空", "bool", None),
    ("speech", "speak_answers", "朗读 AI 回答", "bool", None),
    ("speech", "earcons", "播放提示音", "bool", None),
    ("voice", "input_source", "输入来源（phone 预留）", "choice", ["pc", "phone"]),
    ("voice", "device_index", "音频输入设备", "device", None),
    ("voice", "stt_provider", "语音识别方式", "choice", ["local", "auto", "openai", "sapi", "off"]),
    ("voice", "stt_base_url", "语音识别地址（OpenAI 兼容）", "text", None),
    ("voice", "stt_api_key", "语音识别 Key", "password", None),
    ("voice", "stt_model", "语音识别模型", "text", None),
    ("voice", "silence_ms", "静音判定（毫秒）", "int", None),
    ("hotkeys", "settings", "打开设置", "gesture", None),
    ("hotkeys", "chat", "打开 AI 对话", "gesture", None),
    ("hotkeys", "voice", "语音输入", "gesture", None),
    ("hotkeys", "read_screen", "读屏幕", "gesture", None),
    ("hotkeys", "reread", "重读上一条", "gesture", None),
    ("hotkeys", "stop", "停止 AI", "gesture", None),
    ("logging", "level", "日志级别", "choice", ["debug", "info", "off"]),
    ("tools", "everything_enabled", "启用 Everything 文件搜索", "bool", None),
    ("tools", "everything_path", "Everything 的 es.exe 路径", "text", None),
    ("behavior", "open_window", "唤醒时打开对话窗", "bool", None),
    ("behavior", "confirm_risky", "高风险操作先确认", "bool", None),
    ("behavior", "max_steps", "单次最多工具步数", "int", None),
    ("behavior", "max_tree_nodes", "控件树节点上限", "int", None),
    ("screenshot", "max_depth", "截图裁切层数上限", "int", None),
    ("screenshot", "max_variant_depth", "截图变体层数上限（图像处理）", "int", None),
    ("screenshot", "target_height", "截图目标高度（像素）", "int", None),
]

SECTION_TITLES = {
    "api": "模型接口",
    "context": "上下文与归档",
    "speech": "朗读与提示音",
    "voice": "语音输入",
    "hotkeys": "快捷键（格式 kb:NVDA+alt+space）",
    "behavior": "行为",
    "screenshot": "截图与场景",
    "tools": "工具",
    "logging": "日志",
}


class SettingsDialog(wx.Dialog):
    def __init__(
        self,
        parent: wx.Window | None,
        settings: Settings,
        on_test: Callable[[Settings], str] | None = None,
        on_saved: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, title="Ale AI 设置", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.settings = settings
        self.on_test = on_test
        self.on_saved = on_saved
        self.controls: dict[tuple[str, str], wx.Window] = {}
        self._device_map: list[tuple[int, str]] = []
        self._closing = False
        self._build()
        self.SetSize((720, 720))
        self.SetMinSize((560, 480))
        ui_theme.apply_dark(self)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._close_accel_id = wx.NewIdRef()
        self.SetAcceleratorTable(
            wx.AcceleratorTable(
                [
                    (wx.ACCEL_CTRL, ord("W"), int(self._close_accel_id)),
                ]
            )
        )
        self.Bind(wx.EVT_MENU, self._close_window, id=int(self._close_accel_id))
        self._bind_close_keys(self)
        self.Centre()

    # ---------- 构建 ----------

    def _build(self) -> None:
        outer = wx.BoxSizer(wx.VERTICAL)

        # 最上面一行：导出诊断包。测试者反馈 bug 时先按这个，不用自己去找日志。
        top = wx.BoxSizer(wx.HORIZONTAL)
        self.report_button = wx.Button(self, label="导出诊断包")
        self.report_button.SetName("导出诊断包")
        self.report_button.SetToolTip(
            "把带时间戳的日志、最近的截图、转写源文件和它们的哈希打成一个 zip，"
            "放到下载文件夹，文件名是 AME_REPORT_时间_用户名.zip"
        )
        self.report_hint = wx.StaticText(
            self, label="导出日志、最近截图和转写记录（发给我们定位问题）"
        )
        self.report_hint.SetName("导出诊断包说明")
        top.Add(self.report_button, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top.Add(self.report_hint, 1, wx.ALIGN_CENTER_VERTICAL)
        outer.Add(top, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.report_button.Bind(wx.EVT_BUTTON, self._on_export_report)

        scroll = wx.ScrolledWindow(self, style=wx.VSCROLL)
        scroll.SetScrollRate(0, 16)
        scroll.SetName("设置内容")
        grid = wx.BoxSizer(wx.VERTICAL)

        current_section = ""
        flex: wx.FlexGridSizer | None = None
        for section, key, label, kind, extra in FIELDS:
            if section != current_section:
                current_section = section
                title = wx.StaticText(scroll, label=SECTION_TITLES.get(section, section))
                font = title.GetFont()
                font.SetWeight(wx.FONTWEIGHT_BOLD)
                title.SetFont(font)
                grid.Add(title, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 8)
                flex = wx.FlexGridSizer(cols=2, vgap=6, hgap=10)
                flex.AddGrowableCol(1, 1)
                grid.Add(flex, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
            assert flex is not None
            text = wx.StaticText(scroll, label=label)
            control = self._make_control(scroll, section, key, kind, extra)
            control.SetName(label)
            self.controls[(section, key)] = control
            flex.Add(text, 0, wx.ALIGN_CENTER_VERTICAL)
            flex.Add(control, 1, wx.EXPAND)

        scroll.SetSizer(grid)
        outer.Add(scroll, 1, wx.EXPAND | wx.ALL, 8)

        self.status = wx.StaticText(self, label="")
        self.status.SetName("状态")
        outer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.privacy_button = wx.Button(self, label="隐私与数据")
        self.privacy_button.SetName("隐私与数据")
        self.test_button = wx.Button(self, label="测试连接")
        self.test_button.SetName("测试连接")
        self.save_button = wx.Button(self, label="保存")
        self.save_button.SetName("保存")
        self.cancel_button = wx.Button(self, label="取消")
        self.cancel_button.SetName("取消")
        buttons.Add(self.privacy_button, 0, wx.RIGHT, 8)
        buttons.Add(self.test_button, 0, wx.RIGHT, 8)
        buttons.AddStretchSpacer()
        buttons.Add(self.save_button, 0, wx.RIGHT, 8)
        buttons.Add(self.cancel_button, 0)
        outer.Add(buttons, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        self.SetSizer(outer)
        self.privacy_button.Bind(wx.EVT_BUTTON, self._on_privacy)
        self.test_button.Bind(wx.EVT_BUTTON, self._on_test)
        self.save_button.Bind(wx.EVT_BUTTON, self._on_save)
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self._request_close(wx.ID_CANCEL))

    def _make_control(
        self, parent: wx.Window, section: str, key: str, kind: str, extra: Any
    ) -> wx.Window:
        value = self.settings.get(section, key, "")
        if kind == "device":
            import voice

            devices = voice.local_devices()
            self._device_map = [(-1, "Windows 默认输入")] + [
                (int(item["index"]), f"{item['name']} (#{item['index']})")
                for item in devices
            ]
            control = wx.Choice(parent, choices=[label for _idx, label in self._device_map])
            try:
                current = int(value)
            except Exception:
                current = -1
            for pos, (idx, _label) in enumerate(self._device_map):
                if idx == current:
                    control.SetSelection(pos)
                    break
            return control
        if kind == "bool":
            control = wx.CheckBox(parent)
            control.SetValue(bool(value))
            return control
        if kind == "choice":
            control = wx.Choice(parent, choices=list(extra or []))
            try:
                control.SetSelection(list(extra or []).index(str(value)))
            except ValueError:
                control.SetSelection(0)
            return control
        if kind == "password":
            return wx.TextCtrl(parent, value=str(value), style=wx.TE_PASSWORD)
        return wx.TextCtrl(parent, value=str(value))

    # ---------- 收集 ----------

    def collect(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for section, key, _label, kind, _extra in FIELDS:
            control = self.controls[(section, key)]
            if kind == "bool":
                value: Any = control.GetValue()
            elif kind == "choice":
                value = control.GetStringSelection() or "auto"
            elif kind == "device":
                pos = control.GetSelection()
                value = self._device_map[pos][0] if 0 <= pos < len(self._device_map) else -1
            else:
                raw = control.GetValue().strip()
                if kind == "int":
                    try:
                        value = int(float(raw))
                    except ValueError:
                        value = self.settings.get(section, key)
                elif kind == "float":
                    try:
                        value = float(raw)
                    except ValueError:
                        value = self.settings.get(section, key)
                else:
                    value = raw
            data.setdefault(section, {})[key] = value
        return data

    def _apply_to_settings(self) -> None:
        data = self.collect()
        for section, values in data.items():
            for key, value in values.items():
                self.settings.set(section, key, value)
        self.settings.save()

    def _bind_close_keys(self, widget: wx.Window) -> None:
        try:
            widget.Bind(wx.EVT_KEY_DOWN, self._on_any_key)
            for child in widget.GetChildren():
                self._bind_close_keys(child)
        except Exception:
            pass

    def _request_close(self, modal_code: int = wx.ID_CANCEL) -> None:
        if self._closing:
            return
        self._closing = True
        if self.IsModal():
            self.EndModal(modal_code)
        else:
            self.Close()

    def _on_any_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE or (key == ord("W") and event.ControlDown()):
            self._request_close(wx.ID_CANCEL)
            return
        event.Skip()

    def _close_window(self, _event: wx.CommandEvent) -> None:
        self._request_close(wx.ID_CANCEL)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE or (key == ord("W") and event.ControlDown()):
            self._request_close(wx.ID_CANCEL)
            return
        event.Skip()

    def _on_save(self, _event: wx.CommandEvent) -> None:
        self._apply_to_settings()
        if self.on_saved:
            try:
                self.on_saved()
            except Exception:
                pass
        self._request_close(wx.ID_OK)

    def _on_privacy(self, _event: wx.CommandEvent) -> None:
        import consent as consent_mod
        from consent_dialog import ConsentDialog

        store = consent_mod.ConsentStore(self.settings.config_dir)
        dialog = ConsentDialog(self, store, "edit")
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()
        self.status.SetLabel("隐私设置已更新；撤回同意后重启 NVDA 生效")

    def _on_export_report(self, _event: wx.CommandEvent) -> None:
        """一键导出诊断包：后台打包，完成后把路径念出来。"""
        import report as report_mod

        self.report_button.Disable()
        self.status.SetLabel("正在打包诊断包……")
        config_dir = getattr(self.settings, "config_dir", None)
        if config_dir is None:
            self.status.SetLabel("导出失败：找不到配置目录")
            self.report_button.Enable()
            return

        def worker() -> None:
            try:
                path = report_mod.build_report(config_dir)
                wx.CallAfter(self._report_done, str(path), "")
            except Exception as exc:  # noqa: BLE001
                wx.CallAfter(self._report_done, "", str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _report_done(self, path: str, error: str) -> None:
        self.report_button.Enable()
        if error:
            self.status.SetLabel("导出失败：" + error)
            try:
                import ui

                ui.message("导出诊断包失败：" + error)
            except Exception:  # noqa: BLE001
                pass
            return
        self.status.SetLabel("已导出：" + path)
        try:
            import ui

            ui.message("诊断包已导出到下载文件夹：" + os.path.basename(path))
        except Exception:  # noqa: BLE001
            pass

    def _on_test(self, _event: wx.CommandEvent) -> None:
        if not self.on_test:
            return
        self.status.SetLabel("正在测试……")
        snapshot = Settings(self.settings.config_dir)
        snapshot.data = self.collect()

        def worker() -> None:
            try:
                result = self.on_test(snapshot)
            except Exception as exc:  # noqa: BLE001
                result = "测试失败：" + str(exc)
            wx.CallAfter(self.status.SetLabel, result)

        threading.Thread(target=worker, daemon=True).start()
