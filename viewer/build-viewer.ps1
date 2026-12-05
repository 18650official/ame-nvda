# 编译 AleAI 文档窗口（viewer/dist/AleAIDoc.exe）。
#
# 只用 Windows 自带的 .NET Framework 编译器（csc），不引入任何 SDK 或 NuGet 工具链，
# 这样离线机器上也能重现同一份产物。

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $PSScriptRoot 'src'
$web = Join-Path $PSScriptRoot 'web'
$sdk = Join-Path $PSScriptRoot 'vendor\webview2'
$dist = Join-Path $PSScriptRoot 'dist'

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw "找不到 csc.exe：$csc" }

$references = @(
    'System.Windows.Forms.dll',
    'System.Drawing.dll',
    'System.Web.Extensions.dll',
    (Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll'),
    (Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll')
)
foreach ($item in $references) {
    if ($item -match '\\' -and -not (Test-Path $item)) { throw "缺少引用：$item" }
}

New-Item -ItemType Directory -Force $dist | Out-Null

$sources = Get-ChildItem $src -Filter '*.cs' | ForEach-Object { $_.FullName }
$manifest = Join-Path $src 'app.manifest'
$arguments = @(
    '/nologo', '/target:winexe', '/platform:x64', '/codepage:65001',
    '/optimize+', '/warn:2',
    "/out:$dist\AleAIDoc.exe"
)
if (Test-Path -LiteralPath $manifest) { $arguments += "/win32manifest:$manifest" }
foreach ($reference in $references) { $arguments += "/r:$reference" }
$icon = Join-Path $root 'installer\assets\aleai.ico'
if (Test-Path $icon) { $arguments += "/win32icon:$icon" }
$arguments += $sources

& $csc @arguments
if ($LASTEXITCODE -ne 0) { throw "csc 编译失败（退出码 $LASTEXITCODE）" }

Copy-Item (Join-Path $sdk '*.dll') $dist -Force
Copy-Item (Join-Path $sdk 'WebView2Loader.dll') $dist -Force

$webOut = Join-Path $dist 'web'
if (Test-Path $webOut) { Remove-Item $webOut -Recurse -Force }
Copy-Item $web $webOut -Recurse -Force

$files = Get-ChildItem $dist -Recurse -File
$size = ($files | Measure-Object Length -Sum).Sum
Write-Output ("built {0}  ({1} files, {2:N1} KB)" -f (Join-Path $dist 'AleAIDoc.exe'), $files.Count, ($size / 1KB))
