#requires -Version 5.1
<#
.SYNOPSIS
    Ale AI 助手（NVDA 插件）安装程序。

.DESCRIPTION
    中文 WPF 安装向导。安装本地语音服务（Python 3.12 embeddable、sherpa-onnx、
    PyAudio、SenseVoice 模型）和 NVDA 插件，写入配置与同意记录。

    参数：
      -DryRun / -Check   只做预检：NVDA 检测、安装包校验、URL HEAD、路径与磁盘，
                         不下载、不写入 %APPDATA%。
      -Strict            预检出现警告时返回非零退出码。
      -AsLibrary         只加载函数，不启动界面（供后台 runspace 使用）。
      -PayloadDir        安装包所在目录（IExpress 解压目录；默认脚本所在目录）。
      -AddonPath         指定 .nvda-addon 路径（默认在安装包目录/仓库根目录查找）。
      -ServerPath        指定 server.py 路径（默认安装包目录/仓库 stt 目录）。
      -PythonVersion     嵌入版 Python 版本，默认 3.12.10。
      -LogPath           预检日志输出路径（可选）。

    退出码（DryRun）：0 可以安装（允许网络警告）；1 存在阻塞问题；-Strict 时警告也返回 1。
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Check,
    [switch]$Strict,
    [switch]$AsLibrary,
    [string]$PayloadDir = '',
    [string]$AddonPath = '',
    [string]$ServerPath = '',
    [string]$PythonVersion = '3.12.10',
    [string]$LogPath = '',
    [string]$OfflineDir = ''
)

$ErrorActionPreference = 'Stop'

$script:ScriptPath = $PSCommandPath
if (-not $script:ScriptPath) { $script:ScriptPath = $MyInvocation.MyCommand.Path }

$script:AppName = 'Ale AI 助手'
$script:AppTitle = 'Ale AI 助手安装程序'
$script:DefaultPythonVersion = '3.12.10'
$script:ModelFolderName = 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17'
$script:MinModelBytes = 200MB
$script:MinTokensBytes = 100KB
$script:AleLogFile = ''

# 共享文件夹（比如 Mac 虚拟机映射出来的 \\Mac\Home\...）经过 Resolve-Path 之后，
# 拿到的字符串可能带 provider 前缀：Microsoft.PowerShell.Core\FileSystem::\\Mac\...
# PowerShell 自己认得，.NET 的 ZipFile 不认，会报“不支持给定路径的格式”。
# 所有要交给 .NET 的路径都先过一遍这里。
function ConvertTo-AlePath {
    param([string]$Path)
    if (-not $Path) { return $Path }
    $value = [string]$Path
    $value = $value -replace '^Microsoft\.PowerShell\.Core\\FileSystem::', ''
    $value = $value -replace '^Microsoft\.PowerShell\.Core\\FileSystem\\', ''
    $value = $value -replace '^FileSystem::', ''
    return $value
}

# 离线安装：负载目录里已经有 python、vendor、models 和插件包，整个安装过程不联网。
if ($OfflineDir) {
    if (-not (Test-Path -LiteralPath $OfflineDir)) {
        throw ('找不到离线负载目录：' + $OfflineDir)
    }
    $script:OfflineDir = ConvertTo-AlePath (Resolve-Path -LiteralPath $OfflineDir).Path
    if (-not (Test-Path -LiteralPath (Join-Path $script:OfflineDir 'stt'))) {
        throw ('离线负载不完整，缺少 stt 目录：' + $script:OfflineDir)
    }
} else {
    $script:OfflineDir = ''
}

foreach ($assembly in @('System.IO.Compression', 'System.IO.Compression.FileSystem')) {
    try { Add-Type -AssemblyName $assembly -ErrorAction Stop } catch { }
}

# ---------------------------------------------------------------------------
# 通用帮助函数
# ---------------------------------------------------------------------------

function Format-AleSize {
    param([long]$Bytes)
    if ($Bytes -ge 1GB) { return ('{0:N2} GB' -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ('{0:N1} MB' -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ('{0:N0} KB' -f ($Bytes / 1KB)) }
    return ('{0} 字节' -f $Bytes)
}

function Get-AleScriptRoot {
    if ($script:ScriptPath) { return (Split-Path -Parent $script:ScriptPath) }
    return (Get-Location).Path
}

function Get-AleUserProfile {
    if ($env:USERPROFILE) { return $env:USERPROFILE }
    return [Environment]::GetFolderPath([Environment+SpecialFolder]::UserProfile)
}

function Get-AleAppData {
    if ($env:APPDATA) { return $env:APPDATA }
    return [Environment]::GetFolderPath([Environment+SpecialFolder]::ApplicationData)
}

function Write-AleTextFile {
    param([string]$Path, [string]$Text)
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Text, $encoding)
}

function Write-AleJsonFile {
    param([string]$Path, $Object)
    $json = ConvertTo-Json -InputObject $Object -Depth 20
    if (-not $json) { throw "无法生成 JSON：$Path" }
    Write-AleTextFile -Path $Path -Text ($json + "`r`n")
}

function ConvertTo-AleHashtable {
    param($InputObject)
    if ($null -eq $InputObject) { return $null }
    if ($InputObject -is [System.Collections.IDictionary]) {
        $table = @{}
        foreach ($key in @($InputObject.Keys)) {
            $table[[string]$key] = ConvertTo-AleHashtable $InputObject[$key]
        }
        return $table
    }
    if ($InputObject -is [pscustomobject]) {
        $table = @{}
        foreach ($property in $InputObject.PSObject.Properties) {
            $table[$property.Name] = ConvertTo-AleHashtable $property.Value
        }
        return $table
    }
    if (($InputObject -is [System.Collections.IEnumerable]) -and -not ($InputObject -is [string])) {
        $list = New-Object System.Collections.ArrayList
        foreach ($item in $InputObject) { [void]$list.Add((ConvertTo-AleHashtable $item)) }
        return ,$list.ToArray()
    }
    return $InputObject
}

function Find-AleNvda {
    if ($env:ProgramFiles) {
        $candidate = Join-Path $env:ProgramFiles 'NVDA\nvda.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return [pscustomobject]@{
                Path = (ConvertTo-AlePath (Resolve-Path -LiteralPath $candidate).Path)
                Source = '%ProgramFiles%\NVDA'
            }
        }
    }
    $keys = @(
        @{ Path = 'HKLM:\SOFTWARE\WOW6432Node\NVDA'; Label = '注册表 HKLM\SOFTWARE\WOW6432Node\NVDA' },
        @{ Path = 'HKLM:\SOFTWARE\NVDA'; Label = '注册表 HKLM\SOFTWARE\NVDA' }
    )
    foreach ($key in $keys) {
        try {
            $installDir = (Get-ItemProperty -Path $key.Path -Name 'InstallDir' -ErrorAction Stop).InstallDir
            if ($installDir) {
                $candidate = Join-Path ([string]$installDir) 'nvda.exe'
                if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                    return [pscustomobject]@{
                        Path = (ConvertTo-AlePath (Resolve-Path -LiteralPath $candidate).Path)
                        Source = $key.Label
                    }
                }
            }
        } catch { }
    }
    return $null
}

function Get-AleSavedKey {
    $userHome = Get-AleUserProfile
    if (-not $userHome) { return '' }
    $path = Join-Path $userHome '.ale-ai\key.txt'
    try {
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            return ([System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)).Trim()
        }
    } catch { }
    return ''
}

function Get-AleLicenseText {
    param([string]$PayloadRoot)
    if (-not $PayloadRoot) { $PayloadRoot = Get-AleScriptRoot }
    $path = Join-Path $PayloadRoot 'LICENSE.txt'
    try {
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $text = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
            if ($text.Trim()) { return $text.Trim() }
        }
    } catch { }
    return $script:LicenseFallbackText.Trim()
}

function Find-AleAddonPackage {
    param([string]$PayloadRoot)
    if (-not $PayloadRoot) { $PayloadRoot = Get-AleScriptRoot }
    $primary = Join-Path $PayloadRoot 'aleAI.nvda-addon'
    if (Test-Path -LiteralPath $primary -PathType Leaf) {
        return (ConvertTo-AlePath (Resolve-Path -LiteralPath $primary).Path)
    }
    $candidates = New-Object System.Collections.ArrayList
    foreach ($dir in @($PayloadRoot, (Split-Path -Parent $PayloadRoot))) {
        if (-not $dir -or -not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
        foreach ($file in @(Get-ChildItem -LiteralPath $dir -Filter '*.nvda-addon' -File -ErrorAction SilentlyContinue)) {
            [void]$candidates.Add($file)
        }
    }
    $best = $candidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($best) { return $best.FullName }
    return ''
}

function Find-AleServerScript {
    param([string]$PayloadRoot)
    if (-not $PayloadRoot) { $PayloadRoot = Get-AleScriptRoot }
    foreach ($candidate in @(
            (Join-Path $PayloadRoot 'server.py'),
            (Join-Path $PayloadRoot '..\stt\server.py'))) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return (ConvertTo-AlePath (Resolve-Path -LiteralPath $candidate).Path)
        }
    }
    return ''
}

function Test-AleAddonPackage {
    param([string]$Path)
    $Path = ConvertTo-AlePath $Path
    $result = [pscustomobject]@{
        Ok = $false
        Manifest = $false
        Plugin = $false
        Entries = 0
        Error = ''
    }
    if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        $result.Error = "安装包不存在：$Path"
        return $result
    }
    try {
        $zip = [System.IO.Compression.ZipFile]::OpenRead($Path)
        try {
            $names = @($zip.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
            $result.Entries = $names.Count
            $result.Manifest = $names -contains 'manifest.ini'
            $result.Plugin = @($names | Where-Object { $_ -match '^globalPlugins/aleAI/__init__\.py$' }).Count -gt 0
            $result.Ok = ($result.Manifest -and $result.Plugin)
            if (-not $result.Ok) {
                $result.Error = '压缩包根目录缺少 manifest.ini 或 globalPlugins/aleAI/__init__.py'
            }
        } finally {
            $zip.Dispose()
        }
    } catch {
        $result.Error = $_.Exception.Message
    }
    return $result
}

function Get-AleAddonVersion {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Container)) { return '' }
    $manifest = Join-Path $Path 'manifest.ini'
    if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { return '' }
    try {
        $text = [System.IO.File]::ReadAllText($manifest, [System.Text.Encoding]::UTF8)
        if ($text -match '(?im)^\s*version\s*=\s*([^\r\n]+)') { return $Matches[1].Trim() }
    } catch { }
    return ''
}

function Get-AleAddonPackageVersion {
    param([string]$Path)
    $Path = ConvertTo-AlePath $Path
    if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) { return '' }
    try {
        Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
        $zip = [System.IO.Compression.ZipFile]::OpenRead($Path)
        try {
            $entry = $zip.GetEntry('manifest.ini')
            if (-not $entry) { return '' }
            $reader = New-Object System.IO.StreamReader($entry.Open(), [System.Text.Encoding]::UTF8)
            try { $text = $reader.ReadToEnd() } finally { $reader.Dispose() }
            if ($text -match '(?im)^\s*version\s*=\s*([^\r\n]+)') { return $Matches[1].Trim() }
        } finally {
            $zip.Dispose()
        }
    } catch { }
    return ''
}

function Get-AleStoredConfigKey {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) { return '' }
    try {
        $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
        $data = ConvertFrom-Json -InputObject $raw -ErrorAction Stop
        if ($data.api -and $data.api.api_key) { return [string]$data.api.api_key }
    } catch { }
    return ''
}

function Enable-AleTls {
    $protocols = [System.Net.SecurityProtocolType]::Tls12
    try { $protocols = $protocols -bor [System.Net.SecurityProtocolType]::Tls13 } catch { }
    [System.Net.ServicePointManager]::SecurityProtocol = $protocols
}

function Get-AleProxyRaw {
    param([string]$Url = 'https://example.com')
    if ($Url -match '^https') {
        if ($env:HTTPS_PROXY) { return $env:HTTPS_PROXY }
        if ($env:https_proxy) { return $env:https_proxy }
    } else {
        if ($env:HTTP_PROXY) { return $env:HTTP_PROXY }
        if ($env:http_proxy) { return $env:http_proxy }
    }
    return ''
}

function Get-AleProxy {
    param([string]$Url)
    $raw = Get-AleProxyRaw -Url $Url
    if (-not $raw) { return $null }
    $normalized = $raw.Trim()
    if ($normalized -notmatch '^[A-Za-z][A-Za-z0-9+.-]*://') { $normalized = 'http://' + $normalized }
    try {
        $proxy = New-Object System.Net.WebProxy($normalized)
        $proxy.BypassProxyOnLocal = $true
        $uri = New-Object System.Uri($normalized)
        if ($uri.UserInfo) {
            $parts = $uri.UserInfo.Split(':', 2)
            $user = [Uri]::UnescapeDataString($parts[0])
            $pass = ''
            if ($parts.Count -gt 1) { $pass = [Uri]::UnescapeDataString($parts[1]) }
            $proxy.Credentials = New-Object System.Net.NetworkCredential($user, $pass)
        }
        return $proxy
    } catch {
        return $null
    }
}

function Get-AleProxyDisplay {
    $raw = Get-AleProxyRaw -Url 'https://example.com'
    if (-not $raw) { return '未设置（使用系统默认网络设置）' }
    return ($raw -replace '//[^@/]+@', '//***@')
}

function New-AleWebRequest {
    param([string]$Url, [string]$Method = 'GET', [switch]$Direct)
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.Method = $Method
    $request.UserAgent = 'AleAI-Installer/1.0'
    $request.Timeout = 45000
    $request.ReadWriteTimeout = 600000
    $request.AllowAutoRedirect = $true
    $request.MaximumAutomaticRedirections = 10
    if ($Direct) {
        $request.Proxy = $null
        return $request
    }
    $proxy = Get-AleProxy -Url $Url
    if ($proxy) {
        $request.Proxy = $proxy
    } else {
        # 不跟随系统 WinINET 代理。很多机器上系统代理指向已关闭的本地端口，
        # 会让所有 HTTPS 下载都失败；只有显式设置 HTTPS_PROXY 时才使用代理。
        $request.Proxy = $null
    }
    return $request
}

function Get-AleJson {
    param([string]$Url, [int]$Attempts = 3, [int]$TimeoutSec = 40, [switch]$Direct)
    $lastError = $null
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        $response = $null
        try {
            $request = New-AleWebRequest -Url $Url -Method 'GET' -Direct:$Direct
            $request.Timeout = $TimeoutSec * 1000
            $response = $request.GetResponse()
            $stream = $response.GetResponseStream()
            $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
            try {
                $text = $reader.ReadToEnd()
            } finally {
                $reader.Dispose()
                $stream.Dispose()
            }
            return (ConvertFrom-Json -InputObject $text)
        } catch {
            $lastError = $_
            if ($attempt -lt $Attempts) { Start-Sleep -Seconds (2 * $attempt) }
        } finally {
            if ($response) { $response.Close() }
        }
    }
    if (-not $Direct -and (Get-AleProxyRaw -Url $Url)) {
        return Get-AleJson -Url $Url -Attempts 1 -TimeoutSec $TimeoutSec -Direct
    }
    throw $lastError
}

$script:SimpleIndexCache = @{}

function Get-AleText {
    param([string]$Url, [int]$Attempts = 2, [int]$TimeoutSec = 30, [switch]$Direct)
    $lastError = $null
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        $response = $null
        try {
            $request = New-AleWebRequest -Url $Url -Method 'GET' -Direct:$Direct
            $request.Timeout = $TimeoutSec * 1000
            $response = $request.GetResponse()
            $stream = $response.GetResponseStream()
            $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
            try {
                return $reader.ReadToEnd()
            } finally {
                $reader.Dispose()
                $stream.Dispose()
            }
        } catch {
            $lastError = $_
            if ($attempt -lt $Attempts) { Start-Sleep -Seconds $attempt }
        } finally {
            if ($response) { $response.Close() }
        }
    }
    if (-not $Direct -and (Get-AleProxyRaw -Url $Url)) {
        return Get-AleText -Url $Url -Attempts 1 -TimeoutSec $TimeoutSec -Direct
    }
    return ''
}

# 直接改 files.pythonhosted.org 的域名拼镜像地址是错的：清华的 /packages 路径
# 与 PyPI 不一致，中科大直接 403。正确做法是从镜像的 simple 索引里找同名文件。
function Find-AleWheelInMirror {
    param([string]$MirrorBase, [string]$Name, [string]$File)
    $indexUrl = '{0}/simple/{1}/' -f $MirrorBase.TrimEnd('/'), $Name.ToLowerInvariant()
    if (-not $script:SimpleIndexCache.ContainsKey($indexUrl)) {
        $script:SimpleIndexCache[$indexUrl] = Get-AleText -Url $indexUrl -Attempts 1 -TimeoutSec 25
    }
    $text = $script:SimpleIndexCache[$indexUrl]
    if (-not $text) { return '' }
    foreach ($match in [regex]::Matches($text, 'href="([^"]+\.whl[^"]*)"')) {
        $href = ($match.Groups[1].Value -split '#')[0]
        if (-not $href) { continue }
        if (($href -split '/')[-1] -ne $File) { continue }
        if ($href -match '^https?://') { return $href }
        try {
            $base = New-Object System.Uri($indexUrl)
            return (New-Object System.Uri($base, $href)).AbsoluteUri
        } catch {
            return ''
        }
    }
    return ''
}

