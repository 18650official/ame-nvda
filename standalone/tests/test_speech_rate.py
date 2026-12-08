# -*- coding: utf-8 -*-
"""单元测试：朗读语速映射 + 改设置后是否真的作用到 SAPI。

跑法：standalone\\.venv\\Scripts\\python.exe tests\\test_speech_rate.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "standalone" / "app"))

import speech  # noqa: E402


def test_mapping() -> None:
    cases = [
        ((50, False), 0),
        ((100, False), 10),
        ((1, False), -10),
        ((40, True), 6),
        ((10, False), -8),
        ((100, True), 10),
    ]
    for (value, double), expected in cases:
        actual = speech.Speaker._rate_to_sapi(value, double)
        assert actual == expected, f"{value} double={double}: {actual} != {expected}"
    print("语速映射 OK：", len(cases), "组")


def test_apply_hits_sapi() -> None:
    speaker = speech.get()
    # 等 SAPI 初始化线程
    for _ in range(50):
        if speaker._voice is not None:
            break
        time.sleep(0.1)
    if speaker._voice is None:
        print("SAPI 不可用，跳过 apply 测试")
        return
    speaker.apply_settings(90, "", False)
    assert speaker.current_rate() == 8, f"SAPI Rate {speaker.current_rate()} != 8"
    speaker.apply_settings(30, "", False)
    assert speaker.current_rate() == -4, f"SAPI Rate {speaker.current_rate()} != -4"
    speaker.apply_settings(70, "", True)  # 70*2=100 → +10
    assert speaker.current_rate() == 10, f"SAPI Rate {speaker.current_rate()} != 10"
    print("apply_settings 真的改了 SAPI Rate OK")


def test_apply_now_happens() -> None:
    """回归：旧版 apply_settings 只存属性、不碰 SAPI（用户听不出变化）。"""
    speaker = speech.get()
    if speaker._voice is None:
        print("SAPI 不可用，跳过回归测试")
        return
    speaker.apply_settings(20, "", False)
    before = speaker.current_rate()
    speaker.apply_settings(95, "", False)
    after = speaker.current_rate()
    assert before != after, "改语速后 SAPI Rate 没变"
    print(f"回归 OK：{before} → {after}")


if __name__ == "__main__":
    test_mapping()
    test_apply_hits_sapi()
    test_apply_now_happens()
    print("ALL OK")
