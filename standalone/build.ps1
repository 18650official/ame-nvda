# 组装独立版负载并打出离线安装包（不再有在线安装）。
# 用法：powershell -ExecutionPolicy Bypass -File standalone\build.ps1
param(
    [string]$Version = '1.2.3',
    [switch]$SkipRuntime,
    [switch]$SkipInno
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$sa = $PSScriptRoot
$payload = Join-Path $sa 'build\payload'

Write-Host '== 1. 清空负载目录'
if (Test-Path $payload) { Remove-Item $payload -Recurse -Force }
New-Item -ItemType Directory $payload -Force | Out-Null

Write-Host '== 2. 应用代码'
robocopy (Join-Path $sa 'app') (Join-Path $payload 'app') /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
New-Item -ItemType Directory (Join-Path $payload 'app\plugin') -Force | Out-Null
Copy-Item (Join-Path $root 'addon\globalPlugins\aleAI\*.py') (Join-Path $payload 'app\plugin') -Force

Write-Host '== 3. 阅读窗口'
robocopy (Join-Path $root 'viewer\dist') (Join-Path $payload 'viewer') /E /NFL /NDL /NJH /NJS /NP | Out-Null

Write-Host '== 4. 启动器'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /target:winexe /platform:anycpu "/out:$(Join-Path $payload 'AleAI.exe')" `
    "/win32icon:$(Join-Path $root 'installer\assets\aleai.ico')" `
    '/r:System.Windows.Forms.dll' (Join-Path $sa 'launcher\Launcher.cs') | Out-Null
if (-not (Test-Path (Join-Path $payload 'AleAI.exe'))) { throw '启动器编译失败' }

if (-not $SkipRuntime) {
    Write-Host '== 5. 嵌入 Python + 依赖（wx / comtypes / uiautomation）'
    $runtime = Join-Path $payload 'runtime'
    New-Item -ItemType Directory $runtime -Force | Out-Null
    $pyzip = 'D:\Dev\Rust\ALE\offline-build\downloads\python-3.12.10-embed-amd64.zip'
    if (-not (Test-Path $pyzip)) { throw "缺少 Python 嵌入包：$pyzip" }
    Expand-Archive -Path $pyzip -DestinationPath $runtime -Force
    @('python312.zip', '.', 'applib', '..\app', '..\app\plugin') | Set-Content (Join-Path $runtime 'python312._pth') -Encoding ascii
    & (Join-Path $sa '.venv\Scripts\python.exe') -m pip install --disable-pip-version-check -q `
        --target (Join-Path $runtime 'applib') --only-binary=:all: wxPython comtypes uiautomation
    & (Join-Path $runtime 'python.exe') -c "import wx, comtypes, uiautomation; print('runtime ok', wx.version())"
}

Write-Host '== 6. 语音侧车（含模型，全部离线）'
$sttDst = Join-Path $payload 'stt'
New-Item -ItemType Directory $sttDst -Force | Out-Null
Copy-Item (Join-Path $root 'stt\*.py') $sttDst -Force
$source = 'D:\Dev\Rust\ALE\offline-build\stage-1.1.1\payload\stt'
if (-not (Test-Path (Join-Path $source 'vendor'))) {
    throw "缺少语音依赖目录：$source\vendor（先跑离线包准备脚本）"
}
robocopy (Join-Path $source 'vendor') (Join-Path $sttDst 'vendor') /E /NFL /NDL /NJH /NJS /NP | Out-Null
robocopy (Join-Path $source 'models') (Join-Path $sttDst 'models') /E /NFL /NDL /NJH /NJS /NP | Out-Null

Write-Host '== 7. 版本号'
$manifest = Join-Path $payload 'app\main.py'
(Get-Content $manifest -Encoding UTF8) -replace 'APP_VERSION = "[^"]+"', "APP_VERSION = `"$Version`"" |
    Set-Content $manifest -Encoding UTF8

$size = [math]::Round((Get-ChildItem $payload -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Host "   负载大小：$size MB"

if (-not $SkipInno) {
    Write-Host '== 8. 打包安装器'
    $iscc = 'C:\Program Files\Inno Setup 7\ISCC.exe'
    if (-not (Test-Path $iscc)) { $iscc = 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' }
    if (-not (Test-Path $iscc)) { throw '找不到 ISCC.exe（Inno Setup）' }
    & $iscc (Join-Path $sa 'installer\AleAI.iss') | Select-Object -Last 3
    $setup = Join-Path $sa 'installer\output\AleAI-Setup-1.2.3.exe'
    if (-not (Test-Path $setup)) { throw '安装器没有生成' }

    Write-Host '== 9. 打离线 zip（解压后运行 setup）'
    $zipRoot = Join-Path $sa 'build\dist'
    if (Test-Path $zipRoot) { Remove-Item $zipRoot -Recurse -Force }
    New-Item -ItemType Directory $zipRoot -Force | Out-Null
    Copy-Item $setup $zipRoot
    Copy-Item (Join-Path $sa 'installer\README-安装.txt') $zipRoot -ErrorAction SilentlyContinue
    $zip = Join-Path $sa "build\AleAI-Offline-$Version.zip"
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path (Join-Path $zipRoot '*') -DestinationPath $zip -Force
    Write-Host ("   安装器：{0}（{1:N1} MB）" -f $setup, ((Get-Item $setup).Length / 1MB))
    Write-Host ("   离线包：{0}（{1:N1} MB）" -f $zip, ((Get-Item $zip).Length / 1MB))
}
