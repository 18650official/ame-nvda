# 把 Ale AI 从 NVDA 插件里摘出来：可行性、代价、许可

结论先说：**代码层面可以摘，而且比想象中容易；真正的难点不是代码，是 NVDA 提供的那三样"看不见的东西"——虚拟缓冲区、审阅光标、语音/盲文通道。许可是真风险，现在就有。**

下面全部是实测数字，不是估计。

## 1. 现状：耦合到底有多深

### 1.1 规模

| 部分 | 行数 | NVDA 依赖 |
| --- | --- | --- |
| `addon/globalPlugins/aleAI`（25 个文件） | ≈ 9,100 | 集中在 7 个文件 |
| `stt/`（侧车：server、pdfdoc、pdfvision、ocr、docmd…） | ≈ 4,200 | **零** |
| `viewer/`（C# WinForms + WebView2） | ≈ 4,000（含前端） | **零** |

侧车和阅读窗口已经是独立进程，本来就不认识 NVDA。

### 1.2 每个文件对 NVDA / wx 的引用密度

`引用数 / 每 100 行`，数字越大越难搬：

| 文件 | 行 | 引用 | 密度 | 性质 |
| --- | --- | --- | --- | --- |
| `consent_dialog.py` | 104 | 34 | 32.7 | wx 对话框 |
| `settings_dialog.py` | 267 | 56 | 21.0 | wx 对话框 |
| `chat_window.py` | 238 | 46 | 19.3 | wx 窗口 |
| `ui_theme.py` | 72 | 11 | 15.3 | wx 配色 |
| `policy.py` | 72 | 8 | 11.1 | 配置读写 |
| `__init__.py` | 1,538 | 57 | 3.7 | 插件壳 + 主循环 |
| `screen.py` | 145 | 4 | 2.8 | 截图 |
| `settings.py` | 251 | 3 | 1.2 | 配置 |
| `action_review.py` | 113 | 1 | 0.9 | 动作复核 |
| `scene_tools.py` | 670 | 5 | 0.7 | 场景工具 |
| `tools.py` | 2,760 | 13 | 0.5 | 工具集（13 处里 8 处只是局部变量名叫 `api`） |
| `providers.py` | 253 | 1 | 0.4 | 模型 HTTP 客户端 |

**完全不含 NVDA / wx 的 13 个文件（可直接搬走）**：
`actions.py`、`tree.py`、`scene.py`、`context.py`、`providers.py`、`prompts.py`、`skills.py`、`knowledge.py`、`voice.py`、`document_viewer.py`、`consent.py`、`captcha_knowledge.py`、`nvda_docs.py`、`windows_docs.py`。

特别值得一提的是 `tree.py`：它当初就是按"鸭子类型"写的，文件里一行 NVDA 都没 import，只要求节点有 `role / role.name / states / location / name / value / description / children`。**换成 UIA 只需要写一个适配器把这些属性凑出来，不用重写它。**

### 1.3 插件里真正碰 NVDA 的地方（全部 57 处，去重后 32 个调用点）

| 能力 | 调用 | 次数 | 摘出去以后替换成什么 |
| --- | --- | --- | --- |
| 语音输出 | `speech.speakMessage` / `speech.cancelSpeech` | 5 | 自己的 TTS（SAPI / OneCore），或转发给 NVDA |
| 提示 | `ui.message` | 5 | 同上 |
| 焦点 / 桌面对象 | `api.getFocusObject` / `getForegroundObject` / `getDesktopObject` | 9 | UIA `AutomationElement.FocusedElement` 等 |
| 审阅光标 | `api.getNavigatorObject` + `textInfos` | 5 | **没有对应物**，要自己定义"当前读位置" |
| 事件循环 | `core.callLater` | 7 | `threading.Timer` / 自己的循环 |
| 快捷键 | `scriptHandler` / `inputCore.decide_handleRawKey` | 8 | Win32 `RegisterHotKey` + 低级键盘钩子 |
| 音效 | `tones.beep` | 1 | `winsound.Beep` |
| 插件包装 | `addonHandler` / `globalPluginHandler` | 2 | 不需要 |
| 界面 | `gui` / `wx` | 2 | 自己的 wxPython 或换 Qt |

**加起来约 350 行胶水，其余 8,700 行是纯逻辑。**

## 2. 摘出去"容易"，但这三样会丢

### 2.1 浏览器 = 虚拟缓冲区，不是 UIA

NVDA 读网页靠的是 **虚拟缓冲区（virtual buffer）**：它把整页 DOM 拍平成一份可导航文本，再映射回屏幕坐标。这是 NVDA 十几年积累的核心资产，也是我们 B 站验证码、网页读屏能工作的原因。

独立程序用 UIA 拿到的浏览器树是**残缺的**：Chrome/Edge 只暴露当前可见的辅助功能节点，没有整页文本、没有 `Tab` 逐段浏览、没有"屏幕外的段落"。要补上，等于自己写一个虚拟缓冲区——**这是人年量级的工作**，而且 NVDA 那份是 GPL，抄不得。

**结论：摘出去 = 网页能力基本归零**（除非只做"读当前视口"，那就不是同一个产品了）。

### 2.2 审阅光标：NVDA 自己的状态，不是系统的

"焦点"是系统的（哪个窗口有输入焦点），"审阅光标 / navigator object"是 **NVDA 自己的状态**：它能停在屏幕任何对象上，和焦点分离，`NVDA+NumPad` 那套就是绕它转的。我们的 `reading_info()`、`action_review.py`、验证码定位都建立在"焦点 ≠ 审阅位置"这个前提上。

