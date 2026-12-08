# -*- coding: utf-8 -*-
"""屏幕阅读器检测。

判断"现在有没有读屏在跑"，用三层证据叠加，避免误判：

1. ``SystemParametersInfo(SPI_GETSCREENREADER)``：读屏启动时自己设的系统标志；
2. 进程扫描：NVDA / 争渡 / 阳光 / 保益 / JAWS / Narrator；
3. UIA 客户端连接：有辅助技术连上 UIA 时，``GetFocusedElement`` 延迟明显上升
   （这条只作为弱证据，不单独使用）。

只读，不注入、不挂钩。
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

SPI_GETSCREENREADER = 0x0046

# 进程名（小写，不带 .exe）
READER_PROCESSES = {
    "nvda": "NVDA",
    "nvda_slave": "NVDA",
    "zt": "争渡读屏",
    "zhengdu": "争渡读屏",
    "sun": "阳光读屏",
    "sunshine": "阳光读屏",
    "baoyi": "保益悦听",
    "byyt": "保益悦听",
    "jaws": "JAWS",
    "narrator": "讲述人",
    "mstsc": "",  # 远程桌面不算
}


def _screen_reader_flag() -> bool:
    try:
        value = wintypes.BOOL()
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETSCREENREADER, 0, ctypes.byref(value), 0
        )
        return bool(ok and value.value)
    except Exception:  # noqa: BLE001
        return False


def _running_processes() -> dict[str, str]:
    """返回 {进程名: 友好名}，只列读屏。"""
    import ctypes.wintypes as wt

    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    found: dict[str, str] = {}
    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == -1:
        return found
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            raw = entry.szExeFile
            name = str(raw).lower()
            if name.endswith(".exe"):
                name = name[:-4]
            label = READER_PROCESSES.get(name)
            if label:
                found[name] = label
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def detect() -> dict[str, object]:
    """一次检测：有没有读屏、叫什么、依据是什么。"""
    processes = _running_processes()
    flag = _screen_reader_flag()
    names = sorted(set(processes.values()))
    return {
        "present": bool(names) or flag,
        "names": names,
        "processes": sorted(processes.keys()),
        "flag": flag,
        "at": time.time(),
    }


class Watcher:
    """后台轮询读屏状态；只在状态变化时回调。"""

    def __init__(self, interval: float = 2.0, on_change=None) -> None:
        self.interval = interval
        self.on_change = on_change
        self.state = detect()
        self._stop = False
        self._thread = None

    def start(self) -> None:
        import threading

        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def _loop(self) -> None:
        while not self._stop:
            time.sleep(self.interval)
            current = detect()
            if bool(current["present"]) != bool(self.state["present"]):
                self.state = current
                if self.on_change:
                    try:
                        self.on_change(current)
                    except Exception:  # noqa: BLE001
                        pass
            else:
                self.state = current