function Get-AleWheelUrls {
    param([string]$Name, [string]$File, [string]$OfficialUrl)
    $urls = New-Object System.Collections.ArrayList
    foreach ($mirror in @('https://pypi.tuna.tsinghua.edu.cn', 'https://mirrors.ustc.edu.cn/pypi', 'https://mirrors.aliyun.com/pypi')) {
        try {
            $found = Find-AleWheelInMirror -MirrorBase $mirror -Name $Name -File $File
        } catch {
            $found = ''
        }
        if ($found -and -not $urls.Contains($found)) { [void]$urls.Add($found) }
    }
    if ($OfficialUrl -and -not $urls.Contains($OfficialUrl)) { [void]$urls.Add($OfficialUrl) }
    return $urls.ToArray()
}

function Test-AleUrl {
    param([string]$Url, [int]$TimeoutSec = 25, [switch]$Direct)
    $methods = New-Object System.Collections.ArrayList
    [void]$methods.Add('HEAD')
    $lastError = ''
    $index = 0
    while ($index -lt $methods.Count) {
        $method = [string]$methods[$index]
        $index++
        $response = $null
        try {
            $request = New-AleWebRequest -Url $Url -Method $method -Direct:$Direct
            $request.Timeout = $TimeoutSec * 1000
            if ($method -eq 'GET') { $request.AddRange(0, 0) }
            $response = $request.GetResponse()
            try {
                $code = [int]$response.StatusCode
                $length = [long]$response.ContentLength
                if ($method -eq 'GET') {
                    $range = [string]$response.Headers['Content-Range']
                    if ($range -match '/([0-9]+)\s*$') { $length = [long]$Matches[1] }
                }
            } finally {
                $response.Close()
            }
            return [pscustomobject]@{
                Ok = $true
                StatusCode = $code
                Length = $length
                Method = $method
                Error = ''
            }
        } catch {
            $exception = $_.Exception
            $lastError = $exception.Message
            $status = 0
            if ($exception -is [System.Net.WebException]) {
                if ($exception.Response) {
                    try { $status = [int]$exception.Response.StatusCode } catch { }
                    try { $exception.Response.Close() } catch { }
                }
            }
            # 少数服务器拒绝 HEAD（405/403），此时才用 Range GET 兜底；
            # 连接超时等错误直接返回，避免把等待时间翻倍。
            if ($method -eq 'HEAD' -and ($status -eq 405 -or $status -eq 403)) {
                [void]$methods.Add('GET')
                continue
            }
            break
        } finally {
            if ($response) { $response.Close() }
        }
    }
    if (-not $Direct -and (Get-AleProxyRaw -Url $Url)) {
        return Test-AleUrl -Url $Url -TimeoutSec $TimeoutSec -Direct
    }
    return [pscustomobject]@{
        Ok = $false
        StatusCode = 0
        Length = -1
        Method = 'HEAD/GET'
        Error = $lastError
    }
}

function Test-AleCancelled {
    param($Sync)
    if ($Sync -and $Sync.Cancel) {
        throw (New-Object System.OperationCanceledException('已取消安装。'))
    }
}

function Add-AleLog {
    param($Sync, [string]$Message)
    $line = '[{0}] {1}' -f (Get-Date -Format 'HH:mm:ss'), $Message
    if ($Sync) {
        $Sync.Queue.Enqueue(@{ Kind = 'log'; Text = $line })
    }
    if ($script:AleLogFile) {
        try {
            [System.IO.File]::AppendAllText($script:AleLogFile, $line + "`r`n", (New-Object System.Text.UTF8Encoding($false)))
        } catch { }
    }
}

function Add-AleStatus {
    param($Sync, [string]$Text)
    if ($Sync) { $Sync.Queue.Enqueue(@{ Kind = 'status'; Text = $Text }) }
}

function Add-AleProgress {
    param($Sync, [double]$Percent, [string]$Text)
    if ($Percent -lt 0) { $Percent = 0 }
    if ($Percent -gt 100) { $Percent = 100 }
    if ($Sync) { $Sync.Queue.Enqueue(@{ Kind = 'progress'; Value = $Percent; Text = $Text }) }
}

function Invoke-AleDownload {
    param(
        [string]$Url,
        [string]$Destination,
        [string]$Label,
        $Sync,
        [double]$BasePercent = 0,
        [double]$Weight = 1,
        [int]$Attempts = 3,
        [int]$ConnectTimeoutSec = 60,
        [long]$MinBytes = 0,
        [switch]$Direct
    )
    $parent = Split-Path -Parent $Destination
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $part = $Destination + '.part'
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        $response = $null
        $stream = $null
        $file = $null
        $have = [long]0
        try {
            Test-AleCancelled $Sync
            # 断点续传：.part 已经有内容就用 Range 接着下。镜像经常在中途把连接掐掉，
            # 每次从头下 229 MB 的模型几乎不可能完成。
            if (Test-Path -LiteralPath $part) {
                $have = [long](Get-Item -LiteralPath $part).Length
            }
            $request = New-AleWebRequest -Url $Url -Method 'GET' -Direct:$Direct
            $request.Timeout = $ConnectTimeoutSec * 1000
            if ($have -gt 0) {
                $request.AddRange($have)
            }
            $response = $request.GetResponse()
            $partial = ([int]$response.StatusCode -eq 206)
            if ($have -gt 0 -and -not $partial) {
                # 服务器不认 Range：只能把旧文件丢掉重来
                $have = [long]0
            }
            $total = [long]$response.ContentLength
            if ($total -gt 0) { $total += $have }
            $stream = $response.GetResponseStream()
            $mode = [System.IO.FileMode]::Create
            if ($have -gt 0) { $mode = [System.IO.FileMode]::Append }
            $file = [System.IO.File]::Open($part, $mode, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
            try {
                $buffer = New-Object byte[] (1048576)
                $got = $have
                $startGot = $have
                $started = [DateTime]::UtcNow
                $lastReport = [DateTime]::MinValue
                while ($true) {
                    $read = $stream.Read($buffer, 0, $buffer.Length)
                    if ($read -le 0) { break }
                    Test-AleCancelled $Sync
                    $file.Write($buffer, 0, $read)
                    $got += $read
                    $now = [DateTime]::UtcNow
                    if (($now - $lastReport).TotalMilliseconds -ge 250) {
                        $fraction = 0.0
                        if ($total -gt 0) { $fraction = [Math]::Min(1.0, $got / [double]$total) }
                        $seconds = [Math]::Max(0.1, ($now - $started).TotalSeconds)
                        $speed = (($got - $startGot) / 1MB) / $seconds
                        if ($total -gt 0) {
                            $text = '{0}：{1:N1} / {2:N1} MB（{3:N0}%，{4:N1} MB/s）' -f $Label, ($got / 1MB), ($total / 1MB), ($fraction * 100), $speed
                        } else {
                            $text = '{0}：{1:N1} MB（{2:N1} MB/s）' -f $Label, ($got / 1MB), $speed
                        }
                        Add-AleProgress $Sync ($BasePercent + $Weight * $fraction) $text
                        $lastReport = $now
                    }
                }
            } finally {
                if ($file) { $file.Dispose(); $file = $null }
                if ($stream) { $stream.Dispose(); $stream = $null }
            }
            if ($total -gt 0 -and $got -ne $total) {
                throw ('下载不完整：{0} / {1} 字节' -f $got, $total)
            }
            if ($MinBytes -gt 0 -and $got -lt $MinBytes) {
                throw ('下载文件过小：{0} 字节，至少需要 {1} 字节' -f $got, $MinBytes)
            }
            [System.IO.File]::Copy($part, $Destination, $true)
            Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
            Add-AleProgress $Sync ($BasePercent + $Weight) ($Label + '：完成')
            return
        } catch [System.OperationCanceledException] {
            if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue }
            throw
        } catch {
            Test-AleCancelled $Sync
            # 保留 .part：下一次从断点接着下，别让 229 MB 从头再来。
            $kept = 0
            if (Test-Path -LiteralPath $part) {
                $kept = [math]::Round((Get-Item -LiteralPath $part).Length / 1MB, 1)
            }
            if ($attempt -lt $Attempts) {
                Add-AleLog $Sync ('下载失败（第 {0}/{1} 次）：{2}。已保留 {3} MB，{4} 秒后从断点续传。' -f $attempt, $Attempts, $_.Exception.Message, $kept, (2 * $attempt))
                Start-Sleep -Seconds (2 * $attempt)
            } else {
                throw
            }
        } finally {
            if ($file) { try { $file.Dispose() } catch { } }
            if ($stream) { try { $stream.Dispose() } catch { } }
            if ($response) { $response.Close() }
        }
    }
}

function Sort-AleUrlsBySpeed {
    # 每个地址先拉 1 MB 测速，按实测速度从快到慢排；一个都连不上就保持原顺序。
    param([string[]]$Urls, $Sync)
    $measured = @()
    foreach ($url in $Urls) {
        $kbps = 0
        try {
            $request = New-AleWebRequest -Url $url -Method 'GET'
            $request.Timeout = 20000
            $request.ReadWriteTimeout = 20000
            $request.AddRange(0, 1048575)
            $watch = [System.Diagnostics.Stopwatch]::StartNew()
            $response = $request.GetResponse()
            try {
                $stream = $response.GetResponseStream()
                $buffer = New-Object byte[] 65536
                $got = 0
                while ($got -lt 1048576) {
                    $read = $stream.Read($buffer, 0, $buffer.Length)
                    if ($read -le 0) { break }
                    $got += $read
                }
            } finally {
                $response.Close()
            }
            $watch.Stop()
            if ($watch.Elapsed.TotalSeconds -gt 0.05 -and $got -gt 65536) {
                $kbps = [int]($got / 1024 / $watch.Elapsed.TotalSeconds)
            }
        } catch {
            $kbps = 0
        }
        $measured += [pscustomobject]@{ Url = $url; Kbps = $kbps }
        Add-AleLog $Sync ('  测速 {0,6} KB/s  {1}' -f $kbps, $url)
    }
    $ok = @($measured | Where-Object { $_.Kbps -gt 0 } | Sort-Object Kbps -Descending)
    if ($ok.Count -eq 0) { return $Urls }
    $rest = @($measured | Where-Object { $_.Kbps -le 0 } | ForEach-Object { $_.Url })
    return @($ok | ForEach-Object { $_.Url }) + $rest
}

function Invoke-AleDownloadFromUrls {
    param(
        [string[]]$Urls,
        [string]$Destination,
        [string]$Label,
        $Sync,
        [double]$BasePercent = 0,
        [double]$Weight = 1,
        [long]$MinBytes = 0
    )
    $lastError = $null
    # 先量一下每个候选地址的实际速度，把最快的排到前面。
    # 目的：在纯国内家用网、无代理的环境里，不要因为“先试了慢的那个”卡在 100 KB/s。
    if ($Urls.Count -gt 1) {
        try {
            $Urls = @(Sort-AleUrlsBySpeed -Urls $Urls -Sync $Sync)
        } catch { }
    }
    for ($index = 0; $index -lt $Urls.Count; $index++) {
        $url = $Urls[$index]
        $isLast = ($index -eq ($Urls.Count - 1))
        $attempts = 3
        $connectTimeout = 60
        if (-not $isLast) {
            # 主地址（例如 Hugging Face）在部分网络下会连接超时。先快速试一次，
            # 把 3 次重试留给镜像，避免连续等待 3 分钟。
            $attempts = 1
            $connectTimeout = 30
        }
        if ($index -gt 0) {
            Add-AleLog $Sync ('上一个地址不可用，改用：{0}' -f $url)
        }
        try {
            Invoke-AleDownload -Url $url -Destination $Destination -Label $Label -Sync $Sync `
                -BasePercent $BasePercent -Weight $Weight -Attempts $attempts `
                -ConnectTimeoutSec $connectTimeout -MinBytes $MinBytes
            return $url
        } catch [System.OperationCanceledException] {
            throw
        } catch {
            Test-AleCancelled $Sync
            $lastError = $_
            Add-AleLog $Sync ('下载地址失败：{0}。原因：{1}' -f $url, $_.Exception.Message)
            if (Get-AleProxyRaw -Url $url) {
                try {
                    Add-AleLog $Sync '代理下载失败，改用直连重试一次。'
                    Invoke-AleDownload -Url $url -Destination $Destination -Label $Label -Sync $Sync `
                        -BasePercent $BasePercent -Weight $Weight -Attempts 1 `
                        -ConnectTimeoutSec $connectTimeout -MinBytes $MinBytes -Direct
                    return $url
                } catch [System.OperationCanceledException] {
                    throw
                } catch {
                    $lastError = $_
                    Add-AleLog $Sync ('直连也失败：{0}' -f $_.Exception.Message)
                }
            }
        }
    }
    throw ('无法下载 {0}：{1}' -f $Label, $lastError.Exception.Message)
}

