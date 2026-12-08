# -*- coding: utf-8 -*-
"""开机自启动：写/删 HKCU 的 Run 项。不需要管理员。"""

from __future__ import annotations

import os
import winreg
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "AleAI"


def _command() -> str:
    """自启动命令 = 安装目录里的 AleAI.exe（不是 python.exe）。"""
    home = os.environ.get("ALEAI_HOME")
    if home:
        exe = Path(home) / "AleAI.exe"
        if exe.is_file():
            return f'"{exe}"'
    return f'"{Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "AleAI" / "AleAI.exe"}"'


def enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, VALUE_NAME)
        return bool(str(value or "").strip())
    except OSError:
        return False


def set_enabled(flag: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if flag:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, _command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except OSError:
                pass


def apply(settings) -> None:
    """设置保存后的钩子：让注册表和设置项保持一致。"""
    try:
        wanted = bool(settings.get("startup", "auto_run", False))
        if wanted != enabled():
            set_enabled(wanted)
    except Exception:  # noqa: BLE001
        pass
