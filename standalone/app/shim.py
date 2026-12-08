# -*- coding: utf-8 -*-
"""NVDA 兼容层：把插件代码原样跑在独立进程里。

插件的业务逻辑（回合循环、工具、提示词、PDF 窗口）一行不改，只把 12 个 NVDA
模块换成这里的实现：

===== ==========================================================
模块   独立版行为
===== ==========================================================
api    焦点/前台/桌面 → UIA（a11y.py）
ui     message → 朗读或 UIA Notification
speech speakMessage/cancelSpeech → SAPI 朗读
core   callLater → wx.CallLater（主线程）
tones  beep → kernel32.Beep
textInfos 常量；makeTextInfo 退化成节点级文本
treeInterceptorHandler getTreeInterceptor → None（没有虚拟缓冲区）
logHandler log → logging
addonHandler / globalVars / buildVersion 版本与路径
gui    mainFrame.prePopup/postPopup 空实现
scriptHandler / inputCore / globalPluginHandler 热键注册表
===== ==========================================================
"""

from __future__ import annotations

import logging
import sys
import types
from types import SimpleNamespace
from typing import Any, Callable

LOG = logging.getLogger("AleAI")


class Hooks:
    """宿主提供的能力。main.py 填进来，shim 只管转发。"""

    def __init__(self) -> None:
        self.focus: Callable[[], Any] = lambda: None
        self.foreground: Callable[[], Any] = lambda: None
        self.desktop: Callable[[], Any] = lambda: None
        self.navigator: Callable[[], Any] = lambda: None
        self.announce: Callable[[str], None] = lambda text: None
        self.speak: Callable[..., None] = lambda text, **_: None
        self.cancel_speech: Callable[[], None] = lambda: None
        # 让正在念的读屏停下来（独立版发 Ctrl；NVDA 里不用这个）
        self.stop_reader: Callable[[], None] = lambda: None
        # 等朗读念完
        self.wait_speech: Callable[[int], None] = lambda timeout_ms: None
        # 朗读语速/音色（独立版 SAPI 专用，NVDA 下不需要）
        self.apply_speech: Callable[[int, str, bool], None] = lambda rate, voice, double: None
        self.beep: Callable[[int, int], None] = lambda hz, ms: None
        self.call_later: Callable[..., Any] = lambda delay, func, *a, **k: None
        self.bind_gesture: Callable[[str, Callable[[], None]], bool] = (
            lambda gesture, callback: False
        )
        self.clear_gestures: Callable[[], None] = lambda: None
        # 当前真正注册成功的系统热键（给设置窗口的“检查冲突”用，避免把自己的键
        # 报成“被占用”）。返回 list[str] 或 None。
        self.hotkey_status: Callable[[], list[str] | None] = lambda: None
        self.raw_key_callbacks: list[Callable[..., bool]] = []
        self.version: str = ""


HOOKS = Hooks()


