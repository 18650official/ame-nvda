# Ale AI 助手（NVDA 插件）

English link: [README_en.md](README_en.md)

协作开发和提交指南：[CONTRIBUTING.md](docs/CONTRIBUTING.md)

一个给 **NVDA 屏幕阅读器**用的 AI 助手插件：能读屏、能看图、能语音输入、能读文档，还能把 **PDF 一页一页拆成可朗读的文字**，配一个左右分栏的阅读窗口。

面向重度视障用户设计：所有输出都会**通过 NVDA 念出来**，不依赖手看。

![分栏阅读：左侧原页，右侧文字](docs/images/pdf-single-page.png)

## 技术栈

| 层 | 用什么 |
| --- | --- |
| NVDA 插件 | Python 3.13（NVDA 自带环境），`globalPlugins/aleAI` |
| 本地服务 | Python 3.12 embeddable，`stt/server.py`，127.0.0.1:37660 |
| 语音识别 | sherpa-onnx + SenseVoice（离线，CPU 即可，不需要 GPU） |
| OCR | RapidOCR + onnxruntime（本地兜底） |
| PDF 解析 | pypdfium2（pdfium）：书签、页码标签、文字层、渲染 |
| 页面理解 | 视觉模型（默认 `deepseek-chat`），把页面分成 3 段图逐段转写 |
| 阅读窗口 | C# WinForms + WebView2；Markdown-it + KaTeX + highlight.js（全部本地内置） |
| 通信 | 本地 HTTP + 页内 IPC，不经过任何第三方服务器 |

不依赖 PyTorch，不依赖 GPU，8 GB 内存的老机器（i3-2310M 实测）能跑。

## 安装

### 方式一：离线安装包（推荐，国内网络）

1. 下载 `AleAI-Offline-*.zip`，解压到本地磁盘（不要放在网络共享目录）；
2. 双击 **`安装（图形界面）.cmd`** —— 会打开可朗读的安装向导，全程不联网；
3. 装完重启 NVDA。

包里自带 Python、语音依赖、语音模型、渲染窗口，适合“只装了 NVDA”的新电脑。

### 方式二：在线安装包

1. 运行 `AleAI-Setup.exe`；
2. 向导会自动选最快的国内镜像下载依赖（清华 / USTC / 阿里云 / npmmirror）；
3. 装完重启 NVDA。

### 方式三：只装插件

NVDA 菜单 → 工具 → 插件商店 → 从文件安装，选 `aleAI-*.nvda-addon`。
这种方式只装插件本体，语音和 PDF 的本地依赖要另外准备。

安装完成后，第一次使用按 **NVDA+Ctrl+空格** 打开设置，填 API Key。

## 快捷键

### 全局（NVDA 里随时可用）

| 按键 | 作用 |
| --- | --- |
| `NVDA+Ctrl+空格` | 打开设置（API Key、模型、语音、快捷键） |
| `NVDA+Alt+V` | 打开聊天窗口 |
| `NVDA+Alt+空格` | 语音输入（按住说，松手发送） |
| 读屏 / 重读 / 停止 / 开关朗读 | 可在设置里自行绑定 |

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
