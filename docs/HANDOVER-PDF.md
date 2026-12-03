# Ale AI NVDA 插件交接文档：PDF 阅读模块

- 交接时间：2026-12-04
- 仓库：https://github.com/18650official/ame-nvda
- 当前版本：0.1.8
- 当前提交：见 `git log -1`
- 运行环境：NVDA 2026.3.1 / Windows 10-11 / Python 3.13（插件）/ Python 3.12（侧车）

## 1. 现在已经完成的东西

插件本身已经可用，主要能力：

- 对话窗口、控件树读取、焦点操作、点击、输入、截图、场景坐标换算。
- 文字验证码 `read_captcha`：原图加红/绿/蓝色盲滤镜，四次不带上下文的独立读数，按位投票，返回 `agree`、`conflict`、`diff_positions`。
- `verify_char` 单字第二意见，`ocr_scene` 本地 OCR 兜底。
- 说“清空上下文/缓存/历史记录”会清空对话上下文；设置里有开关。
- 安装器 0.1.8：保留配置、API Key、聊天记录；Python 和 wheel 版本记录在 `install-manifest.json`，版本不一致会清空重装。
- 安装目录生成 `uninstall.bat` / `uninstall.ps1`。
- 语音热键不再回退到 NVDA 进程内的 ctypes 录音；侧车没就绪时只报错，不崩 NVDA。

**不要回退的地方：**

- 验证码先走 `read_captcha`，不要改回让主模型自己反复裁图猜。
- 语音热键不要重新引入 `voice.record_wav` 的进程内路径，64 位 Python 3.13 下会崩 NVDA。
- 安装器升级时不要删除 `config.json`、`~/.ale-ai/key.txt`、`history.json` 和 `sessions/last.json`。
- 安装器备份不能再放回 `addons` 目录，否则 NVDA 会把备份当第二个插件加载。

## 2. PDF 模块的目标

面向视网膜色素变性、畏光、眩光、视野狭窄、低视力、色觉重度缺损的读者，把 PDF 变成可读、可导航、可逐步生成的内容。

需求：

- 深色、大字号、可重排；不要依赖用户自己开系统反色。
- 文字型 PDF 直接抽文字；扫描 PDF 走 OCR；图片自动裁出并放进 Markdown。
- 学术论文公式要能显示，文本视图要能朗读或给出公式描述。
- 支持“识别屏幕上的 PDF 这一页”，也支持整份 PDF 文件。
- 可以指定页码范围，例如第 3 到第 7 页、第 5 页之后。
- 边生成边显示；退出时没生成完就停止，不自动续跑。
- 最近 5 条记录；新上传永远是新的文件记录。
- 渲染出来的内容要能被 NVDA 聚焦、朗读、按标题导航。

## 3. 技术选型结论

### 3.1 PDF 引擎

- `pypdfium2`：BSD/Apache，约 4 MB，渲染页面、取文字块坐标、取图片、链接。逐页处理首选。
- `pdfminer.six`：MIT，约 6.3 MB，段落/文本行/字号分析，补 pypdfium2 的结构。
- `pdfplumber`：MIT，很小，文字型 PDF 的表格。
- 不要用 PyMuPDF：AGPL 或商业双许可，装进安装包会增加分发义务。

### 3.2 anydoc 的定位

anydoc 是 MIT、Rust、Windows 有 `cp310-abi3` wheel，适合 docx、pptx、xlsx、odt、rtf、epub、csv 转 Markdown。

但 PDF 这条路不适合做逐页引擎：

- 只做文字型 PDF，本地不做 OCR；扫描页只抛 `NeedsOcrError` 告诉页码。
- OCR 是 Firecrawl 托管服务，会把整份文档上传，不能按页选。
- `to_document` 对 PDF 不支持；PDF 只能出整篇 Markdown，没有页对象、没有图片资产。

结论：anydoc 用于 Office/EPUB 入口，以及“整篇快速转换”备选；PDF 分页用 pypdfium2 + pdfminer。

### 3.3 渲染与无障碍

- `wx.html2.WebView`（Edge WebView2）做视觉视图，深色、大字号、重排。
- NVDA 已合并过 wx WebView 焦点支持，但嵌入式 WebView 仍有焦点不稳的情况；必须准备降级：
  - `ui.browseableMessage(html, isHtml=True)` 逐页朗读；
  - 或 wx.TextCtrl 纯文本视图。
