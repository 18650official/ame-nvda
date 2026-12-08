# Ale AI 助手（独立桌面版 + NVDA 插件）

**版本 2.0（Preview）** · 中文 · [English](README_en.md) · [协作与提交指南](docs/CONTRIBUTING.md) · [更新日志](CHANGELOG.md)

> 2.0 是**预览版**：功能已经可用、装完即跑，但还在收集真实使用反馈。
> 遇到问题请用设置里的“导出诊断包”生成 `AME_REPORT_*.zip`，附在 issue 里。

一个面向**重度视障用户**的 AI 助手：能读屏、能看图、能语音输入、能读文档，还能把 **PDF 一页一页拆成可朗读的文字**，配一个左右分栏的阅读窗口。

同一套业务代码，两种用法：

1. **独立桌面版（推荐）**：双击 `AleAI.exe` 就是完整程序，自带朗读（Windows SAPI）、离线语音识别、PDF 阅读窗口，**不装 NVDA 也能用**。窗口、设置、朗读都是自己的，装完即用。
2. **NVDA 插件**：把 `aleAI` 放进 NVDA 的 `globalPlugins`，快捷键走 NVDA 手势，朗读交给 NVDA。和独立版共用配置目录与功能，**实测两者同时运行兼容良好**。

两种方式都**不依赖手看**：所有输出都会念出来（独立版用自己的嗓音，插件版交给 NVDA）。

![分栏阅读：左侧原页，右侧文字](docs/images/pdf-single-page.png)

## 2.0 有什么

- **自朗读不再被读屏“静音”**：检测到 NVDA 时也始终用自己的 SAPI 播报（旧版会把声音整个关掉）。
- **任务收尾会抢回前台**：结束后自动把窗口拉到前台、让读屏先停口、再用自己的嗓音把结果念一遍。
- **录音有明确反馈**：按语音键先“滴”一声并说“请说话”，等提示念完才开麦，说完自动结束。
- **语音服务按需自愈**：侧车没在跑会现场拉起；识别方式被误设成“关闭”会自动改回“本地”并告诉你。
- **语速/音色即时生效**：设置里有“试听”，保存后立刻作用到 SAPI。
- **PDF 文本修复**：字体把汉字映射成“康熙部首”码位的报告（如医院化验单）不再出现怪字符和乱空格，`O D:`→`OD:`、`m m H g`→`mmHg`。
- **读屏工具更稳**：修掉工作线程里 `wx.CallLater` 的断言崩溃；目标程序卡住 UIA 时 3 秒超时并如实报错，不再假装读到、也不会拖垮整轮。

## 技术栈

| 层 | 用什么 |
| --- | --- |
| 独立版外壳 | Python 3.12 embeddable + wxPython，`standalone/app`，启动器 `AleAI.exe` |
| NVDA 插件 | Python 3（NVDA 自带环境），`globalPlugins/aleAI` |
| 本地服务 | Python 3.12 embeddable，`stt/server.py`，127.0.0.1:37660 |
| 语音识别 | sherpa-onnx + SenseVoice（离线，CPU 即可，不需要 GPU） |
| 朗读 | Windows SAPI（独立版）；NVDA 语音合成（插件版） |
| OCR | RapidOCR + onnxruntime（本地兜底） |
| PDF 解析 | pypdfium2（pdfium）：书签、页码标签、文字层、渲染 |
| 页面理解 | 视觉模型（默认 `deepseek-chat`），把页面分成 3 段图逐段转写 |
| 阅读窗口 | C# WinForms + WebView2；Markdown-it + KaTeX + highlight.js（全部本地内置） |
| 通信 | 本地 HTTP + 页内 IPC，不经过任何第三方服务器 |

不依赖 PyTorch，不依赖 GPU，8 GB 内存的老机器（i3-2310M 实测）能跑。

## 安装

### 方式一：独立版离线安装包（推荐，国内网络）

1. 下载 `AleAI-Offline-2.0.0.zip`，解压到本地磁盘（不要放在网络共享目录）；
2. 双击 **`AleAI-Setup-2.0.0.exe`**，装到 `%LOCALAPPDATA%\Programs\AleAI`，**不需要管理员权限**，全程不联网；
3. 装完直接打开即可用，不需要 NVDA。

