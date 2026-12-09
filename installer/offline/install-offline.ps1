#Requires -Version 5.1
<#
.SYNOPSIS
    Ale AI 助手：离线安装。

.DESCRIPTION
    不联网、不比较、不替换：只清理运行产物目录（stt / viewer / downloads），
    保留用户的 config.json / consent.json / history.json / sessions / archive / pdf 等数据，
    再从本目录的 payload 里拷一份新的运行环境；NVDA 插件删掉旧的再解压。

    用法：双击 Install-Offline.cmd，或
      powershell -NoProfile -ExecutionPolicy Bypass -File install-offline.ps1
#>
param(
    [string]$AppData = $env:APPDATA
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue

$root = $PSScriptRoot
if (-not $root) { $root = Split-Path -Parent $MyInvocation.MyCommand.Path }
$payload = Join-Path $root 'payload'
$sttSrc = Join-Path $payload 'stt'
$addonPkg = Join-Path $payload 'aleAI.nvda-addon'

$configDir = Join-Path $AppData 'nvda\ale-ai'
$addonsDir = Join-Path $AppData 'nvda\addons'
$addonTarget = Join-Path $addonsDir 'aleAI'
$sttDst = Join-Path $configDir 'stt'
$viewerDst = Join-Path $configDir 'viewer'
$viewerZip = Join-Path $payload 'viewer.zip'
$viewerSrc = Join-Path $payload 'viewer'

Write-Host ''
Write-Host 'Ale AI 助手：离线安装'
Write-Host ('  负载目录：' + $payload)
Write-Host ''

foreach ($path in @($sttSrc, $addonPkg)) {
    if (-not (Test-Path -LiteralPath $path)) { throw ('安装包不完整，缺少：' + $path) }
}

# 1. 停掉还在跑的语音服务和渲染窗口（它们正从旧目录里读文件，不先停会删不掉）
$stopped = 0
try {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
        $exe = [string]$_.ExecutablePath
        if ($exe -and $exe.StartsWith($configDir, [System.StringComparison]::OrdinalIgnoreCase)) {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            $script:stopped = $stopped + 1
        }
    }
    Get-Process -Name 'AleAIDoc' -ErrorAction SilentlyContinue | ForEach-Object {
        Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        $script:stopped = $stopped + 1
    }
} catch { }
if ($stopped -gt 0) {
    Write-Host ('  已停止旧的运行进程：' + $stopped + ' 个')
    Start-Sleep -Milliseconds 400
}

# 2. 只清理运行产物目录，保留用户配置、聊天记录、会话与 PDF 校对稿
New-Item -ItemType Directory -Path $configDir -Force | Out-Null
foreach ($dirName in @('stt', 'viewer', 'downloads')) {
    $target = Join-Path $configDir $dirName
    if (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Recurse -Force
    }
}
Write-Host '  旧运行环境已清理（已保留 config.json / consent.json / history.json / sessions / archive / pdf 等用户数据）'

# 3. 拷贝语音服务（python + vendor + models + 脚本）与文档渲染窗口（如有）
New-Item -ItemType Directory -Path $sttDst -Force | Out-Null
Copy-Item -Path (Join-Path $sttSrc '*') -Destination $sttDst -Recurse -Force
Write-Host '  语音服务已复制'
if (Test-Path -LiteralPath $viewerZip -PathType Leaf) {
    New-Item -ItemType Directory -Path $viewerDst -Force | Out-Null
    [System.IO.Compression.ZipFile]::ExtractToDirectory($viewerZip, $viewerDst)
    Write-Host '  文档渲染窗口已解压（viewer.zip）'
} elseif (Test-Path -LiteralPath $viewerSrc -PathType Container) {
    New-Item -ItemType Directory -Path $viewerDst -Force | Out-Null
    Copy-Item -Path (Join-Path $viewerSrc '*') -Destination $viewerDst -Recurse -Force
    Write-Host '  文档渲染窗口已复制'
}

# 4. NVDA 插件：删掉旧的，重新解压
New-Item -ItemType Directory -Path $addonsDir -Force | Out-Null
if (Test-Path -LiteralPath $addonTarget) {
    Remove-Item -LiteralPath $addonTarget -Recurse -Force
}
Get-ChildItem -LiteralPath $addonsDir -Directory -Filter 'aleAI.bak-*' -ErrorAction SilentlyContinue | ForEach-Object {
    Remove-Item -LiteralPath $_.FullName -Recurse -Force
}
[System.IO.Compression.ZipFile]::ExtractToDirectory($addonPkg, $addonTarget)
Write-Host '  NVDA 插件已安装'

# 5. 自检：文件在不在、模型全不全、依赖能不能导入
$python = Join-Path $sttDst 'python\python.exe'
$modelDir = Join-Path $sttDst 'models\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17'
$model = Join-Path $modelDir 'model.int8.onnx'
$tokens = Join-Path $modelDir 'tokens.txt'
$vendor = Join-Path $sttDst 'vendor'
foreach ($path in @($python, $model, $tokens, (Join-Path $sttDst 'server.py'))) {
    if (-not (Test-Path -LiteralPath $path)) { throw ('自检失败，缺少：' + $path) }
}
$modelSize = (Get-Item -LiteralPath $model).Length
if ($modelSize -lt 200MB) { throw ('自检失败：模型只有 ' + [math]::Round($modelSize / 1MB, 1) + ' MB，不完整') }
$probe = & $python -c "import sys; sys.path.insert(0, r'$vendor'); import numpy, cv2, PIL, sherpa_onnx; print('ok')" 2>&1
if (($probe -join ' ') -notmatch 'ok') {
    throw ('自检失败：语音依赖导入不了。' + ($probe -join ' '))
}
Write-Host ('  自检通过：模型 ' + [math]::Round($modelSize / 1MB, 1) + ' MB，依赖可导入')

# 6. 配置
$configPath = Join-Path $configDir 'config.json'
if (Test-Path -LiteralPath $configPath) {
    Write-Host '  已保留原有配置（config.json）、聊天记录（history.json / sessions）与 PDF 校对稿'
} else {
    Write-Host '  没有 config.json：启动 NVDA 后按 NVDA+Ctrl+空格 填 API Key'
}

Write-Host ''
Write-Host '安装完成。' -ForegroundColor Green
Write-Host '请重新启动 NVDA（先退出，再打开），插件才会加载。'
Write-Host ''