独立程序没有这个状态，得自己造一个（"用户正在听的位置"），并且要重新定义所有工具的语义——**这不是移植，是重新设计**。

### 2.3 语音：自己 TTS 没问题，"被 NVDA 接管"要看方向

- 自己出声音：SAPI5 或 OneCore，`comtypes` 调 `ISpVoice`，~150 行，简单。
- **NVDA 接管**：可行，但方向要说清楚。
  - **反向桥（推荐）**：保留一个几百行的 NVDA 插件，暴露本地 socket；独立程序说"这句你念"，插件调 `speech.speakMessage`。这是松耦合进程间通信，不构成链接。
  - **正向客户端**：`nvdaControllerClient.dll` 让外部程序命令 NVDA 朗读。这个是 NVDA 仓库里的东西，**许可要单独确认**（见第 4 节），而且它只能"念一句话"，拿不到 NVDA 的焦点/审阅状态。

## 3. 三种摘法

### 方案 A：薄插件 + 独立内核（推荐）

```
独立程序（MIT，exe）
  ├─ 内核：tools / tree / scene / prompts / providers / actions（原样搬）
  ├─ UIA 适配器：给 tree.py 喂 role/states/location/children（新写，~400 行）
  ├─ TTS：SAPI / OneCore，可切到"NVDA 桥"
  └─ 侧车 stt/ + 阅读窗口 viewer/（本来就是独立进程，不动）
        ▲
        │ 本地 socket（可选安装）
薄插件（GPL-2.0，~400 行）
  └─ 把 NVDA 的 speak / 焦点 / 审阅位置 转给独立程序
```

- 工作量：**内核搬家 1–2 天**（模块本来就零依赖），**UIA 适配器 2–4 天**，**TTS 1 天**，**桥接插件 1–2 天**，**wx 界面换成独立应用形态 2–3 天**。合计约 **2–3 周**（不含网页虚拟缓冲区）。
- 代价：网页能力基本丢；审阅光标语义要重定义；两套安装、两套更新。
- 收益：许可干净（内核 MIT 可商用）、不依赖 NVDA 版本、能上商店/能卖给明眼人。

### 方案 B：全独立，不要插件

把方案 A 的"薄插件"也去掉，TTS 只用自己的。工作量少 1–2 天，但就**彻底放弃 NVDA 用户**——他们已经在用 NVDA，不会为一个朗读器换一套。**不建议**。

### 方案 C：继续留在插件里，只把内核抽成库

把 `tools/tree/scene/prompts` 抽成纯 Python 包（零 NVDA），插件只做壳。工作量 **3–5 天**，不改产品形态，但为将来 A 铺好路，顺带让单元测试更好写。

**我的建议：先 C，再决定要不要 A。** C 是纯收益、无风险；A 一旦做了就回不去（网页能力）。

## 4. 许可证：现在就有风险

### 4.1 现状

- 仓库里**没有 LICENSE 文件**；
- `README.md` 写的是 MIT；
- 但插件 `import api / speech / ui / core / controlTypes…`，**和 NVDA（GPLv2）在同一进程里链接**。

GPLv2 的立场是：同进程 import 构成衍生作品。所以"插件本体 MIT"这个说法**站不住**——不是"可能有问题"，是只要有人较真就成立。NVDA 官方插件商店也基本默认插件是 GPL 兼容的。

### 4.2 应当怎么改

| 部分 | 许可 | 理由 |
| --- | --- | --- |
| NVDA 插件（`addon/`） | **GPL-2.0-or-later** | 与 NVDA 同进程，衍生作品 |
| 独立内核 / 侧车 / 阅读窗口 | **MIT** | 不 import NVDA，只走 socket / 命令行 |
| 桥接插件 | **GPL-2.0-or-later** | 同上 |

关键点：**MIT 与 GPL 可以共存于一个仓库**（各自文件各自声明），只要 MIT 部分不链接 GPL 部分。进程间 socket 通信不构成链接。

### 4.3 其它要小心的地方

1. **"模仿 NVDA 的行为"必须干净实现**：读 UIA/MSAA 文档、看 Windows 无障碍规范，**不能抄 NVDA 源码**（含 `virtualBuffers/`、`NVDAObjects/`、`treeInterceptor`）。抄了，GPL 就传染到你的闭源/MIT 部分。
2. **`nvdaControllerClient.dll`**：在 NVDA 仓库里，随 NVDA 一起以 GPLv2 发布。作为"通过进程外 RPC 调用的客户端"用，多数项目这么做，但**没有官方书面豁免**；商用前建议要么只走自己的桥接插件（我们自己写的 GPL 代码，许可清楚），要么找 NV Access 要书面说明。
3. **模型与数据**：SenseVoice 模型、RapidOCR 模型、pypdfium2 的 pdfium、WebView2 运行时，各有各的许可（Apache-2.0 / BSD / Microsoft 条款），**这些和 NVDA 无关**，但也要在发行包里列清楚。仓库现在缺 `THIRD_PARTY_NOTICES.md`（README 里引用了它，文件却不存在）。
4. **插件商店**：如果最终发布到 NVDA 官方商店，许可证必须 GPL 兼容；MIT 的插件会被拒。

## 5. 一句话给"领导者"

> 代码能摘，两周到三周；但摘掉 NVDA 就等于摘掉网页读屏、审阅光标和 NVDA 用户群。真正该先做的不是拆，而是**把内核抽成零依赖的库（3–5 天）**——既解决许可分层，也为将来拆留好路。许可上现在就该把插件的 MIT 改成 GPL-2.0，并补 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`，否则发布即风险。
