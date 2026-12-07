#requires -Version 5.1
<#
.SYNOPSIS
    用 IExpress 生成 Ale AI 助手自解压安装程序（installer\AleAI-Setup.exe）。

.DESCRIPTION
    1. 检查 install.ps1 语法、addon 包结构、server.py 和 LICENSE.txt。
    2. 在 installer\build\payload 暂存安装脚本、aleAI.nvda-addon、server.py、
       LICENSE.txt 和可选图标。
    3. 生成 IExpress SED 文件，调用 C:\Windows\System32\iexpress.exe /N /Q 编译。
    4. 输出 installer\AleAI-Setup.exe，并尽量用 7-Zip 校验内嵌文件。

    参数：
      -Check          只做检查并生成 SED（写到临时目录），打印 SED 内容，不编译。
      -SkipCompile    完成暂存与 SED 生成，但不调用 IExpress；保留 build 目录。
      -KeepStage      编译成功后仍保留 installer\build。
      -SkipAddonBuild 不重新构建 addon，直接使用仓库里最新的 aleAI-*.nvda-addon。
      -AddonPath      指定要嵌入的 .nvda-addon。
      -IconPath       指定 .ico；默认 installer\assets\aleai.ico。
      -OutFile        指定输出 EXE 路径；默认 installer\AleAI-Setup.exe。

    说明：IExpress 不支持在 SED 中指定自定义 EXE 图标。图标会作为负载文件
    （aleai.ico）嵌入，并由安装向导用作窗口图标；EXE 本身仍显示 IExpress 图标。
#>
[CmdletBinding()]
param(
    [switch]$Check,
    [switch]$SkipCompile,
    [switch]$KeepStage,
    [switch]$SkipAddonBuild,
    [string]$AddonPath = '',
    [string]$IconPath = '',
    [string]$OutFile = ''
)

$ErrorActionPreference = 'Stop'

$script:InstallerDir = $PSScriptRoot
$script:RepoRoot = Split-Path -Parent $script:InstallerDir
$script:InstallScript = Join-Path $script:InstallerDir 'install.ps1'
$script:LicenseFile = Join-Path $script:InstallerDir 'LICENSE.txt'
$script:ServerFile = Join-Path $script:RepoRoot 'stt\server.py'
$script:ServerModules = @(
    (Join-Path $script:RepoRoot 'stt\image_ops.py'),
    (Join-Path $script:RepoRoot 'stt\ocr.py'),
    (Join-Path $script:RepoRoot 'stt\docmd.py'),
    (Join-Path $script:RepoRoot 'stt\pdfdoc.py'),
    (Join-Path $script:RepoRoot 'stt\pdfvision.py'),
    (Join-Path $script:RepoRoot 'stt\pdfworker.py')
)
$script:IExpressPath = Join-Path $env:SystemRoot 'System32\iexpress.exe'
$script:CreatedBuildDir = $false

if (-not $OutFile) { $OutFile = Join-Path $script:InstallerDir 'AleAI-Setup.exe' }

if ($Check) {
    $script:BuildDir = Join-Path ([System.IO.Path]::GetTempPath()) ('ale-installer-check-' + [guid]::NewGuid().ToString('N'))
    $KeepStage = $false
} else {
    $script:BuildDir = Join-Path $script:InstallerDir 'build'
}
if ($SkipCompile) { $KeepStage = $true }

$script:StageDir = Join-Path $script:BuildDir 'payload'
$script:SedPath = Join-Path $script:BuildDir 'AleAI-Setup.sed'

function Write-Step {
    param([string]$Text)
    Write-Host ('==> ' + $Text)
}

function Assert-PowerShellSyntax {
    param([string]$Path)
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$errors) | Out-Null
    if (@($errors).Count -gt 0) {
        $details = (@($errors) | ForEach-Object {
                '  行 {0} 列 {1}：{2}' -f $_.Extent.StartLineNumber, $_.Extent.StartColumnNumber, $_.Message
            }) -join "`r`n"
        throw ("PowerShell 语法检查失败：{0}`r`n{1}" -f $Path, $details)
    }
}

