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
    ("startup", "auto_run", "开机自动启动（登录 Windows 后自动运行）", "bool", None),
    ("speech", "rate", "朗读语速（1 到 100）", "rate", None),
    ("speech", "double", "双倍语速（勾上后再用滑块微调）", "bool", None),
    ("speech", "voice", "朗读音色", "voice", None),
    ("speech", "verbosity", "播报粒度", "choice", [("详细：过程、结果都说", "detailed"), ("简略：只说结果和错误", "simple")]),
    ("speech", "speak_process", "播报过程（正在截屏、读屏幕…）", "bool", None),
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
    "startup": "启动",
    "speech": "朗读与提示音",
    "api": "模型接口",
    "context": "上下文与归档",
    "voice": "语音输入",
    "hotkeys": "全局快捷键（写成 ctrl+alt+p 这样，必须有 Ctrl/Alt/Win）",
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
        on_preview: Callable[[int, bool], None] | None = None,
    ) -> None:
        super().__init__(parent, title="Ale AI 设置", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.settings = settings
        self.on_test = on_test
        self.on_saved = on_saved
        self.on_preview = on_preview
        self.controls: dict[tuple[str, str], wx.Window] = {}
        self._device_map: list[tuple[int, str]] = []
        self._choice_map: dict[tuple[str, str], dict[str, Any]] = {}
        self._build()
        self.SetSize((1000, 780))
        self.SetMinSize((820, 520))
        ui_theme.apply_dark(self)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._close_accel_id = wx.NewIdRef()
        self._save_accel_id = wx.NewIdRef()
        self.SetAcceleratorTable(
            wx.AcceleratorTable(
                [
                    (wx.ACCEL_CTRL, ord("W"), int(self._close_accel_id)),
                    (wx.ACCEL_CTRL, ord("S"), int(self._save_accel_id)),
                ]
            )
        )
        self.Bind(wx.EVT_MENU, self._close_window, id=int(self._close_accel_id))
        self.Bind(wx.EVT_MENU, self._on_save, id=int(self._save_accel_id))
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

        # 分区顺序：最常用的在最上面。语音排第一，模型接口第二。
        order = ["startup", "speech", "api", "voice", "hotkeys", "tools", "behavior", "screenshot", "context", "logging"]
        ordered = sorted(FIELDS, key=lambda item: order.index(item[0]) if item[0] in order else 99)
        current_section = ""
        flex: wx.FlexGridSizer | None = None
        for section, key, label, kind, extra in ordered:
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
            if kind in ("rate", "voice"):
                # 语速/音色旁边放“试听”，拖完滑块立刻能听出来，不用先保存。
                row = wx.BoxSizer(wx.HORIZONTAL)
                row.Add(control, 1, wx.EXPAND)
                button = wx.Button(scroll, label="试听(&T)")
                button.SetName("试听")
                button.SetToolTip("用当前滑块上的语速念一句，不需要先保存")
                if kind == "rate":
                    self.preview_rate_button = button
                else:
                    self.preview_voice_button = button
                button.Bind(
                    wx.EVT_BUTTON,
                    lambda _e, s=section, k=key: self._preview(s, k),
                )
                # 注意：wx.EXPAND 和 ALIGN_* 不能同时给一个 sizer.Add，否则 wx 会
                # 抛断言（CheckSizerFlags）把整个设置窗口建不出来。
                row.Add(button, 0, wx.LEFT, 6)
                flex.Add(row, 1, wx.EXPAND)
            else:
                flex.Add(control, 1, wx.EXPAND)

        # ---- 快捷键状态：列出现有绑定，并能检测是否被别的程序占用 ----
        hotkey_title = wx.StaticText(scroll, label="快捷键状态（系统级热键，在任何程序里都能触发）")
        hotkey_font = hotkey_title.GetFont()
        hotkey_font.SetWeight(wx.FONTWEIGHT_BOLD)
        hotkey_title.SetFont(hotkey_font)
        grid.Add(hotkey_title, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 8)
        self.hotkey_button = wx.Button(scroll, label="检查冲突")
        self.hotkey_button.SetName("检查快捷键冲突")
        self.hotkey_report = wx.TextCtrl(
            scroll, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 130)
        )
        self.hotkey_report.SetName("快捷键状态")
        grid.Add(self.hotkey_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        grid.Add(self.hotkey_report, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.hotkey_button.Bind(wx.EVT_BUTTON, lambda _e: self._refresh_hotkeys(check=True))
        self._refresh_hotkeys(check=False)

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
        self.save_button = wx.Button(self, label="保存(&S)")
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
        self.cancel_button.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        # 回车 = 保存（盲人用户不用去找按钮），Ctrl+S 也可以。
        try:
            self.save_button.SetDefault()
        except Exception:  # noqa: BLE001
            pass

    def _voice_names(self) -> list[str]:
        """列出系统里的 SAPI / OneCore 语音（读注册表，不依赖 COM）。"""
        import winreg

        names: list[str] = []
        roots = (
            r"SOFTWARE\Microsoft\Speech\Voices\Tokens",
            r"SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens",
        )
        for root in roots:
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    key = winreg.OpenKey(hive, root)
                except OSError:
                    continue
                try:
                    for index in range(winreg.QueryInfoKey(key)[0]):
                        sub = None
                        try:
                            sub = winreg.OpenKey(key, winreg.EnumKey(key, index))
                            label, _kind = winreg.QueryValueEx(sub, "")
                        except OSError:
                            continue
                        finally:
                            if sub is not None:
                                winreg.CloseKey(sub)
                        text = str(label or "").strip()
                        if text and text not in names:
                            names.append(text)
                finally:
                    winreg.CloseKey(key)
        return names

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
        if kind == "rate":
            try:
                current = max(1, min(100, int(float(value))))
            except Exception:  # noqa: BLE001
                current = 50
            control = wx.Slider(parent, value=current, minValue=1, maxValue=100,
                                style=wx.SL_HORIZONTAL | wx.SL_LABELS)
            return control
        if kind == "percent":
            try:
                current = max(10, min(200, int(float(value))))
            except Exception:  # noqa: BLE001
                current = 100
            control = wx.SpinCtrl(parent, min=10, max=200, initial=current)
            control.SetIncrement(5)
            return control
        if kind == "voice":
            names = self._voice_names()
            labels = ["系统默认"] + names
            control = wx.Choice(parent, choices=labels)
            try:
                position = labels.index(str(value)) if str(value) in labels else 0
            except Exception:  # noqa: BLE001
                position = 0
            control.SetSelection(position)
            return control
        if kind == "choice":
            pairs = list(extra or [])
            labelled = bool(pairs) and isinstance(pairs[0], tuple)
            if labelled:
                self._choice_map[(section, key)] = {str(label): val for label, val in pairs}
                choices = [str(label) for label, _val in pairs]
                position = 0
                for index, (_label, val) in enumerate(pairs):
                    if str(val) == str(value):
                        position = index
                        break
            else:
                choices = [str(item) for item in pairs]
                position = 0
                if str(value) in choices:
                    position = choices.index(str(value))
            control = wx.Choice(parent, choices=choices)
            control.SetSelection(position)
            return control
        if kind == "password":
            return wx.TextCtrl(parent, value=str(value), style=wx.TE_PASSWORD)
        return wx.TextCtrl(parent, value=str(value))

    # ---------- 收集 ----------

    def _preview(self, section: str, key: str) -> None:
        """试听：直接把滑块/下拉框里的当前值推给朗读层，不写配置。"""
        if not callable(self.on_preview):
            self.status.SetLabel("试听只在独立版里可用")
            return
        rate = 50
        double = False
        control = self.controls.get(("speech", "rate"))
        if control is not None:
            try:
                rate = int(control.GetValue())
            except Exception:  # noqa: BLE001
                rate = 50
        control = self.controls.get(("speech", "double"))
        if control is not None:
            try:
                double = bool(control.GetValue())
            except Exception:  # noqa: BLE001
                double = False
        try:
            self.on_preview(rate, double)
            self.status.SetLabel(f"试听：语速 {rate}{'（双倍）' if double else ''}")
        except Exception as exc:  # noqa: BLE001
            self.status.SetLabel("试听失败：" + str(exc))

    def collect(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for section, key, _label, kind, _extra in FIELDS:
            control = self.controls[(section, key)]
            if kind == "bool":
                value: Any = control.GetValue()
            elif kind == "rate":
                value = int(control.GetValue())
            elif kind == "percent":
                try:
                    value = int(control.GetValue())
                except Exception:  # noqa: BLE001
                    value = 100
            elif kind == "voice":
                label = control.GetStringSelection()
                value = "" if label in ("", "系统默认") else label
            elif kind == "choice":
                label = control.GetStringSelection()
                mapping = self._choice_map.get((section, key)) or {}
                value = mapping.get(label, label or "auto")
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


    # ---------- 快捷键状态 ----------
    _ACTIONS = [
        ("settings", "打开设置"),
        ("chat", "打开对话"),
        ("voice", "语音输入"),
        ("read_screen", "读屏幕"),
        ("reread", "重读上一条"),
        ("stop", "停止 AI"),
        ("toggle_speech", "开关朗读"),
    ]

    @staticmethod
    def _chord(text: str) -> str:
        raw = str(text or "").strip()
        if raw.lower().startswith("kb:"):
            raw = raw[3:]
        parts = [part.strip().lower() for part in raw.split("+") if part.strip()]
        parts = [part for part in parts if part not in ("nvda", "nvdainsert")]
        return "+".join(parts)

    def _is_taken(self, chord: str) -> bool | None:
        """用 RegisterHotKey 试一下：能注册就说明没被别的程序占用。"""
        import ctypes

        names = {
            "ctrl": 0x0002, "control": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008,
        }
        vk_names = {
            "space": 0x20, "tab": 0x09, "enter": 0x0D, "escape": 0x1B, "esc": 0x1B,
            "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
        }
        mods = 0
        vk = 0
        for part in chord.split("+"):
            if part in names:
                mods |= names[part]
            elif part in vk_names:
                vk = vk_names[part]
            elif len(part) == 1:
                vk = ord(part.upper())
            else:
                return None
        if not vk or not mods:
            return None
        user32 = ctypes.windll.user32
        hotkey_id = 0xA1E0
        ok = user32.RegisterHotKey(None, hotkey_id, mods, vk)
        if ok:
            user32.UnregisterHotKey(None, hotkey_id)
            return False
        return True

    def _live_chords(self) -> set[str] | None:
        """独立版：问宿主现在真正注册成功的热键，避免把自己报成“被占用”。"""
        try:
            import shim  # 只有独立版才有这个模块

            getter = getattr(shim.HOOKS, "hotkey_status", None)
            if callable(getter):
                return set(getter() or ())
        except Exception:  # noqa: BLE001
            pass
        return None

    def _refresh_hotkeys(self, check: bool) -> None:
        if not hasattr(self, "hotkey_report"):
            return
        live = self._live_chords() if check else None
        lines = ["下面这些组合键在任意程序里都有效：", ""]
        for key, label in self._ACTIONS:
            chord = self._chord(self.settings.get("hotkeys", key, ""))
            if not chord:
                lines.append(f"{label}：未设置")
                continue
            state = ""
            if check:
                if live is not None and chord in live:
                    state = "已生效"
                else:
                    taken = self._is_taken(chord)
                    if taken is None:
                        state = "格式无效"
                    elif taken:
                        state = "被别的程序占用"
                    else:
                        state = "可用，但当前未生效"
            lines.append(f"{label}：{chord}" + (f"（{state}）" if state else ""))
        lines.append("")
        lines.append("说明：独立版用系统的 RegisterHotKey 注册；"
                     "“已生效”表示 Ale AI 已经占住这个组合，按键会直接触发。")
        lines.append("必须带 Ctrl、Alt 或 Win 中的一个，否则会抢普通按键。")
        self.hotkey_report.SetValue("\n".join(lines))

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

    def _on_any_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE or (key == ord("W") and event.ControlDown()):
            self.Destroy()
            return
        event.Skip()

    def _close_window(self, _event: wx.CommandEvent) -> None:
        self.Destroy()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE or (key == ord("W") and event.ControlDown()):
            self.Destroy()
            return
        event.Skip()

    def _on_save(self, _event: wx.CommandEvent) -> None:
        self._apply_to_settings()
        if self.on_saved:
            try:
                self.on_saved()
            except Exception:
                pass
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Destroy()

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