配置和日志在 `%APPDATA%\AleAI`（卸载时会问是否保留）。

### 方式二：NVDA 插件

NVDA 菜单 → 工具 → 插件商店 → 从文件安装，选 `aleAI-*.nvda-addon`。
插件版依赖 NVDA 自带的 Python 环境；语音识别和 PDF 的本地依赖仍需独立版安装目录或另外准备。

### 2.0 Preview 的已知限制

- 当目标程序是**忙着的 Chromium/Electron 应用**时，Windows UIA 的 `GetFocusedControl` 会被对面拖住：应用会在 3 秒后如实报“读不到焦点”，此时请改用 `read_tree`，或换到记事本、Word、资源管理器这类应用（焦点读取是毫秒级）。
- 扫描版 PDF 用小字标注的图片内文字可能未转写，页面底部会标注“本页有 N 处图内小字没有转写”。
- 只做了 Windows；中文界面，暂未做多语言。

## 快捷键

### 独立版（系统级热键，任何程序里都能按）

| 按键 | 作用 |
| --- | --- |
| `Ctrl+Alt+P` | 打开设置 |
| `Ctrl+Alt+C` | 打开对话窗口 |
| `Ctrl+Shift+空格` | 语音输入（按一下开始录，再按一下停止，说完自动结束） |
| `Ctrl+Alt+R` | 读当前屏幕 |
| `Ctrl+Alt+E` | 重读上一条回答 |
| `Ctrl+Alt+X` | 停止 AI 正在做的事 |
| `Ctrl+Shift+M` | 开关 AI 朗读 |
| `Ctrl+Alt+Q` | 完全退出（含后台语音识别） |

设置 → 全局快捷键里可以改，必须带 Ctrl、Alt 或 Win 之一。
任务结束时窗口会自己弹到前台，先让读屏停口，再用自己的嗓音把结果念一遍。

### NVDA 插件版

| 按键 | 作用 |
| --- | --- |
| `NVDA+Ctrl+空格` | 打开设置（API Key、模型、语音、快捷键） |
| `NVDA+Alt+V` | 打开聊天窗口 |
| `NVDA+Alt+空格` | 语音输入 |
| `NVDA+Alt+D` / `NVDA+Alt+R` | 读屏 / 重读 |
| `NVDA+Alt+S` / `NVDA+Alt+M` | 停止 / 开关朗读 |

插件版的按键都可以在设置里改成别的 NVDA 手势。

### 阅读窗口（PDF 分栏，两个版本相同）

### 阅读窗口（PDF 分栏）

| 按键 | 作用 |
| --- | --- |
| `Ctrl+↑` / `Ctrl+↓` | 上一页 / 下一页（500 毫秒消抖，连按只跳一次） |
| `Ctrl+Shift+↑` / `Ctrl+Shift+↓` | 只滚动文字窗格 |
| `Ctrl+=` / `Ctrl+-` | 文字放大 / 缩小 |
| `Ctrl+F` | 查找（本页高亮，本页没有就去已读过的页里找） |
| `Ctrl+Shift+←` / `Ctrl+Shift+→` | 左栏（原页）变窄 / 变宽 |
| `Ctrl+Shift+=` / `Ctrl+Shift+-` | 原页放大 / 缩小 |
| `Ctrl+Shift+P` | 显示 / 隐藏左侧原页 |
| `Ctrl+Shift+D` | 原页反色（白底黑字 ↔ 黑底白字） |
| `Tab` | 在左右窗格之间切换 |
| `Ctrl+W` | 关闭窗口 |

底部有固定的 **上一页 / 第 N 页 / 下一页** 实体按钮，也可以用读屏直接 Tab 过去按。

## 使用方法

### 1. 读文档

把 Word、Excel、PPT、PDF、图片、网页交给助手，它会：

- 文字类文档：直接转成干净的 Markdown，逐段朗读；
- 扫描版 PDF：**一页一页**用视觉模型转写，左右分栏显示——左边是原页图片，右边是可朗读、可搜索、可复制的中文正文；
- 公式：识别成 **TeX**，用 KaTeX 渲染，读屏会念出公式内容；
- 插图：只截“真正的图”（曲线、几何图、结构图、统计图），从原页裁切后插进正文；反色模式下自动换成白底版本。

