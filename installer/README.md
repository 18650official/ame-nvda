# Ale AI 助手安装程序（installer）

用 Windows 自带的 IExpress 生成自解压安装程序，安装 NVDA 插件和本地语音服务。

## 文件

| 文件 | 说明 |
| --- | --- |
| `install.ps1` | 中文 WPF 安装向导，负责检测 NVDA、下载运行时与模型、写入配置。 |
| `build-installer.ps1` | 校验并暂存负载，生成 IExpress SED，编译 `AleAI-Setup.exe`。 |
| `LICENSE.txt` | 中文使用协议与隐私说明，会嵌入安装包并显示在向导中。 |
| `assets/aleai.ico` | 安装向导窗口图标，同时作为负载嵌入 EXE。 |
| `AleAI-Setup.exe` | 构建产物，不提交；由 `build-installer.ps1` 生成。 |

## 构建

要求：Windows 10/11 x64、Windows PowerShell 5.1、系统自带 `C:\Windows\System32\iexpress.exe`。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build-installer.ps1
```

产物：`installer\AleAI-Setup.exe`。

构建脚本会：

1. 检查 `install.ps1` 语法、`addon` 包结构、`stt\server.py` 和 `LICENSE.txt`。
2. 从 `addon\` 重新打包 `.nvda-addon`（复制 `manifest.ini` 与 `globalPlugins\`，去掉 `__pycache__`）。
   不调用仓库根目录的 `build.ps1`：该文件是无 BOM 的 UTF-8 + LF，Windows PowerShell 5.1
   会把 `param()` 行吞进第一行注释，导致 `-Out` 失效。
3. 在 `installer\build\payload\` 暂存 5 个负载文件，并确保 `install.ps1` 带 UTF-8 BOM。
4. 生成 `installer\build\AleAI-Setup.sed`，调用 `iexpress.exe /N /Q <sed>`。
5. 用 7-Zip（如果找到）校验 EXE 内是否包含全部负载。
6. 成功后清理 `installer\build\`（`-KeepStage` 可保留）。

注意：SED 路径不能含空格，IExpress 的 `/N` 参数加引号会返回退出码 1；构建脚本会检查路径。

### 只检查、不编译

```powershell
# 在临时目录生成并打印 SED，不产生 EXE
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build-installer.ps1 -Check

# 保留暂存目录和 SED，便于检查，不调用 IExpress
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build-installer.ps1 -SkipCompile
```

其他参数：`-KeepStage`、`-SkipAddonBuild`（使用仓库里最新的 `.nvda-addon`）、
`-AddonPath`、`-IconPath`、`-OutFile`。

## 预检（不安装）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File installer\install.ps1 -DryRun
```

`-DryRun` 与 `-Check` 等价。只读检查：NVDA 检测、`aleAI.nvda-addon` 结构、`server.py`、
协议文本、目标路径、磁盘空间、HTTP_PROXY/HTTPS_PROXY、所有下载 URL 的 HEAD 请求、
现有 `config.json` 的合并结果和 `consent.json` 预览。不下载文件，不写 `%APPDATA%`。

退出码：`0` 可以安装（允许网络警告）；`1` 有阻塞问题；加 `-Strict` 时警告也返回 `1`。

## 安装程序做什么

安装目标（当前用户，不需要管理员权限）：

- 配置目录：`%APPDATA%\nvda\ale-ai`
- 语音服务：`%APPDATA%\nvda\ale-ai\stt\server.py`
- 依赖：`...\stt\vendor`
- Python 3.12 embeddable：`...\stt\python`
- SenseVoice 模型：`...\stt\models\sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17`
- NVDA 插件：`%APPDATA%\nvda\addons\aleAI`（旧版本备份为 `aleAI.bak-<时间戳>`）
- 同意记录：`%APPDATA%\nvda\ale-ai\consent.json`
- API Key：`%USERPROFILE%\.ale-ai\key.txt`（留空则保留原文件）

向导页面：欢迎（NVDA 检测）→ 协议与三项可选遥测（默认全不勾选，必须勾选“我已阅读并同意”才能继续）
→ API Key（可从 `key.txt` 预填，可“稍后填写”）→ 安装进度（进度条 + 可滚动日志）→ 完成（“启动 NVDA”）。

安装步骤是幂等的：已存在的 Python、依赖和模型会跳过；插件会先解压到临时目录并校验
`manifest.ini`，再备份旧版本、整体替换，失败时回滚。所有界面文字为中文，控件设置了
`AutomationProperties.Name`、`LiveSetting` 和 TabIndex，便于屏幕阅读器使用。

下载器支持 HTTPS、HTTP_PROXY/HTTPS_PROXY、代理认证、进度显示和 3 次重试。
SenseVoice 模型先试 Hugging Face；在无法直连的网络（例如中国大陆）会快速切换到
`hf-mirror.com` 镜像，再重试 3 次。模型下载完成后校验大小并写入 `install-ok.json`。

## 运行 EXE

双击 `AleAI-Setup.exe`。IExpress 会把负载解压到 `%TEMP%\IXP*.TMP`，以该目录为工作目录执行：

```
powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1
```

安装向导关闭后，IExpress 自动删除临时解压目录。`install.ps1` 用 `$PSScriptRoot` 定位
`aleAI.nvda-addon`、`server.py`、`LICENSE.txt` 和 `aleai.ico`。

EXE 未签名，Windows SmartScreen 或安全软件可能提示；首次运行请选择“运行”。
如果双击后没有反应，先尝试把 EXE 复制到桌面或 `%TEMP%` 再运行，并检查安全软件是否
在仓库目录拦住了 IExpress 自解压包（本机测试时仓库目录下会挂起，复制到 `%TEMP%` 正常）。
本安装程序不重启 NVDA；只有点击“启动 NVDA”且 NVDA 已在运行时才会请求重启。

## 卸载

1. 在 NVDA 的“工具 → 插件商店/插件管理”中移除 `aleAI`，或删除 `%APPDATA%\nvda\addons\aleAI`。
2. 删除 `%APPDATA%\nvda\ale-ai`（配置、语音依赖、模型、日志、同意记录）。
3. 按需删除 `%USERPROFILE%\.ale-ai\key.txt`。

## 已知限制

- IExpress SED 不支持指定自定义 EXE 图标。`aleai.ico` 只作为负载嵌入并用作向导窗口图标，
  EXE 本身仍是 IExpress 的默认图标。
- 安装包未做 Authenticode 签名；正式分发前建议签名，否则 SmartScreen 会提示。
- 模型下载依赖 Hugging Face 或 hf-mirror.com；两者都不通时安装会失败，可预先放好模型文件。
- 未在真实 NVDA 会话里执行完整安装（避免覆盖现有环境）；完整下载与运行时已在本机
  临时目录验证（Python 3.12.10、numpy、sherpa-onnx、PyAudio 导入成功，模型 SHA256 一致）。