- 不要起本地 HTTP 服务器；直接加载本地 HTML，或用 `SetPage`；更新时用 JS 往 DOM 追加页面，避免整页 Reload 丢朗读位置。
- 文本视图是 NVDA 的主阅读面；视觉视图给低视力用户看排版。两者读同一份 Markdown。

### 3.4 公式、表格、图片

- 公式保留 LaTeX；视觉视图用 KaTeX 离线渲染；文本视图显示 LaTeX 原文，并生成一句口语描述。
- 文字型表格用 pdfplumber；扫描表格用 OCR 坐标 + 线检测，失败就保留图片并给图注。
- 图片从页面渲染结果裁切，存 `assets/`；Markdown 用 `![图注](assets/...)`，图注可由 AI 生成。

### 3.5 侧车与插件分工

- 侧车 Python 3.12：PDF 解析、OCR、图片处理、Markdown 合成；现有 `stt/server.py` 扩展 JSON 命令。
- 插件 Python 3.13：窗口、页面列表、WebView、NVDA 朗读、键盘快捷键；不导入重型原生库。
- 新增协议示例：`pdf_open`、`pdf_page`、`pdf_render`、`pdf_ocr`、`pdf_range`；每页结果单独返回，UI 逐页更新。

## 4. 数据与目录

每个项目一个目录：

```text
%APPDATA%\nvda\ale-ai\docs\<yyyymmdd-hhmmss>-<slug>\
  source.pdf            小文件复制，大文件记录路径
  manifest.json         页数、范围、状态、主题、每页状态
  pages\001.md
  assets\p001-img1.png
  index.html            按页增量生成
```

最近 5 条：启动时扫 `docs`，按最后打开时间排序；新建第 6 条时删除最旧且未打开的项目；正在看的项目不删。

## 5. 状态机

文档级：

```text
S0 空闲
  → 打开文件 → S1 选来源
S1 选屏幕页 → 截当前窗口内容区 → S4 单页渲染
S1 选文件 → S2 解析元数据（页数/加密/类型）
S2 加密 → 密码框 → 正确进 S3；取消回 S0
S2 损坏/0 页 → S7 失败
S2 正常 → S3 等范围（默认全部）
S3 确认 → S4 渲染中；取消 → S0
S4 单页完成 → S4；全部完成 → S6 完成
S4 用户暂停 → S5；继续 → S4
S4/S5 关闭窗口或退出 NVDA → S8 关闭中 → S9 归档（保留已完成页，停止后续）
S4 打开新文件 → 先 S8 归档旧项目，再 S1/S2
S6/S9 打开记录 → 只读查看，不自动续跑
```

页级：

```text
排队 → 分类（文字/扫描/混合） → 文本抽取 → OCR（扫描页）
     → 版面与阅读顺序 → 图片/公式资产 → 合成 Markdown → 已渲染
```

规则：

- 每页完成立即原子写盘；崩溃/退出不丢已完成页。
- 一页最多重试 2 次；失败记录原因，继续下一页。
- 队列优先级：当前可见页 > 后续页 > 预取。
- OCR 串行（模型线程安全），AI 调用最多并发 2。
- 取消在阶段之间检查；不强行杀正在跑的 OCR，最多等 30 秒。

### 边界条件

- 每次上传新建项目 id，即使文件相同；内容哈希只用于复用已完成页缓存。
- 范围支持“1-10”“第 3 到第 7 页”“第 5 页之后”“前 20 页”“全部”；越界提示实际页数并夹紧。
- 渲染中改范围：取消范围外排队任务，不杀在跑页，保留已完成页，更新进度分母。
- 退出没生成完：停止取新页，等在跑页最多 30 秒，落盘已完成页，标记“未完成”，不自动续跑。
- 密码 PDF：弹密码框，不保存密码；取消则失败。
- 文件被移动：记录源路径和哈希；打不开提示重新定位。
- 超大文件：超过 50 MB 不复制源文件，只记路径和哈希。
- 空白页、旋转页、裁切页：按实际 crop box 渲染；空白页写“本页无文字”。
- 双栏论文：先按 x 聚类分栏，再按栏内 y 排序；未标记的多栏 PDF 不能直接横读。
- 混合 PDF：逐页判断文字/扫描，分别走不同路径。

## 6. 深色与反色

Zotero 的经验：早期整页反色会把图片也反掉，图表颜色失真；7.1/8 改成主题机制，深色下只把图片稍微压暗。

