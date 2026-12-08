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

# --- 快速单实例检查：必须在 import wx 之前跑，否则第二次启动还要等 wx 加载 ---
def _fast_single_instance() -> bool:
    import ctypes as _c

    kernel32 = _c.windll.kernel32
    user32 = _c.windll.user32
    handle = kernel32.CreateMutexW(None, False, "Global\\AleAI-SingleInstance")
    if kernel32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = user32.FindWindowW(None, "Ale AI")
    if hwnd:
        user32.ShowWindow(hwnd, 9)       # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    return True


if _fast_single_instance():
    raise SystemExit(0)


import wx
import wx.adv


APP_NAME = "AleAI"
APP_VERSION = "1.2.0"
MUTEX_NAME = "Global\\AleAI-SingleInstance"

APP_DIR = Path(__file__).resolve().parent
PLUGIN_DIR = APP_DIR / "plugin"
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "AleAI"
LEGACY_DIR = Path(os.environ.get("APPDATA", Path.home())) / "nvda" / "ale-ai"

if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))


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


def _single_instance() -> tuple[int, bool]:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    already = kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    if already:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "Ale AI")
        if hwnd:
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
    return handle, already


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


def _install_excepthook() -> None:
    """pythonw 没有控制台，异常默认会被吞掉。全部写进日志。"""
    log = logging.getLogger("AleAI")

    def hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            return
        log.error("未捕获异常", exc_info=(exc_type, exc_value, exc_tb))

    sys.excepthook = hook
    try:
        import threading

        threading.excepthook = lambda args: log.error(
            "线程 %s 未捕获异常",
            getattr(args.thread, "name", "?"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
    except Exception:  # noqa: BLE001
        pass


def _start_stall_watchdog() -> None:
    """排错用：主线程同一行卡住 3 秒以上就把它的调用栈写进日志。

    只有设了环境变量 ``ALEAI_DEBUG_STALL=1`` 才启用，正式运行不产生噪音。
    """
    if os.environ.get("ALEAI_DEBUG_STALL") != "1":
        return
    import sys as _sys
    import threading as _threading
    import time as _time
    import traceback

    log = logging.getLogger("AleAI")

    def loop() -> None:
        last = None
        same = 0
        while True:
            _time.sleep(0.5)
            frame = _sys._current_frames().get(_threading.main_thread().ident)
            key = (frame.f_code.co_filename, frame.f_lineno) if frame else None
            if key == last:
                same += 1
            else:
                last, same = key, 0
            if same == 5 and frame is not None:
                same = 0
                log.warning(
                    "主线程卡在：\n%s",
                    "".join(traceback.format_stack(frame)[-6:]),
                )

    _threading.Thread(target=loop, name="aleai-stall-watch", daemon=True).start()


def main() -> int:
    _setup_logging()
    _start_stall_watchdog()
    _install_excepthook()
    logging.getLogger("AleAI").info("启动 %s %s", APP_NAME, APP_VERSION)
    _migrate_config()

    import wx
    import wx.adv

    app = wx.App(False)
    app.SetAppName(APP_NAME)

    # 必须在建任何窗口之前打开系统深色模式，否则标题栏/滚动条会先画成浅色。
    try:
        import ui_theme

        ui_theme.enable_dark(app)
    except Exception:  # noqa: BLE001
        logging.getLogger("AleAI").exception("深色模式初始化失败")

    import a11y
    import detect
    import hotkeys
    import notify
    import shim
    import startup as startup_mod
    import speech
    import wxtimer

    speaker = speech.get()
    hotkey_manager = hotkeys.HotkeyManager(dispatch=lambda fn: wx.CallAfter(fn))
    state = {"compat": False}

    def process_allowed() -> bool:
        speech_cfg = getattr(plugin, "settings", None)
        if not speech_cfg:
            return True
        if not bool(speech_cfg.speech.get("speak_process", True)):
            return False
        return str(speech_cfg.speech.get("verbosity", "detailed")) != "simple"

    def announce(text: str) -> None:
        """播报一句状态。

        以前检测到读屏就 ``speaker.set_enabled(False)``，把播报交给状态行，
        结果读屏不念状态行的时候就整段静音——用户反馈“读屏开着时更容易没声音”
        就是这个。现在**永远用自己的 SAPI 念**，读屏只负责窗口里的内容。
        """
        if not text or not process_allowed():
            return
        speaker.say(str(text))

    def speak(text: str, **kwargs) -> None:
        speaker.say(str(text), interrupt=bool(kwargs.get("interrupt", True)))

    def stop_reader() -> None:
        """让 NVDA 之类的读屏停口：发一个单独的 Ctrl（NVDA 默认的“停止朗读”键）。

        只在本进程不是读屏本体时有意义，所以先看有没有检测到读屏。
        """
        if not state["compat"]:
            return
        try:
            user32 = ctypes.windll.user32
            VK_CONTROL = 0x11
            KEYEVENTF_KEYUP = 0x0002
            user32.keybd_event(VK_CONTROL, 0, 0, 0)
            user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
            log.info("已发送 Ctrl 让读屏停止朗读")
        except Exception:  # noqa: BLE001
            log.exception("让读屏停止朗读失败")

    def call_later(delay: float, func, *args, **kwargs):
        """``core.callLater`` 的落地实现，线程安全（见 wxtimer.py）。"""
        return wxtimer.call_later(delay, func, *args, **kwargs)

    log = logging.getLogger("AleAI")

    def invoke_script(func, chord: str) -> None:
        """按 NVDA 的约定调用脚本：脚本签名是 ``script_xxx(self, gesture)``。

        之前这里直接把 ``plugin.script_settings`` 交给热键管理器、不带参数调用，
        于是每次都抛 ``TypeError: missing 1 required positional argument``，
        在 pythonw 下被静默吞掉——表现就是“除了快捷方式，按什么键都没反应”。
        """
        try:
            if _accepts_gesture(func):
                func(None)
            else:
                func()
        except Exception:  # noqa: BLE001
            log.exception("快捷键 %s 执行 %s 失败", chord, getattr(func, "__name__", func))

    def bind_gesture(gesture: str, script) -> bool:
        """插件 ``bindGesture(gesture, script)`` 的落地点：转成系统热键并登记。"""
        chord = _chord_from_gesture(gesture)
        if not chord:
            log.warning("手势无法转换，跳过：%s", gesture)
            return False
        if callable(script):
            target = script
            name = getattr(script, "__name__", "callback")
        else:
            name = "script_" + str(script)
            target = getattr(plugin, name, None)
        if target is None:
            log.warning("找不到脚本 %s（手势 %s）", name, gesture)
            return False
        ok = hotkey_manager.bind(chord, lambda: invoke_script(target, chord))
        log.info("快捷键 %s → %s：%s", chord, name, "已登记" if ok else "失败")
        return ok

    shim.HOOKS.focus = a11y.focused
    shim.HOOKS.foreground = a11y.foreground
    shim.HOOKS.desktop = a11y.desktop
    shim.HOOKS.navigator = a11y.navigator
    shim.HOOKS.announce = announce
    shim.HOOKS.speak = speak
    shim.HOOKS.cancel_speech = speaker.stop
    shim.HOOKS.stop_reader = stop_reader
    shim.HOOKS.wait_speech = speaker.wait_until_done
    shim.HOOKS.beep = lambda hz, ms: ctypes.windll.kernel32.Beep(int(hz), int(ms))
    shim.HOOKS.call_later = call_later
    shim.HOOKS.bind_gesture = bind_gesture
    shim.HOOKS.clear_gestures = hotkey_manager.clear
    shim.HOOKS.hotkey_status = lambda: sorted(hotkey_manager.registered.values())
    shim.HOOKS.version = APP_VERSION

    shim.install()
    try:
        a11y.start_worker()
        # 预热：第一次 UIA 调用要初始化 COM，放在启动后立刻做，
        # 免得第一次“读屏幕”平白多等几秒。
        wx.CallAfter(lambda: a11y.focused())
    except Exception:  # noqa: BLE001
        logging.getLogger("AleAI").exception("UIA 线程启动失败")

    # 插件默认把配置放在 %APPDATA%\ale-ai\ale-ai；独立版固定成 %APPDATA%\AleAI。
    if str(PLUGIN_DIR) not in sys.path:
        sys.path.insert(0, str(PLUGIN_DIR))
    import settings as settings_mod

    settings_mod.default_config_dir = lambda: CONFIG_DIR
    settings_mod.POST_SAVE_HOOKS.append(lambda s: startup_mod.apply(s))

    # 独立版默认热键（系统级，实测可用的组合）。必须在插件 __init__ 之前写进配置，
    # 否则插件的第一次 _apply_hotkeys() 会先拿旧值（NVDA 的 alt+space 之类）去注册，
    # 注册失败、来回重绑，日志里全是噪音。
    default_chords = {
        "settings": "ctrl+alt+p",
        "chat": "ctrl+alt+c",
        "voice": "ctrl+shift+space",
        "read_screen": "ctrl+alt+r",
        "reread": "ctrl+alt+e",
        "stop": "ctrl+alt+x",
        "toggle_speech": "ctrl+shift+m",
    }
    BAD_CHORDS = {"alt+space", "ctrl+space", "shift+space", "s", "v", "escape"}

    def patch_hotkey_defaults() -> bool:
        try:
            preset = settings_mod.Settings()
            changed = False
            for name, chord in default_chords.items():
                value = str(preset.hotkeys.get(name, "") or "")
                lowered = value.lower()
                if (
                    (not value)
                    or "nvda" in lowered
                    or "+" not in value
                    or lowered in BAD_CHORDS
                ):
                    log.info("热键默认值 %s：%r → %s", name, value, chord)
                    preset.hotkeys[name] = chord
                    changed = True
            if changed:
                preset.save()
            return changed
        except Exception:  # noqa: BLE001
            log.exception("写入默认热键失败")
            return False

    patch_hotkey_defaults()

    try:
        plugin_module = _load_plugin()
    except Exception:  # noqa: BLE001
        logging.getLogger("AleAI").exception("加载插件失败")
        raise

    plugin = plugin_module.GlobalPlugin()

    def apply_speech_settings() -> None:
        """把设置里的语速/音色推给 SAPI。启动时一次，每次保存设置再一次。"""
        cfg = getattr(plugin, "settings", None)
        if cfg is None:
            return
        try:
            speaker.apply_settings(
                int(cfg.speech.get("rate", 50)),
                str(cfg.speech.get("voice", "") or ""),
                bool(cfg.speech.get("double", False)),
            )
            logging.getLogger("AleAI").info(
                "朗读设置：rate=%s double=%s voice=%r → SAPI %s",
                cfg.speech.get("rate"),
                cfg.speech.get("double"),
                cfg.speech.get("voice"),
                speaker.current_rate(),
            )
        except Exception:  # noqa: BLE001
            logging.getLogger("AleAI").exception("应用朗读设置失败")

    shim.HOOKS.apply_speech = lambda rate, voice, double: speaker.apply_settings(
        rate, voice, double
    )
    settings_mod.POST_SAVE_HOOKS.append(lambda _settings: apply_speech_settings())

    apply_speech_settings()

    # 读屏检测：只用来“决定要不要让读屏停口”，不再决定我们自己发不发声。
    def apply_compat(present: bool, why: str = "") -> None:
        state["compat"] = bool(present)
        speaker.set_enabled(True)   # 自己的声音永远开着
        if present:
            logging.getLogger("AleAI").info("检测到读屏（%s），应用仍然自己发声", why)
        else:
            logging.getLogger("AleAI").info("没有检测到读屏，应用自己发声")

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

    watcher = detect.Watcher(2.0)

    def on_change(info: dict) -> None:
        present = bool(info.get("present"))
        if present and not state["compat"]:
            apply_compat(True, "检测到 " + "、".join(info.get("names") or []))
        elif not present and state["compat"]:
            apply_compat(False)

    watcher.on_change = on_change
    watcher.start()

    # Ctrl+Alt+Q：完全退出（含语音侧车）。窗口里的“退出程序”按钮走同一条路。
    hotkey_manager.bind("ctrl+alt+q", plugin._quit_application, owner="main")
    hotkey_manager.start()
    logging.getLogger("AleAI").info(
        "热键结果：可用 %s；被占用 %s",
        sorted(hotkey_manager.registered.values()),
        hotkey_manager.failed,
    )
    missing = [c for c in default_chords.values() if c not in hotkey_manager.registered.values()]
    if missing:
        logging.getLogger("AleAI").warning("这些热键没注册上（可能被别的程序占用）：%s", missing)

    tray = TrayIcon(app, plugin, hotkey_manager)
    plugin.quit_callback = lambda: wx.CallAfter(tray.on_exit, None)
    if getattr(plugin, "_initialized", False):
        plugin.ensure_window(show=False)
        notify.set_sink(lambda text: plugin.set_status(text))
        # 先按深色建好、画完首帧再显示，避免一帧白底。
        wx.CallAfter(plugin.ensure_window, True)

    announce(
        "Ale AI 已启动。"
        "Ctrl 加 Alt 加 P 设置，Ctrl 加 Alt 加 C 对话，"
        "Ctrl 加 Shift 加空格 语音，Ctrl 加 Alt 加 R 读屏，"
        "Ctrl 加 Alt 加 Q 退出。"
    )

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
    """'kb:ctrl+shift+space' → 'ctrl+shift+space'；顺带剥掉 NVDA 迁移过来的 NVDA 键。"""
    text = str(gesture or "").strip()
    if text.lower().startswith("kb:"):
        text = text[3:]
    parts = [part.strip() for part in text.split("+") if part.strip()]
    kept = [p for p in parts if p.lower() not in ("nvda", "nvdainsert")]
    return "+".join(kept)


def _accepts_gesture(func) -> bool:
    """脚本是不是 ``def script_x(self, gesture)`` 这种要一个位置参数的形状。"""
    import inspect

    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return True
    positional = [
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind
        in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
    ]
    return len(positional) >= 1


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