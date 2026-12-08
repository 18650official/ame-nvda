# -*- coding: utf-8 -*-
"""独立版入口：wx.App + NVDA 兼容层 + UIA + SAPI 朗读。

启动顺序（有讲究）：
1. 单实例检查（第二个实例把第一个唤到前台）；
2. 建 ``wx.App``（wx.CallLater 和所有窗口都依赖它）；
3. 安装兼容层（把 NVDA 的 12 个模块替换掉）；
4. 装 UIA / 朗读 / 热键的钩子；
5. 导入插件包（它自己会读配置、建客户端、注册热键、启动语音服务）；
6. 托盘常驻 + 主循环。
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from pathlib import Path

import wx
import wx.adv

APP_NAME = "AleAI"
APP_VERSION = "1.2.0"
MUTEX_NAME = "Global\\AleAI-SingleInstance"

APP_DIR = Path(__file__).resolve().parent
PLUGIN_DIR = APP_DIR / "plugin"
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "AleAI"
LEGACY_DIR = Path(os.environ.get("APPDATA", Path.home())) / "nvda" / "ale-ai"


def _setup_logging() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("AleAI")
    log.setLevel(logging.INFO)
    if log.handlers:
        return
    handler = logging.FileHandler(CONFIG_DIR / "ale-ai.log", encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    log.addHandler(handler)
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    log.addHandler(stream)


def _migrate_config() -> None:
    """旧版（NVDA 插件）的配置搬过来，只搬 API Key、历史、同意记录。"""
    if (CONFIG_DIR / "config.json").exists():
        return
    if not LEGACY_DIR.is_dir():
        return
    import shutil

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("config.json", "consent.json", "history.json", "doc-history.json"):
        source = LEGACY_DIR / name
        if source.is_file():
            try:
                shutil.copy2(source, CONFIG_DIR / name)
            except OSError:
                pass
    logging.getLogger("AleAI").info("已从 %s 迁移配置", LEGACY_DIR)


def _single_instance() -> int | None:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "Ale AI")
        if hwnd:
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
        return handle
    return handle


def _load_plugin():
    """导入插件包：目录加进 sys.path，按文件路径加载。"""
    import importlib.util

    if str(PLUGIN_DIR) not in sys.path:
        sys.path.insert(0, str(PLUGIN_DIR))
    target = PLUGIN_DIR / "__init__.py"
    spec = importlib.util.spec_from_file_location("aleai_plugin", target)
    module = importlib.util.module_from_spec(spec)
    sys.modules["aleai_plugin"] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def main() -> int:
    _setup_logging()
    logging.getLogger("AleAI").info("启动 %s %s", APP_NAME, APP_VERSION)
    _migrate_config()

    import wx
    import wx.adv

    app = wx.App(False)
    app.SetAppName(APP_NAME)

    import a11y
    import detect
    import hotkeys
    import notify
    import shim
    import startup as startup_mod
    import speech

    speaker = speech.get()
    hotkey_manager = hotkeys.HotkeyManager()
    state = {"compat": False}

    def process_allowed() -> bool:
        speech_cfg = getattr(plugin, "settings", None)
        if not speech_cfg:
            return True
        if not bool(speech_cfg.speech.get("speak_process", True)):
            return False
        return str(speech_cfg.speech.get("verbosity", "detailed")) != "simple"

    def announce(text: str) -> None:
        if not text or not process_allowed():
            return
        if state["compat"]:
            # 兼容模式：交给 UIA Notification，让读屏自己念（避免双份朗读）
            try:
                import notify

                notify.post(str(text))
            except Exception:  # noqa: BLE001
                pass
        else:
            speaker.say(str(text))

    def speak(text: str, **kwargs) -> None:
        if state["compat"]:
            announce(str(text))
        else:
            speaker.say(str(text), interrupt=bool(kwargs.get("interrupt", True)))

    def call_later(delay: float, func, *args, **kwargs):
        return wx.CallLater(max(0, int(delay)), func, *args, **kwargs)

    def bind_gesture(gesture: str, callback) -> bool:
        chord = _chord_from_gesture(gesture)
        if not chord:
            return False
        return True  # 热键暂停：这一版不注册全局热键
        return hotkey_manager.bind(chord, callback)

    shim.HOOKS.focus = a11y.focused
    shim.HOOKS.foreground = a11y.foreground
    shim.HOOKS.desktop = a11y.desktop
    shim.HOOKS.navigator = a11y.navigator
    shim.HOOKS.announce = announce
    shim.HOOKS.speak = speak
    shim.HOOKS.cancel_speech = speaker.stop
    shim.HOOKS.beep = lambda hz, ms: ctypes.windll.kernel32.Beep(int(hz), int(ms))
    shim.HOOKS.call_later = call_later
    shim.HOOKS.bind_gesture = bind_gesture
    shim.HOOKS.clear_gestures = hotkey_manager.clear
    shim.HOOKS.version = APP_VERSION

    shim.install()
    try:
        a11y.start_worker()
    except Exception:  # noqa: BLE001
        logging.getLogger("AleAI").exception("UIA 线程启动失败")

    # 插件默认把配置放在 %APPDATA%\ale-ai\ale-ai；独立版固定成 %APPDATA%\AleAI。
    if str(PLUGIN_DIR) not in sys.path:
        sys.path.insert(0, str(PLUGIN_DIR))
    import settings as settings_mod

    settings_mod.default_config_dir = lambda: CONFIG_DIR
    settings_mod.POST_SAVE_HOOKS.append(lambda s: startup_mod.apply(s))

    try:
        plugin_module = _load_plugin()
    except Exception:  # noqa: BLE001
        logging.getLogger("AleAI").exception("加载插件失败")
        raise

    plugin = plugin_module.GlobalPlugin()

    def apply_speech_settings() -> None:
        cfg = getattr(plugin, "settings", None)
        if cfg is None:
            return
        try:
            speaker.apply_settings(
                int(cfg.speech.get("rate", 100)),
                str(cfg.speech.get("voice", "") or ""),
            )
        except Exception:  # noqa: BLE001
            pass

    apply_speech_settings()

    # 独立版默认热键： 作引导键，单键即可；alt+space 是系统窗口菜单，不能用。
    default_chords = {
        "settings": "s",
        "chat": "v",
        "voice": "alt+space",
        "read_screen": "r",
        "reread": "e",
        "stop": "escape",
    }
    try:
        if getattr(plugin, "settings", None) is None:
            raise RuntimeError("插件还没完成初始化（等待同意协议）")
        current = dict(plugin.settings.hotkeys)
        changed = False
        for name, chord in default_chords.items():
            value = str(current.get(name, ""))
            if (not value) or "nvda" in value.lower():
                plugin.settings.hotkeys[name] = chord
                changed = True
        if changed:
            plugin.settings.save()
            plugin.clearGestureBindings()
            plugin._apply_hotkeys()
    except Exception:  # noqa: BLE001
        logging.getLogger("AleAI").exception("默认热键设置失败")


    # 读屏检测与兼容模式
    def apply_compat(present: bool, why: str = "") -> None:
        if not present:
            state["compat"] = False
            speaker.set_enabled(True)
            return
        state["compat"] = True
        speaker.set_enabled(False)
        logging.getLogger("AleAI").info("兼容模式开启（%s）", why)

    bundled_stt = APP_DIR.parent / "stt" / "server.py"
    if bundled_stt.is_file():
        try:
            plugin.settings.voice["local_server"] = str(bundled_stt)
            plugin.settings.voice["local_python"] = str(APP_DIR.parent / "runtime" / "python.exe")
            plugin.settings.save()
        except Exception:  # noqa: BLE001
            pass

    initial = detect.detect()
    if initial["present"]:
        apply_compat(True, "启动时检测到 " + "、".join(initial["names"]))
        announce("检测到屏幕阅读器，已开启兼容模式。按反引号再按 Alt 加空格打开设置。")

    watcher = detect.Watcher(2.0)

    def on_change(info: dict) -> None:
        present = bool(info.get("present"))
        if present and not state["compat"]:
            apply_compat(True, "检测到 " + "、".join(info.get("names") or []))
            announce("检测到屏幕阅读器，已切换到兼容模式。")
        elif not present and state["compat"]:
            apply_compat(False)
            announce("屏幕阅读器已退出，改为应用自己朗读。")

    watcher.on_change = on_change
    watcher.start()

    hotkey_manager.on_ctrl = speaker.stop
    hotkey_manager.start()

    tray = TrayIcon(app, plugin, hotkey_manager)
    if getattr(plugin, "_initialized", False):
        plugin.ensure_window(show=True)
        notify.set_sink(lambda text: plugin.set_status(text))

    announce("Ale AI 助手已启动。按反引号再按 Alt 加空格打开对话。")

    def cleanup() -> None:
        watcher.stop()
        hotkey_manager.stop()
        speaker.stop()

    try:
        app.MainLoop()
    finally:
        cleanup()
    return 0


def _chord_from_gesture(gesture: str) -> str:
    """'kb:NVDA+Alt+Space' → 'alt+space'；'kb:ctrl+shift+d' → 'ctrl+shift+d'。"""
    text = str(gesture or "").strip()
    if text.lower().startswith("kb:"):
        text = text[3:]
    had_nvda = "nvda" in text.lower()
    parts = [part for part in text.split("+") if part.strip()]
    kept = [part.strip() for part in parts if part.strip().lower() not in ("nvda", "nvdainsert")]
    chord = "+".join(kept)
    if had_nvda:
        # 独立版没有 NVDA 键：默认键改成 ` 后的单键（alt+space 是系统窗口菜单，不能用）
        chord = {"control+space": "s", "alt+v": "v", "alt+space": "alt+space"}.get(chord, chord)
    return chord


class TrayIcon(wx.adv.TaskBarIcon):
    def __init__(self, app, plugin, hotkey_manager) -> None:
        import wx

        super().__init__()
        self.app = app
        self.plugin = plugin
        self.hotkeys = hotkey_manager
        icon = self._icon()
        if icon:
            self.SetIcon(icon, "Ale AI 助手")
        self.Bind(wx.adv.EVT_TASKBAR_LEFT_DCLICK, self.on_show)

    def _icon(self):
        import wx

        path = APP_DIR / "assets" / "aleai.ico"
        if path.is_file():
            try:
                return wx.Icon(str(path), wx.BITMAP_TYPE_ICO)
            except Exception:  # noqa: BLE001
                return None
        return None

    def CreatePopupMenu(self):
        import wx

        menu = wx.Menu()
        item = menu.Append(wx.ID_ANY, "打开对话")
        self.Bind(wx.EVT_MENU, self.on_show, item)
        item = menu.Append(wx.ID_ANY, "设置")
        self.Bind(wx.EVT_MENU, self.on_settings, item)
        item = menu.Append(wx.ID_ANY, "导出诊断包")
        self.Bind(wx.EVT_MENU, self.on_report, item)
        menu.AppendSeparator()
        item = menu.Append(wx.ID_ANY, "退出")
        self.Bind(wx.EVT_MENU, self.on_exit, item)
        return menu

    def on_show(self, _event) -> None:
        self.plugin.ensure_window(show=True)

    def on_settings(self, _event) -> None:
        self.plugin.script_settings(None)

    def on_report(self, _event) -> None:
        try:
            import report

            path = report.build_report(CONFIG_DIR)
            shim.HOOKS.announce("诊断包已导出：" + path.name)
        except Exception as exc:  # noqa: BLE001
            shim.HOOKS.announce("导出失败：" + str(exc))

    def on_exit(self, _event) -> None:
        try:
            self.plugin.stop()
        except Exception:  # noqa: BLE001
            pass
        self.RemoveIcon()
        self.app.ExitMainLoop()


if __name__ == "__main__":
    raise SystemExit(main())
