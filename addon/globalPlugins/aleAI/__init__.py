# -*- coding: utf-8 -*-
"""Ale AI：把 NVDA 变成可以对话、可以看、可以动手的读屏助手。

设计约束（有意为之）：
- 不要求手机、不要求服务器、不要求本地大模型；
- 所有能力都通过工具显式调用，AI 不静默接管；
- 不改 NVDA 本体，只做插件；
- 每个控件都是标准 wx 控件，NVDA 能读。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable

_PKG_DIR = os.path.dirname(__file__)
if _PKG_DIR not in sys.path:
    sys.path.insert(0, _PKG_DIR)

import addonHandler  # noqa: E402
import api  # noqa: E402
import core  # noqa: E402
import globalPluginHandler  # noqa: E402
import inputCore  # noqa: E402
import scriptHandler  # noqa: E402
import speech  # noqa: E402
import tones  # noqa: E402
import ui  # noqa: E402
import wx  # noqa: E402
from logHandler import log  # noqa: E402

addonHandler.initTranslation()

import context as context_mod  # noqa: E402
import consent as consent_mod  # noqa: E402
import knowledge  # noqa: E402
import policy  # noqa: E402
import prompts  # noqa: E402
import action_review as review_mod  # noqa: E402
import scene_tools  # noqa: E402
import tools as tools_mod  # noqa: E402
import tree  # noqa: E402
from chat_window import ChatWindow  # noqa: E402
from providers import ChatClient, ProviderError, image_part  # noqa: E402
from settings import Settings  # noqa: E402
from settings_dialog import SettingsDialog  # noqa: E402

VK_ESCAPE = 0x1B
SCENE_TOOLS = {
    "capture_scene",
    "crop_scene",
    "revert_scene",
    "click_scene",
    "drag_scene",
    "scroll_scene",
}
# 连续失败后只停用“看一眼”的工具，点击类照常可用。
# 验证码画在画布上时控件树里没有目标，连点击都禁掉就彻底卡死了。
SCENE_LOOK_TOOLS = {
    "capture_scene",
    "crop_scene",
    "revert_scene",
    "mark_scene",
    "process_scene",
    "captcha_zoom",
    "captcha_candidates",
}
MUTATING_TOOLS = set(review_mod.MUTATING_TOOLS)
# 鼠标类工具即使成功也要记参数：出问题时要能看到它点的是哪张图、哪个坐标。
CLICK_TOOLS = {
    "click_scene",
    "click_mark",
    "click_sequence",
    "drag_scene",
    "scroll_scene",
}
SCENE_PENALTY_MESSAGE = (
    "已连续失败两次：本轮不要再截图、放大或编号。"
    "若已经有坐标，直接用 click_scene 或 click_sequence 点；"
    "没有坐标就改用 read_tree，或 revert_scene 回上一层再裁。"
)
# 验证码回合里给"看图"类工具硬限额。日志里见过一轮 60 秒截屏 8 次、放大 9 次，
# 一次编号都没做就往回跳——提示词劝不住，限额才劝得住。
CAPTCHA_TOOL_LIMITS = {
    "capture_scene": 3,
    "captcha_zoom": 4,
    "crop_scene": 4,
    "process_scene": 5,
}
# 一轮里同时留几张图。验证码要同时看：提示行（题目要几个、什么顺序）、增强主图、
# 编号图、最新局部。只留 2 张时，模型多裁两张就把提示行挤掉，接着凭记忆把候选全点
# （2026-12-04 18:29 那轮就是这么多点了一枚）。5 张能把提示行多留一会儿，
# 文字点选题（银鱼柳这类）尤其吃这个。
CAPTCHA_IMAGE_KEEP = 5
IMAGE_KEEP = 3

HOTKEY_SCRIPTS = {
    "settings": "settings",
    "chat": "chat",
    "voice": "voice",
    "read_screen": "read_screen",
    "reread": "reread",
    "stop": "stop",
    "toggle_speech": "toggle_speech",
}


class Cancelled(Exception):
    pass


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    scriptCategory = "Ale AI"

    def __init__(self) -> None:
        super().__init__()
        self._initialized = False
        base = Settings()
        self.consent_store = consent_mod.ConsentStore(base.config_dir)
        if self.consent_store.accepted():
            self._initialize()
        else:
            log.info("Ale AI: 尚未同意使用协议，等待用户确认")
            core.callLater(2500, self._prompt_consent)

    def _prompt_consent(self) -> None:
        from consent_dialog import ConsentDialog

        dialog = ConsentDialog(None, self.consent_store, "first")
        try:
            accepted = dialog.ShowModal() == wx.ID_OK
        finally:
            dialog.Destroy()
        if accepted:
            log.info("Ale AI: 用户已同意协议")
            self._initialize()
        else:
            log.info("Ale AI: 用户拒绝协议，本次 NVDA 会话不启动插件")

    def _initialize(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self.settings = Settings()
        self.context = context_mod.ContextManager(
            budget_tokens=int(self.settings.context.get("budget_tokens", 60000)),
            compress_at=float(self.settings.context.get("compress_at", 0.8)),
            target=float(self.settings.context.get("target", 0.2)),
            archive_dir=self.settings.archive_dir(),
            retention_days=int(self.settings.context.get("retention_days", 30)),
        )
        state_path = self.settings.sessions_dir() / "last.json"
        if self.settings.context.get("persist", True):
            self.context.load_state(state_path)
        self._state_path = state_path
        self.client = self._build_client(self.settings)
        self.scene_session = scene_tools.SceneSession(
            self.settings.config_dir,
            max_depth=int(self.settings.screenshot.get("max_depth", 3)),
            target_height=int(self.settings.screenshot.get("target_height", 720)),
            max_variant_depth=int(self.settings.screenshot.get("max_variant_depth", 8)),
            image_port=int(self.settings.voice.get("local_port", 37660)),
            capture=self._scene_capture,
        )
        self.runner = tools_mod.ToolRunner(self, self.scene_session)
        # 动作后回看闸门：动作之后必须补一次截图 + 控件树，否则下一个动作直接拦下。
        self.review = review_mod.ActionReview()

        self.window: ChatWindow | None = None
        self.busy = False
        self.cancel = threading.Event()
        self.last_answer = ""
        self.prev_focus: Any = None
        self.user_focus: Any = None
        self.user_foreground: Any = None
        self._last_esc = 0.0
        self._moved_focus = False
        self._turn_lock = threading.Lock()
        self.stt_process = None
        self.policy = policy.ScreenshotPolicy(self.settings)
        self._recording = False
        self.pending_command = None
        self.settings_window = None
        self.history: list[str] = self._load_history()
        self.thoughts: list[dict] = []
        self._thought_hint = False
        self.captcha_mode = False
        self.captcha_deadline = 0.0
        self._captcha_extended = False
        self._captcha_urge20 = False
        self._captcha_urge8 = False
        self._captcha_forced = False
        self._scene_failures = 0
        self._scene_blocked = False
        self._scene_warned = False
        self._voice_stop = threading.Event()
        threading.Thread(target=self._start_stt_server, daemon=True).start()

        self.system_prompt = prompts.SYSTEM_PROMPT + "\n\n" + knowledge.build(self.settings)
        self.context.purge_old()
        self._apply_hotkeys()
        try:
            inputCore.decide_handleRawKey.register(self._esc_decider)
        except Exception as exc:  # noqa: BLE001
            log.warning("Ale AI: 无法注册 Esc 拦截：%s", exc)
        log.info("Ale AI: 已加载，配置目录 %s", self.settings.config_dir)

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------

    def _build_client(self, settings: Settings) -> ChatClient:
        return ChatClient(
            base_url=str(settings.api.get("base_url", "")),
            api_key=settings.api_key(),
            model=str(settings.api.get("model", "deepseek-flash")),
            timeout=int(settings.api.get("timeout", 90)),
            proxy=str(settings.api.get("proxy", "")),
            temperature=float(settings.api.get("temperature", 0.2)),
            max_tokens=max(2000, int(settings.api.get("max_tokens", 2000))),
        )

    def call_main(self, func: Callable[[], Any], timeout: float = 15.0) -> Any:
        """把需要 NVDA 对象/主线程的工作送回主线程执行。"""
        if threading.current_thread() is threading.main_thread():
            return func()
        box: dict[str, Any] = {}
        done = threading.Event()

        def wrapper() -> None:
            try:
                box["value"] = func()
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc
            finally:
                done.set()

        core.callLater(0, wrapper)
        waited = time.monotonic()
        if not done.wait(timeout):
            raise RuntimeError("主线程没有响应")
        cost = time.monotonic() - waited
        if cost > 0.5:
            log.warning(
                "Ale AI: 工具在主线程上耗了 %.1f 秒（%s）——多半是目标程序把 UIA 拖住了",
                cost,
                getattr(func, "__name__", "work"),
            )
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _scene_capture(
        self, scope: str = "screen"
    ) -> tuple[bytes, tuple[int, int, int, int], tuple[int, int]]:
        """给场景树用的截图函数：在主线程抓图，返回 JPEG、屏幕矩形和图片尺寸。"""

        def work() -> tuple[bytes, tuple[int, int, int, int], tuple[int, int]]:
            import screen as screen_mod

            rect = None
            if scope == "focus":
                target = self.user_focus or api.getFocusObject()
                rect = screen_mod.rect_for_object(target)
            elif scope == "chat" and self.window is not None:
                rect = screen_mod.window_rect(int(self.window.GetHandle()))
                if rect is None:
                    raise RuntimeError("对话窗当前不在屏幕上（可能已收起）")
            elif scope == "window":
                target = self.user_foreground or api.getForegroundObject()
                rect = screen_mod.rect_for_object(target)
            # max_width 设得足够大，先拿原尺寸，缩放交给场景树按 target_height 做。
            shot = screen_mod.capture(rect, max_width=100000)
            return (
                shot.jpeg,
                (shot.left, shot.top, shot.width, shot.height),
                (shot.width, shot.height),
            )

        return self.call_main(work)

    def say(self, text: str) -> None:
        try:
            if threading.current_thread() is threading.main_thread():
                ui.message(text)
            else:
                core.callLater(0, ui.message, text)
        except Exception:
            log.info("Ale AI: %s", text)

    def _is_clear_request(self, text: str) -> bool:
        """识别“清空上下文/缓存”这类明确指令，避免被普通提问误触发。"""
        if not bool(self.settings.context.get("clear_on_request", True)):
            return False
        return context_mod.is_clear_request(text)

    def _has_task_intent(self, text: str) -> bool:
        """清空指令里还带着别的任务时，清完继续做，不把后半句吞掉。"""
        words = (
            "识别", "输入", "填入", "填写", "登录", "点击", "打开",
            "刷新", "读取", "处理", "继续", "试试", "看看",
        )
        return any(word in text for word in words)

    def _clear_context(self, announce: bool = True) -> None:
        self.context.reset()
        self._save_history([])
        self.thoughts = []
        self.captcha_mode = False
        try:
            thinking = self.settings.config_dir / "thinking.jsonl"
            if thinking.exists():
                thinking.unlink()
        except OSError:
            pass
        try:
            self.context.save_state(self._state_path)
        except Exception:
            pass
        self.log_event("clear_context")
        self._append_chat("system", "上下文已清空，长期归档保留。")
        if announce:
            self.say("上下文已清空")

    def _load_history(self) -> list[str]:
        try:
            return list(json.loads((self.settings.config_dir / "history.json").read_text(encoding="utf-8")))[-30:]
        except Exception:
            return []

    def _save_history(self, items: list[str]) -> None:
        self.history = list(items)[-30:]
        try:
            (self.settings.config_dir / "history.json").write_text(
                json.dumps(self.history, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:
            pass

    def _append_chat(self, role: str, text: str) -> None:
        if self.window is None:
            return
        try:
            wx.CallAfter(self.window.append, role, text)
        except Exception as exc:  # noqa: BLE001
            log.warning("Ale AI: 写入对话窗失败：%s", exc)
    def speak(self, text: str) -> None:
        if not text or not self.settings.speech.get("speak_answers", True):
            return
        limit = int(self.settings.speech.get("max_speak_chars", 1200))
        text = text[:limit]
        # 先清空队列，再用 NOW 独占朗读，避免焦点播报、工具提示插队。
        try:
            speech.cancelSpeech()
        except Exception:
            pass
        try:
            core.callLater(0, speech.speakMessage, text, speech.Spri.NOW)
        except Exception:
            try:
                core.callLater(0, speech.speakMessage, text)
            except Exception:
                pass

    def earcon(self, kind: str) -> None:
        if not self.settings.speech.get("earcons", True):
            return
        patterns = {
            "start": [(660, 60), (990, 60)],
            "stop": [(520, 80), (330, 120)],
            "question": [(880, 70), (880, 70)],
            "done": [(1046, 80)],
            "error": [(220, 250)],
            "exit": [(784, 70), (523, 90)],
            "wait": [(440, 50)],
        }
        for hz, length in patterns.get(kind, []):
            try:
                core.callLater(0, tones.beep, hz, length)
            except Exception:
                pass

    def mark_focus_moved(self) -> None:
        self._moved_focus = True

    def set_status(self, text: str) -> None:
        if self.window is not None:
            wx.CallAfter(self.window.set_status, text)

    # ------------------------------------------------------------------
    # 本地语音识别进程
    # ------------------------------------------------------------------

    def _stt_roots(self) -> list[str]:
        """按优先级列出可能放着 stt\\ 的目录。

        安装版把 stt 放在 %APPDATA%\\nvda\\ale-ai，开发版放在仓库根目录；
        换电脑后仓库文件夹可能改名（ale-nvda / ame-nvda），所以不能只写死一条路径。
        """
        here = os.path.dirname(os.path.abspath(__file__))
        addon_root = os.path.dirname(os.path.dirname(here))
        roots = [
            str(self.settings.config_dir),
            addon_root,
            os.path.join(addon_root, os.pardir),
            r"D:\Dev\Rust\ALE\ame-nvda",
            r"D:\Dev\Rust\ALE\ale-nvda",
            r"D:\Dev\Rust\ALE",
        ]
        seen: set[str] = set()
        ordered: list[str] = []
        for item in roots:
            path = os.path.abspath(item)
            if path not in seen:
                seen.add(path)
                ordered.append(path)
        return ordered

    def _stt_server_path(self) -> str:
        configured = str(self.settings.voice.get("local_server", "") or "").strip()
        if configured and os.path.isfile(configured):
            return configured
        for root in self._stt_roots():
            candidate = os.path.join(root, "stt", "server.py")
            if os.path.isfile(candidate):
                return candidate
        return ""

    def _stt_python(self, server: str = "") -> str:
        configured = str(self.settings.voice.get("local_python", "") or "").strip()
        candidates: list[str] = []
        if configured:
            candidates.append(configured)
        sidecar = os.path.dirname(server) if server else ""
        if sidecar:
            # 安装版自带的 Python 3.12 embeddable
            candidates.append(os.path.join(sidecar, "python", "python.exe"))
        for root in self._stt_roots():
            candidates.append(os.path.join(root, "stt", "python", "python.exe"))
            candidates.append(os.path.join(root, ".venv", "Scripts", "python.exe"))
        candidates.append(shutil.which("python.exe") or "")
        for path in candidates:
            if path and os.path.isfile(path):
                return path
        return ""

    def stt_log_tail(self, lines: int = 6) -> str:
        """读侧车日志末尾几行。日志由子进程写，可能是 UTF-8 也可能是 GBK。"""
        path = self.settings.config_dir / "stt.log"
        try:
            raw = path.read_bytes()
        except Exception:
            return ""
        text = ""
        for encoding in ("utf-8", "gbk"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            text = raw.decode("utf-8", "replace")
        items = [line.strip() for line in text.splitlines() if line.strip()]
        return " ｜ ".join(items[-lines:])

    def _start_stt_server(self, wait_seconds: float = 40.0) -> bool:
        """拉起本地语音侧车，返回是否可用。"""
        import voice

        provider = str(self.settings.voice.get("stt_provider", "local")).lower()
        if provider not in ("local", "auto"):
            log.info("Ale AI: 语音识别方式=%s，不启动本地侧车", provider)
            return False
        port = int(self.settings.voice.get("local_port", 37660))
        if voice.local_available(port, 0.5):
            log.info("Ale AI: 本地语音识别已在运行")
            return True
        server = self._stt_server_path()
        python = self._stt_python(server)
        if not server or not python:
            log.warning("Ale AI: 找不到本地语音识别服务或 Python（server=%s python=%s）", server, python)
            return False
        log.info("Ale AI: 语音侧车 server=%s python=%s", server, python)
        log_path = self.settings.config_dir / "stt.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            stream = open(log_path, "ab", buffering=0)
            self.stt_process = subprocess.Popen(
                [python, server, "--port", str(port)],
                cwd=os.path.dirname(server),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=0x08000000,
            )
            log.info("Ale AI: 启动本地语音识别 pid=%s", self.stt_process.pid)
        except Exception as exc:  # noqa: BLE001
            log.warning("Ale AI: 启动本地语音识别失败：%s", exc)
            return False
        deadline = time.monotonic() + max(1.0, wait_seconds)
        while time.monotonic() < deadline:
            if voice.local_available(port, 1.0):
                log.info("Ale AI: 本地语音识别就绪")
                return True
            if self.stt_process.poll() is not None:
                log.warning("Ale AI: 本地语音识别进程退出，见 stt.log")
                return False
            time.sleep(0.5)
        log.warning("Ale AI: 本地语音识别 %.0f 秒内未就绪", wait_seconds)
        return False

    def _ensure_stt_server(self, announce: bool = False) -> bool:
        """确保本地语音服务可用，必要时现场拉起来。

        以前语音键只探测不启动：只要侧车没跑（或者识别方式被误设成 off），
        按下去就直接报“服务没有启动，请重新安装”，把人挡在门外。
        """
        import voice

        provider = str(self.settings.voice.get("stt_provider", "local")).lower()
        if provider == "off":
            # 语音是这个工具的主入口，被误设成 off 时不要让人对着报错误发呆：
            # 自动改回本地识别，并明确说一声。
            self.settings.voice["stt_provider"] = "local"
            self.settings.save()
            provider = "local"
            log.info("Ale AI: 语音识别方式 off → local（自动修复）")
            self.say("语音识别方式原来是关闭，已自动改成本地识别")
        if provider not in ("local", "auto"):
            return False
        port = int(self.settings.voice.get("local_port", 37660))
        if voice.local_available(port, 0.5):
            return True
        if announce:
            self.say("正在启动本地语音识别，请稍等")
        return self._start_stt_server(wait_seconds=45.0)

    def _stop_stt_server(self) -> None:
        process = self.stt_process
        self.stt_process = None
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass

    def scope_root(self, scope: str) -> Any:
        if scope == "desktop":
            return api.getDesktopObject()
        if scope == "focus":
            return self.user_focus or api.getFocusObject()
        if scope == "chat":
            return self.chat_root() or self.window
        return self.user_foreground or api.getForegroundObject()

    def chat_root(self) -> Any:
        if self.window is None:
            return None
        try:
            hwnd = int(self.window.GetHandle())
        except Exception:
            return None
        try:
            desktop = api.getDesktopObject()
            queue = [desktop]
            seen = 0
            while queue and seen < 300:
                node = queue.pop(0)
                seen += 1
                if getattr(node, "windowHandle", 0) == hwnd:
                    return node
                try:
                    queue.extend(list(node.children)[:40])
                except Exception:
                    continue
        except Exception:
            return None
        return None

    def reading_info(self) -> dict[str, Any]:
        """区分浏览模式（网页/文档，蓝框）与焦点模式（应用，橙框）。"""
        import textInfos
        import treeInterceptorHandler

        focus = self.user_focus or api.getFocusObject()
        interceptor = None
        try:
            interceptor = getattr(focus, "treeInterceptor", None)
            if interceptor is None:
                interceptor = treeInterceptorHandler.getTreeInterceptor(focus)
        except Exception:
            interceptor = None
        browse = bool(
            interceptor is not None
            and getattr(interceptor, "isActive", False)
            and not getattr(interceptor, "passThroughMode", False)
        )
        info: dict[str, Any] = {
            "mode": "browse" if browse else "focus",
            "mode_hint": "浏览模式：方向键在文档里移动，蓝框是阅读位置"
            if browse
            else "焦点模式：按键直接交给应用，橙框是键盘焦点",
            "app": str(getattr(getattr(focus, "appModule", None), "appName", "") or ""),
            "focus_name": str(getattr(focus, "name", "") or ""),
            "line": "",
            "paragraph": "",
        }
        if browse:
            nav = api.getNavigatorObject()
            try:
                text = nav.makeTextInfo(textInfos.POSITION_CARET)
                text.expand(textInfos.UNIT_LINE)
                info["line"] = str(text.text or "").strip()
            except Exception:
                pass
            try:
                text = nav.makeTextInfo(textInfos.POSITION_CARET)
                text.expand(textInfos.UNIT_PARAGRAPH)
                info["paragraph"] = str(text.text or "").strip()[:1200]
            except Exception:
                pass
        return info

    def guard_action(self, description: str) -> None:
        """会改变状态的动作之前，给用户一个可听的理由和 200ms 的逃生窗口。"""
        if self.cancel.is_set():
            raise Cancelled()
        if self.settings.behavior.get("confirm_risky", True):
            log.info("Ale AI: %s", description)
        time.sleep(0.2)
        if self.cancel.is_set():
            raise Cancelled()

    # ------------------------------------------------------------------
    # 热键
    # ------------------------------------------------------------------

    def _apply_hotkeys(self) -> None:
        try:
            self.clearGestureBindings()
        except Exception:
            pass
        bound = 0
        for name, script_name in HOTKEY_SCRIPTS.items():
            gesture = str(self.settings.hotkeys.get(name, "") or "").strip()
            if not gesture:
                continue
            try:
                self.bindGesture(gesture, script_name)
                bound += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("Ale AI: 绑定 %s（%s）失败：%s", name, gesture, exc)
        if not bound:
            defaults = {
                "settings": "kb:NVDA+control+space",
                "chat": "kb:NVDA+alt+v",
                "voice": "kb:NVDA+alt+space",
            }
            for name, gesture in defaults.items():
                try:
                    self.bindGesture(gesture, HOTKEY_SCRIPTS[name])
                except Exception:
                    pass
        log.info("Ale AI: 已绑定 %d 个快捷键", bound)

    # ------------------------------------------------------------------
    # 窗口
    # ------------------------------------------------------------------

    def ensure_window(self, show: bool = True) -> ChatWindow:
        if self.window is None:
            self.window = ChatWindow(
                on_submit=self.start_turn,
                on_stop=self.stop,
                on_escape=self._on_escape_dialog,
                on_hide=self.hide_window,
                history=self.history,
                on_history=self._save_history,
                on_quit=self._quit_application,
            )
        if show:
            if not self.window.IsShown():
                try:
                    self.prev_focus = api.getFocusObject()
                    self.user_focus = self.prev_focus
                    self.user_foreground = api.getForegroundObject()
                except Exception:
                    self.prev_focus = None
                    self.user_focus = None
                    self.user_foreground = None
                self.window.show_strip()
            else:
                self.window.bring_to_front()
        return self.window

    def hide_window(self) -> None:
        if self.window is None:
            return
        self.window.hide_strip()
        try:
            speech.cancelSpeech()
        except Exception:
            pass
        self.earcon("exit")
        target = self.prev_focus
        if target is not None:
            try:
                target.setFocus()
                ui.message("焦点已回到 " + (getattr(target, "name", "") or "原来的窗口"))
                return
            except Exception:
                pass
        ui.message("已收起 Ale AI")

    def _present_result(self, text: str) -> None:
        """任务收尾：窗口到前台 + 掐掉读屏的朗读 + 自己念结果。

        读屏（NVDA）在跑的时候尤其重要：应用在后台时它的朗读会被读屏盖掉，
        所以先把窗口抢到前台，再发 Ctrl 让 NVDA 停口，最后用 SAPI 念。
        """
        if not text:
            return
        if self.window is not None:
            try:
                self.window.show_strip()
                self.window.force_foreground()
            except Exception:  # noqa: BLE001
                log.exception("Ale AI: 拉回前台失败")
        try:
            speech.cancelSpeech()   # NVDA 里是真的停 NVDA；独立版停自己的 SAPI
        except Exception:  # noqa: BLE001
            pass
        stop_reader = getattr(speech, "stopReader", None)
        if callable(stop_reader):
            try:
                stop_reader()
            except Exception:  # noqa: BLE001
                pass
        if self.window is not None:
            try:
                self.window.set_status("完成：" + text[:40])
            except Exception:  # noqa: BLE001
                pass
        self.speak(text)
        self.earcon("done")
        log.info("Ale AI: 任务结束，已把窗口拉到前台并播报结果")

    def _voice_hint(self, text: str) -> None:
        """录音前后立刻出声：提示音 + 一句话，绝不静默。

        用 ``speak`` 而不是 ``say``：``say`` 会走“播报过程”的开关，用户把详细
        播报关掉时连“请说话”都会被吞掉，麦克风前就是一片安静。
        """
        log.info("Ale AI: 录音提示 %s", text)
        self.earcon("start")
        self.speak(text)

    def _on_escape_dialog(self) -> None:
        """Esc：正在干活就停，闲着就直接收起窗口（不再要求按两下）。"""
        if self.busy:
            self.stop()
            self.say("已停止")
            if self.window is not None:
                self.window.set_status("已停止")
            return
        self.hide_window()

    def _quit_application(self) -> None:
        """窗口里的“退出程序”按钮：停掉语音侧车和线程，然后退出主循环。"""
        callback = getattr(self, "quit_callback", None)
        try:
            self.stop()
        except Exception:  # noqa: BLE001
            pass
        if callable(callback):
            callback()
            return
        try:
            self._stop_stt_server()
        except Exception:  # noqa: BLE001
            pass
        if self.window is not None:
            self.window.Hide()
        try:
            wx.GetApp().ExitMainLoop()
        except Exception:  # noqa: BLE001
            pass

    def _esc_decider(self, vkCode: Any = None, pressed: bool = True, injected: bool = False, **_kw: Any) -> bool:
        if injected or not pressed or vkCode != VK_ESCAPE:
            return True
        if self.busy:
            core.callLater(0, self.stop)
            return False
        if self.window is not None and self.window.IsShown() and self._is_foreground(self.window):
            core.callLater(0, self._on_escape_dialog)
            return False
        return True

    def _is_foreground(self, window: wx.Window) -> bool:
        try:
            import ctypes

            return ctypes.windll.user32.GetForegroundWindow() == int(window.GetHandle())
        except Exception:
            return False

    # ------------------------------------------------------------------
    # 对话
    # ------------------------------------------------------------------

    def start_turn(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if self.busy:
            self.say("正在处理上一条，请稍等")
            return
        if self._is_clear_request(text):
            self.ensure_window(show=False)
            continuing = self._has_task_intent(text)
            self._clear_context(announce=not continuing)
            if not continuing:
                return
        self.ensure_window(show=True)
        if self.window is not None:
            self.window.set_busy(True)
            self.window.set_status("思考中…")
        self.busy = True
        self.cancel.clear()
        self._moved_focus = False
        self.context.add_user(text)
        log.info('Ale AI: 用户输入 %s', text[:120])
        threading.Thread(target=self._turn, args=(text,), daemon=True).start()

    def _turn(self, _user_text: str) -> None:
        final = ""
        self.policy.reset_turn(_user_text)
        try:
            # 新回合先把上一轮带图的消息清干净，再写一句时间戳提醒：
            # 模型很容易把旧截图、旧坐标、旧读数通过上下文联想当成现在的。
            dropped = self.context.drop_images()
            if dropped:
                self.log_event("drop_images", count=dropped)
            messages = self.context.api_messages(self.system_prompt)
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"【{time.strftime('%H:%M:%S')} 新的一轮】"
                        "前面记录里的截图、坐标、编号和验证码读数都只是历史，"
                        "现在的屏幕只以本轮新截的图为准；旧图和新图对不上时，一律信新的。"
                    ),
                }
            )
            max_steps = max(80, int(self.settings.behavior.get("max_steps", 80)))
            budget = float(self.settings.behavior.get("tool_budget_seconds", 70))
            wrapup = float(self.settings.behavior.get("wrapup_seconds", 20))
            started = time.monotonic()
            deadline = started + budget
            soft_deadline = deadline - wrapup
            wrapup_mode = False
            self._thought_hint = False
            self._emergency_retry = False
            self._tool_retry = False
            self._scene_failures = 0
            self._scene_blocked = False
            self._scene_warned = False
            self._captcha_used: dict[str, int] = {}
            # 验证码模式只在确认它的那一轮有效（规则 46），下一轮必须重新确认；
            # 否则上一轮过期的 deadline 会把后面每一轮直接判超时。
            self.captcha_mode = False
            self.captcha_deadline = 0.0
            self._captcha_urge20 = False
            self._captcha_urge8 = False
            self._captcha_forced = False
            # 新一轮：上一轮的截图哈希和坐标一律不许直接拿来点。
            self.review.reset_turn()
            # 用户一开口提到验证码就开始计时，不等模型自己调 enter_captcha_mode：
            # 它不调的话，整套倒计时策略就永远不会生效。
            if "验证码" in _user_text or "captcha" in _user_text.lower():
                self.captcha_mode = True
                self.captcha_deadline = started + tools_mod.CAPTCHA_SECONDS
                self.log_event("captcha_auto", seconds=tools_mod.CAPTCHA_SECONDS)
            self.log_event("turn_start", text_len=len(_user_text), budget=budget)
            for _step in range(max_steps):
                if self.cancel.is_set():
                    raise Cancelled()
                now = time.monotonic()
                if self.captcha_mode and self.captcha_deadline:
                    if self.captcha_deadline > deadline:
                        deadline = self.captcha_deadline
                        self.log_event(
                            "captcha_budget", seconds=int(self.captcha_deadline - started)
                        )
                    left = deadline - now
                    # 倒计时是硬的：先催，再逼，最后只留“点击”这一个动作。
                    if not self._captcha_forced and left <= 0:
                        self._captcha_forced = True
                        self._scene_blocked = True
                        messages.append({"role": "user", "content": prompts.CAPTCHA_FORCE_NOW})
                        self.log_event("captcha_force")
                    elif not self._captcha_urge8 and left <= 8:
                        self._captcha_urge8 = True
                        self._scene_blocked = True
                        messages.append({"role": "user", "content": prompts.CAPTCHA_URGE_8})
                        self.log_event("captcha_urge", level=8, left=round(left, 1))
                    elif not self._captcha_urge20 and left <= 20:
                        self._captcha_urge20 = True
                        messages.append({"role": "user", "content": prompts.CAPTCHA_URGE_20})
                        self.log_event("captcha_urge", level=20, left=round(left, 1))
                    # 已经逼过一次还没点，最多再等 8 秒就收尾
                    if self._captcha_forced and left < -8:
                        final = self._farewell()
                        break
                # 验证码模式不催 think，也不让它在最后 20 秒写总结：
                # 这两条都会白送一轮模型调用，60 秒的验证码根本耗不起。
                if not self.captcha_mode:
                    if time.monotonic() > deadline:
                        final = self._farewell()
                        break
                    if not wrapup_mode and time.monotonic() > soft_deadline:
                        wrapup_mode = True
                        messages.append(
                            {
                                "role": "user",
                                "content": "只剩 20 秒。请停止新的操作，用两句话总结已完成和未完成的部分。",
                            }
                        )
                self.set_status("思考中…")
                # 保留最近几张：验证码要同时看"提示顺序"和"编号主图"。
                # 验证码一轮多留两张，否则模型后来裁的图会把提示行挤掉。
                keep = CAPTCHA_IMAGE_KEEP if self.captcha_mode else IMAGE_KEEP
                pruned = context_mod.prune_images(messages, keep=keep)
                if pruned:
                    self.log_event("prune_images", count=pruned)
                result = self.client.chat(self._sanitize_messages(messages), tools=tools_mod.TOOL_SCHEMAS)
                usage = result.usage or {}
                self.log_event(
                    "model",
                    step=_step,
                    elapsed=round(time.monotonic() - started, 1),
                    content_len=len(result.content or ""),
                    tools=len(result.tool_calls),
                    finish=result.finish_reason,
                    ptok=int(usage.get("prompt_tokens") or 0),
                    ctok=int(usage.get("completion_tokens") or 0),
                )
                if not result.tool_calls:
                    if self.captcha_mode and not self._captcha_forced:
                        # 验证码里空手而归不能再去截图，只能逼它点
                        self._captcha_forced = True
                        self._scene_blocked = True
                        self.log_event("captcha_force", reason="no_tool")
                        messages.append({"role": "user", "content": prompts.CAPTCHA_FORCE_NOW})
                        continue
                    if (
                        not self.captcha_mode
                        and not self._tool_retry
                        and any(word in _user_text for word in ("截图", "标记", "验证码", "图片", "看看", "屏幕"))
                    ):
                        self._tool_retry = True
                        self.log_event("tool_retry_nudge", step=_step)
                        messages.append(
                            {
                                "role": "user",
                                "content": "你刚才没有调用任何工具。请先调用 capture_scene 截图，再做后续处理；禁止编造截图哈希。",
                            }
                        )
                        continue
                    if result.finish_reason == "length" and not self._emergency_retry:
                        self._emergency_retry = True
                        self.log_event("length_retry", step=_step)
                        messages.append(
                            {
                                "role": "user",
                                "content": "上一次输出被长度截断了。请缩短思考，直接给结论或调用工具。",
                            }
                        )
                        continue
                    if not (result.content or "").strip() and not self._thought_hint:
                        self._thought_hint = True
                        self.log_event("empty_model", step=_step)
                        messages.append(
                            {
                                "role": "user",
                                "content": "你刚才没有输出内容。请直接回答，或调用工具继续。",
                            }
                        )
                        continue
                    final = result.content
                    break
                calls = [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.arguments},
                    }
                    for call in result.tool_calls
                ]
                assistant_message = {
                    "role": "assistant",
                    "content": result.content or None,
                    "tool_calls": calls,
                }
                messages.append(assistant_message)
                self.context.add_message(assistant_message)
                budget_hit = False
                action_images = []
                penalty_pending = False
                time_up = False
                for call in result.tool_calls:
                    if self.cancel.is_set():
                        raise Cancelled()
                    if time.monotonic() > deadline:
                        time_up = True
                    if time_up:
                        note = '{"ok": false, "error": "时间到，未执行"}'
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call.id,
                                "name": call.name,
                                "content": note,
                            }
                        )
                        self.context.add_tool(call.name, note, call.id)
                        continue
                    if wrapup_mode and call.name in MUTATING_TOOLS:
                        note = '{"ok": false, "error": "时间不足，已跳过"}'
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call.id,
                                "name": call.name,
                                "content": note,
                            }
                        )
                        self.context.add_tool(call.name, note, call.id)
                        continue
                    if time.monotonic() > deadline:
                        budget_hit = True
                        timeout_note = '{"ok": false, "error": "超时未执行"}'
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call.id,
                                "name": call.name,
                                "content": timeout_note,
                            }
                        )
                        self.context.add_tool(call.name, timeout_note, call.id)
                        continue
                    brief = self._brief_text(call.arguments)
                    if not brief:
                        brief = "正在执行 " + call.name
                    self.set_status(brief)
                    self.say(brief)
                    over_budget = (
                        self._captcha_tool_guard(call.name) if self.captcha_mode else ""
                    )
                    blocked = bool(over_budget) or (
                        call.name in SCENE_LOOK_TOOLS and self._scene_blocked
                    )
                    review_block = "" if blocked else self._review_guard(call.name, call.arguments)
                    blocked = blocked or bool(review_block)
                    if not blocked and call.name in MUTATING_TOOLS and self.policy.want_before_action():
                        shot = self._grab("操作前截图")
                        if shot:
                            action_images.append(shot)
                    log.info('Ale AI: 调用工具 %s %s', call.name, call.arguments[:200])
                    ok = False
                    if blocked and over_budget:
                        output, image = over_budget, None
                        self.log_event("captcha_tool_cap", tool=call.name)
                    elif blocked and review_block:
                        output, image = review_block, None
                        self.log_event("review_block", tool=call.name)
                    elif blocked:
                        output, image = (
                            '{"ok": false, "error": "本轮已停用截图、放大与编号（连续失败两次）。'
                            '点击仍然可用：用 click_scene 或 click_sequence 直接点已有坐标；'
                            '没有坐标就先 read_tree，或 revert_scene 回上一层再裁"}',
                            None,
                        )
                        self.log_event("scene_blocked", tool=call.name)
                    else:
                        _t0 = time.monotonic()
                        output, image = self.runner.run(call.name, call.arguments)
                        ok = '"ok": false' not in output
                        detail: dict[str, Any] = {
                            "name": call.name,
                            "ms": round((time.monotonic() - _t0) * 1000),
                            "ok": ok,
                        }
                        brief = ""
                        try:
                            parsed = json.loads(call.arguments) if isinstance(call.arguments, str) else call.arguments
                            if isinstance(parsed, dict):
                                brief = str(parsed.get("brief", "") or "")
                        except Exception:
                            brief = ""
                        if brief:
                            detail["brief"] = brief[:80]
                        # 失败时一定要带上参数，否则事后查日志不知道模型传了什么；
                        # 鼠标类成功时也记，方便核对点的是哪张图、哪个坐标。
                        if not ok or call.name in SCENE_TOOLS or call.name in CLICK_TOOLS:
                            detail["args"] = str(call.arguments)[:200]
                        if not ok:
                            detail["error"] = output[:240]
                        self.log_event("tool", **detail)
                        if call.name in SCENE_TOOLS:
                            if '"ok": false' in output:
                                self._scene_failures += 1
                                self.log_event(
                                    "scene_failure", tool=call.name, count=self._scene_failures
                                )
                                if self._scene_failures >= 2 and not self._scene_warned:
                                    self._scene_warned = True
                                    self._scene_blocked = True
                                    penalty_pending = True
                                    self.log_event("scene_penalty")
                            else:
                                self._scene_failures = 0
                    if not blocked:
                        # 真实执行过的动作才更新回看状态：被拦下的调用什么都没改。
                        self.review.note(call.name, ok, self._json_hash(output))
                    if not blocked and call.name in MUTATING_TOOLS and self.policy.want_after_action():
                        shot = self._grab("操作后截图")
                        if shot:
                            action_images.append(shot)
                    if not blocked and '"ok": false' in output and self.policy.want_on_error():
                        shot = self._grab("出错后的屏幕")
                        if shot:
                            action_images.append(shot)
                    tool_message = {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": output,
                    }
                    messages.append(tool_message)
                    self.context.add_tool(call.name, output, call.id)
                    if image:
                        messages.append(
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": f"{time.strftime('%H:%M:%S')} {call.name} 返回的截图（现在有效）。",
                                    },
                                    image_part(image),
                                ],
                            }
                        )
                if penalty_pending:
                    messages.append({"role": "user", "content": SCENE_PENALTY_MESSAGE})
                if time_up:
                    self.log_event("deadline_skip_tools")
                    final = self._farewell()
                    break
                if action_images:
                    content = [
                        {
                            "type": "text",
                            "text": (
                                "操作过程截图（按时间顺序：前一张是动作前，后一张是动作后，"
                                f"{time.strftime('%H:%M:%S')}）"
                            ),
                        }
                    ]
                    for shot in action_images:
                        content.append(image_part(shot))
                    messages.append({"role": "user", "content": content})
                if budget_hit:
                    final = f"这次操作超过 {int(budget)} 秒，我先停下。你可以让我继续。"
                    break
                continue
            if not final:
                final = self._farewell()
            if self.cancel.is_set():
                raise Cancelled()
            self.last_answer = final
            log.info('Ale AI: 回答 %s', final[:160])
            self.context.add_assistant(final)
            if self.window is not None:
                self._append_chat("assistant", final)
            if not self._moved_focus and self.window is not None:
                # 先把焦点放回输入框，让焦点播报发生在答案之前，避免打断朗读。
                try:
                    self.call_main(self.window.focus_input)
                except Exception:
                    pass
            self.speak(final)
            if final.rstrip().endswith(("？", "?")):
                self.earcon("question")
            else:
                self.earcon("done")
            # 任务结束：把窗口强制拉回前台，打断读屏正在念的内容，再用自己的
            # 嗓音把结果完整念一遍。用户反馈“缩到后台全程静默、做完也不回来、
            # 读屏还在念别的东西”就是缺这一步。
            wx.CallAfter(self._present_result, final)
            self._maybe_compress()
        except Cancelled:
            self.set_status("已停止")
            self.earcon("stop")
        except ProviderError as exc:
            message = "模型调用失败：" + str(exc)
            if getattr(exc, "status", None) == 400:
                # 历史里的 tool_calls 配对坏了，重置上下文再让用户重试。
                try:
                    self.context.reset()
                    self.context.add_user(_user_text)
                    message += "（上下文已重置）"
                except Exception:
                    pass
            if self.window is not None:
                self._append_chat("system", message)
            self.say(message)
            self.earcon("error")
        except Exception as exc:  # noqa: BLE001
            log.exception("Ale AI: 处理失败")
            message = "出错了：" + str(exc)
            if self.window is not None:
                self._append_chat("system", message)
            self.say(message)
            self.earcon("error")
        finally:
            self._release_input()
            self.busy = False
            if self.window is not None:
                wx.CallAfter(self.window.set_busy, False)
                wx.CallAfter(self.window.set_status, "就绪")

    def stop(self) -> None:
        self.cancel.set()
        try:
            speech.cancelSpeech()
        except Exception:
            pass
        self.busy = False
        if self.window is not None:
            self.window.set_busy(False)
            self.window.set_status("已停止")
        self.earcon("stop")

    def _captcha_tool_guard(self, name: str) -> str:
        """验证码回合里限制截图/放大次数；超限返回错误文本，空串表示放行。

        60 秒的回合里每多截一次图就多换一个哈希，编号和映射全部作废，
        模型于是重新"看看"——这正是乱点的来源。到量就直接把它推到编号和点击。
        """
        limit = CAPTCHA_TOOL_LIMITS.get(name)
        if not limit:
            return ""
        counts = getattr(self, "_captcha_used", None)
        if counts is None:
            counts = self._captcha_used = {}
        used = counts.get(name, 0)
        if used >= limit:
            return (
                '{"ok": false, "error": "本轮 ' + name + " 已经用了 " + str(used)
                + " 次（上限 " + str(limit) + "）。停止截图和放大："
                '现在用 captcha_candidates 或 mark_scene 拿编号映射（如果还没拿），'
                '然后 click_mark 或 click_sequence 把目标点出去。'
                '坐标只能来自工具返回的 marks。"}'
            )
        self._captcha_used[name] = used + 1
        return ""

    def _review_guard(self, name: str, arguments: str) -> str:
        """动作后没回看就直接拦下；返回错误文本，空串表示放行。

        验证码最后 20 秒（催点话术已经禁止再截图）和"已停用看图"的惩罚状态例外，
        否则会把封存的那套 60 秒流程卡死。
        """
        if self._scene_blocked:
            return ""
        if self.captcha_mode and self._captcha_urge20:
            return ""
        cap = CAPTCHA_TOOL_LIMITS["capture_scene"]
        if self.captcha_mode and self._captcha_used.get("capture_scene", 0) >= cap:
            # 截图额度已经用完，再逼它截图只会撞上限额，回看只能算作已完成。
            self.review.mark_shot()
        error = self.review.blocking(name)
        if error:
            return error
        if name in review_mod.CLICK_TOOLS:
            hash_value = self._json_hash(arguments)
            if hash_value:
                return self.review.stale(hash_value, self._ancestors)
        return ""

    @staticmethod
    def _json_hash(text: str) -> str:
        """从工具参数或工具返回值里取 hash；不是 JSON 就返回空串。"""
        if isinstance(text, dict):
            return str(text.get("hash", "") or "")
        try:
            data = json.loads(text or "{}")
        except Exception:  # noqa: BLE001
            return ""
        if not isinstance(data, dict):
            return ""
        return str(data.get("hash", "") or "")

    def _ancestors(self, hash_value: str) -> list[str]:
        """沿父节点往上走，返回哈希自己加全部祖先（用来判断是不是本轮截图的派生图）。"""
        nodes = self.scene_session.tree.nodes
        chain: list[str] = []
        seen: set[str] = set()
        node = nodes.get(str(hash_value))
        while node is not None and node.hash not in seen:
            seen.add(node.hash)
            chain.append(node.hash)
            node = nodes.get(node.parent) if node.parent else None
        return chain

    def _brief_text(self, arguments: str) -> str:
        try:
            data = json.loads(arguments or "{}")
        except Exception:
            return ""
        brief = str(data.get("brief", "") or "").strip()
        if len(brief) > 24:
            brief = brief[:24]
        return brief
    def log_event(self, event: str, **fields) -> None:
        import time as _time

        level = str(self.settings.data.get("logging", {}).get("level", "info"))
        if level == "off":
            return
        record = {"ts": _time.strftime("%Y-%m-%d %H:%M:%S"), "event": event}
        record.update(fields)
        try:
            path = self.settings.config_dir / "ale-ai.log"
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass
        if level == "debug":
            log.info("Ale AI event: %s", record)

    def record_thought(self, note: str) -> None:
        import time as _time

        entry = {"ts": _time.strftime("%Y-%m-%d %H:%M:%S"), "note": note[:300]}
        self.thoughts.append(entry)
        try:
            path = self.settings.config_dir / "thinking.jsonl"
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _raise_settings_window(self, hwnd: int) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        try:
            ex = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, ex | 0x00040000)
            user32.ShowWindow(hwnd, 9)
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002)
            user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002)
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
        except Exception:
            pass

    def _release_input(self) -> None:
        import actions

        try:
            released = actions.release_all_input()
            self.log_event("release_input", released=released)
        except Exception as exc:
            self.log_event("release_input_failed", error=str(exc)[:200])

    def _sanitize_messages(self, messages: list) -> list:
        out = []
        i = 0
        while i < len(messages):
            m = messages[i]
            if m.get("role") == "tool":
                i += 1
                continue
            if m.get("role") == "assistant" and m.get("tool_calls"):
                ids = [c.get("id") for c in m["tool_calls"]]
                j = i + 1
                tools = {}
                while j < len(messages) and messages[j].get("role") == "tool":
                    tools[messages[j].get("tool_call_id")] = messages[j]
                    j += 1
                if all(ids) and all(k in tools for k in ids):
                    out.append(m)
                    out.extend(tools[k] for k in ids)
                i = j
                continue
            out.append(m)
            i += 1
        return out

    def _farewell(self) -> str:
        shot = None
        tree_text = ""
        try:
            _note, shot = self.runner.tool_screenshot({"scope": "window", "max_width": 900})
        except Exception:
            shot = None
        try:
            data = self.call_main(
                lambda: tree.serialize(self.scope_root("window"), max_depth=4, max_nodes=80)
            )
            tree_text = "\n".join(tree.to_lines(data))[:2500]
        except Exception:
            tree_text = ""
        content: list = [
            {
                "type": "text",
                "text": "时间到。请根据这张截图和控件树，用两句中文说明：现在屏幕是什么、完成了什么、没完成什么。",
            }
        ]
        if shot:
            content.append(image_part(shot))
        if tree_text:
            content.append({"type": "text", "text": "控件树：\n" + tree_text})
        self.log_event("farewell", has_shot=bool(shot), tree_chars=len(tree_text))
        try:
            result = self.client.chat(
                [
                    {
                        "role": "system",
                        "content": "你是 Ale，必须马上结束。根据附带的截图和控件树，用两句中文说明：现在屏幕是什么、完成了什么、没完成什么。",
                    },
                    {"role": "user", "content": content},
                ],
                max_tokens=500,
                timeout=15,
            )
            text = result.content.strip()
            if not text:
                self.log_event("farewell_failed", error="empty")
                return "时间到，已停止。"
            return text
        except Exception as exc:
            self.log_event("farewell_failed", error=str(exc)[:300])
            return "时间到，已停止。"

    def _grab(self, tag: str):
        if not self.policy.allowed():
            return None
        try:
            _note, jpeg = self.runner.tool_screenshot({"scope": "screen", "max_width": 1000})
        except Exception:
            return None
        if not jpeg:
            return None
        self.policy.note_capture()
        log.info('Ale AI: 截图 %s', tag)
        return jpeg
    def _maybe_compress(self) -> None:
        try:
            stats = self.context.maybe_compress(self._summarize)
        except Exception as exc:  # noqa: BLE001
            log.warning("Ale AI: 压缩上下文失败：%s", exc)
            return
        if not stats:
            return
        log.info("Ale AI: 上下文压缩 %s", stats)
        if self.window is not None:
            wx.CallAfter(
                self.window.append,
                "system",
                f"上下文已压缩：{stats['before']} → {stats['after']} token，旧内容已归档。",
            )
        try:
            self.context.save_state(self._state_path)
        except Exception:
            pass

    def _summarize(self, text: str) -> str:
        result = self.client.chat(
            [
                {"role": "system", "content": prompts.SUMMARIZE_PROMPT},
                {"role": "user", "content": text},
            ],
            max_tokens=300,
            temperature=0.1,
            timeout=60,
        )
        return result.content

    # ------------------------------------------------------------------
    # 语音
    # ------------------------------------------------------------------

    def _voice_result(self, text: str) -> None:
        log.info("Ale AI: 语音识别结果 len=%s：%s", len(text or ""), (text or "")[:80])
        if self.window is None:
            return
        if bool(self.settings.voice.get("auto_send", False)):
            self.window.append("user", text)
            self.start_turn(text)
            return
        # 默认不自动发送：识别结果进输入框，用户确认后按 Enter。
        self.window.input.SetValue(text)
        self.window.input.SetFocus()
        self.window.set_status("已识别，按 Enter 发送")
        self.say("已停止录音，结果进入输入框，按 Enter 发送")
    def _voice_turn(self) -> None:
        import voice

        self._recording = True
        self._voice_stop.clear()
        try:
            self.set_status("请说话…")
            # 先出声再开麦：提示音 + “请说话”，并且等它念完，
            # 免得提示被录进麦克风变成识别结果。
            self._voice_hint("请说话")
            waiter = getattr(speech, "waitUntilDone", None)
            if callable(waiter):
                try:
                    waiter(2500)
                except Exception:  # noqa: BLE001
                    pass
            port = int(self.settings.voice.get("local_port", 37660))
            started_now = False
            if not voice.local_available(port, 0.5):
                # 服务没在跑就现场拉起来（模型约 4 秒加载完），别直接报错。
                started_now = True
                if not self._ensure_stt_server(announce=True):
                    provider = str(self.settings.voice.get("stt_provider", "local"))
                    detail = self.stt_log_tail()
                    hint = (
                        "本地语音识别起不来（识别方式=" + provider + "）。"
                        "设置 → 语音输入 → 语音识别方式 选“本地”，或看 "
                        + str(self.settings.config_dir / "stt.log")
                    )
                    if detail:
                        hint += "。日志末尾：" + detail
                    raise RuntimeError(hint)
            if started_now:
                # 刚才播的是“正在启动”，服务好了再补一句，别让人对着静音说话
                self._voice_hint("语音识别已就绪，请说话")
                waiter = getattr(speech, "waitUntilDone", None)
                if callable(waiter):
                    try:
                        waiter(2500)
                    except Exception:  # noqa: BLE001
                        pass
            if voice.local_available(port):
                reply = voice.local_record(
                    port,
                    seconds=float(self.settings.voice.get("max_seconds", 20)),
                    silence_ms=int(self.settings.voice.get("silence_ms", 4000)),
                    min_record_ms=int(self.settings.voice.get("min_record_ms", 4000)),
                    start_timeout=float(self.settings.voice.get("start_timeout", 12)),
                    device_index=int(self.settings.voice.get("device_index", -1)),
                )
                if not reply.get("ok"):
                    raise RuntimeError(str(reply.get("error", "录音失败")))
                text = str(reply.get("text", "")).strip()
                if not text:
                    raise RuntimeError("没有识别出文字")
                wx.CallAfter(self._voice_result, text)
                return
            # 走到这里说明服务刚起来又没了（进程崩了 / 端口被抢），如实报告。
            raise RuntimeError(
                "本地语音服务没有响应（端口 " + str(port) + "）。日志末尾：" + self.stt_log_tail()
            )
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            log.warning("Ale AI: 语音输入失败：%s", message)
            if self.window is not None:
                self._append_chat("system", "语音输入失败：" + message)
            wx.CallAfter(self.say, "语音输入失败：" + message)
            self.earcon("error")
            self.set_status("就绪")
        finally:
            self._recording = False
        self.pending_command = None
        self.history: list[str] = self._load_history()
        self.thoughts: list[dict] = []
        self._thought_hint = False

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------

    def _preview_speech(self, rate: int, double: bool) -> None:
        """设置窗口的“试听”：用滑块上的语速立刻念一句（不写配置）。"""
        apply = getattr(speech, "applySettings", None)
        if callable(apply):
            try:
                apply(int(rate), str(self.settings.speech.get("voice", "") or ""), bool(double))
            except Exception:  # noqa: BLE001
                log.exception("Ale AI: 试听时应用语速失败")
        log.info("Ale AI: 试听语速 rate=%s double=%s", rate, double)
        self.say("这是语速 %d 的朗读效果" % int(rate))

    def _test_settings(self, snapshot: Settings) -> str:
        client = self._build_client(snapshot)
        return client.test()

    def apply_settings(self) -> None:
        self.settings.save()
        self.client = self._build_client(self.settings)
        self.context.budget_tokens = int(self.settings.context.get("budget_tokens", 60000))
        self.context.compress_at = float(self.settings.context.get("compress_at", 0.8))
        self.context.target = float(self.settings.context.get("target", 0.2))
        self.context.archive_dir = self.settings.archive_dir()
        self.context.retention_days = int(self.settings.context.get("retention_days", 30))
        self.system_prompt = prompts.SYSTEM_PROMPT + "\n\n" + knowledge.build(self.settings)
        self.policy = policy.ScreenshotPolicy(self.settings)
        if getattr(self, "scene_session", None) is not None:
            self.scene_session.configure(
                max_depth=int(self.settings.screenshot.get("max_depth", 3)),
                max_variant_depth=int(self.settings.screenshot.get("max_variant_depth", 8)),
                target_height=int(self.settings.screenshot.get("target_height", 720)),
            )
        self._apply_hotkeys()
        self.say("设置已保存")

    # ------------------------------------------------------------------
    # 脚本
    # ------------------------------------------------------------------

    @scriptHandler.script(description="打开 Ale AI 设置", category="Ale AI")
    def script_settings(self, gesture: Any) -> None:
        import gui

        if getattr(self, "settings_window", None) is not None:
            try:
                self.settings_window.Raise()
                self.settings_window.SetFocus()
            except Exception:
                self.settings_window = None
            return
        main = gui.mainFrame
        main.prePopup()
        try:
            dialog = SettingsDialog(
                None,
                self.settings,
                on_test=self._test_settings,
                on_saved=self.apply_settings,
                on_preview=self._preview_speech,
            )
        except Exception as exc:
            log.error("Ale AI: 设置窗口创建失败：%s", exc)
            main.postPopup()
            ui.message("设置窗口打不开，详情见日志")
            return
        main.postPopup()
        self.settings_window = dialog

        def _closed(event: wx.CloseEvent) -> None:
            self.settings_window = None
            wx.CallAfter(dialog.Destroy)

        dialog.Bind(wx.EVT_CLOSE, _closed)
        dialog.SetWindowStyleFlag(dialog.GetWindowStyleFlag() | wx.STAY_ON_TOP)
        dialog.Show()
        dialog.Raise()
        wx.CallLater(250, self._raise_settings_window, dialog.GetHandle())
        try:
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = dialog.GetHandle()
            ex = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, ex | 0x00040000)
            user32.ShowWindow(hwnd, 9)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
        except Exception:
            pass

    @scriptHandler.script(description="打开 Ale AI 对话窗口", category="Ale AI")
    def script_chat(self, gesture: Any) -> None:
        self.ensure_window(show=True)
        if self.window is not None:
            self.window.focus_input()
        self.say("AI 对话，输入后回车")

    @scriptHandler.script(description="用语音对 Ale AI 说话", category="Ale AI")
    def script_voice(self, gesture: Any) -> None:
        self.ensure_window(show=True)
        if self._recording:
            self._voice_stop.set()
            try:
                import voice as _voice

                _voice.local_stop(int(self.settings.voice.get("local_port", 37660)))
            except Exception:
                pass
            self.say("已停止录音，正在识别")
            return
        if self.busy:
            self.say("正在处理上一条")
            return
        threading.Thread(target=self._voice_turn, daemon=True).start()

    @scriptHandler.script(description="让 Ale AI 读当前屏幕", category="Ale AI")
    def script_read_screen(self, gesture: Any) -> None:
        self.ensure_window(show=True)
        if self.window is not None:
            self.window.append("user", prompts.READ_SCREEN_PROMPT)
        self.start_turn(prompts.READ_SCREEN_PROMPT)

    @scriptHandler.script(description="重读 Ale AI 的上一条回答", category="Ale AI")
    def script_reread(self, gesture: Any) -> None:
        text = self.last_answer or (self.window.last_assistant if self.window else "")
        if text:
            self.speak(text)
        else:
            self.say("还没有可以重读的回答")


    @scriptHandler.script(description="开关 Ale AI 朗读", category="Ale AI")
    def script_toggle_speech(self, gesture: Any) -> None:
        value = not bool(self.settings.speech.get("speak_answers", True))
        self.settings.set("speech", "speak_answers", value)
        self.settings.save()
        if not value:
            try:
                speech.cancelSpeech()
            except Exception:
                pass
        self.say("AI 朗读已" + ("开启" if value else "关闭"))
    @scriptHandler.script(description="停止 Ale AI 正在做的事", category="Ale AI")
    def script_stop(self, gesture: Any) -> None:
        self.stop()

    # ------------------------------------------------------------------

    def terminate(self) -> None:
        self._stop_stt_server()
        try:
            inputCore.decide_handleRawKey.unregister(self._esc_decider)
        except Exception:
            pass
        self.cancel.set()
        try:
            self.context.save_state(self._state_path)
        except Exception:
            pass
        if self.window is not None:
            try:
                wx.CallAfter(self.window.Destroy)
            except Exception:
                pass
            self.window = None
        super().terminate()


def _split_sentences(text: str, limit: int = 180) -> list[str]:
    parts: list[str] = []
    buffer = ""
    for ch in text:
        buffer += ch
        if ch in "。！？；\n" or len(buffer) >= limit:
            if buffer.strip():
                parts.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        parts.append(buffer.strip())
    return parts
