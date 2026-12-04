#Requires -Version 5.1
<#
.SYNOPSIS
    Ale AI 助手：离线安装。

.DESCRIPTION
    不联网、不比较、不替换：除 config.json / consent.json 以外，
    把 %APPDATA%\nvda\ale-ai 整个清空，再从本目录的 payload 里拷一份新的；
    NVDA 插件同理，删掉旧的再解压。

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
$keep = @('config.json', 'consent.json')

Write-Host ''
Write-Host 'Ale AI 助手：离线安装'
Write-Host ('  负载目录：' + $payload)
Write-Host ''

foreach ($path in @($sttSrc, $addonPkg)) {
    if (-not (Test-Path -LiteralPath $path)) { throw ('安装包不完整，缺少：' + $path) }
}

# 1. 停掉还在跑的语音服务（它正从旧目录里读文件，不先停会删不掉）
$stopped = 0
try {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
        $exe = [string]$_.ExecutablePath
        if ($exe -and $exe.StartsWith($configDir, [System.StringComparison]::OrdinalIgnoreCase)) {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            $script:stopped = $stopped + 1
        }
    }
} catch { }
if ($stopped -gt 0) { Write-Host ('  已停止旧的语音服务进程：' + $stopped + ' 个') }

# 2. 除了配置文件，全部删掉
New-Item -ItemType Directory -Path $configDir -Force | Out-Null
Get-ChildItem -LiteralPath $configDir -Force | Where-Object { $keep -notcontains $_.Name } | ForEach-Object {
    Remove-Item -LiteralPath $_.FullName -Recurse -Force
}
Write-Host '  旧安装已清空（只保留 config.json / consent.json）'

# 3. 拷贝语音服务（python + vendor + models + 脚本）
New-Item -ItemType Directory -Path $sttDst -Force | Out-Null
Copy-Item -Path (Join-Path $sttSrc '*') -Destination $sttDst -Recurse -Force
Write-Host '  语音服务已复制'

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
    Write-Host '  已保留原有 config.json（API Key 和历史记录都在里面）'
} else {
    Write-Host '  没有 config.json：启动 NVDA 后按 NVDA+Ctrl+空格 填 API Key'
}

Write-Host ''
Write-Host '安装完成。' -ForegroundColor Green
Write-Host '请重新启动 NVDA（先退出，再打开），插件才会加载。'
Write-Host ''
