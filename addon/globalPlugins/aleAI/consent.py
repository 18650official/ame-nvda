# -*- coding: utf-8 -*-
"""首次使用同意与遥测开关的本地存储。"""

from __future__ import annotations

import json
import time
from pathlib import Path

CURRENT_VERSION = 1
DEFAULT_TELEMETRY = {
    "usage_stats": False,
    "crash_reports": False,
    "model_feedback": False,
}

TELEMETRY_ITEMS = [
    (
        "usage_stats",
        "匿名使用统计",
        "只记录功能被使用的次数，例如“打开了设置页”，不包含屏幕内容、语音、按键或对话文字。",
    ),
    (
        "crash_reports",
        "崩溃报告",
        "出错时上传错误堆栈和版本号，不包含截图、语音或文件内容，用于定位崩溃。",
    ),
    (
        "model_feedback",
        "回答质量评分",
        "只上传“有用/无用”的评分和模型名，不包含问题和回答的正文，用于改进提示词。",
    ),
]


class ConsentStore:
    def __init__(self, config_dir: Path) -> None:
        self.path = Path(config_dir) / "consent.json"
        self.data = self._load()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        telemetry = dict(DEFAULT_TELEMETRY)
        telemetry.update(data.get("telemetry") or {})
        return {
            "version": int(data.get("version", 0)),
            "accepted_at": data.get("accepted_at", ""),
            "telemetry": telemetry,
        }

    def accepted(self) -> bool:
        return int(self.data.get("version", 0)) >= CURRENT_VERSION

    def save(self, telemetry: dict | None = None) -> None:
        if telemetry is not None:
            merged = dict(DEFAULT_TELEMETRY)
            merged.update({k: bool(telemetry.get(k, False)) for k in DEFAULT_TELEMETRY})
            self.data["telemetry"] = merged
        self.data["version"] = CURRENT_VERSION
        self.data["accepted_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._write()

    def withdraw(self) -> None:
        self.data["version"] = 0
        self.data["accepted_at"] = ""
        self._write()

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
