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

# 开发版也要把语音侧车的路径写进配置，否则插件会去猜路径，
# 换一台电脑（仓库目录名变了）就猜不到，按语音键只会报“语音服务没有启动”。
$repoStt = Join-Path $PSScriptRoot 'stt\server.py'
$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$usingVenv = Test-Path -LiteralPath $venvPython -PathType Leaf
if (-not $usingVenv) {
    # 没有 .venv 时退回系统 Python（需要自己先装好 stt 依赖）。
    $venvPython = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
}
if ((Test-Path -LiteralPath $repoStt -PathType Leaf) -and $venvPython) {
    $configDir = Join-Path $env:APPDATA 'nvda\ale-ai'
    if (-not (Test-Path -LiteralPath $configDir)) {
        New-Item -ItemType Directory -Path $configDir -Force | Out-Null
    }
    $configPath = Join-Path $configDir 'config.json'
    $config = @{}
    if (Test-Path -LiteralPath $configPath -PathType Leaf) {
        try {
            $raw = [System.IO.File]::ReadAllText($configPath, [System.Text.Encoding]::UTF8)
            $parsed = ConvertFrom-Json -InputObject $raw -ErrorAction Stop
            $config = @{}
            foreach ($property in $parsed.PSObject.Properties) {
                $config[$property.Name] = $property.Value
            }
        } catch {
            Write-Host ("现有 config.json 无法解析，将重建：" + $_.Exception.Message)
            $config = @{}
        }
    }
    if (-not ($config['voice'] -is [hashtable])) { $config['voice'] = @{} }
    $config['voice']['stt_provider'] = 'local'
    $config['voice']['local_server'] = $repoStt
    $config['voice']['local_python'] = $venvPython
    $json = ConvertTo-Json -InputObject $config -Depth 20
    [System.IO.File]::WriteAllText($configPath, $json + "`r`n", (New-Object System.Text.UTF8Encoding($false)))
    Write-Host ("语音侧车：{0}" -f $repoStt)
    Write-Host ("语音 Python：{0}" -f $venvPython)
    if (-not $usingVenv) {
        Write-Host "提示：没有找到 .venv，用的是系统 Python；先运行 tools\setup-dev.ps1 准备依赖。"
    }
} else {
    Write-Host "未找到 stt\server.py，跳过语音配置。"
}

if ($Restart) {
    $nvda = Join-Path $env:ProgramFiles 'NVDA\nvda.exe'
    if (-not (Test-Path $nvda)) { throw "没有找到 $nvda" }
    Write-Host "正在重启 NVDA…"
    & $nvda -r
}
