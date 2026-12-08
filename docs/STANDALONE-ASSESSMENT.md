# 独立版评估（只评估，不动手）

> 目标：脱离 NVDA 插件形态，做成真正的 Windows 应用：自己的安装器、卸载、自启动、
> 全局快捷键、UIA 控件树、自朗读、屏幕阅读器兼容模式。
> 本文只回答"还差什么逻辑、要定什么、风险在哪"，不含代码。

## 0. 环境事实（本机实测）

- NVDA 插件目录里**已经没有 aleAI**（你已移除），当前没有 NVDA 进程在跑；
- **没有安装任何安装器工具链**：Inno Setup、NSIS、WiX 全都没有；
- 独立 Python 3.12 存在，但 venv 里缺 `comtypes`、`uiautomation`、`wx`、`PyInstaller`；
- 侧车（`stt/`）与阅读窗口（`viewer/`）本来就是独立进程，不受影响。

## 1. 必须替换的 NVDA 逻辑（共 12 类，32 个调用点）

| NVDA 依赖 | 出现位置 | 独立版拿什么换 | 难度 |
| --- | --- | --- | --- |
| `api.getFocusObject` / `getForegroundObject` / `getDesktopObject` | `__init__.py` 9 处、`tools.py` 5 处 | UIA `AutomationElement.FocusedElement` + `GetForegroundWindow` | 低 |
| `api.getNavigatorObject` + `textInfos` | `__init__.py` 5 处（`reading_info`、读行/读段） | 自己维护"最后一次阅读位置"，没有逐行文本模型 | **中**（语义变了） |
| `treeInterceptorHandler` + `passThroughMode` | `reading_info`（判断浏览/焦点模式） | **没有对等物**：浏览模式是 NVDA 的概念，UIA 没有 | 删掉或只由 NVDA 桥提供 |
| `speech.speakMessage` / `cancelSpeech` | 5 处 | `SpeechBackend`：SAPI 自朗读 / NVDA 桥 / 关闭 | 低 |
| `tones.beep` | 1 处 | `winsound.Beep` 或自己的提示音 | 低 |
| `ui.message` | 5 处 | UIA `Notification`（屏幕阅读器自动播报）或自朗读 | 中 |
| `core.callLater` | 7 处 | `wx.CallLater` | 低 |
| `scriptHandler` / `globalPluginHandler` / `inputCore` | 8 处 | 自建全局热键管理器（见 §3.5） | **中** |
| `addonHandler` / `gui` / `logHandler` | 各 1–2 处 | 普通 `logging` + 自己版本信息 | 低 |
| `globalVars` | `settings.py` 1 处 | `%APPDATA%` 环境变量 | 低 |
| `nvda_docs`（NVDA 用户指南检索） | `tools.py` | 删掉，或换成"Windows 帮助" | 低 |
| `wx`（NVDA 自带的 wxPython） | 5 个文件、179 处 | 独立版必须自带 wxPython（约 25 MB） | 低但占体积 |

**不动的部分**：回合循环、工具协议、提示词、PDF 阅读窗口、诊断包导出、上下文压缩。
也就是说"业务逻辑一行不改"，改的是那 32 个调用点和 UI 外壳。

## 2. 还缺的模块（要新写）

### A. 应用外壳（新，约 600 行）
- 入口 + `wx.App` 主循环；单实例（命名 Mutex，第二个实例把窗口唤到前台）；
- 托盘图标与菜单（显示/退出/导出诊断包/开关朗读）；
- 自启动：写 `HKCU\...\CurrentVersion\Run`，设置里可关；
- 结束时把主窗口 `SetForegroundWindow`（需要 `AttachThreadInput` 技巧）；
- 崩溃兜底：未捕获异常写进 `ale-ai.log`，避免"静默消失"。

### B. 无障碍提供者（新，约 500–700 行）
- `FocusProvider`：UIA 焦点元素；失败时退 `GetGUIThreadInfo` 的 `hwndFocus`；
- `TreeProvider`：UIA `TreeWalker` 走父/子，转成 `tree.py` 现在要求的鸭子节点
  （`role.name`、`states`、`location`、`name`、`value`、`children`）——`tree.py` 不用改；
- 角色/状态映射表：UIA `ControlType`（Button/Edit/Document…）→ 现有名字；
  UIA 属性（IsEnabled/IsOffscreen/IsKeyboardFocusable/IsPassword）→ `states`；
- `ActionProvider`：`InvokePattern` / `SetFocus` / `ValuePattern`，替代现在的 `doAction`；
- `ReadingProvider`：**自己定义**"阅读位置"（最近一次焦点/播报的节点 + 路径），
  提供给 `reading_info` 与"读当前行/段"；没有 NVDA 的逐行文本模型，只能退化成节点级。

### C. 语音（新，约 350 行）
- `SpeechBackend` 接口：`speak(text, priority)`、`stop()`、`earcon(name)`；
- 后端：`SapiBackend`（comtypes + `SAPI.SpVoice`）、`BridgeBackend`（可选 NVDA）、`NullBackend`；
- 规则：兼容模式下**不**自朗读（避免和读屏重复），改用 UIA Notification；
  自朗读模式下：过程一条、结果一条、可打断、带提示音。

