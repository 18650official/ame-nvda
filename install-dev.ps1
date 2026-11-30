param(
    [switch]$Restart
)

$ErrorActionPreference = 'Stop'
$addons = Join-Path $env:APPDATA 'nvda\addons'
if (-not (Test-Path $addons)) {
    throw "没有找到 NVDA 用户目录：$addons。请先启动一次 NVDA 2026.3。"
}
$target = Join-Path $addons 'aleAI'
if (Test-Path $target) {
    Remove-Item $target -Recurse -Force
}
New-Item -ItemType Directory -Path $target | Out-Null
Copy-Item (Join-Path $PSScriptRoot 'addon\*') $target -Recurse -Force
Write-Host "已安装到：$target"

if ($Restart) {
    $nvda = Join-Path $env:ProgramFiles 'NVDA\nvda.exe'
    if (-not (Test-Path $nvda)) { throw "没有找到 $nvda" }
    Write-Host "正在重启 NVDA…"
    & $nvda -r
}
