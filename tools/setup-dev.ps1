# 准备本机开发环境：Python 3.12 虚拟环境 + 侧车依赖 + SenseVoice 模型。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup-dev.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup-dev.ps1 -Python C:\Path\to\python.exe
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup-dev.ps1 -SkipModel
#
# 说明：
# - pip 走清华源，Hugging Face 走 hf-mirror（写入用户环境变量 HF_ENDPOINT）。
# - 模型优先复用安装程序已经下好的那一份（目录联接，不重复占 228 MB）。
param(
    [string]$Python = '',
    [string]$PipIndex = 'https://pypi.tuna.tsinghua.edu.cn/simple',
    [string]$HfMirror = 'https://hf-mirror.com',
    [string]$ModelRepo = 'csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17',
    [switch]$SkipModel
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $repo '.venv'

function Find-Python312 {
    if ($Python) {
        if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "指定的 Python 不存在：$Python" }
        return $Python
    }
    $candidates = @()
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $listed = & $launcher.Source -0p 2>$null
        foreach ($line in $listed) {
            if ($line -match '^\s*-V:3\.12\*?\s+(.+python\.exe)\s*$') { $candidates += $Matches[1].Trim() }
        }
    }
    $candidates += @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        'C:\Python312\python.exe',
        'C:\Program Files\Python312\python.exe'
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $version = & $candidate -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>$null
            if ($version -eq '3.12') { return $candidate }
        }
    }
    throw '没有找到 Python 3.12。请先安装 Python 3.12（侧车必须是 3.12，和安装程序自带的嵌入式版本一致）。'
}

Write-Host '== 1/4 选择 Python 3.12 =='
$pythonExe = Find-Python312
Write-Host ("  使用：{0}" -f $pythonExe)

Write-Host '== 2/4 创建 .venv =='
if (-not (Test-Path -LiteralPath (Join-Path $venv 'Scripts\python.exe') -PathType Leaf)) {
    & $pythonExe -m venv $venv
}
$venvPython = Join-Path $venv 'Scripts\python.exe'
Write-Host ("  {0}" -f (& $venvPython -c 'import sys;print(sys.version)'))

Write-Host '== 3/4 安装依赖（清华源） =='
& $venvPython -m pip install --upgrade pip --index-url $PipIndex
& $venvPython -m pip install --index-url $PipIndex -r (Join-Path $repo 'requirements-dev.txt')

Write-Host '== 4/4 准备 SenseVoice 模型 =='
[Environment]::SetEnvironmentVariable('HF_ENDPOINT', $HfMirror, 'User')
$env:HF_ENDPOINT = $HfMirror
Write-Host ("  HF_ENDPOINT = {0}" -f $HfMirror)
if ($SkipModel) {
    Write-Host '  已跳过模型下载。'
    exit 0
}

$modelRoot = Join-Path $repo 'stt\models'
$modelDir = Join-Path $modelRoot $ModelRepo.Split('/')[-1]
if (-not (Test-Path -LiteralPath $modelRoot)) { New-Item -ItemType Directory -Path $modelRoot -Force | Out-Null }
if (Test-Path -LiteralPath $modelDir) {
    Write-Host ("  模型已存在：{0}" -f $modelDir)
    exit 0
}

$installed = Join-Path $env:APPDATA ('nvda\ale-ai\stt\models\' + $ModelRepo.Split('/')[-1])
if (Test-Path -LiteralPath (Join-Path $installed 'model.int8.onnx') -PathType Leaf) {
    try {
        & cmd.exe /c mklink /J "`"$modelDir`"" "`"$installed`"" | Out-Null
        Write-Host ("  已链接到安装程序下载的模型：{0}" -f $installed)
        exit 0
    } catch {
        Write-Host ("  建立目录联接失败，改为直接下载：{0}" -f $_.Exception.Message)
    }
}

foreach ($file in @('model.int8.onnx', 'tokens.txt')) {
    $url = '{0}/{1}/resolve/main/{2}' -f $HfMirror.TrimEnd('/'), $ModelRepo, $file
    $dest = Join-Path $modelDir $file
    if (-not (Test-Path -LiteralPath $modelDir)) { New-Item -ItemType Directory -Path $modelDir -Force | Out-Null }
    Write-Host ("  下载 {0} -> {1}" -f $url, $dest)
    Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing -TimeoutSec 900
}
Write-Host '  模型已就绪。'