function Assert-AddonPackage {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw ('插件包不存在：{0}' -f $Path)
    }
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($Path)
    try {
        $names = @($zip.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
        if ($names -notcontains 'manifest.ini') {
            throw ('插件包根目录缺少 manifest.ini：{0}' -f $Path)
        }
        if (@($names | Where-Object { $_ -match '^globalPlugins/aleAI/__init__\.py$' }).Count -eq 0) {
            throw ('插件包缺少 globalPlugins/aleAI/__init__.py：{0}' -f $Path)
        }
        $manifestEntry = $zip.GetEntry('manifest.ini')
        $reader = New-Object System.IO.StreamReader($manifestEntry.Open(), [System.Text.Encoding]::UTF8)
        try { $manifestText = $reader.ReadToEnd() } finally { $reader.Dispose() }
        if ($manifestText -notmatch '(?im)^\s*name\s*=\s*aleAI\s*$') {
            throw ('manifest.ini 中 name 不是 aleAI：{0}' -f $Path)
        }
        return [pscustomobject]@{ Entries = $names.Count; Size = (Get-Item -LiteralPath $Path).Length }
    } finally {
        $zip.Dispose()
    }
}

function New-AddonPackage {
    param([string]$Destination)
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $addonDir = Join-Path $script:RepoRoot 'addon'
    if (-not (Test-Path -LiteralPath (Join-Path $addonDir 'manifest.ini') -PathType Leaf)) {
        throw ('addon 目录缺少 manifest.ini：{0}' -f $addonDir)
    }
    $temp = Join-Path ([System.IO.Path]::GetTempPath()) ('ale-addon-build-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $temp -Force | Out-Null
    try {
        Copy-Item -Path (Join-Path $addonDir '*') -Destination $temp -Recurse -Force
        foreach ($cache in @(Get-ChildItem -LiteralPath $temp -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue)) {
            Remove-Item -LiteralPath $cache.FullName -Recurse -Force
        }
        foreach ($pyc in @(Get-ChildItem -LiteralPath $temp -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Extension -eq '.pyc' -or $_.Extension -eq '.pyo' })) {
            Remove-Item -LiteralPath $pyc.FullName -Force
        }
        if (Test-Path -LiteralPath $Destination) { Remove-Item -LiteralPath $Destination -Force }
        [System.IO.Compression.ZipFile]::CreateFromDirectory(
            $temp, $Destination, [System.IO.Compression.CompressionLevel]::Optimal, $false)
    } finally {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Resolve-StageAddon {
    param([string]$StageAddon)
    if ($AddonPath) {
        if (-not (Test-Path -LiteralPath $AddonPath -PathType Leaf)) {
            throw ('指定的插件包不存在：{0}' -f $AddonPath)
        }
        $source = (Resolve-Path -LiteralPath $AddonPath).Path
        Copy-Item -LiteralPath $source -Destination $StageAddon -Force
        Write-Step ('使用指定插件包：{0}' -f $source)
        return
    }
    if ($SkipAddonBuild) {
        $source = Get-ChildItem -LiteralPath $script:RepoRoot -Filter 'aleAI-*.nvda-addon' -File -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if (-not $source) {
            throw ('没有找到 aleAI-*.nvda-addon，请先运行 build.ps1，或去掉 -SkipAddonBuild。')
        }
        Copy-Item -LiteralPath $source.FullName -Destination $StageAddon -Force
        Write-Step ('使用现有插件包：{0}' -f $source.FullName)
        return
    }
    # 注意：仓库里的 build.ps1 是无 BOM 的 UTF-8 + LF，Windows PowerShell 5.1
    # 会把 param() 行吞进第一行注释，导致 -Out 参数失效。这里直接用同样的
    # 规则（复制 addon、去掉 __pycache__）打包，避免构建链依赖该脚本。
    Write-Step '从 addon 目录打包最新插件...'
    New-AddonPackage -Destination $StageAddon
    Write-Step ('已生成插件包：{0}' -f $StageAddon)
}

function Resolve-StageIcon {
    param([string]$StageIcon)
    if (-not $IconPath) {
        foreach ($candidate in @(
                (Join-Path $script:InstallerDir 'assets\aleai.ico'),
                (Join-Path $script:InstallerDir 'aleai.ico'))) {
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $script:IconPath = $candidate; break }
        }
    }
    if (-not $IconPath) {
        Write-Step '没有找到图标文件，跳过图标（可选）。'
        return $false
    }
    if (-not (Test-Path -LiteralPath $IconPath -PathType Leaf)) {
        throw ('指定的图标不存在：{0}' -f $IconPath)
    }
    $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $IconPath).Path)
    if ($bytes.Length -lt 6 -or $bytes[0] -ne 0 -or $bytes[1] -ne 0 -or $bytes[2] -ne 1 -or $bytes[3] -ne 0) {
        throw ('不是有效的 .ico 文件：{0}' -f $IconPath)
    }
    Copy-Item -LiteralPath $IconPath -Destination $StageIcon -Force
    Write-Step ('图标：{0}' -f (Resolve-Path -LiteralPath $IconPath).Path)
    return $true
}

