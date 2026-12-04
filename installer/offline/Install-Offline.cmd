@echo off
chcp 65001 >nul
title Ale AI 助手：离线安装
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-offline.ps1"
if errorlevel 1 (
    echo.
    echo [失败] 安装没有完成，请把上面的错误信息截图或复制给开发者。
) else (
    echo.
    echo [完成] 请重新启动 NVDA。
)
pause
