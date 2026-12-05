# 状态清单（更新：0.1.19 待打包，PDF 双视口）

- 更新日期：2026-12-05
- 当前版本：0.1.19（开发中，未发布）；已发布的最新版是 0.1.16
  （<https://github.com/18650official/ame-nvda/releases/tag/v0.1.16>）
- **0.1.19 的改动清单、部署位置、打包步骤见 `docs/RELEASE-0.1.19.md`**，打包时照那份走
- 0.1.15 封存版仍在 `stable-0.1.15` 分支，tag `v0.1.15` 未动
- 运行环境：NVDA 2026.3.1 以上 / Windows 10-11 / 插件 Python 3.13（NVDA 自带）/ 侧车 Python 3.12

## 0.1.16 离线包修补：共享文件夹里安装失败

有测试者在 Mac 虚拟机的 Windows 上安装，解压到 Parallels 映射出来的共享文件夹
`\\Mac\Home\Downloads\AleAI-Offline-0.1.16\`，向导在“安装 NVDA 插件”这一步报
“插件包无效……不支持给定路径的格式”。

原因是 `Resolve-Path` 对这种路径会返回带 provider 前缀的字符串
（`Microsoft.PowerShell.Core\FileSystem::\\Mac\Home\...`）：PowerShell 自己认得，
但 `.NET` 的 `ZipFile.OpenRead` 不认，直接抛 `NotSupportedException`。
在线安装器不受影响——它从 `%TEMP%\IXP*.TMP` 运行，路径是本地的。

修法是加一个 `ConvertTo-AlePath`，把前缀去掉，所有交给 .NET 的路径都先过它：
`$script:OfflineDir`、`Find-AleAddonPackage` / `Find-AleServerScript` 的返回值、
`Test-AleAddonPackage` / `Get-AleAddonPackageVersion` / `Expand-AleZip` 的入参。
已复现验证：带前缀时 `OpenRead` 报的就是那句“不支持给定路径的格式”，归一化之后
正常读出 28 个条目。

只重新打了 0.1.16 的离线整包（内容不变，只换 `install.ps1`），
新 SHA256 `4E044151C3BB37F20978D109E3685E29F1C184CBE3F9C030E200D51EDE0E5F97`，
已覆盖 Release 上的同名资产。0.1.17 的渲染器、Office 解析器都不在这次发布里。

## 0.1.17 文档渲染窗口（Markdown 链路打通）

目标：把“模型写 Markdown → 用户看到成品”这条链路先跑通，PDF/印刷类文档的 MD 化在下一阶段接。

**它是一个独立进程，不是插件里的一个对话框。**

```
%APPDATA%\nvda\ale-ai\viewer\
  AleAIDoc.exe                       原生 WinForms 窗口 + WebView2（Chromium）
  web\index.html app.js app.css      深色高对比度界面
  web\vendor\                        markdown-it 14.1 / KaTeX 0.16.11 / highlight.js 11.10 / DOMPurify 3.1.7
```

- 进程自己开窗口、自己盯文件、自己起本地接口；NVDA 退出、插件重载都不带走它。
- 本地接口只监听 `127.0.0.1` 的随机端口，端口和窗口句柄写在
  `%APPDATA%\nvda\ale-ai\viewer.json`，另有一份 `doc-history.json` 记最近 10 个文件。
- 接口：`/api/state`（当前文件、rev、hwnd、pid、标题）、`/api/doc`（文件内容 + ETag）、
  `/api/open`、`/api/history`、`/api/diag`（页面自检：公式/代码/表格/标题数量）、
  `/api/screenshot`（窗口画面 PNG）、`/api/close`。
- 实时：宿主每 400 ms 看一次文件时间戳和大小，变了就把 rev 加一；页面带 ETag 轮询，
  304 就什么都不做，变了才重画，并且保住滚动位置。
- 渲染：markdown-it（允许内联 HTML）+ DOMPurify 消毒 + KaTeX 自动找公式 + highlight.js 高亮代码块。

**助手侧（插件）**

- `document_viewer.py`：找 exe（配置 → `%APPDATA%` → 仓库，开发时直接可用）、按需启动、
  复用已开窗口、调接口、按文件名在桌面/文档/下载里找文件（有历史记录时优先历史）。
- `render_document(file, action)`：`open` 默认；`status` 给句柄和窗口标题；`history` 列 10 条；
  `screenshot` 直接返回窗口画面；`close` 关窗。
- `write_document(text, mode, heading, where)`：`append` / `prepend` / `replace` /
  `heading`（写进某一节，`section_end` 或紧跟标题），写完等窗口 rev 变化再返回，模型能确认“真的刷新了”。
- 提示词 71-75 讲清楚：说“本地渲染”才用渲染器，说“打开”仍走默认逻辑；写文档不要用
  `run_powershell` 拼字符串；窗口自己会刷新，不要反复截图；句柄只用来定位窗口。

**依赖可追溯 / 空机器可用**

- 编译链只用 Windows 自带的 `csc.exe`（.NET Framework 4.x），不引入 SDK。
- WebView2 SDK 三份 DLL 提交在 `viewer/vendor/webview2/`（NuGet 包 1.0.4370.26，
  SHA256 `1C0DACAC…`），前端五个库提交在 `viewer/web/vendor/`，版本与来源写在
  `viewer/vendor/SOURCES.md`。
- 渲染引擎是系统级 WebView2 运行时：安装程序先查注册表（HKLM/HKCU 都查），没有就用包里带的
  微软官方离线安装器（`/silent /install`，当前用户装，不强制管理员），再没有才联网下载并校验
  微软签名。离线整包里放这份约 295 MB 的安装器，保证空机器也能装出可用的窗口。
- 在线安装器 `installer/build-installer.ps1` 会把 `viewer/dist` 压成 `viewer.zip` 一起打包
  （IExpress 只支持平铺文件，所以用 zip），安装步骤新增“步骤 f：安装文档渲染窗口”。

**测试**：`tests/test_document_viewer.py`，12 项——写入四种模式、找文件与同名候选、
状态文件失效判断，外加两个真进程用例（窗口服务 + 无窗口 `--api-only` 模式）。
全量 96 passed。

### 0.1.17 修补（用户试读后的一轮）

1. **音量调不动**：日志里那次 `run_powershell` 自己拼了 `IAudioEndpointVolume` 的 COM
   接口，虚表位置写错（`SetMasterVolumeLevelScalar` 写在第 7 槽，实际第 4 槽），
   结果抛“值不在预期的范围内”；接着改用 `keybd_event` 连按音量键——实测在同一台机器上
   音量从 50% 到 50%，**根本没生效**（注入的音量键被 NVDA 的键盘钩子挡住，外壳收不到）。
   现在改成专门的工具：`control_volume` + `addon/globalPlugins/aleAI/scripts/volume.ps1`，
   走正确的 Core Audio 接口，设完立刻回读，返回 `before` / `level` / `mute` 实测值。
   提示词第 76 条禁止再用 COM 手写或 `keybd_event` 改音量。
2. **Ctrl+W 关窗**：页面里拦截，调用 `/api/close`；同时新增 **Ctrl+= 放大 / Ctrl+- 缩小 /
   Ctrl+0 复位**（70%–200%，改 html 字号，rem/em 一起缩放，行宽跟着变）。
   缩放比例存在 `viewer-ui.json`，下次开窗沿用；`/api/zoom` 给助手用，
   `render_document` 新增 `zoom_in` / `zoom_out` / `zoom_reset` / `zoom` 四个动作。
3. **NVDA 焦点框偏**：系统缩放是 125%（`LogPixels=120`），而 `AleAIDoc.exe` 没有声明
   DPI 感知，被 Windows 位图拉伸，Chromium 报给 UIA 的矩形停在缩放前的坐标系里，
   焦点框自然对不上。新增 `viewer/src/app.manifest`（PerMonitorV2 + longPathAware），
   `csc /win32manifest:` 编译进去；实测进程 DPI 感知等级从 0（unaware）变成 2（per-monitor）。
4. **长文朗读断断续续**：页面每 500 ms 轮询一次，原来每次都会改状态栏文字，
   Chromium 就持续发无障碍事件，NVDA 的朗读被打断。现在状态栏只在文字真变时写 DOM，
   整条 `aria-hidden`，正文也只在 Markdown 内容真的变化时才重画。
5. **“描述当前这一页”**：`capture_scene` / `screenshot` 截图前先看前台——
   是自己的对话窗就自动收起（`ShowWindow(SW_MINIMIZE)`）再拍；前台是渲染窗口时，
   把页面正文放进 `document_text` 一起返回。正文由 `/api/text` 生成：标题带 `#`、
   表格按行、代码块保留、**公式用 TeX 原文**（`[公式：E = mc^2]`），比让模型读像素稳。
   别的程序（浏览器、Word）完全不受影响。

