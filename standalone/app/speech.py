# -*- coding: utf-8 -*-
"""朗读层：SAPI 自朗读 + 提示音，给独立版用。

设计原则（和需求对齐）：
- ``say(text)``：播报过程/结果的简短句子，异步、可被打断；
- ``say_result(text)``：播报最终结果，优先于过程；
- ``earcon(name)``：开始/成功/失败/需要确认，四种提示音；
- 屏幕阅读器接管时，``enabled`` 关掉，改由 UIA Notification 播报（见 notify.py），
  避免 NVDA 和 SAPI 抢着念同一句话。
"""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Any

try:
    import comtypes.client

    _HAS_SAPI = True
except Exception:  # noqa: BLE001
    _HAS_SAPI = False

_SVSF_ASYNC = 1
_SVSFlagsAsync = 1

_EARCONS = {
    "start": (880, 60),
    "done": (1180, 70),
    "error": (320, 160),
    "ask": (740, 90),
}


class Speaker:
    def __init__(self) -> None:
        self.enabled = True
        self.rate = 100
        self.volume = 100
        self._lock = threading.Lock()
        self._voice: Any = None
        self._ready = threading.Event()
        self.speaking = False
        threading.Thread(target=self._init_voice, daemon=True).start()

    # -- 初始化 -----------------------------------------------------------
    def _init_voice(self) -> None:
        self.voice = getattr(self, 'voice', '')
        if not _HAS_SAPI:
            self._ready.set()
            return
        try:
            comtypes.CoInitialize()
            self._voice = comtypes.client.CreateObject("SAPI.SpVoice")
            self._apply_voice()
            self._voice.Rate = int(self._rate_to_sapi(self.rate, getattr(self, "double", False)))
            self._voice.Volume = int(self.volume)
        except Exception:  # noqa: BLE001
            self._voice = None
        finally:
            self._ready.set()


    @staticmethod
    def _rate_to_sapi(percent: int, double: bool = False) -> int:
        """NVDA 式：1-100 的滑块，勾了双倍就 ×2。100 对应 SAPI 的 +10。"""
        value = max(1, min(100, int(percent or 50)))
        if double:
            value = min(100, value * 2)
        return int(round((value - 50) / 50.0 * 10))

    @staticmethod
    def _legacy_rate_to_sapi(percent: int) -> int:
        """NVDA 式百分比 → SAPI 的 -10..10。100% 是 0，10% 到 -10，200% 到 +9。"""
        value = max(10, min(200, int(percent or 100)))
        if value <= 100:
            return int(round((value - 100) / 90.0 * 10))
        return int(round((value - 100) / 100.0 * 9))

    def _apply_voice(self) -> None:
        if not self._voice:
            return
        try:
            self._voice.Rate = int(self._rate_to_sapi(self.rate, getattr(self, "double", False)))
        except Exception:  # noqa: BLE001
            pass
        wanted = (getattr(self, "voice", "") or "").strip()
        if not wanted:
            return
        try:
            voices = self._voice.GetVoices()
            for index in range(voices.Count):
                token = voices.Item(index)
                if wanted.lower() in str(token.GetDescription()).lower():
                    self._voice.Voice = token
                    break
        except Exception:  # noqa: BLE001
            pass

    def _ensure(self) -> bool:
        self._ready.wait(3.0)
        return self._voice is not None

    # -- 朗读 -------------------------------------------------------------
    def say(self, text: str, interrupt: bool = False) -> None:
        text = (text or "").strip()
        if not text or not self.enabled:
            return
        threading.Thread(
            target=self._speak, args=(text, interrupt), daemon=True
        ).start()

    def say_result(self, text: str) -> None:
        self.say(text, interrupt=True)

    def _speak(self, text: str, interrupt: bool) -> None:
        with self._lock:
            if not self._ensure():
                return
            try:
                if interrupt:
                    self._voice.Speak("", 2)  # purge
                self.speaking = True
                self._voice.Speak(text, _SVSFlagsAsync)
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        self.speaking = False
        if not self._ensure():
            return
        try:
            self._voice.Speak("", 2)
        except Exception:  # noqa: BLE001
            pass

    # -- 提示音 -----------------------------------------------------------
    def earcon(self, name: str) -> None:
        if not self.enabled:
            return
        hz, ms = _EARCONS.get(name, (800, 60))
        try:
            ctypes.windll.kernel32.Beep(int(hz), int(ms))
        except Exception:  # noqa: BLE001
            pass

    # -- 设置 -------------------------------------------------------------
    def apply_settings(self, rate: int = 50, voice: str = '', double: bool = False) -> None:
        """改语速/音色并**立刻**作用到 SAPI。

        旧版只把值存进属性、从没调用 ``_apply_voice()``，所以设置里怎么拖滑块
        都听不出变化——这是“语速一直是默认值”的根因。
        """
        self.rate = max(1, min(100, int(rate or 50)))
        self.double = bool(double)
        self.voice = str(voice or '')
        self._apply_voice()
        if self._voice is not None:
            try:
                self._voice.Rate = int(self._rate_to_sapi(self.rate, self.double))
            except Exception:  # noqa: BLE001
                pass

    def preview(self, rate: int | None = None, double: bool | None = None,
                voice: str | None = None, text: str = "") -> None:
        """用给定（或当前）语速念一句样本，供设置窗口“试听”用。"""
        if rate is not None:
            self.rate = max(1, min(100, int(rate)))
        if double is not None:
            self.double = bool(double)
        if voice is not None:
            self.voice = str(voice or '')
        self._apply_voice()
        if self._voice is not None:
            try:
                self._voice.Rate = int(self._rate_to_sapi(self.rate, self.double))
            except Exception:  # noqa: BLE001
                pass
        sample = text or f"这是当前语速，速度值 {self.rate}"
        self.stop()
        self.say(sample, interrupt=True)

    def current_rate(self) -> int:
        """返回 SAPI 现在的 -10..10 语速，测试和排错用。"""
        if self._voice is None:
            return 0
        try:
            return int(self._voice.Rate)
        except Exception:  # noqa: BLE001
            return 0

    def wait_until_done(self, timeout_ms: int = 2500) -> None:
        """等当前这句话念完（录音前用：别把“请说话”录进麦克风）。"""
        if not self._ensure():
            return
        try:
            self._voice.WaitUntilDone(int(timeout_ms))
        except Exception:  # noqa: BLE001
            pass

    def set_enabled(self, value: bool) -> None:
        self.enabled = bool(value)
        if not self.enabled:
            self.stop()


_SPEAKER: Speaker | None = None


def get() -> Speaker:
    global _SPEAKER
    if _SPEAKER is None:
        _SPEAKER = Speaker()
    return _SPEAKER