function Expand-AleZip {
    param([string]$Path, [string]$Destination, $Sync)
    $Path = ConvertTo-AlePath $Path
    $Destination = ConvertTo-AlePath $Destination
    $destFull = [System.IO.Path]::GetFullPath($Destination)
    if (-not [System.IO.Directory]::Exists($destFull)) {
        [System.IO.Directory]::CreateDirectory($destFull) | Out-Null
    }
    $prefix = $destFull.TrimEnd('\') + '\'
    $zip = [System.IO.Compression.ZipFile]::OpenRead($Path)
    try {
        foreach ($entry in $zip.Entries) {
            Test-AleCancelled $Sync
            $name = $entry.FullName.Replace('/', '\')
            if ([string]::IsNullOrWhiteSpace($name)) { continue }
            if ($name.EndsWith('\')) {
                $dir = Join-Path $destFull $name.TrimEnd('\')
                if (-not [System.IO.Directory]::Exists($dir)) { [System.IO.Directory]::CreateDirectory($dir) | Out-Null }
                continue
            }
            $target = [System.IO.Path]::GetFullPath((Join-Path $destFull $name))
            if (-not $target.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw ('压缩包包含不安全路径：{0}' -f $entry.FullName)
            }
            $parent = [System.IO.Path]::GetDirectoryName($target)
            if ($parent -and -not [System.IO.Directory]::Exists($parent)) {
                [System.IO.Directory]::CreateDirectory($parent) | Out-Null
            }
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
        }
    } finally {
        $zip.Dispose()
    }
}

function Select-AleWheel {
    param($Json, [string]$Version)
    $releaseProperty = $null
    foreach ($property in $Json.releases.PSObject.Properties) {
        if ($property.Name -eq $Version) { $releaseProperty = $property; break }
    }
    if (-not $releaseProperty) { return $null }
    $files = @($releaseProperty.Value | Where-Object { $_.filename -like '*.whl' })
    foreach ($pattern in @(
            '(?i)cp312.*win_amd64',
            '(?i)cp3\d+-abi3.*win_amd64',
            '(?i)py3-none-any',
            '(?i)py3-none-win_amd64',
            '(?i)cp3\d+-abi3.*any')) {
        $match = $files | Where-Object { $_.filename -match $pattern } | Select-Object -First 1
        if ($match) { return $match }
    }
    return $null
}

$script:AleServerModules = @(
    'image_ops.py',
    'ocr.py',
    'docmd.py',
    'pdfdoc.py',
    'pdfvision.py',
    'pdfworker.py'
)
$script:AleWheelSpecs = @(
    'sherpa-onnx',
    'sherpa-onnx-core',
    'numpy',
    'PyAudio',
    'opencv-python',
    'rapidocr-onnxruntime',
    'onnxruntime',
    'pyclipper',
    'shapely',
    'six',
    @{ Name = 'pypdfium2'; Version = '4.30.0' },
    'firecrawl-anydoc'
)

function Resolve-AleWheelPlan {
    param($Names, [string]$PythonTag = 'cp312', [string]$Platform = 'win_amd64')
    $queue = New-Object System.Collections.Queue
    foreach ($name in $Names) {
        # 字符串 = 取最新；对象 {Name; Version} = 钉死版本（pypdfium2 的接口在 4.x/5.x
        # 之间改过，必须钉在我们测过的那一版）。
        if ($name -is [string]) {
            $queue.Enqueue([pscustomobject]@{ Name = $name; Version = '' })
        } else {
            $queue.Enqueue([pscustomobject]@{ Name = [string]$name.Name; Version = [string]$name.Version })
        }
    }
    $seen = @{}
    $result = New-Object System.Collections.ArrayList
    while ($queue.Count -gt 0) {
        $item = $queue.Dequeue()
        $key = ([string]$item.Name).ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        # pyreadline 只支持 Python 2，Python 3.12 用 pyreadline3，别再当缺失依赖。
        if ($key -eq 'pyreadline') { continue }
        try {
            $json = $null
            foreach ($pypiBase in @('https://pypi.tuna.tsinghua.edu.cn/pypi', 'https://mirrors.ustc.edu.cn/pypi', 'https://pypi.org/pypi')) {
                try {
                    $json = Get-AleJson -Url ('{0}/{1}/json' -f $pypiBase, [Uri]::EscapeDataString($item.Name))
                    break
                } catch { }
            }
            if (-not $json) { throw 'PyPI 元数据不可用' }
        } catch {
            [void]$result.Add([pscustomobject]@{
                Name = $item.Name
                Version = ''
                File = ''
                Url = ''
                Size = 0
                Ok = $false
                Error = $_.Exception.Message
            })
            continue
        }
        $version = [string]$json.info.version
        if ($item.Version) {
            foreach ($property in $json.releases.PSObject.Properties) {
                if ($property.Name -eq $item.Version) { $version = $item.Version; break }
            }
        }
        $wheel = Select-AleWheel -Json $json -Version $version
        if (-not $wheel) {
            [void]$result.Add([pscustomobject]@{
                Name = $item.Name
                Version = $version
                File = ''
                Url = ''
                Size = 0
                Ok = $false
                Error = '没有适用于 Python 3.12 / Windows x64 的 wheel'
            })
        } else {
            $officialUrl = [string]$wheel.url
            $urls = @(Get-AleWheelUrls -Name $item.Name -File ([string]$wheel.filename) -OfficialUrl $officialUrl)
            if ($urls.Count -eq 0) {
                [void]$result.Add([pscustomobject]@{
                    Name = $item.Name
                    Version = $version
                    File = [string]$wheel.filename
                    Url = ''
                    Urls = @()
                    Size = 0
                    Ok = $false
                    Error = '找不到可下载的 wheel 地址'
                })
                continue
            }
            [void]$result.Add([pscustomobject]@{
                Name = $item.Name
                Version = $version
                File = [string]$wheel.filename
                # 第一个地址优先走国内镜像，失败再依次回退。
                Url = [string]$urls[0]
                Urls = $urls
                Size = [long]$wheel.size
                Ok = $true
                Error = ''
            })
        }
        foreach ($spec in @($json.info.requires_dist)) {
            if (-not $spec) { continue }
            if ($spec -match '(?i)extra\s*==') { continue }
            $base = (($spec -split ';')[0]).Trim()
            if (-not $base) { continue }
            if ($base -match '^([A-Za-z0-9][A-Za-z0-9_.\-]*)\s*(\[[^\]]+\])?\s*(==\s*([^\s,]+))?') {
                $dependency = [pscustomobject]@{ Name = $Matches[1]; Version = '' }
                if ($Matches[4]) { $dependency.Version = $Matches[4] }
                $queue.Enqueue($dependency)
            }
        }
    }
    return $result
}

function New-AleInstallPlan {
    param(
        [string]$PayloadRoot,
        [string]$Addon,
        [string]$Server,
        [string]$Python = '3.12.10',
        [string]$ApiKey = '',
        [hashtable]$Telemetry = @{},
        [string]$LicenseFile = ''
    )
    if (-not $PayloadRoot) { $PayloadRoot = Get-AleScriptRoot }
    if (-not $Python) { $Python = $script:DefaultPythonVersion }
    $appData = Get-AleAppData
    $userHome = Get-AleUserProfile
    if (-not $appData) { throw '无法确定 %APPDATA% 目录。' }
    if (-not $userHome) { throw '无法确定当前用户目录。' }
    if ($script:OfflineDir) {
        if (-not $Addon) { $Addon = Join-Path $script:OfflineDir 'aleAI.nvda-addon' }
        if (-not $Server) { $Server = Join-Path $script:OfflineDir 'stt\server.py' }
        if (-not $LicenseFile) { $LicenseFile = Join-Path $script:OfflineDir 'LICENSE.txt' }
    }
    if (-not $Addon) { $Addon = Find-AleAddonPackage -PayloadRoot $PayloadRoot }
    if (-not $Server) { $Server = Find-AleServerScript -PayloadRoot $PayloadRoot }
    if (-not $LicenseFile) { $LicenseFile = Join-Path $PayloadRoot 'LICENSE.txt' }

    $configDir = Join-Path $appData 'nvda\ale-ai'
    $sttDir = Join-Path $configDir 'stt'
    $vendorDir = Join-Path $sttDir 'vendor'
    $modelsDir = Join-Path $sttDir 'models'
    $pythonDir = Join-Path $sttDir 'python'
    $serverDest = Join-Path $sttDir 'server.py'
    $backupDir = Join-Path $configDir 'backups'
    $legacyPluginTarget = Join-Path $appData 'nvda\globalPlugins\aleAI'
    $moduleSources = [ordered]@{}
    foreach ($name in $script:AleServerModules) {
        foreach ($candidate in @(
                (Join-Path $PayloadRoot $name),
                (Join-Path (Split-Path -Parent $Server) $name))) {
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                $moduleSources[$name] = (ConvertTo-AlePath (Resolve-Path -LiteralPath $candidate).Path)
                break
            }
        }
    }
    $addonsDir = Join-Path $appData 'nvda\addons'
    $addonTarget = Join-Path $addonsDir 'aleAI'
    $viewerDir = Join-Path $configDir 'viewer'
    $viewerZip = Join-Path $PayloadRoot 'viewer.zip'
    $webviewInstaller = Join-Path $PayloadRoot 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
    if ($script:OfflineDir) {
        $viewerZip = Join-Path $script:OfflineDir 'viewer.zip'
        $webviewInstaller = Join-Path $script:OfflineDir 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
    }

    return @{
        PayloadRoot = $PayloadRoot
        PythonVersion = $Python
        ConfigDir = $configDir
        SttDir = $sttDir
        VendorDir = $vendorDir
        ModelsDir = $modelsDir
        ModelDir = (Join-Path $modelsDir $script:ModelFolderName)
        PythonDir = $pythonDir
        PythonExe = (Join-Path $pythonDir 'python.exe')
        ServerDest = $serverDest
        ServerSource = $Server
        ModuleSources = $moduleSources
        BackupDir = $backupDir
        LegacyPluginTarget = $legacyPluginTarget
        AddonsDir = $addonsDir
        AddonTarget = $addonTarget
        AddonSource = $Addon
        ViewerDir = $viewerDir
        ViewerExe = (Join-Path $viewerDir 'AleAIDoc.exe')
        ViewerZip = $viewerZip
        WebView2Installer = $webviewInstaller
        ConfigPath = (Join-Path $configDir 'config.json')
        ConsentPath = (Join-Path $configDir 'consent.json')
        KeyPath = (Join-Path $userHome '.ale-ai\key.txt')
        LicensePath = $LicenseFile
        LogFile = (Join-Path $configDir 'install.log')
        ApiKey = $ApiKey
        Telemetry = $Telemetry
        OfflineDir = $script:OfflineDir
        OfflineStt = $(if ($script:OfflineDir) { Join-Path $script:OfflineDir 'stt' } else { '' })
    }
}

# ---------------------------------------------------------------------------
# 安装步骤
# ---------------------------------------------------------------------------

function Install-AleDirs {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 a：创建配置目录'
    if (-not (Test-Path -LiteralPath $Plan.ConfigDir)) {
        New-Item -ItemType Directory -Path $Plan.ConfigDir -Force | Out-Null
    }
    $script:AleLogFile = $Plan.LogFile
    Add-AleLog $Sync ('步骤 a：创建配置目录与子目录。')
    foreach ($dir in @($Plan.SttDir, $Plan.VendorDir, $Plan.ModelsDir, $Plan.BackupDir)) {
        $existed = Test-Path -LiteralPath $dir
        if (-not $existed) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        $state = '已创建'
        if ($existed) { $state = '已存在' }
        Add-AleLog $Sync ('  {0}：{1}' -f $state, $dir)
    }
    Add-AleProgress $Sync ($Start + $Weight) '配置目录已准备好'
}

function Stop-AleSidecar {
    # 停掉从配置目录里启动的 python（旧侧车），返回停掉的个数。
    param([string]$ConfigDir)
    $count = 0
    try {
        Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
            $exe = [string]$_.ExecutablePath
            if ($exe -and $ConfigDir -and $exe.StartsWith($ConfigDir, [System.StringComparison]::OrdinalIgnoreCase)) {
                Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
                $count = $count + 1
            }
        }
    } catch { }
    return $count
}

# 离线安装：只清理运行产物目录（stt / viewer / downloads），保留用户的
# config.json / consent.json / history.json / sessions / archive / pdf / backups 等数据。
function Install-AleOfflineBundle {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 a：更新离线运行环境（保留用户数据）'
    Add-AleLog $Sync ('步骤 a：离线安装，负载目录 {0}' -f $Plan.OfflineDir)
    $stopped = Stop-AleSidecar -ConfigDir $Plan.ConfigDir
    if ($stopped -gt 0) {
        Add-AleLog $Sync ('  已停止旧的语音服务进程：{0} 个' -f $stopped)
    }
    $stoppedViewer = Stop-AleViewer
    if ($stoppedViewer -gt 0) {
        Add-AleLog $Sync ('  已关闭正在运行的渲染窗口：{0} 个' -f $stoppedViewer)
    }
    if ($stopped -gt 0 -or $stoppedViewer -gt 0) {
        Start-Sleep -Milliseconds 400
    }
    if (-not (Test-Path -LiteralPath $Plan.ConfigDir)) {
        New-Item -ItemType Directory -Path $Plan.ConfigDir -Force | Out-Null
    }
    foreach ($dirName in @('stt', 'viewer', 'downloads')) {
        $target = Join-Path $Plan.ConfigDir $dirName
        if (Test-Path -LiteralPath $target) {
            Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    Add-AleLog $Sync '  旧运行环境（stt / viewer / downloads）已清理，用户配置、聊天记录与 PDF 校对稿已保留'
    New-Item -ItemType Directory -Path $Plan.SttDir -Force | Out-Null
    Copy-Item -Path (Join-Path $Plan.OfflineStt '*') -Destination $Plan.SttDir -Recurse -Force
    $size = (Get-ChildItem -LiteralPath $Plan.SttDir -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
    Add-AleLog $Sync ('  语音服务已复制：{0}（{1}）' -f $Plan.SttDir, (Format-AleSize $size))
    foreach ($path in @($Plan.PythonExe, (Join-Path $Plan.ModelDir 'model.int8.onnx'), (Join-Path $Plan.ModelDir 'tokens.txt'), $Plan.ServerDest)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            throw ('离线负载缺少文件：' + $path)
        }
    }
    Add-AleProgress $Sync ($Start + $Weight) '语音服务已复制（离线）'
}

# ---------------------------------------------------------------------------
# 文档渲染窗口（viewer/AleAIDoc.exe）
# WebView2 是微软随 Edge 一起分发的运行时；系统里没有就装安装包带的离线版本。
# ---------------------------------------------------------------------------

$script:WebView2ProductId = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
# 微软官方的 WebView2 常青版离线安装器（fwlink 永远指向当前稳定版）。
$script:WebView2InstallerUrl = 'https://go.microsoft.com/fwlink/?linkid=2124701'

function Get-AleWebView2Version {
    foreach ($root in @(
            'HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients',
            'HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients',
            'HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients')) {
        $path = Join-Path $root $script:WebView2ProductId
        try {
            if (Test-Path -LiteralPath $path) {
                $item = Get-ItemProperty -LiteralPath $path -ErrorAction SilentlyContinue
                if ($item -and $item.pv) { return [string]$item.pv }
            }
        } catch { }
    }
    return ''
}

function Stop-AleViewer {
    # 关掉正在跑的渲染窗口，避免文件被占用、旧版本继续显示。
    $count = 0
    try {
        Get-Process -Name 'AleAIDoc' -ErrorAction SilentlyContinue | ForEach-Object {
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
            $count = $count + 1
        }
    } catch { }
    return $count
}

function Install-AleWebView2 {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    $version = Get-AleWebView2Version
    if ($version) {
        Add-AleLog $Sync ('  文档渲染引擎 WebView2 已存在：{0}' -f $version)
        return $version
    }
    Add-AleStatus $Sync '步骤 f：安装文档渲染引擎'

    $installer = $Plan.WebView2Installer
    if (-not (Test-Path -LiteralPath $installer -PathType Leaf) -and -not $script:OfflineDir) {
        # 在线安装：临时下载微软官方安装器；离线包则直接用包里带的那份。
        $installer = Join-Path $Plan.ConfigDir 'downloads\MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
        try {
            Add-AleLog $Sync '  系统没有 WebView2，正在下载微软官方运行时安装器。'
            Invoke-AleDownload -Url $script:WebView2InstallerUrl -Destination $installer `
                -Label 'WebView2 运行时' -Sync $Sync -BasePercent $Start -Weight $Weight `
                -Attempts 2 -MinBytes 50MB
        } catch {
            Add-AleLog $Sync ('  警告：下载 WebView2 失败：{0}' -f $_.Exception.Message)
            return ''
        }
    }

    if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {
        Add-AleLog $Sync '  警告：系统没有 WebView2 运行时，安装包也没有带离线安装文件；文档渲染窗口暂时打不开。'
        return ''
    }

    # 只认微软签名的安装器：这东西要以当前用户身份跑，来路必须干净。
    $signature = Get-AuthenticodeSignature -LiteralPath $installer
    if (-not $signature -or $signature.Status -ne 'Valid' -or
        $signature.SignerCertificate.Subject -notmatch 'Microsoft Corporation') {
        $state = '未知'
        if ($signature) { $state = [string]$signature.Status }
        Add-AleLog $Sync ('  警告：WebView2 安装器签名不可信（{0}），已跳过安装。' -f $state)
        return ''
    }

    Add-AleLog $Sync ('  正在静默安装 WebView2 运行时：{0}' -f $installer)
    try {
        $process = Start-Process -FilePath $installer -ArgumentList '/silent', '/install' -PassThru -ErrorAction Stop
        if (-not $process.WaitForExit(900000)) {
            try { $process.Kill() } catch { }
            Add-AleLog $Sync '  警告：WebView2 安装超过 15 分钟，已结束该进程。'
        } else {
            Add-AleLog $Sync ('  WebView2 安装器退出码：{0}' -f $process.ExitCode)
        }
    } catch {
        Add-AleLog $Sync ('  警告：WebView2 安装失败：{0}' -f $_.Exception.Message)
    }
    $version = Get-AleWebView2Version
    if ($version) {
        Add-AleLog $Sync ('  WebView2 已就绪：{0}' -f $version)
    } else {
        Add-AleLog $Sync '  警告：装完仍然没有检测到 WebView2，文档渲染窗口会在打开时提示重新安装。'
    }
    return $version
}

function Install-AleViewer {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 f：安装文档渲染窗口'
    $stopped = Stop-AleViewer
    if ($stopped -gt 0) {
        Add-AleLog $Sync ('  已关闭正在运行的渲染窗口：{0} 个' -f $stopped)
        Start-Sleep -Milliseconds 400
    }
    if (-not (Test-Path -LiteralPath $Plan.ViewerZip -PathType Leaf)) {
        Add-AleLog $Sync ('  警告：没有找到 {0}，跳过文档渲染窗口。' -f $Plan.ViewerZip)
        Add-AleProgress $Sync ($Start + $Weight) '文档渲染窗口已跳过（缺少文件）'
        return
    }
    if (Test-Path -LiteralPath $Plan.ViewerDir) {
        Remove-Item -LiteralPath $Plan.ViewerDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    New-Item -ItemType Directory -Path $Plan.ViewerDir -Force | Out-Null
    Expand-AleZip -Path $Plan.ViewerZip -Destination $Plan.ViewerDir -Sync $Sync
    if (-not (Test-Path -LiteralPath $Plan.ViewerExe -PathType Leaf)) {
        throw ('文档渲染窗口解压后缺少 AleAIDoc.exe：{0}' -f $Plan.ViewerDir)
    }
    $size = (Get-ChildItem -LiteralPath $Plan.ViewerDir -Recurse -File -ErrorAction SilentlyContinue |
        Measure-Object Length -Sum).Sum
    Add-AleLog $Sync ('  文档渲染窗口已安装：{0}（{1}）' -f $Plan.ViewerDir, (Format-AleSize $size))
    [void](Install-AleWebView2 -Plan $Plan -Sync $Sync -Start $Start -Weight ($Weight / 2))
    Add-AleProgress $Sync ($Start + $Weight) '文档渲染窗口已安装'
}

function Test-AleWheelsInstalled {
    param([string]$VendorDir)
    foreach ($marker in @(
            (Join-Path $VendorDir 'sherpa_onnx\__init__.py'),
            (Join-Path $VendorDir 'pyaudio\__init__.py'),
            (Join-Path $VendorDir 'numpy\__init__.py'),
            (Join-Path $VendorDir 'rapidocr_onnxruntime\__init__.py'),
            (Join-Path $VendorDir 'pypdfium2\__init__.py'))) {
        if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { return $false }
    }
    $core = @(Get-ChildItem -LiteralPath $VendorDir -Filter 'sherpa_onnx_core-*.dist-info' -Directory -ErrorAction SilentlyContinue)
    if ($core.Count -eq 0) { return $false }
    $anydoc = @(Get-ChildItem -LiteralPath $VendorDir -Filter 'firecrawl_anydoc-*.dist-info' -Directory -ErrorAction SilentlyContinue)
    return ($anydoc.Count -gt 0)
}

function Install-AlePython {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 b：准备 Python 3.12 运行环境'
    $pythonUrls = @(
        ('https://mirrors.tuna.tsinghua.edu.cn/python/{0}/python-{0}-embed-amd64.zip' -f $Plan.PythonVersion),
        ('https://registry.npmmirror.com/-/binary/python/{0}/python-{0}-embed-amd64.zip' -f $Plan.PythonVersion),
        ('https://www.python.org/ftp/python/{0}/python-{0}-embed-amd64.zip' -f $Plan.PythonVersion)
    )
    $versionMarker = Join-Path $Plan.PythonDir 'ale-python-version.txt'
    $installedPython = ''
    if (Test-Path -LiteralPath $versionMarker -PathType Leaf) {
        try { $installedPython = ([System.IO.File]::ReadAllText($versionMarker, [System.Text.Encoding]::UTF8)).Trim() } catch { }
    }
    if ((Test-Path -LiteralPath $Plan.PythonExe -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $Plan.PythonDir 'python312.zip') -PathType Leaf) -and
        ($installedPython -eq $Plan.PythonVersion)) {
        Add-AleLog $Sync ('  已存在 Python {0}：{1}，跳过下载与解压。' -f $Plan.PythonVersion, $Plan.PythonExe)
        Add-AleProgress $Sync ($Start + $Weight) 'Python 已存在，已跳过'
        return
    }
    $tempZip = Join-Path ([System.IO.Path]::GetTempPath()) ('aleai-python-' + [guid]::NewGuid().ToString('N') + '.zip')
    try {
        Add-AleLog $Sync '  下载 Python（优先 npmmirror，失败回退 python.org）'
        [void](Invoke-AleDownloadFromUrls -Urls $pythonUrls -Destination $tempZip -Label 'Python 3.12 嵌入式包' `
            -Sync $Sync -BasePercent $Start -Weight ($Weight * 0.8))
        Add-AleStatus $Sync '步骤 b：解压 Python 3.12'
        if (Test-Path -LiteralPath $Plan.PythonDir) {
            Remove-Item -LiteralPath $Plan.PythonDir -Recurse -Force
        }
        New-Item -ItemType Directory -Path $Plan.PythonDir -Force | Out-Null
        Expand-AleZip -Path $tempZip -Destination $Plan.PythonDir -Sync $Sync
    } finally {
        if (Test-Path -LiteralPath $tempZip) { Remove-Item -LiteralPath $tempZip -Force -ErrorAction SilentlyContinue }
    }
    if (-not (Test-Path -LiteralPath $Plan.PythonExe -PathType Leaf)) {
        throw ('Python 解压后没有找到 python.exe：{0}' -f $Plan.PythonExe)
    }
    [System.IO.File]::WriteAllText($versionMarker, $Plan.PythonVersion, (New-Object System.Text.UTF8Encoding($false)))
    Add-AleLog $Sync ('  Python 已就绪：{0}（{1}）' -f $Plan.PythonExe, $Plan.PythonVersion)
    Add-AleProgress $Sync ($Start + $Weight) 'Python 3.12 已就绪'
}

function Get-AleWheelFingerprint {
    param($Wheels)
    $items = @($Wheels | Where-Object { $_.Ok } | ForEach-Object { '{0}=={1}' -f ([string]$_.Name).ToLowerInvariant(), [string]$_.Version } | Sort-Object)
    return ($items -join ';')
}

function Test-AleWheelsMatch {
    param($Plan, [string]$Fingerprint)
    $manifest = Join-Path $Plan.SttDir 'install-manifest.json'
    if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { return $false }
    try {
        $data = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($manifest, [System.Text.Encoding]::UTF8))
        if ([string]$data.wheels -ne $Fingerprint) { return $false }
        if ([string]$data.python -ne [string]$Plan.PythonVersion) { return $false }
    } catch {
        return $false
    }
    return (Test-AleWheelsInstalled -VendorDir $Plan.VendorDir)
}

function Test-AleWheelsFresh {
    param($Plan, [string]$InstallerVersion)
    if (-not $InstallerVersion) { return $false }
    $manifest = Join-Path $Plan.SttDir 'install-manifest.json'
    if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { return $false }
    try {
        $data = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($manifest, [System.Text.Encoding]::UTF8))
        if ([string]$data.installer -ne $InstallerVersion) { return $false }
        if ([string]$data.python -ne [string]$Plan.PythonVersion) { return $false }
    } catch {
        return $false
    }
    return (Test-AleWheelsInstalled -VendorDir $Plan.VendorDir)
}

function Save-AleInstallManifest {
    param($Plan, [string]$Fingerprint, $Wheels)
    $record = [ordered]@{
        installer = (Get-AleAddonPackageVersion -Path $Plan.AddonSource)
        python = [string]$Plan.PythonVersion
        wheels = $Fingerprint
        wheel_list = @($Wheels | Where-Object { $_.Ok } | ForEach-Object {
                [ordered]@{ name = [string]$_.Name; version = [string]$_.Version; file = [string]$_.File }
            })
        updated_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    }
    Write-AleJsonFile -Path (Join-Path $Plan.SttDir 'install-manifest.json') -Object $record
}

function Install-AleWheels {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 c：下载并解压语音依赖'
    Add-AleLog $Sync '步骤 c：从 PyPI 获取 sherpa-onnx、sherpa-onnx-core、numpy、PyAudio 的 cp312 / win_amd64 wheel。'
    $installerVersion = Get-AleAddonPackageVersion -Path $Plan.AddonSource
    if (Test-AleWheelsFresh -Plan $Plan -InstallerVersion $installerVersion) {
        Add-AleLog $Sync ('  依赖与当前安装版本 {0} 一致，跳过联网检查。' -f $installerVersion)
        Add-AleProgress $Sync ($Start + $Weight) '语音依赖已是最新，已跳过'
        return
    }
    $wheels = @(Resolve-AleWheelPlan -Names $script:AleWheelSpecs)
    if ($wheels.Count -eq 0) { throw '无法从 PyPI 解析出任何 wheel。' }
    $fingerprint = Get-AleWheelFingerprint -Wheels $wheels
    if (Test-AleWheelsMatch -Plan $Plan -Fingerprint $fingerprint) {
        Add-AleLog $Sync ('  依赖版本与安装记录一致：{0}，跳过。' -f $Plan.VendorDir)
        Add-AleProgress $Sync ($Start + $Weight) '语音依赖已是最新，已跳过'
        return
    }
    $stoppedSidecar = Stop-AleSidecar -ConfigDir $Plan.ConfigDir
    if ($stoppedSidecar -gt 0) {
        Add-AleLog $Sync ('  已停止占用依赖的侧车进程：{0} 个' -f $stoppedSidecar)
        Start-Sleep -Milliseconds 400
    }
    if (Test-Path -LiteralPath $Plan.VendorDir) {
        Add-AleLog $Sync '  依赖版本不一致或缺少安装记录，清空后重新安装。'
        Remove-Item -LiteralPath $Plan.VendorDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    New-Item -ItemType Directory -Path $Plan.VendorDir -Force | Out-Null
    foreach ($wheel in $wheels) {
        if ($wheel.Ok) {
            Add-AleLog $Sync ('  依赖：{0} {1} -> {2}（{3}）' -f $wheel.Name, $wheel.Version, $wheel.File, (Format-AleSize $wheel.Size))
        } else {
            Add-AleLog $Sync ('  依赖：{0} 不可用：{1}' -f $wheel.Name, $wheel.Error)
        }
    }
    $tempDir = Join-Path ([System.IO.Path]::GetTempPath()) ('aleai-wheels-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
    try {
        for ($index = 0; $index -lt $wheels.Count; $index++) {
            $wheel = $wheels[$index]
            if (-not $wheel.Ok) { throw ('找不到可用的 wheel：{0}' -f $wheel.Name) }
            $file = Join-Path $tempDir $wheel.File
            $span = $Weight / [double]$wheels.Count
            $base = $Start + $span * $index
            Add-AleLog $Sync ('  下载 {0} {1}：{2}' -f $wheel.Name, $wheel.Version, $wheel.File)
            Invoke-AleDownloadFromUrls -Urls @($wheel.Urls) -Destination $file -Label ($wheel.Name + ' wheel') `
                -Sync $Sync -BasePercent $base -Weight ($span * 0.75) | Out-Null
            Add-AleLog $Sync ('  解压 {0}' -f $wheel.File)
            Expand-AleZip -Path $file -Destination $Plan.VendorDir -Sync $Sync
            Add-AleProgress $Sync ($base + $span) ($wheel.Name + ' 已安装')
        }
    } finally {
        if (Test-Path -LiteralPath $tempDir) { Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
    if (-not (Test-AleWheelsInstalled -VendorDir $Plan.VendorDir)) {
        throw ('语音依赖解压后缺少必要文件，请查看 {0}' -f $Plan.VendorDir)
    }
    Save-AleInstallManifest -Plan $Plan -Fingerprint $fingerprint -Wheels $wheels
    Add-AleLog $Sync ('  依赖已安装到：{0}' -f $Plan.VendorDir)
}

function Test-AleModelComplete {
    param([string]$ModelDir)
    $model = Join-Path $ModelDir 'model.int8.onnx'
    $tokens = Join-Path $ModelDir 'tokens.txt'
    if (-not (Test-Path -LiteralPath $model -PathType Leaf)) { return $false }
    if (-not (Test-Path -LiteralPath $tokens -PathType Leaf)) { return $false }
    $modelLength = (Get-Item -LiteralPath $model).Length
    $tokensLength = (Get-Item -LiteralPath $tokens).Length
    if ($modelLength -lt $script:MinModelBytes) { return $false }
    if ($tokensLength -lt $script:MinTokensBytes) { return $false }
    $okFile = Join-Path $ModelDir 'install-ok.json'
    if (Test-Path -LiteralPath $okFile -PathType Leaf) {
        try {
            $ok = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($okFile, [System.Text.Encoding]::UTF8))
            if ([long]$ok.model_size -ne $modelLength) { return $false }
            if ([long]$ok.tokens_size -ne $tokensLength) { return $false }
        } catch {
            return $false
        }
    }
    return $true
}

function Install-AleModel {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 d：下载 SenseVoice 语音模型'
    Add-AleLog $Sync '步骤 d：下载 SenseVoice int8 模型与词表（约 229 MB）。'
    if (Test-AleModelComplete -ModelDir $Plan.ModelDir) {
        $modelLength = (Get-Item -LiteralPath (Join-Path $Plan.ModelDir 'model.int8.onnx')).Length
        Add-AleLog $Sync ('  模型已存在（{0}），跳过下载。' -f (Format-AleSize $modelLength))
        Add-AleProgress $Sync ($Start + $Weight) '语音模型已存在，已跳过'
        return
    }
    if (-not (Test-Path -LiteralPath $Plan.ModelDir)) {
        New-Item -ItemType Directory -Path $Plan.ModelDir -Force | Out-Null
    }
    $mirrorUrl = 'https://hf-mirror.com/csukuangfj/{0}/resolve/main' -f $script:ModelFolderName
    $baseUrl = 'https://huggingface.co/csukuangfj/{0}/resolve/main' -f $script:ModelFolderName
    # huggingface.co 在国内多半解析不了，只给它一次快速尝试；三次重试留给 hf-mirror。
    # 之前顺序反了：hf-mirror 只有一次机会，连接一被掐掉就转去 huggingface，然后连不上。
    $modelUrls = @(($baseUrl + '/model.int8.onnx'), ($mirrorUrl + '/model.int8.onnx'))
    $tokensUrls = @(($baseUrl + '/tokens.txt'), ($mirrorUrl + '/tokens.txt'))

    $usedModelUrl = Invoke-AleDownloadFromUrls -Urls $modelUrls `
        -Destination (Join-Path $Plan.ModelDir 'model.int8.onnx') -Label 'SenseVoice 模型' `
        -Sync $Sync -BasePercent $Start -Weight ($Weight * 0.95) -MinBytes $script:MinModelBytes
    $usedTokensUrl = Invoke-AleDownloadFromUrls -Urls $tokensUrls `
        -Destination (Join-Path $Plan.ModelDir 'tokens.txt') -Label 'SenseVoice 词表' `
        -Sync $Sync -BasePercent ($Start + $Weight * 0.95) -Weight ($Weight * 0.05) -MinBytes $script:MinTokensBytes

    $modelLength = (Get-Item -LiteralPath (Join-Path $Plan.ModelDir 'model.int8.onnx')).Length
    $tokensLength = (Get-Item -LiteralPath (Join-Path $Plan.ModelDir 'tokens.txt')).Length
    $record = [ordered]@{
        downloaded_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
        model_url = $usedModelUrl
        tokens_url = $usedTokensUrl
        model_size = $modelLength
        tokens_size = $tokensLength
    }
    Write-AleJsonFile -Path (Join-Path $Plan.ModelDir 'install-ok.json') -Object $record
    Add-AleLog $Sync ('  模型已就绪：{0}（{1}），词表 {2}（{3}）' -f $Plan.ModelDir, (Format-AleSize $modelLength), (Join-Path $Plan.ModelDir 'tokens.txt'), (Format-AleSize $tokensLength))
    Add-AleProgress $Sync ($Start + $Weight) '语音模型已就绪'
}

function Install-AleServer {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 e：安装语音服务脚本'
    if (-not $Plan.ServerSource -or -not (Test-Path -LiteralPath $Plan.ServerSource -PathType Leaf)) {
        throw ('安装包中缺少 server.py：{0}' -f $Plan.ServerSource)
    }
    Copy-Item -LiteralPath $Plan.ServerSource -Destination $Plan.ServerDest -Force
    $size = (Get-Item -LiteralPath $Plan.ServerDest).Length
    Add-AleLog $Sync ('  已复制 server.py：{0} -> {1}（{2}）' -f $Plan.ServerSource, $Plan.ServerDest, (Format-AleSize $size))
    foreach ($name in $script:AleServerModules) {
        $source = $Plan.ModuleSources[$name]
        if (-not $source -or -not (Test-Path -LiteralPath $source -PathType Leaf)) {
            throw ('安装包中缺少语音模块：{0}' -f $name)
        }
        $dest = Join-Path $Plan.SttDir $name
        Copy-Item -LiteralPath $source -Destination $dest -Force
        Add-AleLog $Sync ('  已复制语音模块：{0} -> {1}' -f $name, $dest)
    }
    Add-AleProgress $Sync ($Start + $Weight) '语音服务脚本已安装'
}

function Test-AlePortOpen {
    param([int]$Port, [string]$TargetHost = '127.0.0.1', [int]$TimeoutMs = 400)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync($TargetHost, $Port)
        if (-not $task.Wait($TimeoutMs)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

# 装完必须真跑一次侧车：只看文件存在不够。嵌入式 Python 不会把脚本目录
# 放进 sys.path，import 一失败侧车就秒退，而安装程序看起来“成功”，
# 用户按语音键只会看到“语音服务没有启动”。
function Test-AleVoiceService {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 j：自检语音服务'
    Add-AleLog $Sync '步骤 j：启动一次本地语音服务，确认它能加载模型并应答端口。'
    $port = 37660
    $log = Join-Path $Plan.ConfigDir 'stt.log'
    if (Test-AlePortOpen -Port $port) {
        Add-AleLog $Sync ('  端口 {0} 已有服务在运行，跳过自检。' -f $port)
        Add-AleProgress $Sync ($Start + $Weight) '语音服务已在运行'
        return
    }
    if (-not (Test-Path -LiteralPath $Plan.PythonExe -PathType Leaf)) {
        throw ('语音自检失败：找不到 Python：{0}' -f $Plan.PythonExe)
    }
    if (-not (Test-Path -LiteralPath $Plan.ServerDest -PathType Leaf)) {
        throw ('语音自检失败：找不到 server.py：{0}' -f $Plan.ServerDest)
    }
    $process = $null
    try {
        $info = New-Object System.Diagnostics.ProcessStartInfo
        $info.FileName = $Plan.PythonExe
        $info.Arguments = '"{0}" --port {1}' -f $Plan.ServerDest, $port
        $info.WorkingDirectory = $Plan.SttDir
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        $process = [System.Diagnostics.Process]::Start($info)
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $deadline = (Get-Date).AddSeconds(90)
        $ready = $false
        while ((Get-Date) -lt $deadline) {
            Test-AleCancelled $Sync
            if ($process.HasExited) { break }
            if (Test-AlePortOpen -Port $port) { $ready = $true; break }
            Start-Sleep -Milliseconds 500
        }
        if (-not $ready) {
            if ($process -and -not $process.HasExited) {
                try { $process.Kill() } catch { }
                try { [void]$process.WaitForExit(3000) } catch { }
            }
            $errText = ''
            $outText = ''
            try { if ($stderr.Wait(2000) -and $stderr.IsCompleted) { $errText = [string]$stderr.Result } } catch { }
            try { if ($stdout.Wait(2000) -and $stdout.IsCompleted) { $outText = [string]$stdout.Result } } catch { }
            $tail = ($errText + ' ' + $outText).Trim()
            if (-not $tail -and (Test-Path -LiteralPath $log -PathType Leaf)) {
                $tail = @(Get-Content -LiteralPath $log -Tail 12 -ErrorAction SilentlyContinue) -join ' '
            }
            if ($tail.Length -gt 800) { $tail = $tail.Substring($tail.Length - 800) }
            throw ('语音服务没有启动：90 秒内端口 {0} 没有监听。错误输出：{1}' -f $port, $tail)
        }
        Add-AleLog $Sync ('  语音服务自检通过：端口 {0} 已监听。' -f $port)
        Add-AleProgress $Sync ($Start + $Weight) '语音服务自检通过'
    } finally {
        if ($process -and -not $process.HasExited) {
            try { $process.Kill() } catch { }
            Add-AleLog $Sync '  自检进程已关闭；NVDA 启动时会自动拉起语音服务。'
        }
    }
}

function Install-AleAddon {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 f：安装 NVDA 插件'
    $check = Test-AleAddonPackage -Path $Plan.AddonSource
    if (-not $check.Ok) {
        throw ('插件包无效：{0}。{1}' -f $Plan.AddonSource, $check.Error)
    }
    if ($Plan.OfflineDir) {
        # 离线安装：不备份、不比较版本，删掉旧的直接解压新的。
        if (-not (Test-Path -LiteralPath $Plan.AddonsDir)) {
            New-Item -ItemType Directory -Path $Plan.AddonsDir -Force | Out-Null
        }
        if (Test-Path -LiteralPath $Plan.AddonTarget) {
            Remove-Item -LiteralPath $Plan.AddonTarget -Recurse -Force
            Add-AleLog $Sync '  已删除旧插件目录'
        }
        foreach ($stale in @(Get-ChildItem -LiteralPath $Plan.AddonsDir -Directory -Filter 'aleAI.bak-*' -ErrorAction SilentlyContinue)) {
            Remove-Item -LiteralPath $stale.FullName -Recurse -Force -ErrorAction SilentlyContinue
        }
        Expand-AleZip -Path $Plan.AddonSource -Destination $Plan.AddonTarget -Sync $Sync
        if (-not (Test-Path -LiteralPath (Join-Path $Plan.AddonTarget 'manifest.ini') -PathType Leaf)) {
            throw ('插件包缺少 manifest.ini：{0}' -f $Plan.AddonSource)
        }
        $fileCount = @(Get-ChildItem -LiteralPath $Plan.AddonTarget -Recurse -File -ErrorAction SilentlyContinue).Count
        Add-AleLog $Sync ('  插件已重新安装：{0}（{1} 个文件）' -f $Plan.AddonTarget, $fileCount)
        Add-AleProgress $Sync ($Start + $Weight) 'NVDA 插件已安装'
        return
    }
    if (-not (Test-Path -LiteralPath $Plan.AddonsDir)) {
        New-Item -ItemType Directory -Path $Plan.AddonsDir -Force | Out-Null
        Add-AleLog $Sync ('  已创建插件目录：{0}' -f $Plan.AddonsDir)
    }
    $oldVersion = Get-AleAddonVersion -Path $Plan.AddonTarget
    $newVersion = Get-AleAddonPackageVersion -Path $Plan.AddonSource
    Add-AleLog $Sync ('  插件版本：现有 {0} -> 安装 {1}' -f $(if ($oldVersion) { $oldVersion } else { '无' }), $(if ($newVersion) { $newVersion } else { '未知' }))
    if (-not (Test-Path -LiteralPath $Plan.BackupDir)) {
        New-Item -ItemType Directory -Path $Plan.BackupDir -Force | Out-Null
    }
    foreach ($stale in @(Get-ChildItem -LiteralPath $Plan.AddonsDir -Directory -Filter 'aleAI.bak-*' -ErrorAction SilentlyContinue)) {
        $target = Join-Path $Plan.BackupDir ('stale-' + $stale.Name)
        try { [System.IO.Directory]::Move($stale.FullName, $target) } catch { Remove-Item -LiteralPath $stale.FullName -Recurse -Force -ErrorAction SilentlyContinue }
        Add-AleLog $Sync ('  已移走旧备份目录：{0}' -f $stale.Name)
    }
    if (Test-Path -LiteralPath $Plan.LegacyPluginTarget) {
        $legacyBackup = Join-Path $Plan.BackupDir ('legacy-globalPlugin-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        try {
            [System.IO.Directory]::Move($Plan.LegacyPluginTarget, $legacyBackup)
            Add-AleLog $Sync ('  发现旧的 globalPlugins 安装，已移到：{0}' -f $legacyBackup)
        } catch {
            Remove-Item -LiteralPath $Plan.LegacyPluginTarget -Recurse -Force -ErrorAction SilentlyContinue
            Add-AleLog $Sync '  发现旧的 globalPlugins 安装，已删除。'
        }
    }
    $disabledTarget = $Plan.AddonTarget + '.disabled'
    if (Test-Path -LiteralPath $disabledTarget) {
        Remove-Item -LiteralPath $disabledTarget -Recurse -Force -ErrorAction SilentlyContinue
        Add-AleLog $Sync '  已删除旧的禁用副本 aleAI.disabled。'
    }
    $staging = Join-Path $Plan.AddonsDir ('.aleAI-install-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $staging -Force | Out-Null
    $backup = ''
    try {
        Expand-AleZip -Path $Plan.AddonSource -Destination $staging -Sync $Sync
        if (-not (Test-Path -LiteralPath (Join-Path $staging 'manifest.ini') -PathType Leaf)) {
            throw ('插件包缺少 manifest.ini：{0}' -f $Plan.AddonSource)
        }
        if (Test-Path -LiteralPath $Plan.AddonTarget) {
            $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
            $label = if ($oldVersion) { $oldVersion } else { 'unknown' }
            $backup = Join-Path $Plan.BackupDir ('addon-' + $label + '-' + $stamp)
            if (Test-Path -LiteralPath $backup) {
                $backup = $backup + '-' + [guid]::NewGuid().ToString('N').Substring(0, 4)
            }
            [System.IO.Directory]::Move($Plan.AddonTarget, $backup)
            Add-AleLog $Sync ('  已备份原有插件 {0}：{1}' -f $label, $backup)
        }
        [System.IO.Directory]::Move($staging, $Plan.AddonTarget)
    } catch {
        if ($backup -and (Test-Path -LiteralPath $backup) -and -not (Test-Path -LiteralPath $Plan.AddonTarget)) {
            try {
                [System.IO.Directory]::Move($backup, $Plan.AddonTarget)
                Add-AleLog $Sync ('  安装失败，已回滚到原有插件：{0}' -f $Plan.AddonTarget)
            } catch { }
        }
        throw
    } finally {
        if (Test-Path -LiteralPath $staging) {
            Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    $fileCount = @(Get-ChildItem -LiteralPath $Plan.AddonTarget -Recurse -File -ErrorAction SilentlyContinue).Count
    Add-AleLog $Sync ('  插件已安装：{0}（{1} 个文件，来源 {2}）' -f $Plan.AddonTarget, $fileCount, $Plan.AddonSource)
    Add-AleProgress $Sync ($Start + $Weight) 'NVDA 插件已安装'
}

function Update-AleConfig {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 g：写入语音配置'
    $config = $null
    if (Test-Path -LiteralPath $Plan.ConfigPath -PathType Leaf) {
        try {
            $raw = [System.IO.File]::ReadAllText($Plan.ConfigPath, [System.Text.Encoding]::UTF8)
            $parsed = ConvertFrom-Json -InputObject $raw -ErrorAction Stop
            $config = ConvertTo-AleHashtable $parsed
            if (-not ($config -is [hashtable])) { throw 'config.json 根节点不是对象。' }
            Add-AleLog $Sync ('  已读取现有配置：{0}' -f $Plan.ConfigPath)
        } catch {
            $broken = $Plan.ConfigPath + '.bak-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
            Copy-Item -LiteralPath $Plan.ConfigPath -Destination $broken -Force
            Add-AleLog $Sync ('  config.json 无法解析，已备份到 {0}：{1}' -f $broken, $_.Exception.Message)
            $config = @{}
        }
    } else {
        $config = @{}
        Add-AleLog $Sync ('  未发现现有配置，将创建：{0}' -f $Plan.ConfigPath)
    }
    if (-not $config.ContainsKey('voice') -or -not ($config['voice'] -is [hashtable])) {
        $config['voice'] = @{}
    }
    if ($Plan.ApiKey -and $Plan.ApiKey.Trim()) {
        if (-not $config.ContainsKey('api') -or -not ($config['api'] -is [hashtable])) {
            $config['api'] = @{}
        }
        $config['api']['api_key'] = $Plan.ApiKey.Trim()
        Add-AleLog $Sync '  已更新 config.json 中的 api.api_key。'
    }
    $config['voice']['stt_provider'] = 'local'
    $config['voice']['local_python'] = $Plan.PythonExe
    $config['voice']['local_server'] = $Plan.ServerDest
    Write-AleJsonFile -Path $Plan.ConfigPath -Object $config
    Add-AleLog $Sync ('  已写入 voice.stt_provider = local')
    Add-AleLog $Sync ('  已写入 voice.local_python = {0}' -f $Plan.PythonExe)
    Add-AleLog $Sync ('  已写入 voice.local_server = {0}' -f $Plan.ServerDest)
    Add-AleProgress $Sync ($Start + $Weight) '语音配置已写入'
}

function Write-AleConsent {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 h：保存隐私选项'
    if (-not $Plan.Telemetry) { $Plan.Telemetry = @{} }
    $telemetry = @{
        usage_stats = [bool]($Plan.Telemetry['usage_stats'] -eq $true)
        crash_reports = [bool]($Plan.Telemetry['crash_reports'] -eq $true)
        model_feedback = [bool]($Plan.Telemetry['model_feedback'] -eq $true)
    }
    $record = [ordered]@{
        version = 1
        accepted_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
        telemetry = $telemetry
    }
    $existing = $null
    if (Test-Path -LiteralPath $Plan.ConsentPath -PathType Leaf) {
        try {
            $existing = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($Plan.ConsentPath, [System.Text.Encoding]::UTF8))
        } catch { }
    }
    if ($existing -and $existing.accepted_at -and $existing.telemetry) {
        $same = ([bool]$existing.telemetry.usage_stats -eq $telemetry['usage_stats']) -and
            ([bool]$existing.telemetry.crash_reports -eq $telemetry['crash_reports']) -and
            ([bool]$existing.telemetry.model_feedback -eq $telemetry['model_feedback'])
        if ($same) {
            $record['accepted_at'] = [string]$existing.accepted_at
            Add-AleLog $Sync '  隐私选项未变化，保留原同意时间。'
        }
    }
    Write-AleJsonFile -Path $Plan.ConsentPath -Object $record
    Add-AleLog $Sync ('  已写入同意记录：{0}（匿名统计={1}，崩溃报告={2}，回答评分={3}）' -f `
            $Plan.ConsentPath, $telemetry['usage_stats'], $telemetry['crash_reports'], $telemetry['model_feedback'])
    Add-AleProgress $Sync ($Start + $Weight) '隐私选项已保存'
}

function Save-AleApiKey {
    param($Plan, $Sync, [double]$Start, [double]$Weight)
    Add-AleStatus $Sync '步骤 i：保存 API Key'
    if ($Plan.ApiKey -and $Plan.ApiKey.Trim()) {
        $key = $Plan.ApiKey.Trim()
        $parent = Split-Path -Parent $Plan.KeyPath
        if (-not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        Write-AleTextFile -Path $Plan.KeyPath -Text ($key + "`r`n")
        Add-AleLog $Sync ('  已保存 API Key 到：{0}（内容不写入日志）' -f $Plan.KeyPath)
    } else {
        Add-AleLog $Sync '  未填写 API Key，已保留原有 key.txt（如有）；可稍后在 NVDA 设置里填写。'
    }
    Add-AleProgress $Sync ($Start + $Weight) 'API Key 已处理'
}

function Write-AleUninstaller {
    param($Plan, $Sync)
    $batPath = Join-Path $Plan.ConfigDir 'uninstall.bat'
    $psPath = Join-Path $Plan.ConfigDir 'uninstall.ps1'
    $bat = @'
@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
'@
    $ps = @'
$ErrorActionPreference = 'SilentlyContinue'
$addon = Join-Path $env:APPDATA 'nvda\addons\aleAI'
$legacy = Join-Path $env:APPDATA 'nvda\globalPlugins\aleAI'
$data = Join-Path $env:APPDATA 'nvda\ale-ai'
Write-Host ''
Write-Host '卸载 Ale AI NVDA 插件'
Write-Host '请先退出 NVDA（按 NVDA+Q 选择退出），然后按回车继续。'
[void](Read-Host)
if (Get-Process -Name nvda -ErrorAction SilentlyContinue) {
    Write-Host '检测到 NVDA 仍在运行，请先退出后再运行本脚本。'
    [void](Read-Host)
    exit 1
}
foreach ($path in @($addon, ($addon + '.disabled'), $legacy)) {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $path) { Write-Host ('无法删除：' + $path) } else { Write-Host ('已删除：' + $path) }
    }
}
Get-ChildItem -LiteralPath (Join-Path $env:APPDATA 'nvda\addons') -Directory -Filter 'aleAI.bak-*' -ErrorAction SilentlyContinue | ForEach-Object {
    Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
}
$purge = Read-Host '是否同时删除配置、聊天记录、API Key 和语音模型？输入 y 删除，直接回车保留'
if ($purge -eq 'y') {
    Remove-Item -LiteralPath $data -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host '配置和模型已删除。'
} else {
    Write-Host ('配置和聊天记录保留在：' + $data)
}
Write-Host '插件已卸载，请重新启动 NVDA。'
[void](Read-Host)
'@
    [System.IO.File]::WriteAllText($batPath, $bat.Replace("`r`n", "`n").Replace("`n", "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
    [System.IO.File]::WriteAllText($psPath, $ps.Replace("`r`n", "`n").Replace("`n", "`r`n"), (New-Object System.Text.UTF8Encoding($true)))
    Add-AleLog $Sync ('  已写入卸载脚本：{0} 和 {1}' -f $batPath, $psPath)
}

function Invoke-AleInstall {
    param($Sync, $Options)
    $script:AleLogFile = ''
    Enable-AleTls
    Add-AleLog $Sync '开始安装 Ale AI 助手。'
    try {
        $nvda = Find-AleNvda
        if ($null -eq $nvda) {
            throw '没有检测到 NVDA。请先安装 NVDA 2026.3 或更高版本，并启动一次。'
        }
        Add-AleLog $Sync ('已检测到 NVDA：{0}（来源：{1}）' -f $nvda.Path, $nvda.Source)
        Add-AleLog $Sync ('安装目标：{0}' -f $Options.ConfigDir)
        Add-AleLog $Sync ('PowerShell：{0}，64 位系统：{1}' -f $PSVersionTable.PSVersion, [Environment]::Is64BitOperatingSystem)

        Install-AleDirs -Plan $Options -Sync $Sync -Start 0 -Weight 2
        if ($Options.OfflineDir) {
            Install-AleOfflineBundle -Plan $Options -Sync $Sync -Start 0 -Weight 85
        } else {
            $stoppedSidecar = Stop-AleSidecar -ConfigDir $Options.ConfigDir
            $stoppedViewer = Stop-AleViewer
            if ($stoppedSidecar -gt 0 -or $stoppedViewer -gt 0) {
                Add-AleLog $Sync ('  安装前已停止运行中的进程：侧车 {0} 个，渲染窗口 {1} 个' -f $stoppedSidecar, $stoppedViewer)
                Start-Sleep -Milliseconds 400
            }
            Install-AlePython -Plan $Options -Sync $Sync -Start 2 -Weight 8
            Install-AleWheels -Plan $Options -Sync $Sync -Start 10 -Weight 20
            Install-AleModel -Plan $Options -Sync $Sync -Start 30 -Weight 55
            Install-AleServer -Plan $Options -Sync $Sync -Start 85 -Weight 2
        }
        Install-AleAddon -Plan $Options -Sync $Sync -Start 87 -Weight 5
        Install-AleViewer -Plan $Options -Sync $Sync -Start 92 -Weight 3
        Update-AleConfig -Plan $Options -Sync $Sync -Start 95 -Weight 2
        Write-AleConsent -Plan $Options -Sync $Sync -Start 97 -Weight 1
        Save-AleApiKey -Plan $Options -Sync $Sync -Start 98 -Weight 1
        Test-AleVoiceService -Plan $Options -Sync $Sync -Start 99 -Weight 1
        Write-AleUninstaller -Plan $Options -Sync $Sync

        Add-AleStatus $Sync '安装完成'
        Add-AleLog $Sync '全部步骤已完成。'
        Add-AleLog $Sync ('  插件目录：{0}' -f $Options.AddonTarget)
        Add-AleLog $Sync ('  语音服务：{0}' -f $Options.SttDir)
        Add-AleLog $Sync ('  配置文件：{0}' -f $Options.ConfigPath)
        Add-AleLog $Sync ('  同意记录：{0}' -f $Options.ConsentPath)
        Add-AleProgress $Sync 100 '安装完成'
        $Sync.Success = $true
    } catch [System.OperationCanceledException] {
        $Sync.Success = $false
        $Sync.Cancelled = $true
        $Sync.Error = $_.Exception.Message
        Add-AleLog $Sync ('安装已取消：{0}' -f $_.Exception.Message)
    } catch {
        $Sync.Success = $false
        $Sync.Error = $_.Exception.Message
        Add-AleLog $Sync ('安装失败：{0}' -f $_.Exception.Message)
        Add-AleLog $Sync ('详细信息：{0}' -f $_.ScriptStackTrace)
        try { Add-AleLog $Sync ('日志文件：{0}' -f $script:AleLogFile) } catch { }
    } finally {
        $Sync.Done = $true
    }
}

# ---------------------------------------------------------------------------
# 预检（DryRun / Check）
# ---------------------------------------------------------------------------

$script:LicenseFallbackText = @'
Ale AI 助手（NVDA 插件）使用协议与隐私说明

一、软件说明
Ale AI 助手是运行在 NVDA 屏幕阅读器中的 AI 助手插件，支持对话、控件树导航、
屏幕截图、文件搜索，以及基于本机 Python 3.12 与 sherpa-onnx 的本地语音识别。
插件本身不包含语音识别模型，模型与依赖在安装时下载到当前用户的 NVDA 配置目录。

二、数据处理
1. 语音识别在本机完成，录音与识别结果不会上传给安装程序作者。
2. 只有在你主动提问或使用截图类工具时，截图与问题文本才会发送给你配置的模型服务商。
3. API Key 保存在本机（%USERPROFILE%\.ale-ai\key.txt 或 NVDA 配置目录），不会写入日志。
4. 安装程序优先从国内镜像（npmmirror、清华 PyPI、hf-mirror）下载运行时与模型文件，失败时才回退到官方源。

三、可选的信息收集（默认全部关闭）
1. 匿名使用统计：只记录功能被使用的次数，不包含屏幕内容、语音、按键或对话文字。
2. 崩溃报告：出错时上传错误堆栈和版本号，不包含截图、语音或文件内容。
3. 回答质量评分：只上传“有用/无用”的评分和模型名，不包含问题和回答正文。

四、你的权利
你可以随时在设置里关闭任何一项，或撤回全部同意；不同意本协议可以退出安装，
安装程序不会写入任何文件。

五、第三方组件
sherpa-onnx（Apache-2.0）、PyAudio（MIT）、NVDA 用户指南文本（GPLv2）。
本插件为 NVDA 的衍生作品，按 GPLv2 或更高版本发布。

六、免责声明
本软件按“现状”提供。AI 生成的回答可能不准确，涉及重要信息时请自行核实。
'@

function Write-AleDry {
    param([string]$Text = '')
    Write-Host $Text
    [void]$script:DryLines.Add($Text)
}

function Write-AleDryUrl {
    param([string]$Label, [string]$Url, $Result, [string]$Kind = 'required')
    if ($Result.Ok) {
        $size = '大小未知'
        if ($Result.Length -gt 0) { $size = Format-AleSize $Result.Length }
        Write-AleDry ('  [正常] HTTP {0}  {1}  {2}' -f $Result.StatusCode, $size, $Url)
        return $true
    }
    if ($Kind -eq 'required') {
        $script:DryBlocking++
        Write-AleDry ('  [失败] {0}：{1}（{2}）' -f $Label, $Url, $Result.Error)
    } else {
        $script:DryWarnings++
        Write-AleDry ('  [警告] {0}：{1}（{2}）' -f $Label, $Url, $Result.Error)
    }
    return $false
}

function Invoke-AleDryRun {
    param(
        [string]$PayloadRoot,
        [string]$Addon,
        [string]$Server,
        [string]$Python,
        [string]$LogOutput,
        [bool]$StrictMode
    )
    $script:DryLines = New-Object System.Collections.ArrayList
    $script:DryBlocking = 0
    $script:DryWarnings = 0

    Write-AleDry 'Ale AI 助手安装程序：预检模式'
    Write-AleDry '不会下载文件，也不会写入 %APPDATA%。'
    Write-AleDry ''
    Write-AleDry ('时间：{0}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
    Write-AleDry ('PowerShell：{0}，64 位系统：{1}，64 位进程：{2}' -f $PSVersionTable.PSVersion, [Environment]::Is64BitOperatingSystem, [Environment]::Is64BitProcess)
    if (-not [Environment]::Is64BitOperatingSystem) {
        $script:DryBlocking++
        Write-AleDry '  [失败] 本安装程序只支持 64 位 Windows 10/11。'
    }

    Write-AleDry ''
    Write-AleDry 'NVDA 检测（按顺序：%ProgramFiles%\NVDA、注册表 WOW6432Node、注册表 64 位）：'
    $nvda = Find-AleNvda
    if ($null -eq $nvda) {
        $script:DryBlocking++
        Write-AleDry '  [失败] 没有检测到 NVDA。'
        Write-AleDry '  请安装 NVDA 2026.3 或更高版本，启动一次后重试。'
    } else {
        Write-AleDry ('  [正常] {0}（来源：{1}）' -f $nvda.Path, $nvda.Source)
        $running = @(Get-Process -Name 'nvda' -ErrorAction SilentlyContinue).Count -gt 0
        if ($running) {
            Write-AleDry '  注意：NVDA 正在运行。安装会替换插件，需要重启 NVDA 后生效。'
        }
    }

    Write-AleDry ''
    Write-AleDry '安装包：'
    $plan = New-AleInstallPlan -PayloadRoot $PayloadRoot -Addon $Addon -Server $Server -Python $Python
    if (-not $plan.AddonSource -or -not (Test-Path -LiteralPath $plan.AddonSource -PathType Leaf)) {
        $script:DryBlocking++
        Write-AleDry '  [失败] 没有找到 .nvda-addon。请先运行 build.ps1 构建，或把 aleAI.nvda-addon 放在安装程序目录。'
    } else {
        $check = Test-AleAddonPackage -Path $plan.AddonSource
        $size = Format-AleSize (Get-Item -LiteralPath $plan.AddonSource).Length
        if ($check.Ok) {
            Write-AleDry ('  [正常] {0}（{1}，{2} 个条目，manifest.ini 与插件入口正常）' -f $plan.AddonSource, $size, $check.Entries)
        } else {
            $script:DryBlocking++
            Write-AleDry ('  [失败] {0}：{1}' -f $plan.AddonSource, $check.Error)
        }
    }
    if (-not $plan.ServerSource -or -not (Test-Path -LiteralPath $plan.ServerSource -PathType Leaf)) {
        $script:DryBlocking++
        Write-AleDry '  [失败] 没有找到 server.py（语音服务脚本）。'
    } else {
        Write-AleDry ('  [正常] server.py：{0}（{1}）' -f $plan.ServerSource, (Format-AleSize (Get-Item -LiteralPath $plan.ServerSource).Length))
    }
    if (Test-Path -LiteralPath $plan.LicensePath -PathType Leaf) {
        Write-AleDry ('  [正常] 协议文本：{0}（{1}）' -f $plan.LicensePath, (Format-AleSize (Get-Item -LiteralPath $plan.LicensePath).Length))
    } else {
        $script:DryWarnings++
        Write-AleDry '  [警告] 没有找到 LICENSE.txt，将使用内置协议文本。'
    }
    $icon = Join-Path $plan.PayloadRoot 'aleai.ico'
    if (-not (Test-Path -LiteralPath $icon)) {
        $icon = Join-Path (Split-Path -Parent $plan.PayloadRoot) 'installer\assets\aleai.ico'
    }
    if (Test-Path -LiteralPath $icon -PathType Leaf) {
        Write-AleDry ('  [正常] 图标：{0}' -f $icon)
    } else {
        Write-AleDry '  [提示] 没有图标文件，窗口使用默认图标。'
    }

    Write-AleDry ''
    Write-AleDry '目标路径：'
    foreach ($entry in @(
            @{ Label = '配置目录'; Path = $plan.ConfigDir },
            @{ Label = '语音依赖'; Path = $plan.VendorDir },
            @{ Label = '语音模型'; Path = $plan.ModelDir },
            @{ Label = 'Python'; Path = $plan.PythonDir },
            @{ Label = '语音服务'; Path = $plan.ServerDest },
            @{ Label = 'NVDA 插件'; Path = $plan.AddonTarget },
            @{ Label = '配置文件'; Path = $plan.ConfigPath },
            @{ Label = '同意记录'; Path = $plan.ConsentPath },
            @{ Label = 'API Key'; Path = $plan.KeyPath })) {
        Write-AleDry ('  {0}：{1}' -f $entry.Label, $entry.Path)
    }
    Write-AleDry ('  安装日志：{0}' -f $plan.LogFile)

    Write-AleDry ''
    try {
        $root = [System.IO.Path]::GetPathRoot($plan.ConfigDir)
        $drive = New-Object System.IO.DriveInfo($root)
        $free = $drive.AvailableFreeSpace
        Write-AleDry ('磁盘：{0} 可用 {1:N1} GB（预计需要约 0.75 GB）' -f $root, ($free / 1GB))
        if ($free -lt 800MB) {
            $script:DryWarnings++
            Write-AleDry '  [警告] 可用空间可能不足 800 MB。'
        }
    } catch {
        $script:DryWarnings++
        Write-AleDry ('  [警告] 无法读取磁盘空间：{0}' -f $_.Exception.Message)
    }

    Write-AleDry ''
    Write-AleDry ('代理：{0}' -f (Get-AleProxyDisplay))
    $savedKey = Get-AleSavedKey
    if ($savedKey) {
        Write-AleDry ('API Key：已在 {0} 找到（长度 {1}，内容不显示）' -f $plan.KeyPath, $savedKey.Length)
    } else {
        Write-AleDry ('API Key：{0} 不存在，可在向导里填写或点“稍后填写”。' -f $plan.KeyPath)
    }

    Write-AleDry ''
    Write-AleDry 'URL 检查（HEAD，失败时用 Range GET 兜底）：'
    $pythonUrls = @(
        ('https://mirrors.tuna.tsinghua.edu.cn/python/{0}/python-{0}-embed-amd64.zip' -f $plan.PythonVersion),
        ('https://registry.npmmirror.com/-/binary/python/{0}/python-{0}-embed-amd64.zip' -f $plan.PythonVersion),
        ('https://www.python.org/ftp/python/{0}/python-{0}-embed-amd64.zip' -f $plan.PythonVersion)
    )
    foreach ($u in $pythonUrls) { $r = Test-AleUrl -Url $u -TimeoutSec 25; [void](Write-AleDryUrl -Label 'Python 3.12' -Url $u -Result $r -Kind 'required') }

    $wheelPlan = @()
    try {
        $wheelPlan = @(Resolve-AleWheelPlan -Names $script:AleWheelSpecs)
        foreach ($wheel in $wheelPlan) {
            if (-not $wheel.Ok) {
                $script:DryBlocking++
                Write-AleDry ('  [失败] {0}：{1}' -f $wheel.Name, $wheel.Error)
                continue
            }
            $wheelResult = Test-AleUrl -Url $wheel.Url -TimeoutSec 25
            if ($wheelResult.Ok) {
                Write-AleDry ('  [正常] HTTP {0}  {1}  {2} {3}（{4}）' -f $wheelResult.StatusCode, (Format-AleSize $wheel.Size), $wheel.Name, $wheel.Version, $wheel.File)
            } else {
                $script:DryBlocking++
                Write-AleDry ('  [失败] {0} wheel：{1}（{2}）' -f $wheel.Name, $wheel.Url, $wheelResult.Error)
            }
        }
    } catch {
        $script:DryBlocking++
        Write-AleDry ('  [失败] 无法访问 PyPI JSON API：{0}' -f $_.Exception.Message)
    }

    $mirrorUrl = 'https://hf-mirror.com/csukuangfj/{0}/resolve/main' -f $script:ModelFolderName
    $baseUrl = 'https://huggingface.co/csukuangfj/{0}/resolve/main' -f $script:ModelFolderName
    foreach ($resource in @(
            @{ Label = '模型 model.int8.onnx'; Primary = ($baseUrl + '/model.int8.onnx'); Mirror = ($mirrorUrl + '/model.int8.onnx'); Min = $script:MinModelBytes },
            @{ Label = '词表 tokens.txt'; Primary = ($baseUrl + '/tokens.txt'); Mirror = ($mirrorUrl + '/tokens.txt'); Min = $script:MinTokensBytes })) {
        $primary = Test-AleUrl -Url $resource.Primary -TimeoutSec 15
        if ($primary.Ok) {
            Write-AleDry ('  [正常] HTTP {0}  {1}  {2}' -f $primary.StatusCode, (Format-AleSize $primary.Length), $resource.Primary)
            continue
        }
        Write-AleDry ('  [警告] Hugging Face 主地址不可达：{0}（{1}）' -f $resource.Primary, $primary.Error)
        $script:DryWarnings++
        $mirror = Test-AleUrl -Url $resource.Mirror -TimeoutSec 20
        if ($mirror.Ok) {
            Write-AleDry ('  [正常] 镜像可用：HTTP {0}  {1}  {2}' -f $mirror.StatusCode, (Format-AleSize $mirror.Length), $resource.Mirror)
            if ($mirror.Length -gt 0 -and $mirror.Length -lt $resource.Min) {
                $script:DryWarnings++
                Write-AleDry '  [警告] 镜像返回的文件大小低于预期，下载时会再次校验。'
            }
        } else {
            $script:DryBlocking++
            Write-AleDry ('  [失败] 主地址与镜像都不可达：{0}' -f $resource.Mirror)
        }
    }

    Write-AleDry ''
    Write-AleDry '配置写入（保留 config.json 中的其他键）：'
    Write-AleDry ('  voice.stt_provider = "local"')
    Write-AleDry ('  voice.local_python = "{0}"' -f $plan.PythonExe)
    Write-AleDry ('  voice.local_server = "{0}"' -f $plan.ServerDest)
    if (Test-Path -LiteralPath $plan.ConfigPath -PathType Leaf) {
        try {
            $existing = ConvertTo-AleHashtable (ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($plan.ConfigPath, [System.Text.Encoding]::UTF8)))
            $topKeys = @($existing.Keys).Count
            $voiceState = '不存在'
            if ($existing.ContainsKey('voice') -and $existing['voice'] -is [hashtable]) { $voiceState = '存在' }
            Write-AleDry ('  现有配置文件：{0}（{1} 个顶层键，voice 段{2}；不会显示其中的密钥）' -f $plan.ConfigPath, $topKeys, $voiceState)
        } catch {
            $script:DryWarnings++
            Write-AleDry ('  [警告] 现有 config.json 无法解析，正式安装时会先备份：{0}' -f $_.Exception.Message)
        }
    } else {
        Write-AleDry '  现有配置文件：不存在，将创建最小配置。'
    }

    Write-AleDry ''
    Write-AleDry '同意记录预览（实际值来自向导勾选，默认全部 false）：'
    $consentPreview = [ordered]@{
        version = 1
        accepted_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
        telemetry = [ordered]@{
            usage_stats = $false
            crash_reports = $false
            model_feedback = $false
        }
    }
    foreach ($line in @((ConvertTo-Json -InputObject $consentPreview -Depth 5) -split "`r?`n")) {
        Write-AleDry ('  ' + $line)
    }

    Write-AleDry ''
    $summary = '结论：检查全部通过，可以安装。'
    $exitCode = 0
    if ($script:DryBlocking -gt 0) {
        $summary = ('结论：存在 {0} 个阻塞问题，暂时无法安装。' -f $script:DryBlocking)
        $exitCode = 1
    } elseif ($script:DryWarnings -gt 0) {
        $summary = ('结论：可以安装，有 {0} 个警告（通常是网络地址不稳定，下载时会重试或改用镜像）。' -f $script:DryWarnings)
        if ($StrictMode) { $exitCode = 1 }
    }
    Write-AleDry $summary
    if ($LogOutput) {
        try {
            Write-AleTextFile -Path $LogOutput -Text (($script:DryLines -join "`r`n") + "`r`n")
            Write-Host ('预检日志已写入：{0}' -f $LogOutput)
        } catch {
            Write-Host ('无法写入预检日志：{0}' -f $_.Exception.Message)
        }
    }
    return $exitCode
}

if ($AsLibrary) { return }

# ---------------------------------------------------------------------------
# WPF 安装向导
# ---------------------------------------------------------------------------

$script:WizardXaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Ale AI 助手安装程序"
        Width="860" Height="660" MinWidth="720" MinHeight="560"
        WindowStartupLocation="CenterScreen"
        Background="#F5F7FA"
        FontFamily="Microsoft YaHei UI" FontSize="14"
        UseLayoutRounding="True" SnapsToDevicePixels="True"
        AutomationProperties.Name="Ale AI 助手安装程序">
  <Grid>
    <Grid.RowDefinitions>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="*"/>
    </Grid.RowDefinitions>
    <Border Grid.Row="0" Background="#1F3A5F" Padding="28,20">
      <StackPanel>
        <TextBlock Text="Ale AI 助手" Foreground="#FFFFFF" FontSize="26" FontWeight="SemiBold"
                   AutomationProperties.Name="Ale AI 助手"/>
        <TextBlock x:Name="HeaderSubtitle" Text="安装程序" Foreground="#D8E2F0" FontSize="14" Margin="0,6,0,0"/>
      </StackPanel>
    </Border>
    <Grid Grid.Row="1" Margin="32,22,32,22">
      <Grid x:Name="PageWelcome" Visibility="Visible">
        <Grid.RowDefinitions>
          <RowDefinition Height="*"/>
          <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>
        <StackPanel Grid.Row="0">
          <TextBlock Text="欢迎使用 Ale AI 助手" FontSize="22" FontWeight="SemiBold" Foreground="#1F3A5F"
                     AutomationProperties.Name="欢迎使用 Ale AI 助手"/>
          <TextBlock Margin="0,14,0,0" TextWrapping="Wrap" LineHeight="26"
                     Text="Ale AI 助手是运行在 NVDA 里的 AI 助手，支持本地语音识别、控件树导航、屏幕截图与文件搜索。安装程序会准备本地语音服务，并安装 NVDA 插件。"/>
          <Border Background="#FFFFFF" BorderBrush="#DCE2EA" BorderThickness="1" CornerRadius="8" Padding="18" Margin="0,20,0,0">
            <StackPanel>
              <TextBlock Text="环境检查" FontWeight="SemiBold" FontSize="16"/>
              <TextBlock x:Name="NvdaStatusText" Margin="0,10,0,0" TextWrapping="Wrap"
                         AutomationProperties.Name="NVDA 检测结果"/>
              <TextBlock x:Name="DiskStatusText" Margin="0,8,0,0" TextWrapping="Wrap"
                         AutomationProperties.Name="磁盘空间检查结果"/>
              <TextBlock x:Name="ProxyStatusText" Margin="0,8,0,0" TextWrapping="Wrap"
                         AutomationProperties.Name="代理设置检查结果"/>
            </StackPanel>
          </Border>
          <TextBlock Margin="0,18,0,0" TextWrapping="Wrap" LineHeight="26"
                     Text="安装只写入当前用户的 NVDA 配置目录，不需要管理员权限，也不会重启 NVDA。"/>
        </StackPanel>
        <DockPanel Grid.Row="1" Margin="0,20,0,0" LastChildFill="False">
          <Button x:Name="BtnWelcomeClose" Content="退出" Width="110" Height="38" DockPanel.Dock="Right"
                  Margin="10,0,0,0" TabIndex="1" AutomationProperties.Name="退出安装"/>
          <Button x:Name="BtnWelcomeNext" Content="下一步" Width="130" Height="38" DockPanel.Dock="Right"
                  IsDefault="True" TabIndex="0" AutomationProperties.Name="下一步"/>
        </DockPanel>
      </Grid>

      <Grid x:Name="PageLicense" Visibility="Collapsed">
        <Grid.RowDefinitions>
          <RowDefinition Height="Auto"/>
          <RowDefinition Height="*"/>
          <RowDefinition Height="Auto"/>
          <RowDefinition Height="Auto"/>
          <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>
        <TextBlock Grid.Row="0" Text="使用协议与隐私选项" FontSize="22" FontWeight="SemiBold" Foreground="#1F3A5F"
                   AutomationProperties.Name="使用协议与隐私选项"/>
        <TextBox x:Name="LicenseText" Grid.Row="1" Margin="0,14,0,0" IsReadOnly="True" AcceptsReturn="True"
                 TextWrapping="Wrap" VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled"
                 BorderBrush="#DCE2EA" Background="#FFFFFF" Padding="12" TabIndex="0"
                 AutomationProperties.Name="使用协议内容"
                 AutomationProperties.HelpText="使用方向键、PageDown 或鼠标滚轮阅读协议。"/>
        <StackPanel Grid.Row="2" Margin="0,14,0,0">
          <TextBlock Text="可选的信息收集（默认全部关闭）" FontWeight="SemiBold" FontSize="15"/>
          <CheckBox x:Name="ChkUsage" Content="匿名使用统计" Margin="0,10,0,0" TabIndex="1"
                    AutomationProperties.Name="匿名使用统计"
                    AutomationProperties.HelpText="只记录功能被使用的次数，不包含屏幕内容、语音、按键或对话文字。"/>
          <CheckBox x:Name="ChkCrash" Content="崩溃报告" Margin="0,8,0,0" TabIndex="2"
                    AutomationProperties.Name="崩溃报告"
                    AutomationProperties.HelpText="出错时上传错误堆栈和版本号，不包含截图、语音或文件内容。"/>
          <CheckBox x:Name="ChkFeedback" Content="回答质量评分" Margin="0,8,0,0" TabIndex="3"
                    AutomationProperties.Name="回答质量评分"
                    AutomationProperties.HelpText="只上传有用或无用的评分和模型名，不包含问题和回答正文。"/>
          <TextBlock Margin="0,10,0,0" TextWrapping="Wrap" Foreground="#4A5568" LineHeight="24"
                     Text="三项均为可选，默认不勾选；安装后可以随时在 NVDA 设置里修改或撤回。"/>
        </StackPanel>
        <CheckBox x:Name="ChkAgree" Grid.Row="3" Content="我已阅读并同意" Margin="0,16,0,0" FontWeight="SemiBold"
                  TabIndex="4" AutomationProperties.Name="我已阅读并同意"
                  AutomationProperties.HelpText="必须勾选才能继续安装。"/>
        <DockPanel Grid.Row="4" Margin="0,18,0,0" LastChildFill="False">
          <Button x:Name="BtnLicenseClose" Content="退出" Width="110" Height="38" DockPanel.Dock="Right"
                  Margin="10,0,0,0" TabIndex="7" AutomationProperties.Name="退出安装"/>
          <Button x:Name="BtnLicenseNext" Content="下一步" Width="130" Height="38" DockPanel.Dock="Right"
                  IsEnabled="False" TabIndex="6" AutomationProperties.Name="下一步"/>
          <Button x:Name="BtnLicenseBack" Content="上一步" Width="110" Height="38" DockPanel.Dock="Right"
                  Margin="0,0,10,0" TabIndex="5" AutomationProperties.Name="上一步"/>
        </DockPanel>
      </Grid>

      <Grid x:Name="PageKey" Visibility="Collapsed">
        <Grid.RowDefinitions>
          <RowDefinition Height="*"/>
          <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>
        <StackPanel Grid.Row="0">
          <TextBlock Text="API Key" FontSize="22" FontWeight="SemiBold" Foreground="#1F3A5F"
                     AutomationProperties.Name="API Key"/>
          <TextBlock Margin="0,14,0,0" TextWrapping="Wrap" LineHeight="26"
                     Text="Ale AI 需要一个 OpenAI 兼容服务的 API Key。现在填写会保存到本机 %USERPROFILE%\.ale-ai\key.txt；也可以留空，稍后在 NVDA 设置里填写。"/>
          <TextBlock Text="API Key（可留空）" Margin="0,20,0,6" FontWeight="SemiBold"/>
          <TextBox x:Name="TxtApiKey" Height="38" VerticalContentAlignment="Center" Padding="8,0" TabIndex="0"
                   AutomationProperties.Name="API Key"
                   AutomationProperties.HelpText="粘贴 API Key，或勾选稍后填写。"/>
          <CheckBox x:Name="ChkLater" Content="稍后填写" Margin="0,12,0,0" TabIndex="1"
                    AutomationProperties.Name="稍后填写"
                    AutomationProperties.HelpText="勾选后不保存 Key，安装完成后可在 NVDA 设置里填写。"/>
          <Border Background="#FFFFFF" BorderBrush="#DCE2EA" BorderThickness="1" CornerRadius="8" Padding="16" Margin="0,20,0,0">
            <StackPanel>
              <TextBlock Text="密钥安全" FontWeight="SemiBold"/>
              <TextBlock Margin="0,8,0,0" TextWrapping="Wrap" LineHeight="24"
                         Text="Key 只保存在本机，不会发送给安装程序作者，也不会写入日志。安装过程中只从 python.org、PyPI 和 Hugging Face（或镜像）下载运行时与模型。"/>
            </StackPanel>
          </Border>
          <TextBlock x:Name="KeyHint" Margin="0,12,0,0" TextWrapping="Wrap" Foreground="#4A5568"
                     AutomationProperties.Name="API Key 提示"/>
        </StackPanel>
        <DockPanel Grid.Row="1" Margin="0,18,0,0" LastChildFill="False">
          <Button x:Name="BtnKeyClose" Content="退出" Width="110" Height="38" DockPanel.Dock="Right"
                  Margin="10,0,0,0" TabIndex="4" AutomationProperties.Name="退出安装"/>
          <Button x:Name="BtnKeyStart" Content="开始安装" Width="130" Height="38" DockPanel.Dock="Right"
                  IsDefault="True" TabIndex="3" AutomationProperties.Name="开始安装"/>
          <Button x:Name="BtnKeyBack" Content="上一步" Width="110" Height="38" DockPanel.Dock="Right"
                  Margin="0,0,10,0" TabIndex="2" AutomationProperties.Name="上一步"/>
        </DockPanel>
      </Grid>

      <Grid x:Name="PageProgress" Visibility="Collapsed">
        <Grid.RowDefinitions>
          <RowDefinition Height="Auto"/>
          <RowDefinition Height="Auto"/>
          <RowDefinition Height="Auto"/>
          <RowDefinition Height="*"/>
          <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>
        <TextBlock Grid.Row="0" Text="正在安装" FontSize="22" FontWeight="SemiBold" Foreground="#1F3A5F"
                   AutomationProperties.Name="正在安装"/>
        <TextBlock x:Name="ProgressStatus" Grid.Row="1" Margin="0,10,0,0" TextWrapping="Wrap"
                   AutomationProperties.Name="安装状态" AutomationProperties.LiveSetting="Polite"/>
        <ProgressBar x:Name="InstallProgress" Grid.Row="2" Height="22" Minimum="0" Maximum="100" Margin="0,14,0,0"
                     AutomationProperties.Name="安装进度"/>
        <Grid Grid.Row="3" Margin="0,16,0,0">
          <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
          </Grid.RowDefinitions>
          <TextBlock Grid.Row="0" Text="安装日志（可滚动阅读）" FontWeight="SemiBold" Margin="0,0,0,6"/>
          <TextBox x:Name="LogBox" Grid.Row="1" IsReadOnly="True" AcceptsReturn="True" TextWrapping="NoWrap"
                   VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Auto"
                   FontFamily="Consolas" FontSize="12" Background="#FFFFFF" BorderBrush="#DCE2EA" Padding="10"
                   AutomationProperties.Name="安装日志"/>
        </Grid>
        <DockPanel Grid.Row="4" Margin="0,18,0,0" LastChildFill="False">
          <Button x:Name="BtnCancel" Content="取消" Width="110" Height="38" DockPanel.Dock="Right"
                  TabIndex="0" AutomationProperties.Name="取消安装"/>
        </DockPanel>
      </Grid>

      <Grid x:Name="PageFinish" Visibility="Collapsed">
        <Grid.RowDefinitions>
          <RowDefinition Height="*"/>
          <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>
        <StackPanel Grid.Row="0">
          <TextBlock Text="安装完成" FontSize="22" FontWeight="SemiBold" Foreground="#1F3A5F"
                     AutomationProperties.Name="安装完成"/>
          <TextBlock x:Name="FinishText" Margin="0,16,0,0" TextWrapping="Wrap" LineHeight="26"
                     AutomationProperties.Name="安装结果"/>
          <Border Background="#FFFFFF" BorderBrush="#DCE2EA" BorderThickness="1" CornerRadius="8" Padding="16" Margin="0,20,0,0">
            <StackPanel>
              <TextBlock Text="下一步" FontWeight="SemiBold"/>
              <TextBlock Margin="0,8,0,0" TextWrapping="Wrap" LineHeight="26"
                         Text="点击“启动 NVDA”。如果 NVDA 正在运行，安装程序会请求重启，以便加载新插件。首次使用时会显示使用协议。"/>
            </StackPanel>
          </Border>
          <TextBlock x:Name="LaunchStatus" Margin="0,14,0,0" TextWrapping="Wrap" Foreground="#2F855A"
                     AutomationProperties.Name="启动状态" AutomationProperties.LiveSetting="Polite"/>
        </StackPanel>
        <DockPanel Grid.Row="1" Margin="0,18,0,0" LastChildFill="False">
          <Button x:Name="BtnFinishClose" Content="关闭" Width="110" Height="38" DockPanel.Dock="Right"
                  Margin="10,0,0,0" TabIndex="1" AutomationProperties.Name="关闭"/>
          <Button x:Name="BtnLaunch" Content="启动 NVDA" Width="140" Height="38" DockPanel.Dock="Right"
                  IsDefault="True" TabIndex="0" AutomationProperties.Name="启动 NVDA"/>
        </DockPanel>
      </Grid>

      <Grid x:Name="PageError" Visibility="Collapsed">
        <Grid.RowDefinitions>
          <RowDefinition Height="*"/>
          <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>
        <StackPanel Grid.Row="0">
          <TextBlock x:Name="ErrorTitle" Text="无法继续安装" FontSize="22" FontWeight="SemiBold" Foreground="#9B2C2C"
                     AutomationProperties.Name="错误标题"/>
          <TextBlock x:Name="ErrorText" Margin="0,16,0,0" TextWrapping="Wrap" LineHeight="26"
                     AutomationProperties.Name="错误信息"/>
          <TextBlock x:Name="ErrorHint" Margin="0,14,0,0" TextWrapping="Wrap" LineHeight="24" Foreground="#4A5568"/>
        </StackPanel>
        <DockPanel Grid.Row="1" Margin="0,18,0,0" LastChildFill="False">
          <Button x:Name="BtnErrorClose" Content="退出" Width="110" Height="38" DockPanel.Dock="Right"
                  IsDefault="True" TabIndex="0" AutomationProperties.Name="退出"/>
        </DockPanel>
      </Grid>
    </Grid>
  </Grid>
</Window>
'@

function Raise-AleLiveRegion {
    param($Element)
    try {
        $peer = [System.Windows.Automation.Peers.UIElementAutomationPeer]::FromElement($Element)
        if ($null -eq $peer) {
            $peer = [System.Windows.Automation.Peers.UIElementAutomationPeer]::CreatePeerForElement($Element)
        }
        if ($peer) {
            $peer.RaiseAutomationEvent([System.Windows.Automation.Peers.AutomationEvents]::LiveRegionChanged)
        }
    } catch { }
}

function Show-AlePage {
    param([string]$Name, [string]$Subtitle)
    foreach ($key in $script:Pages.Keys) {
        $script:Pages[$key].Visibility = [System.Windows.Visibility]::Collapsed
    }
    if (-not $script:Pages.ContainsKey($Name)) { throw ('未知页面：{0}' -f $Name) }
    $script:Pages[$Name].Visibility = [System.Windows.Visibility]::Visible
    $script:HeaderSubtitle.Text = $Subtitle
    foreach ($key in $script:DefaultButtons.Keys) {
        $button = $script:DefaultButtons[$key]
        if ($button) { $button.IsDefault = $false }
    }
    $defaultButton = $script:DefaultButtons[$Name]
    if ($defaultButton -and $defaultButton.IsEnabled) { $defaultButton.IsDefault = $true }
    switch ($Name) {
        'Welcome' { $script:BtnWelcomeNext.Focus() | Out-Null }
        'License' { $script:LicenseText.Focus() | Out-Null }
        'Key' { $script:TxtApiKey.Focus() | Out-Null }
        'Progress' { $script:BtnCancel.Focus() | Out-Null }
        'Finish' { $script:BtnLaunch.Focus() | Out-Null }
        'Error' { $script:BtnErrorClose.Focus() | Out-Null }
    }
}

function New-AleSyncState {
    $queue = [System.Collections.Queue]::Synchronized((New-Object System.Collections.Queue))
    return [hashtable]::Synchronized(@{
        Queue = $queue
        Done = $false
        Success = $false
        Cancelled = $false
        Error = ''
        Cancel = $false
    })
}

function Start-AleInstallWorker {
    param($Options, $Sync)
    $workerScript = @'
param($ScriptPath, $Sync, $Options)
. $ScriptPath -AsLibrary
Invoke-AleInstall -Sync $Sync -Options $Options
'@
    $runspace = [runspacefactory]::CreateRunspace()
    $runspace.ApartmentState = [System.Threading.ApartmentState]::MTA
    $runspace.ThreadOptions = [System.Management.Automation.Runspaces.PSThreadOptions]::ReuseThread
    $runspace.Open()
    $powerShell = [powershell]::Create()
    $powerShell.Runspace = $runspace
    [void]$powerShell.AddScript($workerScript).AddArgument($script:ScriptPath).AddArgument($Sync).AddArgument($Options)
    $handle = $powerShell.BeginInvoke()
    $script:Worker = @{ PS = $powerShell; Handle = $handle; Runspace = $runspace }
}

function Stop-AleWorker {
    if (-not $script:Worker) { return }
    try { $script:Worker.PS.Stop() } catch { }
    try { $script:Worker.PS.Dispose() } catch { }
    try { $script:Worker.Runspace.Close() } catch { }
    try { $script:Worker.Runspace.Dispose() } catch { }
    $script:Worker = $null
}

function Update-AleUi {
    $sync = $script:Sync
    if (-not $sync) { return }
    $appendLog = $false
    $processed = 0
    while ($sync.Queue.Count -gt 0 -and $processed -lt 300) {
        $item = $sync.Queue.Dequeue()
        $processed++
        switch ([string]$item.Kind) {
            'log' {
                $script:LogBox.AppendText([string]$item.Text + "`r`n")
                $appendLog = $true
            }
            'progress' {
                $script:InstallProgress.Value = [double]$item.Value
                $script:ProgressStatus.Text = [string]$item.Text
            }
            'status' {
                $script:ProgressStatus.Text = [string]$item.Text
                Raise-AleLiveRegion $script:ProgressStatus
            }
        }
    }
    if ($appendLog) { $script:LogBox.ScrollToEnd() }
    if ($sync.Done) {
        $script:UiTimer.Stop()
        Complete-AleInstallUi
    }
}

function Complete-AleInstallUi {
    $script:Installing = $false
    $sync = $script:Sync
    if ($sync.Success) {
        $installedVersion = Get-AleAddonVersion -Path $script:BasePlan.AddonTarget
        if (-not $installedVersion) { $installedVersion = '未知' }
        $script:FinishText.Text = ("插件已更新到 {0}：`r`n{1}`r`n`r`n本地语音服务目录：`r`n{2}`r`n`r`n必须重启 NVDA 才会加载新版本；配置、API Key 和聊天记录已保留。" -f $installedVersion, $script:BasePlan.AddonTarget, $script:BasePlan.SttDir)
        $running = @(Get-Process -Name 'nvda' -ErrorAction SilentlyContinue).Count -gt 0
        if ($running) {
            $script:BtnLaunch.Content = '重启 NVDA 使更新生效'
        } else {
            $script:BtnLaunch.Content = '启动 NVDA'
        }
        $script:BtnLaunch.IsEnabled = $true
        Show-AlePage 'Finish' '安装完成'
        $script:LaunchStatus.Text = ''
        $script:InstallProgress.Value = 100
        try { Raise-AleLiveRegion $script:FinishText } catch { }
        try { $script:BtnLaunch.Focus() | Out-Null } catch { }
        if ($running) {
            try {
                $choice = [System.Windows.MessageBox]::Show(
                    '插件已更新，必须重启 NVDA 才会加载新版本。现在重启 NVDA 吗？',
                    'Ale AI 安装完成',
                    [System.Windows.MessageBoxButton]::YesNo,
                    [System.Windows.MessageBoxImage]::Question)
                if ($choice -eq [System.Windows.MessageBoxResult]::Yes) {
                    Start-Process -FilePath $script:NvdaPath -ArgumentList '-r' | Out-Null
                    $script:LaunchStatus.Text = '已请求重启 NVDA，稍等几秒即可使用新版本。'
                    $script:BtnLaunch.IsEnabled = $false
                    Raise-AleLiveRegion $script:LaunchStatus
                }
            } catch { }
        }
    } elseif ($sync.Cancelled) {
        $script:ErrorTitle.Text = '安装已取消'
        $script:ErrorText.Text = '安装过程已停止。已写入的文件会保留；再次运行安装程序可以继续完成，已完成的步骤会自动跳过。'
        $script:ErrorHint.Text = ('日志文件：{0}' -f $script:BasePlan.LogFile)
        Show-AlePage 'Error' '安装已取消'
    } else {
        $script:ErrorTitle.Text = '安装失败'
        $script:ErrorText.Text = [string]$sync.Error
        $script:ErrorHint.Text = ("详细信息见日志文件：{0}`r`n修复问题后可以重新运行安装程序，已完成的步骤会自动跳过。" -f $script:BasePlan.LogFile)
        Show-AlePage 'Error' '安装失败'
    }
    Stop-AleWorker
}

function Start-AleWizardInstall {
    $telemetry = @{
        usage_stats = [bool]($script:ChkUsage.IsChecked -eq $true)
        crash_reports = [bool]($script:ChkCrash.IsChecked -eq $true)
        model_feedback = [bool]($script:ChkFeedback.IsChecked -eq $true)
    }
    $key = ''
    if (-not ($script:ChkLater.IsChecked -eq $true)) {
        $key = [string]$script:TxtApiKey.Text
        if ($key) { $key = $key.Trim() }
    }
    $options = @{}
    foreach ($name in $script:BasePlan.Keys) { $options[$name] = $script:BasePlan[$name] }
    $options['ApiKey'] = $key
    $options['Telemetry'] = $telemetry

    $script:Sync = New-AleSyncState
    $script:Installing = $true
    $script:InstallProgress.Value = 0
    $script:LogBox.Clear()
    $script:ProgressStatus.Text = '准备开始安装…'
    Show-AlePage 'Progress' '第 4 步：正在安装'
    Add-AleLog $script:Sync '安装程序已启动。'
    try {
        Start-AleInstallWorker -Options $options -Sync $script:Sync
        $script:UiTimer.Start()
    } catch {
        $script:Installing = $false
        $script:ErrorTitle.Text = '无法启动安装'
        $script:ErrorText.Text = $_.Exception.Message
        $script:ErrorHint.Text = '请关闭安装程序后重试。'
        Show-AlePage 'Error' '无法启动安装'
    }
}

function Start-AleWizard {
    param(
        [string]$PayloadRoot,
        [string]$Addon,
        [string]$Server,
        [string]$Python
    )
    if ([System.Threading.Thread]::CurrentThread.ApartmentState -ne [System.Threading.ApartmentState]::STA) {
        $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-STA', '-File', ('"{0}"' -f $script:ScriptPath))
        $process = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -Wait -PassThru
        exit $process.ExitCode
    }

    foreach ($assembly in @('PresentationFramework', 'PresentationCore', 'WindowsBase', 'System.Xaml', 'UIAutomationProvider', 'UIAutomationTypes')) {
        Add-Type -AssemblyName $assembly -ErrorAction Stop
    }
    try {
        Add-Type -Namespace AleNative -Name Dpi -MemberDefinition @'
[DllImport("shcore.dll")] public static extern int SetProcessDpiAwareness(int value);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
'@ -ErrorAction Stop
    } catch { }

    $script:BasePlan = New-AleInstallPlan -PayloadRoot $PayloadRoot -Addon $Addon -Server $Server -Python $Python
    $script:Nvda = Find-AleNvda
    $script:NvdaPath = ''
    if ($script:Nvda) { $script:NvdaPath = $script:Nvda.Path }

    $reader = $null
    try {
        $xml = New-Object System.Xml.XmlDocument
        $xml.LoadXml($script:WizardXaml)
        $reader = New-Object System.Xml.XmlNodeReader($xml)
        $script:Window = [System.Windows.Markup.XamlReader]::Load($reader)
    } catch {
        [System.Windows.MessageBox]::Show(('无法加载安装界面：{0}' -f $_.Exception.Message), $script:AppTitle) | Out-Null
        exit 1
    } finally {
        if ($reader) { $reader.Close() }
    }

    try { [AleNative.Dpi]::SetProcessDpiAwareness(2) | Out-Null } catch { }
    try { [AleNative.Dpi]::SetProcessDPIAware() | Out-Null } catch { }

    $script:HeaderSubtitle = $script:Window.FindName('HeaderSubtitle')
    $script:Pages = @{
        Welcome = $script:Window.FindName('PageWelcome')
        License = $script:Window.FindName('PageLicense')
        Key = $script:Window.FindName('PageKey')
        Progress = $script:Window.FindName('PageProgress')
        Finish = $script:Window.FindName('PageFinish')
        Error = $script:Window.FindName('PageError')
    }
    foreach ($name in @(
            'BtnWelcomeNext', 'BtnWelcomeClose',
            'BtnLicenseBack', 'BtnLicenseNext', 'BtnLicenseClose',
            'BtnKeyBack', 'BtnKeyStart', 'BtnKeyClose',
            'BtnCancel', 'BtnLaunch', 'BtnFinishClose', 'BtnErrorClose',
            'ChkUsage', 'ChkCrash', 'ChkFeedback', 'ChkAgree', 'ChkLater',
            'LicenseText', 'TxtApiKey', 'KeyHint',
            'NvdaStatusText', 'DiskStatusText', 'ProxyStatusText',
            'ProgressStatus', 'InstallProgress', 'LogBox',
            'FinishText', 'LaunchStatus',
            'ErrorTitle', 'ErrorText', 'ErrorHint')) {
        Set-Variable -Name $name -Value ($script:Window.FindName($name)) -Scope Script
    }
    $script:DefaultButtons = @{
        Welcome = $script:BtnWelcomeNext
        License = $script:BtnLicenseNext
        Key = $script:BtnKeyStart
        Progress = $null
        Finish = $script:BtnLaunch
        Error = $script:BtnErrorClose
    }

    $iconPath = Join-Path $script:BasePlan.PayloadRoot 'aleai.ico'
    if (-not (Test-Path -LiteralPath $iconPath -PathType Leaf)) {
        $iconPath = Join-Path $PSScriptRoot 'assets\aleai.ico'
    }
    if (Test-Path -LiteralPath $iconPath -PathType Leaf) {
        try {
            $script:Window.Icon = [System.Windows.Media.Imaging.BitmapFrame]::Create((New-Object System.Uri($iconPath)))
        } catch { }
    }

    $script:UiTimer = New-Object System.Windows.Threading.DispatcherTimer
    $script:UiTimer.Interval = [TimeSpan]::FromMilliseconds(150)
    $script:UiTimer.Add_Tick({ Update-AleUi })

    $script:BtnWelcomeNext.Add_Click({ Show-AlePage 'License' '第 2 步：使用协议与隐私选项' })
    $script:BtnWelcomeClose.Add_Click({ $script:Window.Close() })
    $script:BtnLicenseBack.Add_Click({ Show-AlePage 'Welcome' '第 1 步：欢迎' })
    $script:BtnLicenseClose.Add_Click({ $script:Window.Close() })
    $script:BtnLicenseNext.Add_Click({ Show-AlePage 'Key' '第 3 步：API Key' })
    $script:ChkAgree.Add_Checked({
            $script:BtnLicenseNext.IsEnabled = $true
            $script:BtnLicenseNext.IsDefault = $true
        })
    $script:ChkAgree.Add_Unchecked({
            $script:BtnLicenseNext.IsEnabled = $false
            $script:BtnLicenseNext.IsDefault = $false
        })
    $script:ChkLater.Add_Checked({ $script:TxtApiKey.IsEnabled = $false })
    $script:ChkLater.Add_Unchecked({ $script:TxtApiKey.IsEnabled = $true })
    $script:BtnKeyBack.Add_Click({ Show-AlePage 'License' '第 2 步：使用协议与隐私选项' })
    $script:BtnKeyClose.Add_Click({ $script:Window.Close() })
    $script:BtnKeyStart.Add_Click({ Start-AleWizardInstall })
    $script:BtnCancel.Add_Click({
            if ($script:Sync -and -not $script:Sync.Done) {
                $script:Sync.Cancel = $true
                $script:BtnCancel.IsEnabled = $false
                $script:ProgressStatus.Text = '正在取消，请稍候…'
                Raise-AleLiveRegion $script:ProgressStatus
            }
        })
    $script:BtnFinishClose.Add_Click({ $script:Window.Close() })
    $script:BtnErrorClose.Add_Click({ $script:Window.Close() })
    $script:BtnLaunch.Add_Click({
            try {
                $running = @(Get-Process -Name 'nvda' -ErrorAction SilentlyContinue).Count -gt 0
                if ($running) {
                    Start-Process -FilePath $script:NvdaPath -ArgumentList '-r' | Out-Null
                    $message = 'NVDA 正在运行，已请求重启以加载 Ale AI 助手。'
                } else {
                    Start-Process -FilePath $script:NvdaPath | Out-Null
                    $message = '已启动 NVDA。'
                }
                $script:BtnLaunch.IsEnabled = $false
                $script:LaunchStatus.Text = $message
                Raise-AleLiveRegion $script:LaunchStatus
            } catch {
                $script:LaunchStatus.Text = ('无法启动 NVDA：{0}。请手动启动。' -f $_.Exception.Message)
                Raise-AleLiveRegion $script:LaunchStatus
            }
        })
    $script:Window.Add_Closing({
            param($sender, $eventArgs)
            if ($script:Installing -and $script:Sync -and -not $script:Sync.Done) {
                $eventArgs.Cancel = $true
                $script:ProgressStatus.Text = '安装正在进行。请先点击“取消”，等待停止后再关闭窗口。'
                Raise-AleLiveRegion $script:ProgressStatus
            }
        })

    $script:LicenseText.Text = Get-AleLicenseText -PayloadRoot $script:BasePlan.PayloadRoot
    $script:LicenseText.CaretIndex = 0
    $existingConsent = $null
    if (Test-Path -LiteralPath $script:BasePlan.ConsentPath -PathType Leaf) {
        try {
            $existingConsent = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($script:BasePlan.ConsentPath, [System.Text.Encoding]::UTF8))
        } catch { }
    }
    if ($existingConsent -and $existingConsent.telemetry) {
        $script:ChkUsage.IsChecked = [bool]$existingConsent.telemetry.usage_stats
        $script:ChkCrash.IsChecked = [bool]$existingConsent.telemetry.crash_reports
        $script:ChkFeedback.IsChecked = [bool]$existingConsent.telemetry.model_feedback
    }
    $savedKey = Get-AleSavedKey
    $keySource = '%USERPROFILE%\.ale-ai\key.txt'
    if (-not $savedKey) {
        $savedKey = Get-AleStoredConfigKey -Path $script:BasePlan.ConfigPath
        $keySource = 'config.json'
    }
    if ($savedKey) {
        $script:TxtApiKey.Text = $savedKey
        $script:KeyHint.Text = ('已从 {0} 读取 Key，留空不会覆盖它。' -f $keySource)
    } else {
        $script:KeyHint.Text = '没有找到已保存的 Key，可以留空并勾选“稍后填写”。'
    }

    if ($null -eq $script:Nvda) {
        $script:ErrorTitle.Text = '无法继续安装'
        $script:ErrorText.Text = '没有检测到 NVDA。安装程序没有修改任何文件。'
        $script:ErrorHint.Text = ("已检查：`r`n%ProgramFiles%\NVDA\nvda.exe`r`nHKLM:\SOFTWARE\WOW6432Node\NVDA InstallDir`r`nHKLM:\SOFTWARE\NVDA InstallDir`r`n`r`n请先安装 NVDA 2026.3 或更高版本，启动一次后再运行安装程序。")
        Show-AlePage 'Error' '无法继续'
    } else {
        $script:NvdaStatusText.Text = ('已检测到 NVDA：{0}（来源：{1}）' -f $script:Nvda.Path, $script:Nvda.Source)
        $oldAddonVersion = Get-AleAddonVersion -Path $script:BasePlan.AddonTarget
        $newAddonVersion = Get-AleAddonPackageVersion -Path $script:BasePlan.AddonSource
        if ($oldAddonVersion) {
            $script:NvdaStatusText.Text += ('。已安装插件 {0}，将替换为 {1}；配置、Key 和聊天记录保留。' -f $oldAddonVersion, $newAddonVersion)
        } else {
            $script:NvdaStatusText.Text += ('。未发现已安装插件，将安装 {0}。' -f $newAddonVersion)
        }
        try {
            $driveRoot = [System.IO.Path]::GetPathRoot($script:BasePlan.ConfigDir)
            $drive = New-Object System.IO.DriveInfo($driveRoot)
            $free = $drive.AvailableFreeSpace
            $freeText = '{0:N1} GB' -f ($free / 1GB)
            $script:DiskStatusText.Text = ('磁盘可用空间：{0}（预计需要约 0.75 GB）' -f $freeText)
            if ($free -lt 800MB) {
                $script:DiskStatusText.Text = $script:DiskStatusText.Text + '。空间可能不足。'
            }
        } catch {
            $script:DiskStatusText.Text = '无法读取磁盘可用空间。'
        }
        $proxyRaw = Get-AleProxyRaw -Url 'https://example.com'
        if ($proxyRaw) {
            $script:ProxyStatusText.Text = '已检测到 HTTPS_PROXY，下载时会使用该代理。'
        } else {
            $script:ProxyStatusText.Text = '未设置 HTTP_PROXY/HTTPS_PROXY，将使用系统默认网络设置。'
        }
        Show-AlePage 'Welcome' '第 1 步：欢迎'
    }

    # 在 IExpress 解压目录中运行时隐藏控制台窗口；手动运行时保留，方便排错。
    if ($script:BasePlan.PayloadRoot -match '(?i)\\Temp\\IXP[0-9A-F]+\.TMP$') {
        try {
            $console = [AleNative.Dpi]::GetConsoleWindow()
            if ($console -ne [IntPtr]::Zero) { [AleNative.Dpi]::ShowWindow($console, 0) | Out-Null }
        } catch { }
    }

    try {
        $script:Window.ShowDialog() | Out-Null
    } finally {
        if ($script:UiTimer) { $script:UiTimer.Stop() }
        if ($script:Sync -and -not $script:Sync.Done) { $script:Sync.Cancel = $true }
        Stop-AleWorker
    }
}

# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

Enable-AleTls

$script:PayloadRoot = $PayloadDir
if (-not $script:PayloadRoot) { $script:PayloadRoot = Get-AleScriptRoot }

if ($DryRun -or $Check) {
    $exitCode = Invoke-AleDryRun -PayloadRoot $script:PayloadRoot -Addon $AddonPath -Server $ServerPath `
        -Python $PythonVersion -LogOutput $LogPath -StrictMode ([bool]$Strict)
    exit $exitCode
}

try {
    $startLog = Join-Path ([System.IO.Path]::GetTempPath()) 'AleAI-install-start.log'
    Add-Content -LiteralPath $startLog -Value ('[{0}] 启动安装，负载 {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $script:PayloadRoot) -Encoding UTF8
} catch { }

try {
    Start-AleWizard -PayloadRoot $script:PayloadRoot -Addon $AddonPath -Server $ServerPath -Python $PythonVersion
} catch {
    $crash = Join-Path ([System.IO.Path]::GetTempPath()) 'AleAI-install-crash.log'
    try {
        Add-Content -LiteralPath $crash -Value ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $_.Exception.ToString()) -Encoding UTF8
    } catch { }
    $message = ('安装程序启动失败：{0}`r`n`r`n日志：{1}' -f $_.Exception.Message, $crash)
    try {
        Add-Type -AssemblyName PresentationFramework
        [System.Windows.MessageBox]::Show($message, 'Ale AI 安装失败') | Out-Null
    } catch {
        Write-Host $message
    }
    exit 1
}
