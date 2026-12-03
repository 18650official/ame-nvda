# 构建 .nvda-addon（zip）
param([string]$Out = "")

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$addon = Join-Path $root 'addon'
if (-not (Test-Path (Join-Path $addon 'manifest.ini'))) { throw "缺少 manifest.ini" }

if (-not $Out) {
    $Out = Join-Path $root ("aleAI-{0}.nvda-addon" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
}
if (Test-Path $Out) { Remove-Item $Out -Force }

$tmp = Join-Path $env:TEMP ("ale-addon-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    Copy-Item (Join-Path $addon '*') $tmp -Recurse -Force
    # 不把 __pycache__ 和 .pyc 打进去
    Get-ChildItem $tmp -Recurse -Directory -Filter '__pycache__' -Force | Remove-Item -Recurse -Force
    Get-ChildItem $tmp -Recurse -File | Where-Object { $_.Extension -in '.pyc', '.pyo' } | Remove-Item -Force
    $zip = [IO.Path]::ChangeExtension($Out, '.zip')
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path (Join-Path $tmp '*') -DestinationPath $zip -Force
    Move-Item $zip $Out -Force
    Write-Host "已生成：$Out"
}
finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