function New-SedFile {
    param([string]$Path, [string]$Target, [string]$Stage, [object[]]$Files)
    foreach ($file in $Files) {
        if (-not (Test-Path -LiteralPath $file.Path -PathType Leaf)) {
            throw ('暂存文件缺失：{0}' -f $file.Path)
        }
    }
    $lines = New-Object System.Collections.ArrayList
    [void]$lines.Add('[Version]')
    [void]$lines.Add('Class=IEXPRESS')
    [void]$lines.Add('SEDVersion=3')
    [void]$lines.Add('[Options]')
    [void]$lines.Add('PackagePurpose=InstallApp')
    [void]$lines.Add('ShowInstallProgramWindow=0')
    [void]$lines.Add('HideExtractAnimation=1')
    [void]$lines.Add('UseLongFileName=1')
    [void]$lines.Add('InsideCompressed=1')
    [void]$lines.Add('CAB_FixedSize=0')
    [void]$lines.Add('CAB_ResvCodeSigning=0')
    [void]$lines.Add('RebootMode=N')
    [void]$lines.Add('InstallPrompt=')
    [void]$lines.Add('DisplayLicense=')
    [void]$lines.Add('FinishMessage=')
    [void]$lines.Add('TargetName=' + $Target)
    [void]$lines.Add('FriendlyName=Ale AI Setup')
    [void]$lines.Add('AppLaunched=powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1')
    [void]$lines.Add('PostInstallCmd=<None>')
    [void]$lines.Add('AdminQuietInstCmd=')
    [void]$lines.Add('UserQuietInstCmd=')
    [void]$lines.Add('SourceFiles=SourceFiles')
    [void]$lines.Add('[Strings]')
    for ($index = 0; $index -lt $Files.Count; $index++) {
        [void]$lines.Add(('FILE{0}="{1}"' -f $index, $Files[$index].Name))
    }
    [void]$lines.Add('[SourceFiles]')
    [void]$lines.Add('SourceFiles0=' + $Stage.TrimEnd('\') + '\')
    [void]$lines.Add('[SourceFiles0]')
    for ($index = 0; $index -lt $Files.Count; $index++) {
        [void]$lines.Add(('%FILE{0}%=' -f $index))
    }
    $text = ($lines -join "`r`n") + "`r`n"
    [System.IO.File]::WriteAllText($Path, $text, [System.Text.Encoding]::ASCII)
    return $text
}

function Find-SevenZip {
    foreach ($candidate in @(
            (Join-Path $env:ProgramFiles '7-Zip\7z.exe'),
            (Join-Path ${env:ProgramFiles(x86)} '7-Zip\7z.exe'))) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    return ''
}

function Test-ExeContents {
    param([string]$ExePath, [object[]]$Files)
    $sevenZip = Find-SevenZip
    if (-not $sevenZip) {
        Write-Host '未找到 7-Zip，跳过 EXE 内容校验。'
        return
    }
    $output = & $sevenZip l -ba $ExePath 2>&1
    $text = (@($output) -join "`n")
    $missing = @()
    foreach ($file in $Files) {
        if ($text -notmatch [regex]::Escape($file.Name)) { $missing += $file.Name }
    }
    if ($missing.Count -gt 0) {
        Write-Host ('警告：7-Zip 没有在 EXE 中列出以下文件（IExpress 行为可能不同）：{0}' -f ($missing -join ', '))
    } else {
        Write-Step ('7-Zip 校验通过：EXE 包含 {0} 个负载文件。' -f $Files.Count)
    }
}

function Invoke-Build {
    Write-Step '检查构建环境'
    if (-not [Environment]::Is64BitOperatingSystem) {
        throw '只支持 64 位 Windows 10/11。'
    }
    if ([Environment]::OSVersion.Version.Major -lt 10) {
        throw '需要 Windows 10 或 11。'
    }
    if (-not (Test-Path -LiteralPath $script:InstallScript -PathType Leaf)) {
        throw ('缺少安装脚本：{0}' -f $script:InstallScript)
    }
    if (-not (Test-Path -LiteralPath $script:IExpressPath -PathType Leaf)) {
        throw ('找不到 IExpress：{0}' -f $script:IExpressPath)
    }
    if (-not (Test-Path -LiteralPath $script:LicenseFile -PathType Leaf)) {
        throw ('缺少 installer\LICENSE.txt。')
    }
    if (-not (Test-Path -LiteralPath $script:ServerFile -PathType Leaf)) {
        throw ('缺少 stt\server.py，安装包需要它作为本地语音服务。')
    }
    foreach ($module in $script:ServerModules) {
        if (-not (Test-Path -LiteralPath $module -PathType Leaf)) {
            throw ('缺少语音服务模块：{0}' -f $module)
        }
    }
    Assert-PowerShellSyntax -Path $script:InstallScript
    Write-Step ('install.ps1 语法检查通过（{0} 行）' -f (@(Get-Content -LiteralPath $script:InstallScript).Count))

    if ($script:BuildDir -match '[^\x00-\x7F]' -or $OutFile -match '[^\x00-\x7F]') {
        throw '构建路径包含非 ASCII 字符，IExpress 可能无法处理。请把仓库放在纯英文路径下。'
    }

    if (Test-Path -LiteralPath $script:BuildDir) {
        Remove-Item -LiteralPath $script:BuildDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $script:StageDir -Force | Out-Null
    $script:CreatedBuildDir = $true

    $stageInstall = Join-Path $script:StageDir 'install.ps1'
    $installText = [System.IO.File]::ReadAllText($script:InstallScript, [System.Text.Encoding]::UTF8)
    [System.IO.File]::WriteAllText($stageInstall, $installText, (New-Object System.Text.UTF8Encoding($true)))
    Write-Step '已暂存 install.ps1（UTF-8 BOM），确保 Windows PowerShell 5.1 正确读取中文。'
    Assert-PowerShellSyntax -Path $stageInstall

    $stageAddon = Join-Path $script:StageDir 'aleAI.nvda-addon'
    Resolve-StageAddon -StageAddon $stageAddon
    $addonInfo = Assert-AddonPackage -Path $stageAddon
    Write-Step ('插件包校验通过：{0} 个条目，{1}' -f $addonInfo.Entries, ('{0:N1} KB' -f ($addonInfo.Size / 1KB)))

    Copy-Item -LiteralPath $script:LicenseFile -Destination (Join-Path $script:StageDir 'LICENSE.txt') -Force
    if (-not (Test-Path -LiteralPath (Join-Path $script:StageDir 'LICENSE.txt'))) {
        throw '暂存 LICENSE.txt 失败。'
    }

    # 文档渲染窗口：IExpress 只支持平铺的文件，所以整份打成一个 zip 再解压。
    $viewerDist = Join-Path $script:RepoRoot 'viewer\dist'
    if (-not (Test-Path -LiteralPath (Join-Path $viewerDist 'AleAIDoc.exe') -PathType Leaf)) {
        Write-Step '没有找到 viewer\dist\AleAIDoc.exe，先编译文档渲染窗口...'
        & (Join-Path $script:RepoRoot 'viewer\build-viewer.ps1')
        if (-not (Test-Path -LiteralPath (Join-Path $viewerDist 'AleAIDoc.exe') -PathType Leaf)) {
            throw ('文档渲染窗口编译失败：{0}' -f $viewerDist)
        }
    }
    $stageViewerZip = Join-Path $script:StageDir 'viewer.zip'
    if (Test-Path -LiteralPath $stageViewerZip) { Remove-Item -LiteralPath $stageViewerZip -Force }
    Compress-Archive -Path (Join-Path $viewerDist '*') -DestinationPath $stageViewerZip -CompressionLevel Optimal -Force
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $viewerZipInfo = [System.IO.Compression.ZipFile]::OpenRead($stageViewerZip)
    try {
        $viewerNames = @($viewerZipInfo.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
    } finally {
        $viewerZipInfo.Dispose()
    }
    if ($viewerNames -notcontains 'AleAIDoc.exe') {
        throw ('viewer.zip 里没有 AleAIDoc.exe：{0}' -f $stageViewerZip)
    }
    Write-Step ('已暂存文档渲染窗口：viewer.zip（{0} 个条目）' -f $viewerNames.Count)
    Copy-Item -LiteralPath $script:ServerFile -Destination (Join-Path $script:StageDir 'server.py') -Force
    Write-Step ('已暂存 server.py：{0}' -f $script:ServerFile)
    foreach ($module in $script:ServerModules) {
        $name = Split-Path -Leaf $module
        Copy-Item -LiteralPath $module -Destination (Join-Path $script:StageDir $name) -Force
        Write-Step ('已暂存语音模块：{0}' -f $name)
    }

    $stageIcon = Join-Path $script:StageDir 'aleai.ico'
    $haveIcon = Resolve-StageIcon -StageIcon $stageIcon

    $files = New-Object System.Collections.ArrayList
    [void]$files.Add(@{ Name = 'install.ps1'; Path = $stageInstall })
    [void]$files.Add(@{ Name = 'aleAI.nvda-addon'; Path = $stageAddon })
    [void]$files.Add(@{ Name = 'server.py'; Path = (Join-Path $script:StageDir 'server.py') })
    foreach ($module in $script:ServerModules) {
        $name = Split-Path -Leaf $module
        [void]$files.Add(@{ Name = $name; Path = (Join-Path $script:StageDir $name) })
    }
    [void]$files.Add(@{ Name = 'LICENSE.txt'; Path = (Join-Path $script:StageDir 'LICENSE.txt') })
    [void]$files.Add(@{ Name = 'viewer.zip'; Path = $stageViewerZip })
    if ($haveIcon) {
        [void]$files.Add(@{ Name = 'aleai.ico'; Path = $stageIcon })
    }

    $sedText = New-SedFile -Path $script:SedPath -Target $OutFile -Stage $script:StageDir -Files $files.ToArray()
    Write-Step ('已生成 SED：{0}' -f $script:SedPath)

    $requiredLines = @(
        'AppLaunched=powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1',
        'TargetName=' + $OutFile,
        'SourceFiles0=' + $script:StageDir.TrimEnd('\') + '\'
    )
    foreach ($line in $requiredLines) {
        if ($sedText -notmatch [regex]::Escape($line)) {
            throw ('SED 缺少必要内容：{0}' -f $line)
        }
    }

    if ($Check) {
        Write-Host ''
        Write-Host '=== 构建预检通过，未调用 IExpress ==='
        Write-Host ('SED 文件：{0}' -f $script:SedPath)
        Write-Host ('输出路径：{0}' -f $OutFile)
        Write-Host ('负载文件：{0}' -f (($files | ForEach-Object { $_.Name }) -join '、'))
        Write-Host ''
        Write-Host '--- SED 内容开始 ---'
        Write-Host $sedText.TrimEnd()
        Write-Host '--- SED 内容结束 ---'
        return
    }

    if ($SkipCompile) {
        Write-Host ''
        Write-Host '=== 已跳过 IExpress 编译（-SkipCompile） ==='
        Write-Host ('SED 文件：{0}' -f $script:SedPath)
        Write-Host ('暂存目录：{0}' -f $script:StageDir)
        Write-Host ('负载文件：{0}' -f (($files | ForEach-Object { $_.Name }) -join '、'))
        Write-Host ('运行完整构建：powershell -NoProfile -ExecutionPolicy Bypass -File "{0}"' -f (Join-Path $script:InstallerDir 'build-installer.ps1'))
        return
    }

    if (Test-Path -LiteralPath $OutFile -PathType Leaf) {
        Remove-Item -LiteralPath $OutFile -Force
    }
    $outParent = Split-Path -Parent $OutFile
    if ($outParent -and -not (Test-Path -LiteralPath $outParent)) {
        New-Item -ItemType Directory -Path $outParent -Force | Out-Null
    }
    if ($OutFile -match '\s') {
        Write-Host '警告：输出路径包含空格，IExpress 的 TargetName 可能无法处理。'
    }
    # IExpress 的 /N 参数必须直接跟 SED 路径；给路径加引号会导致退出码 1 且不生成 EXE。
    if ($script:SedPath -match '\s' -or $script:StageDir -match '\s') {
        throw ('暂存目录或 SED 路径包含空格，IExpress 无法可靠处理：{0}' -f $script:BuildDir)
    }
    Write-Step ('调用 IExpress 生成：{0}' -f $OutFile)
    $arguments = @('/N', '/Q', $script:SedPath)
    $process = Start-Process -FilePath $script:IExpressPath -ArgumentList $arguments -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(180000)) {
        try { $process.Kill() } catch { }
        throw 'IExpress 在 180 秒内没有结束，已终止。请检查 SED 或改用 -SkipCompile 排查。'
    }
    if ($process.ExitCode -ne 0) {
        throw ('IExpress 返回退出码 {0}。请检查 {1}' -f $process.ExitCode, $script:SedPath)
    }
    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-Path -LiteralPath $OutFile -PathType Leaf) -and (Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
    }
    if (-not (Test-Path -LiteralPath $OutFile -PathType Leaf)) {
        throw ('IExpress 没有生成 {0}。请查看 SED 与 IExpress 窗口提示。' -f $OutFile)
    }
    $size = (Get-Item -LiteralPath $OutFile).Length
    if ($size -lt 50KB) {
        Write-Host ('警告：生成的 EXE 只有 {0} 字节，可能不完整。' -f $size)
    }
    Write-Step ('已生成：{0}（{1:N1} KB）' -f $OutFile, ($size / 1KB))
    Test-ExeContents -ExePath $OutFile -Files $files.ToArray()

    Write-Host ''
    Write-Host '=== 构建完成 ==='
    Write-Host ('EXE：{0}' -f $OutFile)
    Write-Host ('SED：{0}' -f $script:SedPath)
    Write-Host ('负载：{0}' -f (($files | ForEach-Object { $_.Name }) -join '、'))
    Write-Host '注意：EXE 未签名，SmartScreen 或安全软件可能提示；首次运行会解压到 %TEMP%\IXP*.TMP 并启动安装向导。'
}

$exitCode = 0
try {
    Invoke-Build
} catch {
    Write-Host ''
    Write-Host ('构建失败：' + $_.Exception.Message) -ForegroundColor Red
    $exitCode = 1
} finally {
    if ($script:CreatedBuildDir -and -not $KeepStage) {
        try {
            if (Test-Path -LiteralPath $script:BuildDir) {
                Remove-Item -LiteralPath $script:BuildDir -Recurse -Force
            }
        } catch {
            Write-Host ('无法清理构建目录：{0}' -f $_.Exception.Message)
        }
    } elseif ($script:CreatedBuildDir -and (Test-Path -LiteralPath $script:BuildDir)) {
        Write-Host ('构建目录已保留：{0}' -f $script:BuildDir)
    }
}
exit $exitCode