建议：

- 自己的阅读窗口用 CSS 深色主题，不用系统反色。背景深灰而不是纯黑；正文浅灰；链接高对比；图片只 `brightness(.85)`，不 invert。
- 提供“深灰/纯黑/高对比黄黑/米色”几套主题。
- 外部 PDF 阅读器（Edge、Acrobat）才需要系统反色。用户说“太亮/白底刺眼”时，AI 先问“要开 Windows 颜色反转吗？它会反转整个屏幕，图片和图表也会变色；也可以只把我们自己的阅读窗口变深色。”确认后才按 Win+Ctrl+I，并告诉用户怎么关。
- 不要在未确认时自动开反色，也不要在退出时自动改回去。

## 7. 分阶段实施

### 阶段 0：三个原型

1. 在这台机器用 NVDA 2026.3.1 打开 `wx.html2.WebView`，确认能否进入浏览模式、H/方向键导航、焦点是否被吃掉。
2. 找一篇双栏论文，对比 pypdfium2 取字加自写分栏与 pdfminer 的结果，确认阅读顺序不横穿两栏。
3. 取一页扫描论文，比较“RapidOCR 文本 + AI 只补版面”和“AI 整页转写”的漏行率与耗时。

### 阶段 1：文字型 PDF 最小闭环

- 打开文件、页数、范围、逐页文本抽取、Markdown 文本视图、最近 5 条记录。
- 不接 AI，先把“能读、能跳页、能退出、能限制范围”跑稳。

### 阶段 2：扫描页与图片

- 页面渲染 200-300 DPI，RapidOCR 出坐标，按栏重排。
- 图片裁切、存 assets、Markdown 引用、AI 图注可选。
- 屏幕单页识别作为临时画布，不落项目记录。

### 阶段 3：公式、表格、视觉视图

- 公式 LaTeX + KaTeX + 口语描述。
- pdfplumber 表格；扫描表格兜底图片。
- WebView2 深色视觉视图与文本视图并行；NVDA 焦点与朗读验证。

### 阶段 4：打磨

- 大文件性能、缓存、失败重试、进度播报、快捷键、主题、导入导出。
- 真实论文/扫描件测试集。

## 8. 测试计划

- 单元：范围解析、分栏排序、Markdown 合成、状态机、记录清理。
- 集成：10 页文字 PDF、10 页扫描 PDF、双栏论文、含公式论文、含表格论文、加密 PDF、空白页、旋转页。
- 无障碍：NVDA 朗读每页、标题导航、图片 alt、公式描述、焦点不丢。
- 性能：100 页文字 PDF 首屏时间；扫描页每页耗时；内存峰值。
- 隐私：只在用户允许时把页面图发给 AI；默认本地 OCR。

## 9. 构建与发布

```powershell
cd D:\Dev\Rust\ALE\ame-nvda
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build-installer.ps1
```

发布：更新 `addon/manifest.ini` 版本，构建 `.nvda-addon` 和 `AleAI-Setup.exe`，`gh release create` 上传两个资产。安装器 dry-run：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build-installer.ps1 -Check
```

注意：`install.ps1` 和 `build-installer.ps1` 必须保持 UTF-8 BOM；编辑工具可能把 BOM 去掉，保存后要检查前三个字节 `EF BB BF`。

## 10. 已知风险与待决定

- WebView2 在不同 NVDA/Windows 版本上的焦点和浏览模式仍需实测。
- 公式口语描述的质量与成本；是否默认开启。
- AI 整页转写可能漏行；用 OCR 文本做覆盖率校验，AI 只补版面/公式。
- 扫描件 OCR 速度与内存；是否需要按页缓存。
- anydoc 只用于 Office/EPUB，不要拿它做 PDF 分页。
- 大文件复制策略：50 MB 以上只记录路径。
- 隐私：医疗/法律 PDF 不应默认上传；首次使用询问，设置里可关闭。

## 11. 交接清单

- 先读：`STATUS.md`、`README.md`、`addon/globalPlugins/aleAI/prompts.py`、`tools.py`、`scene_tools.py`、`context.py`。
- 验证：`tests/` 下全部测试；`installer/build-installer.ps1 -Check`。
- 不要提交：`.credentials.yaml`、API Key、用户 PDF。
- 下一步：先做阶段 0 的三个原型，再动 PDF 代码。
