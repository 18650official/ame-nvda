# -*- coding: utf-8 -*-
"""单元测试：语音服务“按需拉起 + off 自愈”的逻辑。

回归的是两件事：
1. 识别方式被误设成 off 时，语音键直接报“服务没有启动，请重新安装”，
   其实服务根本没被尝试启动；
2. 侧车进程不在时只探测、不启动。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "standalone" / "app"
PLUGIN = ROOT / "addon" / "globalPlugins" / "aleAI"
for path in (str(APP), str(PLUGIN)):
    if path not in sys.path:
        sys.path.insert(0, path)

import shim  # noqa: E402

shim.install()

import voice  # noqa: E402  (真实模块，只替换网络探测)

module = __import__("__init__")  # 插件包：目录加进 sys.path 后按名导入
GlobalPlugin = module.GlobalPlugin


class FakeSettings:
    def __init__(self, provider: str = "local") -> None:
        self.voice = {
            "stt_provider": provider,
            "local_port": 37660,
            "local_server": "",
            "local_python": "",
        }
        self.config_dir = Path("D:/Dev/Rust/ALE/_probe")
        self.saved = 0

    def save(self) -> None:
        self.saved += 1


def make_plugin(provider: str, *, server_up: bool, start_ok: bool = True):
    plugin = GlobalPlugin.__new__(GlobalPlugin)
    plugin.settings = FakeSettings(provider)
    plugin.stt_process = None
    plugin.said = []
    plugin.say = lambda text, **kwargs: plugin.said.append(text)
    plugin.start_calls = []

    def fake_start(wait_seconds: float = 40.0) -> bool:
        plugin.start_calls.append(wait_seconds)
        return start_ok

    plugin._start_stt_server = fake_start
    voice.local_available = lambda port, timeout=1.5: server_up  # type: ignore[assignment]
    return plugin


def test_off_self_heals() -> None:
    plugin = make_plugin("off", server_up=False)
    assert plugin._ensure_stt_server() is True
    assert plugin.settings.voice["stt_provider"] == "local", plugin.settings.voice
    assert plugin.settings.saved >= 1, "自愈后没有写回配置"
    assert plugin.start_calls == [45.0], plugin.start_calls
    assert plugin.said and "自动改成" in plugin.said[0], plugin.said
    print("off 自愈 OK：provider 改回 local、保存、拉起侧车、明确播报")


def test_running_server_not_restarted() -> None:
    plugin = make_plugin("local", server_up=True)
    assert plugin._ensure_stt_server() is True
    assert plugin.start_calls == [], "服务已在跑却又启动了一次"
    print("服务已在跑 OK：不重复启动")


def test_dead_server_is_started() -> None:
    plugin = make_plugin("local", server_up=False, start_ok=True)
    assert plugin._ensure_stt_server(announce=True) is True
    assert plugin.start_calls == [45.0]
    assert any("正在启动" in item for item in plugin.said), plugin.said
    print("侧车没跑 OK：现场拉起并播报“正在启动”")


def test_start_failure_reports_false() -> None:
    plugin = make_plugin("local", server_up=False, start_ok=False)
    assert plugin._ensure_stt_server() is False
    print("启动失败 OK：返回 False，由上层报错")


if __name__ == "__main__":
    test_running_server_not_restarted()
    test_off_self_heals()
    test_dead_server_is_started()
    test_start_failure_reports_false()
    print("ALL OK")
