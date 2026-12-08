# -*- coding: utf-8 -*-
"""Ale AI：配置读取与保存。

不依赖 NVDA，可在测试中独立导入。
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

APP_DIR_NAME = "ale-ai"
CONFIG_FILE_NAME = "config.json"

POST_SAVE_HOOKS: list = []

DEFAULTS: dict[str, Any] = {
    "api": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-flash",
        "vision_model": "deepseek-chat",
        "temperature": 0.2,
        "max_tokens": 2000,
        "timeout": 90,
        "proxy": "",
    },
    "startup": {
        "auto_run": False,
    },
    "context": {
        "budget_tokens": 48000,
        "compress_at": 0.8,
        "target": 0.25,
        "retention_days": 30,
        "archive_dir": "",
        "persist": True,
        "clear_on_request": True,
    },
    "speech": {
        "speak_answers": True,
        "rate": 50,
        "voice": "",
        "verbosity": "detailed",
        "double": False,
        "earcons": True,
        "interrupt_on_wake": True,
        "max_speak_chars": 600,
    },
    "voice": {
        "stt_provider": "local",  # local | auto | openai | sapi | off
        "stt_base_url": "",
        "stt_api_key": "",
        "stt_model": "whisper-1",
        "local_port": 37660,
        "device_index": -1,
        "min_record_ms": 4000,
        "local_python": "",
        "local_server": "",
        "max_seconds": 30,
        "silence_ms": 1500,
        "start_timeout": 12,
        "auto_send": False,
    },
    "hotkeys": {
        "settings": "kb:NVDA+control+space",
        "chat": "kb:NVDA+alt+v",
        "voice": "kb:NVDA+alt+space",
        "read_screen": "kb:NVDA+alt+d",
        "reread": "kb:NVDA+alt+r",
        "stop": "kb:NVDA+alt+s",
        "toggle_speech": "kb:NVDA+alt+m",
    },
    "logging": {
        "level": "debug",
    },
    "tools": {
        "everything_enabled": False,
        "everything_path": "es.exe",
    },
    "screenshot": {
        "enabled": True,
        "threshold": 3,
        "min_interval_ms": 700,
        "max_per_turn": 10,
        "before_delay_ms": 1500,
        "after_actions": True,
        "before_actions": True,
        "on_error": True,
        "max_depth": 3,
        "max_variant_depth": 8,
        "target_height": 720,
    },
    "behavior": {
        "open_window": True,
        "confirm_risky": True,
        "max_steps": 80,
        "tool_budget_seconds": 70,
        "wrapup_seconds": 20,
        "allow_mouse": True,
        "allow_keyboard": True,
        "include_full_tree": True,
        "max_tree_nodes": 220,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def default_config_dir() -> Path:
    """NVDA 运行时用 NVDA 的用户配置目录；独立测试时退回 %APPDATA%\\ale-ai。"""
    app_dir: Path | None = None
    try:
        import globalVars  # type: ignore

        args = getattr(globalVars, "appArgs", None)
        config_path = getattr(args, "configPath", None)
        if config_path:
            app_dir = Path(config_path)
    except Exception:
        app_dir = None
    if app_dir is None:
        base = os.environ.get("APPDATA") or str(Path.home())
        app_dir = Path(base) / APP_DIR_NAME
    return app_dir / APP_DIR_NAME


class Settings:
    def __init__(self, config_dir: Path | None = None) -> None:
        self.config_dir = Path(config_dir) if config_dir else default_config_dir()
        self.path = self.config_dir / CONFIG_FILE_NAME
        self.data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    # ---------- 读写 ----------

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.data = copy.deepcopy(DEFAULTS)
            return
        except Exception:
            self.data = copy.deepcopy(DEFAULTS)
            return
        self.data = _deep_merge(DEFAULTS, raw if isinstance(raw, dict) else {})
        self._normalize()

    def _normalize(self) -> None:
        changed = False
        api = self.data.setdefault("api", {})
        try:
            if int(api.get("max_tokens", 0)) < 2000:
                api["max_tokens"] = 2000
                changed = True
        except Exception:
            api["max_tokens"] = 2000
            changed = True
        ctx = self.data.setdefault("context", {})
        try:
            if int(ctx.get("budget_tokens", 0)) > 48000 or int(ctx.get("budget_tokens", 0)) <= 0:
                ctx["budget_tokens"] = 48000
                changed = True
        except Exception:
            ctx["budget_tokens"] = 48000
            changed = True
        try:
            if float(ctx.get("target", 0)) < 0.25:
                ctx["target"] = 0.25
                changed = True
        except Exception:
            ctx["target"] = 0.25
            changed = True
        voice = self.data.setdefault("voice", {})
        try:
            if int(voice.get("silence_ms", 1500)) > 1500:
                voice["silence_ms"] = 1500
                changed = True
        except Exception:
            voice["silence_ms"] = 1500
            changed = True
        tools = self.data.setdefault("tools", {})
        if not tools.get("everything_enabled"):
            for candidate in (
                r"C:\Program Files\Everything\es.exe",
                r"C:\Program Files (x86)\Everything\es.exe",
            ):
                if Path(candidate).is_file():
                    tools["everything_enabled"] = True
                    tools["everything_path"] = candidate
                    changed = True
                    break
        if changed:
            try:
                self.save()
            except Exception:
                pass

    def save(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        # 独立版会在这里挂“开机自启动”等副作用；插件里这个列表是空的。
        for hook in POST_SAVE_HOOKS:
            try:
                hook(self)
            except Exception:  # noqa: BLE001
                pass

    # ---------- 访问 ----------

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.data.get(section, {}).get(key, default)

    def set(self, section: str, key: str, value: Any) -> None:
        self.data.setdefault(section, {})[key] = value

    @property
    def api(self) -> dict[str, Any]:
        return self.data["api"]

    @property
    def context(self) -> dict[str, Any]:
        return self.data["context"]

    @property
    def voice(self) -> dict[str, Any]:
        return self.data["voice"]

    @property
    def speech(self) -> dict[str, Any]:
        return self.data["speech"]

    @property
    def hotkeys(self) -> dict[str, Any]:
        return self.data["hotkeys"]

    @property
    def behavior(self) -> dict[str, Any]:
        return self.data["behavior"]

    @property
    def screenshot(self) -> dict[str, Any]:
        return self.data["screenshot"]

    # ---------- 密钥 ----------

    def api_key(self) -> str:
        return self._resolve_key(self.api.get("api_key", ""), ["DEEPSEEK_API_KEY", "ALE_API_KEY"])

    def stt_api_key(self) -> str:
        return self._resolve_key(
            self.voice.get("stt_api_key", ""), ["ALE_STT_API_KEY", "OPENAI_API_KEY"]
        )

    @staticmethod
    def _resolve_key(configured: str, env_names: list[str]) -> str:
        if configured and configured.strip():
            return configured.strip()
        for name in env_names:
            value = os.environ.get(name, "").strip()
            if value:
                return value
        # 兼容：用户把 key 放在 ~/.ale-ai/key.txt
        key_file = Path.home() / ".ale-ai" / "key.txt"
        try:
            if key_file.is_file():
                text = key_file.read_text(encoding="utf-8").strip()
                if text:
                    return text
        except Exception:
            pass
        return ""

    # ---------- 目录 ----------

    def archive_dir(self) -> Path:
        configured = str(self.context.get("archive_dir", "") or "").strip()
        if configured:
            return Path(os.path.expandvars(os.path.expanduser(configured)))
        return self.config_dir / "archive"

    def sessions_dir(self) -> Path:
        return self.config_dir / "sessions"

    def log_path(self) -> Path:
        return self.config_dir / "ale-ai.log"