![公式渲染](docs/images/pdf-math.png)

### 2. 目录与跳转

- 有书签的书：直接用书签；
- 书签是垃圾（比如全是“1、2、3”）或没有书签：助手会**去找真正的目录页**，找到后**记住**（本次会话内有效），之后在正文里问“第 7 章在第几页”就不用再猜；
- 也可以直接说“跳到第 209 页”“跳到第 7 章”。

### 3. 看图说话

按语音键或直接说“看看屏幕上是什么”，助手会截图并描述：焦点在哪、有什么控件、图片里写了什么字。

### 4. 语音输入

`NVDA+Alt+空格` 按住说话，本地识别（SenseVoice），不联网、不花钱。

### 5. 网页与验证码

B 站的实时点击验证码，助手能读懂提示文字并定位要点的位置。这部分已经冻结，不再改动。

![验证码与网页](docs/images/bilibili-captcha.png)

## 使用场景

- **全盲学生读扫描版教材**：离散数学 459 页纯扫描，逐页转写 + 公式 + 图，能一路读下去；
- **读论文**：Word/PDF 论文转成 Markdown，公式和图都在原位；
- **听书**：把一本书丢进去，让它一页页念；
- **半盲用户放大阅读**：左栏看原页（可反色、可放大），右栏看放大后的文字；
- **视障用户操作网页**：描述页面结构、找到输入框、读验证码提示。

![助手与阅读窗口](docs/images/chat-and-pdf.png)

## 反馈问题：一键导出诊断包

按 **NVDA+Ctrl+空格** 打开设置，最上面有一个 **「导出诊断包」** 按钮。点一下就会在你的**下载文件夹**生成：

```
AME_REPORT_20261208_013000_你的用户名.zip
```

里面是：带时间戳的事件日志（`logs/`）、最近的截图（`shots/`）、会话记录（`sessions/`）、
PDF 转写的源文件与校对稿（`pdf/`）、打码后的配置（`meta/config.redacted.json`），
以及 `manifest.json`——每个文件的 SHA256，用来核对某一次识别到底用的是哪份源文件。

把这一个 zip 发过来就够了，不用自己去找日志在哪。
## 配置与隐私

- 配置文件：`%APPDATA%\nvda\ale-ai\config.json`（API Key、模型、快捷键都在这里，**升级安装不会删**）；
- 本地服务只监听 127.0.0.1，不接受外部连接；
- 识别结果缓存：`%APPDATA%\nvda\ale-ai\pdf\<书名>-<哈希>\`，删掉就会重新识别；
- 发给模型的内容：当前这一页的分段图片（以及文字层的“符号字典”），不会整本上传。

## 已知限制

- 扫描页识别一页约 4–5 秒（视觉模型），首次读一本书会慢，之后走缓存；
- 公式偶尔需要校对：`read_pdf(action="raw")` 取原始转写，改完用 `apply` 写回，**改过的页优先于一切缓存**；
- 中文竖排、双栏混排、复杂表格仍可能出错，遇到会标 `⌷` 表示“这字看不清”，不猜；
- 只支持 Windows。

## 开发

```powershell
# 构建插件
.\build.ps1

# 构建阅读窗口
.\viewer\build-viewer.ps1

# 构建安装包（在线）
.\installer\build-installer.ps1

# 测试
.\.venv\Scripts\python.exe -m pytest tests -q
```

架构说明见 [`docs/PDF-DUAL.md`](docs/PDF-DUAL.md)，交接说明见 [`docs/HANDOVER-PDF.md`](docs/HANDOVER-PDF.md)。

## 许可证

- **插件本体（`addon/`）**：GPL-2.0-or-later（与 NVDA 同进程运行，必须与 GPLv2 兼容）——见 [`LICENSE`](LICENSE)；
- **侧车与阅读窗口（`stt/`、`viewer/`）**：MIT——见 [`LICENSE-MIT`](LICENSE-MIT)；
- 第三方组件与模型见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)；
- 为什么这么分、以及把内核拆出去会失去什么，见 [`docs/EXTRACTION-ANALYSIS.md`](docs/EXTRACTION-ANALYSIS.md)。

---

中文文档到此结束。English version: [README_en.md](README_en.md)
