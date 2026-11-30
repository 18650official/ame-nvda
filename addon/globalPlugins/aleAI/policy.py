# -*- coding: utf-8 -*-
"""截图决策策略：用可量化的分数决定什么时候必须截屏。

规则可以通过 settings.screenshot 调整，不写死在提示词里。
"""

from __future__ import annotations

import time
from typing import Any

VISUAL_WORDS = (
    "截图",
    "验证码",
    "图片",
    "照片",
    "颜色",
    "长什么样",
    "界面",
    "屏幕",
    "画面",
    "看一下",
    "看看",
)


class ScreenshotPolicy:
    def __init__(self, settings: Any) -> None:
        config = getattr(settings, "data", {}).get("screenshot", {})
        self.enabled = bool(config.get("enabled", True))
        self.threshold = int(config.get("threshold", 3))
        self.min_interval_ms = int(config.get("min_interval_ms", 700))
        self.max_per_turn = int(config.get("max_per_turn", 10))
        self.before_delay_ms = int(config.get("before_delay_ms", 1500))
        self.after_actions = bool(config.get("after_actions", True))
        self.before_actions = bool(config.get("before_actions", True))
        self.on_error = bool(config.get("on_error", True))
        self.count = 0
        self.last_capture = 0.0
        self.user_visual = False

    def reset_turn(self, user_text: str) -> None:
        self.count = 0
        self.last_capture = 0.0
        text = user_text or ""
        self.user_visual = any(word in text for word in VISUAL_WORDS)

    def allowed(self, ignore_interval: bool = False) -> bool:
        if not self.enabled:
            return False
        if self.count >= self.max_per_turn:
            return False
        now = time.monotonic()
        if not ignore_interval and (now - self.last_capture) * 1000 < self.min_interval_ms and self.count > 0:
            return False
        return True

    def note_capture(self) -> None:
        self.count += 1
        self.last_capture = time.monotonic()

    def _age_ms(self) -> float:
        if self.last_capture == 0.0:
            return 10_000.0
        return (time.monotonic() - self.last_capture) * 1000

    def want_before_action(self) -> bool:
        if not self.before_actions or not self.allowed():
            return False
        score = 0
        if self._age_ms() > self.before_delay_ms:
            score += 3
        if self.user_visual:
            score += 3
        return score >= self.threshold

    def want_after_action(self) -> bool:
        if not self.after_actions or not self.allowed(ignore_interval=True):
            return False
        return 4 >= self.threshold

    def want_on_error(self) -> bool:
        if not self.on_error or not self.allowed():
            return False
        return 3 >= self.threshold
