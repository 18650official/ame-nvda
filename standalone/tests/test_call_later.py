# -*- coding: utf-8 -*-
"""单元测试：core.callLater 在工作线程里不能直接建 wx.Timer。

回归的是这条断言：
    C++ assertion "wxThread::IsMain()" failed ... timer can only be started
    from the main thread
导致读控件树 / 截图 / 读焦点全部失败。
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "standalone" / "app"))

import wx  # noqa: E402

import wxtimer  # noqa: E402


def main() -> int:
    app = wx.App(False)
    # 没有顶层窗口时 wx 主循环会立刻返回，先放一个隐藏窗口把循环撑住。
    keeper = wx.Frame(None, title="test-keeper")
    keeper.Hide()
    results: dict[str, object] = {}
    errors: list[BaseException] = []

    def work() -> None:
        try:
            results["thread"] = threading.current_thread().name

            def payload() -> None:
                results["ran_on"] = threading.current_thread() is threading.main_thread()
                results["value"] = 42
                app.ExitMainLoop()

            handle = wxtimer.call_later(0, payload)
            results["handle"] = type(handle).__name__
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
            app.ExitMainLoop()

    worker = threading.Thread(target=work, name="tool-worker")
    worker.start()
    wx.CallLater(5000, app.ExitMainLoop)  # 兜底，别卡死
    app.MainLoop()
    worker.join(timeout=5)

    assert not errors, f"工作线程里出错：{errors[0]!r}"
    assert results.get("thread") == "tool-worker", results
    assert results.get("handle") == "Later", results
    assert results.get("ran_on") is True, f"回调没在主线程跑：{results}"
    assert results.get("value") == 42, results
    print("call_later 跨线程 OK：工作线程登记，主线程执行")
    _ = time
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