**测试**：新增缩放钳制、音量脚本用例，全量 97 passed / 1 skipped（GUI 用例需 `ALEAI_TEST_GUI=1`）。

### 0.1.17 修补（Office 文档分段转 Markdown）

**转换核心用 anydoc**（`firecrawl-anydoc`，Rust 写的预编译 wheel，本机 Office 不需要装）。
`stt/docmd.py` 负责把文档模型重新排成 Markdown，并按“页”切开：

- 一页 ≈ 1200 字符（`page_chars` 可调），在块边界切，表格、代码块、列表不会被劈开；
- pptx 的幻灯片、xlsx 的工作表都会落成 `## 标题`，一份 10 张幻灯片的 pptx ≈ 10 页；
- 转换结果缓存在 `%APPDATA%\nvda\ale-ai\doc-buffer\<名字>-<hash>\pages.json`，
  源文件的 mtime/size 变了或 `CACHE_VERSION` 变了才重转；重读缓存是毫秒级。

**图片按需求“无条件留图”**：解出来的图写进同一缓冲区的 `images\`，文件名是内容哈希
（`sha1[:16] + 扩展名`），md 里只放相对路径 `images/xxx.png`；目录上限 500 张，超了按
修改时间淘汰最旧的。渲染器新增“文档目录取文件”的路由（`/images/...`），只允许取当前
md 所在目录下的文件，挡住 `../`。

**只有“纯公式”或“很短的纯文本”才 OCR 转文字**，其余一律留图：

- 先看形状：高 ≤ 120 px、宽 ≥ 高、面积 ≤ 50 万像素，才进入 OCR（手机截图、照片、
  统计图在第 0 步就被排除——不筛的话一份带 28 张截图的 docx 要跑 3 分钟，筛完 4 秒）；
- 再看内容：OCR 文本 ≤ 24 字、单行、且像公式（含 `= + × ÷ ∫ √ ^ _` 之类）→ 输出
  `$...$`；≤ 16 字且图很扁 → 输出纯文本；其余保留为图片；
- 另外有总预算：一份文档最多 OCR 12 张图、最多 20 秒，超了剩下的全留图。

**助手侧工具 `convert_document`**：`file` 可以是文件名片段（复用文档查找），
第一次调用自动建缓冲区、转换、打开渲染窗口，写入 `start_page..end_page`（默认两页，
返回 `next_page`），之后按 `next_page` 续写，窗口跟着刷新；`probe=true` 只报总页数。
提示词 82-84、技能表 `office_render` 都已写上。

安装脚本把 `stt/docmd.py` 列进了要复制的模块（在线/离线两条路都覆盖）。

### 0.1.17 修补（渲染器对外开放接口，音量改走界面）

**渲染器不再是“只能截图看”的窗口。** 它在自己的进程里暴露一组问答接口
（`POST /api/view`，页面里的 `window.aleDocCall` 实现），助手直接调，不注入按键：

| 动作 | 返回 / 作用 |
| --- | --- |
| `position` | 阅读位置百分比、第几页/共几页、当前标题与级别、标题总数、缩放、滚动像素 |
| `outline` | 目录树：层级、标题、所在百分比 |
| `text` `scope=page` | 当前这一屏的正文（公式给 TeX） |
| `text` `scope=section` | 当前标题这一节 |
| `text` `scope=all` | 整篇 |
| `scroll` | `to=top/bottom/percent/page/heading/delta`，可直接跳到某个标题 |

插件侧工具 `document_view`（action=position/outline/text/scroll）把这些原样暴露给模型。
`capture_scene` 截到渲染器时也会附带 `document_position`。
页内判定：当前标题取“视口上方十分之一处”所在的最近标题；页码按百分比在总页数上取整，
到底时稳定显示最后一页。

**音量：先界面，后接口。** 上一轮 `control_volume` 是可靠的，但用户希望助手像人一样操作。
提示词第 80/81 条改成阶梯：先 `Win+B` 托盘或 `Win+A` 快速设置，鼠标点中音量滑块、方向键加减，
最多两次，每次都用 `control_volume(get)` 复核；没变才用 `control_volume(set)`。
并且明确：判断音量只信工具返回值，屏幕状态栏上的数字可能是 token 用量，不许拿它当音量。
`windows-shortcuts.json` 与技能表也补了 Win+B / Win+A / 托盘扬声器的路径。



**渲染器不再是“只能截图看”的窗口。** 它在自己的进程里暴露一组问答接口
（`POST /api/view`，页面里的 `window.aleDocCall` 实现），助手直接调，不注入按键：

| 动作 | 返回 / 作用 |
| --- | --- |
| `position` | 阅读位置百分比、第几页/共几页、当前标题与级别、标题总数、缩放、滚动像素 |
| `outline` | 目录树：层级、标题、所在百分比 |
| `text` `scope=page` | 当前这一屏的正文（公式给 TeX） |
| `text` `scope=section` | 当前标题这一节 |
| `text` `scope=all` | 整篇 |
| `scroll` | `to=top/bottom/percent/page/heading/delta`，可直接跳到某个标题 |

插件侧工具 `document_view`（action=position/outline/text/scroll）把这些原样暴露给模型。
`capture_scene` 截到渲染器时也会附带 `document_position`。
页内判定：当前标题取“视口上方十分之一处”所在的最近标题；页码按百分比在总页数上取整，
到底时稳定显示最后一页。

**音量：先界面，后接口。** 上一轮 `control_volume` 是可靠的，但用户希望助手像人一样操作。
提示词第 80/81 条改成阶梯：先 `Win+B` 托盘或 `Win+A` 快速设置，鼠标点中音量滑块、方向键加减，
最多两次，每次都用 `control_volume(get)` 复核；没变才用 `control_volume(set)`。
并且明确：判断音量只信工具返回值，屏幕状态栏上的数字可能是 token 用量，不许拿它当音量。
`windows-shortcuts.json` 与技能表也补了 Win+B / Win+A / 托盘扬声器的路径。

## 0.1.16 发布记录

- tag `v0.1.16` → `a0b8aef`（`-s ours` 合并了 origin/main 的 WIP 线，内容取 0.1.15 封存线 + 本轮修复）
- 产物：`aleAI-0.1.16.nvda-addon`（219715 字节）、`AleAI-Setup.exe`（466944 字节），
  已随 Release 上传，仓库根目录和 `D:\Dev\Rust\ALE\` 各留一份
- 安装器走 IExpress：install.ps1 语法检查通过、负载 7 项、未签名
- 测试：84 passed
- 旧 WIP 线保留在 `wip/minimax-and-text-captcha`（1669c9c），origin 上仍可查

## 0.1.16 离线安装包（不走网络）

21:00 那次在线安装卡在 `下载 sherpa-onnx ...` 一步，之后 4 分钟没有任何进展；再往前一次是
229 MB 模型下到一半被掐断、回退到 huggingface.co 又解析不了。这条路在国内网络下不可靠，
所以做了一个整包离线安装：

- 内容：Python 3.12.10 embeddable、20 个 wheel（sherpa-onnx 1.10.46 + sherpa-onnx-core 2.0.3、
  numpy 1.26.4、onnxruntime 1.18.1、opencv-python 4.10.0.84、rapidocr-onnxruntime 1.3.24、
  PyAudio 0.2.14 等）、SenseVoice int8 模型 228 MB + tokens、插件 0.1.16、安装脚本。
- 行为：除 `config.json` / `consent.json` 外，`%APPDATA%\nvda\ale-ai` 整个清空，再从包里
  整份拷贝；`addons\aleAI` 删掉重新解压；最后自检模型大小和依赖导入。不比较、不替换、不合并。
- 产物：`AleAI-Offline-0.1.16.zip`，288.7 MB，SHA256
  `E51EE252909937B224A58A4869FF7168CA7FAC7DD82BC1CF5F9072902D719DB5`，已挂到 0.1.16 Release。
- **安装方式是图形界面**：`AleAI-Setup.exe` 是一个 winexe 启动器（无控制台窗口），
  以隐藏窗口启动 `install.ps1`，走原来的 WPF 向导：欢迎 → 使用协议 → API Key →
  进度 → 完成；协议、隐私选项、Key 都在向导里。启动器源码 `installer/offline/launcher.cs`。
- 向导新增 `-OfflineDir` 分支：跳过下载步骤，改为“清空（保留 config/consent）→ 整份拷贝
  payload\stt → 删旧插件重解压 → 自检”。
- 脚本源码在 `installer/offline/`，沙箱里跑通过（离线 worker `success=True`，插件 0.1.16，
  模型 228.2 MB，侧车可启动）。控制台脚本只作开发兜底，不放进发布包。
- 注意：`sherpa-onnx==1.10.21` 已从 PyPI 下架，离线包用 1.10.46（`from_sense_voice` 接口相同，
  已用同一个模型实测加载成功）。

## 0.1.16 动作后强制回看，点击只认本轮截图

0.1.15 部署后实测（`ale-ai.log` 17:42–17:44 三段）暴露三件事：

- **动作后不回看**：17:42:52 点完 `click_sequence`，17:43:07 空手结束；17:43:11 和 17:44:10
  两次用**同一个哈希、同一组坐标**原样重放，中间只多了一次截图，没有读控件树。
  验证码输入和点“确定”之后也没有截图确认，凭“应该成功了”收尾。
- **图像工程没成体系**：`scene.json` 里最近四轮（17:27–17:44）只出现过 1 次 `contrast`
  （17:34:28 裁提示图标），`quantize`、`colorblind`、`som_grid` 一次都没有；`process_scene`
  大多被当成裁图工具用（crop + scale），裁出来的非等比图再被 `captcha_candidates` 拒绝。
  整段会话里 contrast + quantize 同时出现只有 17:05:09 那一次。`process_scene` 的工具说明
  （模型每一步都能看到的那段 schema）也确实没列这三个操作，规则 50 则埋在 64 条规则里。
- **验证码点击没有“操作后截图”**：`click_sequence` / `click_mark` 不在 `MUTATING_TOOLS` 里，
  于是最关键的这次点击既不触发操作前截图，也不触发操作后截图。

改动：

- `prompts.py`
  - 工作规则最前面加 ★1–★4 铁律：动作后必须 `capture_scene` 拿新图 + `read_tree`/`get_focus`
    拿控件树，两样齐了才能做下一个动作；动作前的哈希、坐标、映射、旧结论全部作废；
    失败不许原样重放；验证码同样适用（一轮内可以连着认图，但每次点击/输入/提交后必须回看）。
  - 新增规则 65：图标类验证码看不清先做图像工程（contrast + quantize，必要时 colorblind、
    som_grid），只放大不增强等于没看。
  - `SUMMARIZE_PROMPT` 不再把截图哈希、坐标、编号映射写进摘要。
- `tools.py`
  - `process_scene` 说明补上 `contrast`、`quantize`、`colorblind` 并给示例。
  - `mark_scene` 的 `boxes` 改为可选（`mark()` 本来就支持自动检测，schema 之前写错了）。
  - `click_scene`/`click_sequence`/`click_mark` 说明加“动作之后必须重新截图确认”。
- `review.py`（新增）：动作后回看闸门。
  - 动作之后缺截图或缺控件树：下一个动作直接返回错误、不执行（`review_block` 事件）。
  - 按哈希点击只认本回合 `capture_scene` 的图或它的派生图；动作之前、上一轮的哈希拒绝。
  - 只移动焦点（`focus_node`）不算动作：它不改内容，但填表、输入前都要先聚焦；
    连它也要回看，日常输入会变成"聚焦→截图→读树→输入"。
  - 验证码最后 20 秒（催点话术已经禁止截图）、`_scene_blocked` 惩罚状态、
    截图额度用尽这三种情况放行，不碰封存的 60 秒流程。
- `__init__.py`
  - `MUTATING_TOOLS` 改为引用 `action_review.MUTATING_TOOLS`，补上 `click_sequence`、`click_mark`、
    `minimize_window`、`restore_chat`、`run_powershell`、`windows_action`。
  - 工具分发接上闸门，新回合清空“可点击哈希”。
  - 失败的动作不改变回看状态（被拦下的调用什么都没改）。

测试：`tests/test_review.py` 新增 8 条，全套 64 passed。

回退：`git checkout stable-0.1.15` 即回到 0.1.15 封存版；本改动在 `fix/post-action-review` 分支。

### 0.1.16 调整：文字点选题（极验）点错顺序

20:20 那轮极验 demo：提示行是“请在下图依次点击 **银鱼柳**”，模型自己的 brief 也写着
“依次点击银鱼柳”，但 `click_sequence` 实际点的是：

```
第 1 下  图片(32,55)  → 屏幕(1158,644)  左上那个“银”      ✓
第 2 下  图片(205,66) → 屏幕(1417,661)  右上那个黄字
第 3 下  图片(185,114)→ 屏幕(1387,733)  右下那个红字
```

三个位置都点在字上了，但顺序是“银→右上→右下”，也就是按屏幕位置扫下来的，
不是提示要的“银→鱼→柳”——后两个反了。

结论：**不是记忆丢了，也不是没看见字**（提示它读对了，三个字形也都定位到了）。
卡在“把提示的字和图上变形后的字形对上”：这两个字是 3D 透视 + 变色 + 花背景，
模型分不清哪个是“鱼”哪个是“柳”，于是退回按屏幕位置排序。

修复：

- `prompts.py` 规则 70：文字点选题先把提示抄成“银→鱼→柳”，再给每个字找位置、
  写成“1 银=左上，2 鱼=右下，3 柳=右上”，最后按编号给坐标；**不许按屏幕扫点**；
  认不准的变形字单独裁开放大，认准了再排。
- 验证码模式图片保留 4 → **5** 张（用户要求），让提示行多留一会儿；
  代价是每轮多约 1.2k token。

B 站封存部分（规则 45-59、点击工具）一行没改。测试 84 passed。

### 0.1.16 修正：验证码框还是短了一截，最后一个字被切

20:10 那轮（页面上的验证码是 5DSX）：模型把框给到 capture 的 x=938 到 1035，
而验证码元素实际到 x≈1063——**最后一个 X 整块被切掉**，四路读成 5 D S（第三位把握只有 3）。
16 像素的留边不够，因为它短了将近 28 像素。

对照实验（同一张 616 截图，4 个色盲通道各读一次）：

```
模型框 938-1035（97x56）      → 5 D S        （X 完全没了）
16 像素留边 922-1051(129x88)  → 5 D S X      （四路一致，X 把握 3）
更宽 910-1080（170x110）      → 5 D S X
```

修复：框的留边从“16 像素 / 10%”改成“**30% 且至少 24 像素**”（纵向 30%、至少 18），
`_padded_crop_of_crop`（模型先裁再读的情况）同样处理。按这个规则，97 宽的框会自动扩到
155 宽，正好盖住被切掉的 X。

另外：`read_captcha` 现在会把结果记进 `ale-ai.log`（`captcha_read` 事件，含 text、
每路把握分、四路读数、tie/conflict），下次失败不用再靠猜。

还有一个和识别无关但影响成败的点：这几次截图里账号和密码都是空的（红字“请输入账号/
请输入密码”），点登录必然失败，而且一次无效提交会把填好的验证码作废。规则 68 补了一句：
必填项还空着时，填完验证码就停手，把登录留给用户。

B 站封存部分一行没改。测试 84 passed。

### 0.1.16 调整：文字验证码改成“逐字把握分”，平票才回原图

19:58 那轮（新验证码，真值 3AC6）用加边后的框读对了，填 3AC6 通过。但把同一张图
（587 号，150x79）重新跑四通道，模型给出的其实是**逐字把握**：

```
原图    3(4) A(4) C(4) 6(4)   → 3AC6
红色盲  3(4) F(4) C(4) 6(4)   → 3FC6
绿色盲  3(5) F(4) C(5) 6(5)   → 3FC6（把握最高，但错）
蓝色盲  3(4) A(4) C(4) 6(4)   → 3AC6
```

整串按“最高把握”选会选中绿色盲的 3FC6（错）；按**逐字加总**选：第二位 A=8、F=8 打平，
回原图的 A，结果正好是 3AC6。所以采用逐字把握：

- `CAPTCHA_READ_PROMPT`：要求每个字符一行“字符 空格 1-5 的把握”。
- `parse_captcha_answer`：兼容逐行（`3 5 / A 4 / C 4 / 6 4`）和整串（`3AC6 4`）两种格式。
- `read_captcha`：逐位把四个通道的把握分相加，分数最高的字胜出；该位打平就**无条件用原图**
  这一位；四个通道都没给把握分时退回多数票（平票仍回原图）。新增 `scores` 字段。
- 原来的“整串最高分”只在拿不到逐字数据时使用。

这样既满足“把握最高的优先、平票回原图”，又不会因为某一个通道整串把握虚高就带偏整串。

B 站封存部分一行没改。测试：新增逐字把握、平票回原图、解析两种格式，全套 84 passed。

### 0.1.16 修正：文字验证码的框切掉了首尾字符

19:39 那轮，第二次验证码（真值 3FC6）四次投票打成 2:2（3FCG / 3FC6），模型判 conflict，
没敢填，直接去点了“登录”。查图发现根因是**框切掉了最后一个字**：

- 模型给 `read_captcha` 的区域是 (948,461)-(1060,498)，即 112x37；裁出来只剩
  “3FC” 加半个“6”，最后一个字的右半边被切掉，所以 6 会被读成 G。
- 复现（同一张图、同样的 4 通道）：切边版本 `3FC6 / 3C6 / 3FC6 / 3FCC6`；
  把框各向外放 18/16 像素后 `3FC6 / 3FC6 / 3FC6 / 3AC6`（3:1 正确）。
- 也就是说：**投票本身没错，是喂进去的图缺字**。

修复（只动文字验证码，B 站点选部分一律未改）：

- `tools.py` `read_captcha`：
  - 给的框自动向外扩：横向至少 16 像素或 10%，纵向至少 16 像素或 15%，并夹在父图内。
  - 模型先 `crop_scene` 再直接读这张裁图时，从父图按记录重新裁一圈（+16 像素），
    等于替它把切掉的边补回来。
  - 逐位投票；**平票的那一位改用“原图”通道的读数**（用户要求：1:1 用原图），
    只有四次读数彼此全不一样（`conflict`）才刷新，不再因为平票就放弃。
  - 返回里新增 `tie`，note 直接写“直接输入，不要再 verify_char、不要裁字复查、不要刷新”。
- `prompts.py` 规则 60-64 改写：`read_captcha` 是权威读数，`agree`/`tie`/`diff_positions`
  都直接输入；只有 `conflict` 才刷新；不再鼓励自己裁字复查或反复 verify_char。

B 站封存部分（规则 45/46/50/51/58/58b/58c/59、`CAPTCHA_TOOL_LIMITS`、
`click_sequence`/`click_mark`/`mark_scene`/`captcha_candidates`/`captcha_zoom`）
这一轮一行没改。

测试：新增“框会加边”“先裁再读会从父图重裁”“平票用原图”“多数直接可用”，全套 80 passed。

### 0.1.16 修正：点“确定”点在验证码图片的空白处

18:43:47 那轮：三个图标点得对（屏幕 803,575 / 877,586 / 981,571），点“确定”却用了
**511 号那张只框住验证码图片的裁剪图**（816x510，屏幕矩形 777,393 408x254）：
点 (620,484) → 屏幕 (1087,634)，落在验证码图片内部，不是按钮。之后 (358,714) 越界被拒，
(470,380) 在整屏图上又估偏到 (705,570)（弹窗左边）。

根因：确定/刷新/登录 根本不在“只框住验证码图片”的裁剪图里，模型却在那张图上估坐标；
第 3 次截图上限又挡住了新的整屏图。按钮其实在控件树里有名字和 bounds。

修复：

- `tools.py`：`capture_scene` 现在**同时返回控件树**（`tree` 字段，depth 6 / 160 节点），
  截图和读树一次完成，不是二选一；`_scene_image` 把 tree 透传出去。
- `action_review.py`：一次成功的 `capture_scene` 同时算作“截图 + 控件树”，
  回看闸门不再要求额外 `read_tree`。
- `prompts.py` 规则 69：确定/刷新/换一张/登录 不要在没有按钮的验证码裁剪图上估坐标；
  先用 `find_node` 按名字找，用返回的 bounds 中心点击；找不到再用整屏截图。
- `capture_scene` 的工具说明也写明它会带控件树。

测试：新增“capture_scene 带树”“只有 screenshot 不算回看”，全套 76 passed。

### 0.1.16 调整：验证码留 4 张图，新回合清空旧图并标时间

`keep=2` 被证明不够：18:29 那轮点击时，提示行图（483）和编号图（487）已经被模型后来裁的
488/489/490 挤掉，它手里只剩两张局部图标图，于是把 4 个候选全点了。

- `__init__.py`：`CAPTCHA_IMAGE_KEEP = 4`、`IMAGE_KEEP = 3`。4 张刚好能同时留住
  “提示行（题目几个、什么顺序）+ 增强主图 + 编号图 + 最新局部”；每张 1280 宽的图约
  1～1.5k token，再多就明显拖慢、也更容易让模型在碎片之间反复比较。
- 每张图带时间和来源：`18:29:35 captcha_candidates 返回的截图（现在有效）`；
  动作前后那组图也标了时间。
- 新回合开始调用 `context.drop_images()`：清掉所有带图的消息（图片本来就没写进持久上下文，
  这一步是兜底，防止以后改动把旧图带进来），并在用户请求后面追加一句
  `【18:41:09 新的一轮】前面记录里的截图、坐标、编号和验证码读数都只是历史……旧图和新图对不上时，一律信新的`。
- 规则 ★2 补一句：每张图都带时间和来源，比最近一次动作还早的图只是历史。

测试：新增“keep=4 能留住一整轮”“drop_images 只删带图消息”，全套 74 passed。

### 0.1.16 修正：题目要 3 个，它点了 4 个

2026-12-04 18:29 那轮：提示行是“请在下图依次点击,看不清可刷新”加 **3 枚**图标，
主图上检测到 **4 枚**。18:29:54 `click_sequence` 在 680x280 的编号图上给了 4 组点：

    [[188,166],[380,132],[246,243],[362,238]]
    → 屏幕 (846,552) (990,527) (890,609) (976,606)

这四组正好落在【1】【2】【3】【4】四个编号框的中心——四枚都点准了，但多点了 1 枚，
判错；随后点“确定”提交失败，换了一张新题，确定按钮变灰，18:30:17 和 18:30:23
又对着灰按钮点了两次（第二次是 `captcha_force` 推的）。

关键细节：点的时候，提示行那张图（483）和编号图（487）**已经被 `prune_images(keep=2)`
挤掉了**——18:29:44 和 18:29:47 又裁了两张图标局部图，最近两张图就是它们。
模型手里只剩“四个图标”的局部图和一句“已编号 4 个框”，没有“题目要 3 个”的依据，
于是把检测到的候选全点了。规则 50 ① 要求“把顺序用文字写下来”，这轮没做到。

修复：

- `prompts.py` 规则 67：题目要几个就点几个；主图常有一两枚干扰项，多一枚就是错；
  不许“两个都点”或“把候选全点一遍”；点击前数 points 的个数。
- `prompts.py` 规则 68：确定按钮灰着、点了没反应，不要重复点同一个坐标，
  先看验证码是不是换了一张；换了就重新读题、重新编号，旧坐标作废。
- `tools.py`：`mark_scene`/`captcha_candidates` 的说明都加一句“编号是主图上检测到的
  全部图标，可能比题目多，题目要几个就点几个”。
- `tools.py`：验证码模式下 `click_sequence` 返回里加一句“已点 N 个，数量不相等就别点确定”。

测试：新增规则 67/68 的断言，全套 72 passed。

**没有动**：`prune_images(keep=2)` 属于封存范围，但这轮正是被它挤掉参考图。
要不要在验证码模式放宽到 3 到 4 张，等确认——放宽会多花 token，也会让模型更慢。

### 0.1.16 修正：编号图上的坐标点飞到弹窗外面

2026-12-04 18:12 那轮：点中两个图标，第三次点击（想点“确定/登录”）飞到弹窗外面，
把验证码弹窗一起点关了。截图树还原：

- 18:12:48 `capture_scene(scope=screen)` → 节点 464：图片 1280x720，屏幕矩形 0,0 1920x1080，
  比例 1.5，映射正确。
- 18:13:17 `mark_scene` → 节点 476：464 的 `som_boxes` 变体，图片 **3840x2160**，
  屏幕矩形还是 1920x1080（宽高比一致，`_check_ratio` 放行，继承没出错）。
- 18:13:30 用 464 + [[650,327],[702,327]] 点击 → 屏幕 (975,491)、(1053,491)，命中两个图标。
- 18:13:37 用 476 + [[975,491],[844,596]] 点击。按 476 的图片尺寸换算，这两点落在
  屏幕 (488,246)、(422,298)——弹窗在 x≈742 右边，所以点在弹窗外面的页面上，弹窗关了。

根因不是场景树算错，而是**模型不知道图片的真实像素**。把 3840x2160 的编号图交给它，
它按 1920x1080 读数。实测（同一张 476 直接问模型）它回答 (832,587)、(1000,486)、(1074,486)，
并在推理里写“图像宽度约1920，高度约1080”；我们却按 3840 换算，整组坐标正好缩小一半。
3840/2 = 1920 恰好等于屏幕宽度，所以这些数字看着像屏幕坐标，实际是“被它当成 1080p 的图片坐标”。

修复：

- `scene_tools.py`
  - `MAX_IMAGE_WIDTH = 1280`：`capture`、`process` 的输出都压到这个宽度以内，
    `mark` 的放大倍数按父图计算（1280 宽的满屏图不再放大成 3840x2160）。
  - 等比缩放不影响 `marks` 的 screen：`image_to_screen` 用同一个系数换算，测试里锁死了。
- `tools.py`
  - `click_sequence` 现在真的接受编号：`points: [2,1]` 或 `{"n": 2}`（schema 早就这么写，
    实现只认 [x,y]）。
  - 传进来的点如果落在某个编号的 `screen` 坐标上（±16 px），按编号点击，不再当图片像素。
  - `click_scene` 同样处理；每次点击记一条 `click_sequence`/`click_scene` 日志，
    含图片尺寸、屏幕矩形、换算后的屏幕点，下次再飞能直接对账。
- `prompts.py` 规则 66：图片坐标就是那张图的像素（图宽不超过 1280）；编号图只读编号，
  点击用 `click_mark` 或 `click_sequence(points=[编号…])`；`marks` 的 screen 是屏幕坐标。

同一轮还暴露了第二个坑，正是“特殊截图没有重新继承矩形”：

- `process_scene(ops=[{"op":"crop"},…])` 建的变体只换图、**不换屏幕矩形**。日志里
  节点 461（`crop,contrast,quantize,scale`，图片 532x276）和 463（`crop`，280x330）
  的屏幕矩形都还是 0,0 1920x1080。在它们上面换算，坐标会被放大 3 倍以上。
  模型这轮恰好用 464（原图）和 476（整屏 3 倍编号图）点击，没直接踩到，但 467/469/475
  这条链已经是坏的（18:12:57 `mark_scene` 就被“拼接/变形图”拒了）。
- 修法：`process_scene` 一律拒绝 `crop`（工具层和 `SceneSession._normalize_ops` 各拦一次），
  裁切只能走 `crop_scene`——那里会把新的屏幕矩形算出来。`captcha_zoom` 内部用的是
  `crop()` + `process(scale)`，不受影响。

另外核实：18:13:37 那次“登录”点击**没有**重新截图，用的是 18:13:17 的 476；
当时只剩 16 秒，处于催点豁免区，回看闸门放行——这次飞出去是坐标空间混了，不是闸门没开。

测试：新增 6 条（编号图不超 1280、process 结果不超 1280、click_sequence 认编号、
认 marks 的 screen、普通图片坐标照旧、process_scene 拒绝 crop），全套 70 passed。

### 0.1.16 修正：模块名 `review` 撞上 NVDA 自带的 review.py

第一次部署 0.1.16 后，NVDA 里所有快捷键消失、助手打不开。
用 `nvda.exe -l 10` 重启后 `%TEMP%\nvda.log` 里有：

    Error importing global plugin aleAI
      File "...\addons\aleAI\globalPlugins\aleAI\__init__.py", line 74, in <module>
    AttributeError: module 'review' has no attribute 'MUTATING_TOOLS'

原因：NVDA 自带一个 `review.py`（审查光标），打包在 `C:\Program Files\NVDA\library.zip` 里，
并且排在插件目录前面。`import review` 拿到的是 NVDA 那个模块，插件在 import 阶段就失败，
NVDA 于是既没加载插件、也没绑定任何快捷键——不是配置文件丢了。
改名 `action_review.py` 后正常，日志里会出现 `Ale AI: 已绑定 N 个快捷键`。

教训：插件内的模块不要用 `review` 这种 NVDA 自带的模块名（`tree`、`context` 也是高危名），
新模块名要么带前缀，要么起得足够独特。

## 0.1.15 验证码恢复图像工程，堵住"乱点"

**实测通过：`captcha_mode` → `click_sequence` 16 秒（2026-12-04 14:22:52 → 14:23:08），
回合内只截屏 3 次，第 4 次被 `captcha_tool_cap` 拦下。
B 站图片点选验证码到此封存，见 [docs/captcha-frozen.md](docs/captcha-frozen.md)
（封存范围、硬参数、回归点都在里面）。**

0.1.14 之后仍然乱点，日志（`%APPDATA%\NVDA\ale-ai\ale-ai.log`，14:07:50 那轮）显示：
60 秒里 21 步，`capture_scene` 8 次、`captcha_zoom` 9 次、`captcha_candidates` 只有 1 次，
然后连着 4 次 `click_sequence`/`click_scene` 用不同的哈希、彼此矛盾的坐标点击——就是乱点。

三个根因：

- **提示词被简化**（`89ec414` “Make captcha numbering produce clickable coordinates”）。
  它把规则 50 里的 “quantize 256 色 + som_grid 九宫格 + mark_scene 编号” 整段换成了
  “直接 mark_scene 自动检测候选”。图像工程那一步就此从规则里消失，只剩
  `captcha_knowledge` 表格里一句不起眼的建议——模型不再做任何 `process_scene` 增强，
  于是一路 `capture_scene` + `captcha_zoom` 反复看同一张图。
- **`prune_images(keep=1)`**：验证码回合只留最后一帧图。`captcha_zoom`（提示行）和
  `captcha_candidates`（编号主图）在同一步返回两张图时，后一张立刻把前一张挤掉；
  再截一次屏，两张全没。模型只能凭记忆里的顺序去点，点错就成了乱点。
- **规则 58/58c 与催点话术授权盲点**：`efc7029` 加的 “如果编号两次都不准，允许直接
  click_scene 点你算出的坐标”、58c 的 “直接用已有坐标”，以及 `CAPTCHA_URGE_*` 里的
  “看不清也要点”“宁可点错也得点”，把“没有依据也要点”写成了指令。

修复：

- `prompts.py`
  - 规则 50 恢复三段式：① `captcha_zoom` 认顺序并**用文字记下**（截图会被清理，文字能留下）；
    ② 主图先 `process_scene` 增强（`contrast` + `quantize`，颜色相近加 `colorblind`，
    图标拥挤加 `som_grid`）再 `captcha_candidates`/`mark_scene` 拿编号映射；
    ③ `click_sequence`/`click_mark` 批量点。
  - 规则 45 说明“反复整屏截图会换哈希、编号作废”是超时首因；规则 46 改为“点已编号的目标”。
  - 规则 58 恢复“禁止目测、禁止凭印象写坐标”，坐标必须来自工具返回的 marks；
    58c 明确“没有映射就如实说识别不了并请用户刷新，绝对不要随机点”。
  - `CAPTCHA_URGE_20/8`、`CAPTCHA_FORCE_NOW` 去掉“看不清也要点/宁可点错”，
    改成“用已有 marks 的 screen 坐标点出去”。
- `__init__.py`
  - `prune_images` 固定 `keep=2`：提示行图与编号图可以同时在场。
  - 新增 `CAPTCHA_TOOL_LIMITS` 与 `_captcha_tool_guard()`：验证码回合内
    `capture_scene` 上限 3、`captcha_zoom` 4、`crop_scene` 4、`process_scene` 5。
    超限直接返回错误文案并把模型推向编号/点击，日志记 `captcha_tool_cap`。
    提示词劝不住 8 次截图，限额劝得住。
- `scene_tools.py`：宽高比检查抽成 `_check_ratio()`，并接到 `mark()` 上——
  在 som_grid/montage 这类拼接图上编号，算出的屏幕坐标一定是错的，直接报错，
  提示改用等比变体（contrast/quantize/colorblind）再编号。
- `tests/`：`test_prompts.py` 守提示词；`test_scene_tools.py` 补了“拼接图禁止编号”
  与“marks 中心点换算到 1920×1080 应为 180,180”。`pytest` 56 passed。

## 0.1.14 坐标护栏：乱点和“鼠标飞出去”（已在本机验证）

实测那一轮：`click_sequence` 带 hash `…229-a95898`（780×780 的方图）却传了
`[[821,509],[829,610],[1072,595]]`，被 0.1.12 加的边界检查拦下（“不在图片 780x780 内”）。
但紧接着两次成功的点击没有记录参数，看不清它点的是哪张图——于是同时补了三层。

根因（执行树核对）：

- `SceneTree.image_to_screen()` 是 `left + x * width / image_width`，
  **要求图片宽高比与屏幕矩形一致**。`captcha_candidates` 的拼接图、`som_grid` 九宫格
  这类图不满足这个前提，x 和 y 会按两个不同比例放大（方图对 1920×1080：x 方向 2.46 倍、
  y 方向 1.38 倍），坐标直接被推到屏幕外。
- `_normalize_shot()` 对 `screen.Shot` 用的是 `result.width/height`（**编码前**的物理尺寸），
  而 `_encode` 会把宽度压到 1600。宽图不走 `scale_to_height` 时，节点记录的图片尺寸比真实
  JPEG 大，比例就整体算错。

修复：

- `scene_tools._check_point`：宽高比与屏幕矩形相差超过 2% 的图，禁止坐标点击，
  提示改用 `mark_scene`/`captcha_candidates` 的编号（`click_mark`）。
- `scene_tools._check_screen_point`：换算结果必须落在虚拟屏幕内，否则报错而不是移动鼠标；
  `click`/`drag`/`scroll` 统一走这道检查。
- `_normalize_shot`：`Shot` 不再信任 `result.width/height`，一律用 JPEG 的真实尺寸。
- `__init__.py` 新增 `CLICK_TOOLS`：`click_scene`/`click_mark`/`click_sequence`/`drag_scene`/
  `scroll_scene` **成功时也记录参数**，下次能直接看出它点的是哪张图、哪个坐标。

验证：新增 3 个护栏测试（变形图拒绝、屏幕外拒绝、正常点击仍返回 960,540），
`pytest` 50 passed，8 个测试文件单独运行全部通过。

## 0.1.13 验证码 60 秒硬倒计时（已在本机验证）

现象：一轮 16 步、18 次工具、53 秒，一次没点；每步 prompt 已经 37k–43k token，
单步 2–4 秒，时间全花在“看”上。查日志发现两条**我们自己下的指令**在拖慢它：

- 超过 30 秒或 15 步时注入“请先调用 think 写一句判断”，白送一轮模型调用；
- 临近超时注入“停止新操作，用两句话总结”，等于把最后 20 秒也浪费掉。

改动：

- `enter_captcha_mode` 的预算从 120 秒改成 **60 秒**（`tools.CAPTCHA_SECONDS`）。
- 用户话里出现“验证码”就**自动开始计时**，不再依赖模型自己调 `enter_captcha_mode`
  （它不调的话整套策略不生效），日志里记为 `captcha_auto`。
- 三级强化，只在验证码模式：
  - 剩 20 秒：注入催促，禁止再截图/放大/编号/think，只许 `click_sequence`；
  - 剩 8 秒：再逼一次，并**直接停用**看图和思考类工具（`_scene_blocked`）；
  - 到 0 秒：注入“时间到，只能点”，并再给最多 8 秒收尾，然后强制结束本轮。
- 验证码模式**不催 think、不写总结、图片只留 1 张**（`prune_images keep=1`）；
  模型空手而归时直接逼它点，而不是再让它截图。
- **删除 `think` 工具**（schema 里移除，实现保留），并删掉提示词里“先调用 think”的规则；
  日志显示它被调用 11 次，每次都要多一轮往返。

验证：`pytest` 47 passed，`compileall` 通过，`think` 已不在工具表里。
下一轮日志里会出现 `captcha_auto` / `captcha_urge` / `captcha_force` 三个事件，可据此确认生效。

## 0.1.12 场景层数与工具停用修复（已在本机验证）

实测一轮 20 步里有两处硬阻塞，都不是模型“想不明白”，是代码把它挡住了：

- `crop_scene` 两次报“截图深度超过上限 3”：`SceneTree.crop` 用的是 `max_depth`（3），
  而 `add_variant`（放大/增强）用的是 `max_variant_depth`（8）。同一个 depth 计数器两套上限，
  于是“放大过的图不能再裁”，提示行的小图标永远放不大。
- 连续两次场景失败后 `_scene_blocked` 把 `SCENE_TOOLS` 整体停用，**连 `click_scene` 都发不出去**。
  验证码画在画布上、控件树里没有目标时，这就成了死锁。

修复：

- `scene.py` / `scene_tools.py`：裁切、放大、增强共用 `max_variant_depth`，`max_depth` 不再拦截派生层。
- `__init__.py`：新增 `SCENE_LOOK_TOOLS`，连续失败只停用“看一眼”的工具（截图/裁切/放大/编号），
  `click_scene`、`click_sequence`、`drag_scene`、`scroll_scene` 照常可用；失败提示也改成这个说法。
- 坐标边界：`click`/`drag`/`scroll` 统一先 `_check_point` 再换算屏幕坐标（原来 click 是先换算后校验，
  drag/scroll 完全不校验）；`click_sequence` 先校验全部点再开始点，避免第 3 个点越界时前两个已经点出去。
- `prompts`：新增 58b（截屏前确认前台窗口，`read_tree` 只有个位数节点就是焦点跑偏）、
  58c（被停用后直接用已有坐标点，不要继续截图）；58 改为“树能定位用 find_node，画布图标先编号，
  编号两次不准允许在已放大的图上直接 click_scene”。

验证：`pytest` 47 passed；`tests/test_scene_tools.py`（25 项）与 `tests/test_scene.py` 单独运行都通过；
新增 `test_crop_after_enlarging_is_allowed` 覆盖“放大后还能再裁”；`test_scene.py` 的裁切上限断言
改为跟随 `max_variant_depth`。

## 0.1.11 图标验证码“只放大不点击”修复（已在本机验证）

现象：B 站“依次点击图标”验证码，模型连续 20 步反复 `captcha_zoom`/`crop_scene`，
从不编号、点击次数一直是 0。

三个原因叠在一起：

- `mark_scene` 必须传 `boxes`，而模型没法从图里算出像素框；不给框就报“没有要标记的候选框”，
  于是它干脆不用编号。
- `candidates` 检测出的候选坐标被 `[0]` 丢掉了：只返回了编号对照图，没有“编号→坐标”映射，
  编号看得见、点不到。
- 上一轮 `NameError` 的失败记录留在对话上下文里，模型自己写着“mark_scene 报插件 bug，
  改用裁图放大，不用 mark_scene”。

修复：

- `image_ops`：`candidates` 现在同时回传候选框，并把 cv2 的 `(x, y, w, h)` 转成
  `som_boxes`/`mark` 需要的 `(x1, y1, x2, y2)`；`apply()` 支持“既出新图又带数据”的操作。
- `scene_tools`：`mark_scene` 不传 `boxes` 时自动检测候选再编号；`candidates()` 检测完直接在
  原图上编号，返回带 screen 坐标的编号映射。
- `tools`：`captcha_candidates` 也会把编号注册进 `scene_marks`，`click_mark` 能直接用；
  `mark_scene`/`captcha_zoom` 的返回说明改成“编号→click_mark”，并写明“看清后不要再放大”。
- `prompts`：规则 50/51/59 改为“提示行放大一次 → 主图自动编号 → 一次给出编号顺序 → 批量点击”，
  并规定同一区域最多放大 2 次。

验证：拿本机真实验证码截图（900×840）走侧车 `image` 命令，返回 6 个候选框，
坐标全部落在图内；`pytest` 47 passed，8 个测试文件单独运行全部 OK。

## 0.1.9 语音“没有在后台运行”修复（已在本机验证）

**根因**：安装程序用 Python 3.12 embeddable 当侧车运行时，它是 `_pth` 模式，不会把脚本
所在目录放进 `sys.path`。`stt/server.py` 很早就 `import image_ops`，于是进程启动即
`ModuleNotFoundError: No module named 'image_ops'` 退出，端口 37660 从来没有监听。插件按
语音键只能报“本地语音服务没有启动”，看起来像麦克风坏了，其实是侧车根本没起来。

**修复**：

- `stt/server.py` 自己把 `ROOT` 插进 `sys.path`，不再依赖启动方式。
- 安装程序新增“步骤 j：自检语音服务”：装完真的启动一次侧车，90 秒内等端口监听；失败就把
  子进程 stderr 和 `stt.log` 末尾写进安装失败原因，不再出现“装完看起来成功、用的时候才发现坏”。
- 插件路径解析改成多候选：配置 → `%APPDATA%\nvda\ale-ai\stt` → 插件目录 → 仓库
  （`ame-nvda`、`ale-nvda` 都试）→ `.venv` / 系统 Python。换电脑、改仓库目录名都能找到。
- 语音失败提示会带上 `stt.log` 末尾几行，不用再去翻文件。
- `pick_device` 跳过远程桌面与虚拟声卡（远程音频、ToDesk、Steam、VoiceMeeter、VB-Audio…）
  和“声音映射器”，默认优先实体麦克风。
- wheel 下载地址不再用“把 pythonhosted 域名替换成清华/中科大”的拼法（路径不匹配，会 404/403），
  改成从镜像 simple 索引里取真实地址；顺序为清华 → 阿里云 → 官方。

**验证（本机 Windows 11 / NVDA 2026.3.2）**：

- 修复前：侧车约 0 秒退出，`ModuleNotFoundError: No module named 'image_ops'`。
- 修复后：模型 5 秒加载完成，`READY 37660`，`{"cmd":"ping"}` 返回 `{"ok": true, "ready": true}`，
  能列出 12 个录音设备。
- 开发用 `.venv`（Python 3.12 + 清华源安装的依赖）跑同一份 `server.py`：模型 1.7 秒加载，同样通过。
- `pytest tests`：45 passed。

## 0.1.7 安装器修复（已验证）

- 升级保留 `config.json` 的所有键、API Key（`key.txt` 或 `config.api.api_key`）和聊天记录；
  新增设置键由插件默认值补齐。
- 安装向导里新填 API Key 时，同时写入 `key.txt` 和 `config.api.api_key`；留空则不动原 Key。
- 隐私选项（`consent.json`）会预加载；选项未变化时保留原同意时间。
- Python 目录写版本标记，版本不一致时清空重装。
- wheel 依赖写 `install-manifest.json`，记录每个包的名称、版本、文件名；指纹不一致时清空
  `vendor` 重新安装；旧版本没有记录时首次升级会重装一次。
- 旧插件备份移到 `%APPDATA%\nvda\ale-ai\backups`，不再留在 `addons` 目录里被 NVDA 当成第二个插件加载。
- 自动移走 `%APPDATA%\nvda\globalPlugins\aleAI` 旧开发版，删除 `aleAI.disabled` 和旧的 `aleAI.bak-*`。
- 安装完成弹窗询问是否立即重启 NVDA；完成页显示安装后的版本，并提示必须重启。
- 生成 `uninstall.bat` 与 `uninstall.ps1`：删除 `addons` 里的插件、旧 `globalPlugins` 副本，
  可选删除配置、聊天记录、Key 和模型。
- 安装器启动失败会写 `%TEMP%\AleAI-install-crash.log`，避免静默退出。
- 安装包 dry-run 通过，只剩 Hugging Face 主地址超时的网络警告。

## 0.1.6 验证码与上下文（已验证）

- 验证码权威识别 `read_captcha`：只框验证码图，原图加红色盲、绿色盲、蓝色盲三种滤镜，
  各放大 5 倍、对比度 1.3，分四次发给不带系统提示、不带工具、不带历史的新请求；按位投票，
  返回 `text`、`agree`、`conflict`、`diff_positions`、`votes`。
- 验证码决策链：四次一致直接输入；1-2 位不同只复查那几位（`verify_char`，`ocr_scene` 保底）；
  四次完全不同直接刷新验证码。
- 上下文清空：说“清空上下文/缓存/历史记录/对话”等即清空消息、摘要、输入历史和思考记录，
  长期归档保留；同一句带“识别/输入”等任务时，清完继续做。设置里新增“说清空上下文时自动清空”
  开关，默认开。
- 当轮截图只保留最近 2 张（`prune_images`），旧图移出上下文；模型日志新增 ptok/ctok，
  可量化上下文占用。实测单轮约 23k-25k token。
- 文字验证码规则改为先看结构：0 是闭合椭圆、D 有直边加弧、Y 有单竖、X 是四臂交叉；
  禁止用“被旋转的 0”解释带直边的形状；两视角一致才输入。
- 本地逐字 OCR：`ocr_scene` 支持 `split=N` 或 `cells`；实测 RapidOCR 对扭曲手写体验证码
  整串和单字都返回空，因此只作弱参考。
- 安装包：`build-installer` 把 `image_ops.py`、`ocr.py` 和 `server.py` 一起打进负载，
  `install.ps1` 复制到 `stt` 目录；wheel 解析支持 cp3x-abi3，跳过 Python 2 的 `pyreadline`，
  修掉 opencv 被误判为“没有 wheel”的阻塞。
- 单元测试：core 16、image_ops、ocr_cells 4、input_release、scene 5、scene_mapping 9、
  scene_tools 25，全部通过。
- 实机样本：QDY 四次独立读数全部正确；SQM9 四次全部正确（旧主模型读成 SOM9）。

## 仍需人工确认

- 在 NVDA 里实按语音热键：本机只验证到“侧车能起、端口能应答”，没有在夜间真正开 NVDA 录音。
- 真实网站验证码的连续通过率和刷新按钮定位。
- 多显示器、负坐标、DPI 缩放下的截图映射。
- 语音服务孤儿进程清理。
- GitHub Release 资产下载校验。
- 国内网络下把 PyPI 完全阻断时的安装（镜像 simple 索引取地址已修，但没有在断网环境实测）。

## 已知限制

- `read_captcha` 每次 4 个请求，约 4-6 秒；比单次慢，但比填错重试快。
- 本地 OCR 对扭曲手写体验证码基本不可用。
- 视觉模型对个别字符仍可能四次都错；目前靠多数投票和单字复查兜底。
- 截图后 `wx.Image` 处理在 worker 线程，理论上非线程安全，目前实测可用。
- 嵌入式 Python 的 `_pth` 模式不加载 `site`，所以任何“把包丢进 `Lib\site-packages`”的思路
  在侧车这边都不成立；依赖只能放 `vendor` 并显式加进 `sys.path`。

## 下一步

PDF 阅读模块，设计与取舍见 `docs/HANDOVER-PDF.md`。先做阶段 0 的三个原型：
WebView2 在 NVDA 里的焦点与浏览模式、双栏论文的阅读顺序、扫描页 OCR 与 AI 补版面的取舍。