def _module(name: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__dict__["__aleai_shim__"] = True
    sys.modules[name] = module
    return module


# -- api ----------------------------------------------------------------
def _install_api() -> None:
    api = _module("api")
    api.getFocusObject = lambda: HOOKS.focus()
    api.getForegroundObject = lambda: HOOKS.foreground()
    api.getDesktopObject = lambda: HOOKS.desktop()
    api.getNavigatorObject = lambda: HOOKS.navigator()
    api.setFocusObject = lambda obj: getattr(obj, "setFocus", lambda: None)()
    api.processPendingEvents = lambda: None
    api.getMouseObject = lambda: HOOKS.focus()


# -- ui -----------------------------------------------------------------
def _install_ui() -> None:
    ui = _module("ui")
    ui.message = lambda text, *a, **k: HOOKS.announce(str(text))
    ui.reportText = ui.message


# -- speech -------------------------------------------------------------
def _install_speech() -> None:
    speech = _module("speech")

    class Spri:
        NOW = 0
        NEXT = 1

    speech.Spri = Spri
    speech.speakMessage = lambda text, *a, **k: HOOKS.speak(text)
    speech.speakText = speech.speakMessage
    speech.speakObject = lambda obj, *a, **k: HOOKS.speak(
        getattr(obj, "name", "") or ""
    )
    speech.cancelSpeech = lambda: HOOKS.cancel_speech()
    # 独立版扩展：让读屏（NVDA）闭嘴再自己念。NVDA 里由 speech.cancelSpeech 负责，
    # 独立版要靠宿主发一个 Ctrl 键过去。
    speech.stopReader = lambda: HOOKS.stop_reader()
    # 等当前这句念完（录音前用，避免把提示音录进去）
    speech.waitUntilDone = lambda ms=2500: HOOKS.wait_speech(int(ms))
    # 独立版扩展：NVDA 本身没有“改语速”的接口（它有自己的 synth 设置），
    # 所以这里加一个，让插件把滑块值直接推给 SAPI。
    speech.applySettings = lambda rate, voice, double=False: HOOKS.apply_speech(
        int(rate), str(voice or ""), bool(double)
    )


# -- core / tones -------------------------------------------------------
def _install_core() -> None:
    core = _module("core")
    core.callLater = lambda delay, func, *a, **k: HOOKS.call_later(delay, func, *a, **k)
    core.mainThreadId = 0


def _install_tones() -> None:
    tones = _module("tones")
    tones.beep = lambda hz, length: HOOKS.beep(int(hz), int(length))


# -- textInfos ----------------------------------------------------------
def _install_text_infos() -> None:
    text_infos = _module("textInfos")
    text_infos.POSITION_CARET = 0
    text_infos.POSITION_SELECTION = 1
    text_infos.UNIT_LINE = 1
    text_infos.UNIT_PARAGRAPH = 2
    text_infos.UNIT_WORD = 3


def _install_tree_interceptor() -> None:
    handler = _module("treeInterceptorHandler")

    def get_tree_interceptor(obj: Any) -> Any:
        return getattr(obj, "treeInterceptor", None)

    handler.getTreeInterceptor = get_tree_interceptor
    handler.TreeInterceptor = object


# -- logging ------------------------------------------------------------
def _install_logging() -> None:
    log_handler = _module("logHandler")
    log_handler.log = LOG


# -- 插件宿主 -----------------------------------------------------------
def _install_plugin_host() -> None:
    gui = _module("gui")
    gui.mainFrame = SimpleNamespace(prePopup=lambda: None, postPopup=lambda: None)
    gui.isInMessageBox = lambda: False

    addon_handler = _module("addonHandler")

    class _Manifest(dict):
        pass

    class _Addon:
        name = "aleAI"
        manifest = _Manifest(version=HOOKS.version or "1.1.1", summary="Ale AI 助手")

    addon_handler.getCodeAddon = lambda: _Addon()
    addon_handler.initTranslation = lambda: None

    global_vars = _module("globalVars")
    global_vars.appArgs = SimpleNamespace(configPath=None)
    global_vars.appDir = ""

    build_version = _module("buildVersion")
    build_version.version = "standalone"
    build_version.apiVersion = ""

    plugin_handler = _module("globalPluginHandler")

    class GlobalPlugin:
        scriptCategory = "Ale AI"

        def bindGesture(self, gesture: str, script) -> bool:
            # NVDA 的约定：script 传的是“脚本名”（不带 script_ 前缀），由这里解析成方法。
            # 插件里 HOTKEY_SCRIPTS 的值是 'settings'/'chat'/…，直接 getattr 会拿到
            # 同名的 Settings 对象，所以必须先拼前缀。
            if callable(script):
                callback = script
            else:
                callback = getattr(self, "script_" + str(script), None)
            if callback is None:
                return False
            return HOOKS.bind_gesture(gesture, callback)

        def clearGestureBindings(self) -> None:
            HOOKS.clear_gestures()

        def terminate(self) -> None:
            pass

    plugin_handler.GlobalPlugin = GlobalPlugin

    script_handler = _module("scriptHandler")

    def script(**kwargs: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorate(func: Callable[..., Any]) -> Callable[..., Any]:
            func.__script__ = True
            return func

        return decorate

    script_handler.script = script
    script_handler.getLastScriptRepeatCount = lambda: -1

    input_core = _module("inputCore")

    class _Decider:
        def register(self, callback: Callable[..., bool]) -> None:
            HOOKS.raw_key_callbacks.append(callback)

        def unregister(self, callback: Callable[..., bool]) -> None:
            try:
                HOOKS.raw_key_callbacks.remove(callback)
            except ValueError:
                pass

    input_core.decide_handleRawKey = _Decider()


def install() -> None:
    """安装全部兼容模块（必须在 import 插件之前调用）。"""
    _install_api()
    _install_ui()
    _install_speech()
    _install_core()
    _install_tones()
    _install_text_infos()
    _install_tree_interceptor()
    _install_logging()
    _install_plugin_host()
    LOG.info("NVDA 兼容层已安装")