### D. 屏幕阅读器检测与兼容模式（新，约 250 行）
- 启动检测：`SystemParametersInfo(SPI_GETSCREENREADER)` + 进程扫描（nvda.exe / zt.exe /
  sun.exe / baoyi / jaws.exe / narrator.exe）+ 可选 `WM_GETOBJECT` 启发；
- 首次弹窗："检测到屏幕阅读器，是否开启兼容模式？" + "不再提示"（存配置）；
- 后台每 2 秒轮询；**粘性**：SR 在就自动开（不管上次是否手动关过），SR 没了才回落；
- 灰显：没检测到 SR 时"屏幕阅读器兼容"灰掉，并说明原因；
- 兼容模式下的行为：不抢焦点朗读、控件暴露可访问名称、结果通过 UIA Notification 播报。

### E. 设置界面重构（改，约 400 行）
顺序按你说的：**诊断（导出日志）→ 基础（API/模型/代理）→ 朗读与屏幕阅读器 → 语音输入 →
快捷键 → 文档阅读 → 工具与权限 → 高级**；新键：
`sound.speak`（开启朗读）、`a11y.compat`（兼容模式）、`a11y.dont_ask`、`startup.auto_run`、
`hotkeys.leader`（默认 `` ` ``）。

### F. 安装器 / 卸载（新）
- 推荐 **Inno Setup 6**（免费、中文界面、生成单文件 exe + 自带 uninstaller、支持静默安装）；
- 卸载：删程序目录、Run 键、开始菜单、托盘；询问是否删除配置与缓存（PDF 缓存可能几个 GB）；
- 需要决定：装到 `%LOCALAPPDATA%\Programs\AleAI`（免 UAC）还是 `Program Files`（要管理员）。

### G. 迁移（改，约 100 行）
配置目录从 `%APPDATA%\nvda\ale-ai` 迁到 `%APPDATA%\AleAI`：首次启动复制
`config.json`（API Key）、`history.json`、`consent.json`，其余不迁。

### H. 测试（新）
- Provider 单测（用假的 UIA 节点，不依赖真实桌面）；
- 开关矩阵：NVDA 开/关 × 争渡开/关 × 无读屏 × 自朗读关；
- 安装/卸载回归：装完能起、卸载干净、保留配置选项生效。

## 3. 需要你拍板的设计点

1. **安装位置**：`%LOCALAPPDATA%`（免管理员，推荐）还是 `Program Files`？
2. **安装器**：Inno Setup（要下载约 5 MB 工具，产物是 exe）还是 WiX（要额外装 .NET 工具，产物是 MSI）？
3. **运行时**：自带 Python 3.12 embeddable（和现在侧车一致，离线可控）还是 PyInstaller 单文件
   （体积大、杀软误报多）？
4. **热键**：`` ` `` 作为 leader（先 `` ` `` 再 Alt+Space），用低层键盘钩子实现。
   风险：对管理员窗口无效、杀软可能敏感、用户真要在文本框打 `` ` `` 时会歧义 →
   方案：只在 700 ms 内等到后续组合才消费，否则原样放行。**同意这个语义吗？**
5. **兼容模式**：检测到 SR 就自动开（粘性）——但要确认"用户手动关掉后，下一秒又自动开"
   这个体验是否可接受（按你的描述是这样）。
6. **双份朗读**：兼容模式下禁用自朗读；自朗读模式下禁用 UIA Notification。确认？
7. **浏览器整页朗读**：独立版没有虚拟缓冲区。要不要保留"装了 NVDA 时走桥"的可选增强？

## 4. 工作量（单人估算）

| 阶段 | 内容 | 天数 |
| --- | --- | --- |
| 1 | 外壳：入口/单实例/托盘/热键/自启动/配置迁移/设置分区 | 3–4 |
| 2 | UIA 提供者 + 改写 5 处焦点调用 + 树/动作 | 4–6 |
| 3 | 语音后端 + 检测 + 兼容模式 + UIA Notification | 3–4 |
| 4 | Inno 安装器 + 卸载 + 开关矩阵测试 | 3–4 |

**合计 2–3 周**，不含"重建虚拟缓冲区"（那部分不做）。

## 5. 风险（按严重度）

1. **低层键盘钩子**：杀软误报、UIPI 下对管理员窗口失效、`` ` `` 误触；
2. **UIA 性能**：浏览器树可达几万节点 → 必须懒加载 + 深度/节点上限（现有 `max_tree_nodes` 可复用）；
3. **阅读语义退化**：没有 `textInfos`，"读当前行/段"只能到节点级；
4. **自朗读中文语音**：依赖系统 TTS 语音包，缺失时退化为英文或提示音；
5. **兼容模式误判**：Narrator 可能被系统随时拉起；
6. **卸载残留**：Run 键、托盘、缓存目录；
7. **与插件共存**：将来若又装 NVDA 插件，热键会重复注册，需要检测并提示。

## 6. 建议的最小可行路径

先做"能用"：外壳 + UIA 焦点/树 + SAPI + 检测 + 设置分区 + Inno 安装器（约 2 周），
把"完整 SR 兼容（UIA Notification 逐条播报、多读屏适配）"放到第二批。
理由：你的真实使用里 92% 的调用本来就与 NVDA 无关（见 `USAGE-EVIDENCE.md`），
先让这 92% 在独立版里跑起来，收益最大、风险最小。
