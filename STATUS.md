# 状态清单（更新：0.1.18 本地 OCR 恢复）

- 更新日期：2026-12-04
- 当前版本：0.1.18
- 运行环境：NVDA 2026.3.1 以上 / Windows 10-11 / 插件 Python 3.13（NVDA 自带）/ 侧车 Python 3.12

## 0.1.18 本地 OCR 修好了，并且能对付旋转的字

### 为什么之前一直是死的

```
numpy 2.0.1  +  onnxruntime 1.18.1
onnxruntime/capi/_pybind_state.py:32  ImportError: ''
```

onnxruntime 1.18.1 是按 NumPy 1.x 编译的，遇到 NumPy 2.0.1 直接 import 失败，还把真实原因吞成空字符串。
于是 `ocr_scene` 每次都返回 `{"ok": false, "error": ""}`——从装好那天起就是坏的，只是没人看出来。

- 侧车的 `vendor` 换成 numpy 1.26.4（旧版备份在 `ale-ai\backups\numpy-2.0.1-*`），cv2 也一起恢复正常。
- `installer/install.ps1` 新增 `$script:AlePinnedWheels = @{ 'numpy' = '1.26.4' }`，
  种子包和传递依赖都会按这个版本解析，重装不会又升回 2.x。

### 旋转的字

`_read_cell()` 从"原图 + 反色"两种极性，扩成逐级旋转：先 0 度，够确定（≥0.85）就收手；
不够再试 ±20 度，再不够试 ±40 度，整轮受 10 秒 deadline 约束。
`recognize()` 在整图读不出字时再补 90/180/270 三向，处理"整张图被转成竖排"的情况。

实测（就是那张 `YF6H` 的裁图）：

| | 修复前 | 修复后 |
| --- | --- | --- |
| 逐字 | `Y` 0.922、`F` 0.907、空、`工` 0.816 | `Y` 0.922、`F` 0.907、**`6` 0.990**、`工` 0.933 |

本地 OCR 把视觉模型读错的那个 `F` 读对了（视觉四路一致读成 `7`）。

### 把 OCR 接进识别流程

`read_captcha` 现在返回 `text`（视觉多数）、`reads`（四路）、`ocr`（本地逐字），
并用 `merge_ocr_reading()` 合并：只有当本地 OCR 在某个位置置信度 ≥0.85 **且**给的是 ASCII 字母数字时才替换。
实测那张图：视觉 `Y7GX` + 本地 `YF6工` → 合并 `YF6X`（前三位正确；第四位两边都没读对）。
OCR 出错只会记一条 `ocr_unavailable`，不会把整次识别带崩。

### P1（原生分辨率抓取）没有做，因为前提没被验证

你说"前提是缩放确实导致注意力在局部，要验证这是事实"。我做了 A/B 对照
（`tools/captcha_resolution_probe.py`，同一批合成验证码，只差缩放这一步）：

| 难度 | A 现状（缩到 0.656 再放大 5 倍） | B 原生（不缩放，放大 4 倍） |
| --- | --- | --- |
| 中（20 条 80 字） | 单字 83.8%，整串 10/20 | 单字 86.2%，整串 11/20（更好 3 条、打平 16、更差 1） |
| 难（20 条 80 字） | 单字 62.5%，整串 3/20 | 单字 55.0%，整串 3/20 |

差别在噪声范围内，难样本上 B 反而更差。**所以"缩放把字读废了"这件事没有被证实**，
按你的条件，P1 不做。真正的瓶颈是模型本身认不出这些字形，而不是少了那 30% 的像素。

## 0.1.17 裁图留边距，并禁止拿整屏图做逐字复核

那张输入了 `YCDS`、实际是 `WCD5` 的验证码，错的地方很有规律：**中间 CD 对，首尾各错一个**。

- 同一块验证码，上一轮裁屏幕 `1418..1587`（169 像素宽），这一轮裁 `1423..1570`（147 像素宽），
  左右各被切掉几像素。第一个字母 `W` 少了左臂 → `Y`/`X`/`4`；最后一个 `5` 少了右边的碗 →
  `S`/`D`/`U`。中间两个不碰边缘，所以读对。用原裁图重跑四路验证：

  ```
  原图 '4X7D'   红色盲 'YCD5'   绿色盲 'YCD5'   蓝色盲 'X7CDU'   原尺寸 '4CDS'
  ```

  四路都栽在首尾，说明不是投票方式的问题，是**喂进去的图就缺了字**。
- 那次 `verify_char` 的"第二意见"也是假的：模型传的是一张**整屏**节点（1937x1097 压成 404x200），
  `split=4` 把它切成屏幕四等分——第 1 条带（屏幕 `-17..467`）根本不含验证码，却回了 `Y`；
  第 4 条带才含验证码，回了 `S`。于是主读误读 + 假复核背书 = `YCDS`。

修复（只动文字验证码，B 站封存部分未碰）：

- `tools.pad_region()`：矩形四周各扩 5% 再夹回图片范围。
- `read_captcha`：给了 `x1/y1/x2/y2` 就先留边距再裁；只给哈希时，
  `_padded_captcha_image()` 把裁切节点换算回父图坐标后按边距重裁一次——被切掉的那几像素就补回来了。
- `verify_char`：屏幕矩形超过 600x300 的节点直接拒绝，提示"这不是验证码那一块"，
  不再拿整屏图切 band 假装复核。
- `tests/test_captcha_padding.py`：五条断言，其中一条用真实那次的几何复算，
  确认左右各补回 3-8 像素。`pytest` 64 passed。

## 0.1.16 文字验证码：少读、直接输、去标志位

现象：工信部那串四位码，模型每轮"读一次就停"，下一轮又来读，连着四轮都没输进去；
而且越读越不准——`read_captcha` 读出来的居然是输入框里**上一次留下的旧值**。

从 `shots/` 里的真实裁图（`1796365871973-328`）确认：那一轮传给 `read_captcha` 的矩形是
屏幕 `1050,660 449x119`，也就是"输入框 + 一点验证码右边缘"；验证码图本身在
`1422,684 113x89`。模型裁错了区域，工具照读，读回来的正是框里的旧值，于是"读得很自信、结果全错"。

### 工具侧

- `read_captcha` 只返回 `text`（按位多数）和四路 `reads`，删掉 `agree`、`conflict`、
  `diff_positions`、`votes`。标志位会让模型盯着单个字形自我辩论，而它真正缺的是"该动手了"。
- 新增 `_reject_if_input_box()`：读数和当前焦点输入框里的值完全一样时直接报错，
  提示"这是输入框，不是验证码图"。这一条直接掐掉"读回旧值"的路径。
- `ocr_scene` 不再调 `session.revert()`（那会改场景当前节点，是隐藏副作用），
  改为只取 `hash` 的图；错误信息不再为空（之前出现过 `{"ok": false, "error": ""}`）。
- `_vision_text` 读到空内容时区分原因：有 `reasoning_content` 就报"视觉模型把 token 花在思考上，
  请把 vision_model 换成非思考模型"，否则报 finish_reason。
- `__init__.py`：`read_captcha` 2 次 / `verify_char` 3 次 / `ocr_scene` 2 次上限
  （放在独立的 `TEXT_CAPTCHA_LIMITS` + `_text_captcha_guard`，B 站那张封存的
  `CAPTCHA_TOOL_LIMITS` 逐字节未动）；超限直接提示"用上次的 text 输入"；
  识图类工具成功时也记录参数（以前只在失败时记，事后查不出裁的是哪块）。

### 提示词

- 规则 60：用户已经在消息里给出验证码内容时，立刻清空 → `type_text` → 回车；
  禁止 `read_captcha`、`ocr_scene`、`verify_char`，也禁止先截图确认。
- 规则 61：`read_captcha` 读一次就定 text，不要逐位复核、不要读第二次校准；宁可输错重来。
- 规则 62：先 `read_tree` 找名字含"验证码"的图片元素，用它的坐标 `crop_scene`；
  只框图本身，不要带输入框。
- 规则 63/64：结构判别只在完全读不出字符时用；一轮 40 秒，四步走完。

### 另一件已确认的事：这条链路没有开 think

用合成图（内容 `K7Q2`）直接打接口，四路变体各测一次：

```
deepseek-chat    finish=stop    content='K7Q2'   reasoning=无   tok=4/229
deepseek-flash   finish=length  content=''       reasoning=有(63字)  tok=40/255
```

`read_captcha` 用的是 `vision_model`（默认 `deepseek-chat`），**没有思考**，四个 token 就答完，
四路都读对。反而是主模型 `deepseek-flash` 会思考——`max_tokens=40` 时 token 全被推理吃光、
content 为空。所以：识别链路本身不慢在不思考上，慢在"裁错区域 + 反复复核"。
`tools/captcha_probe.py` 保留下来，随时可以重跑这个体检。

## 0.1.15 验证码恢复图像工程，堵住"乱点"

**实测通过：`captcha_mode` → `click_sequence` 16 秒（2026-12-04 14:22:52 → 14:23:08），
回合内只截屏 3 次，第 4 次被 `captcha_tool_cap` 拦下。
B 站图片点选验证码到此封存，见 [docs/captcha-frozen.md](docs/captcha-frozen.md)
（封存范围、硬参数、回归点都在里面）。**

0.1.15 之后仍然乱点，日志（`%APPDATA%\NVDA\ale-ai\ale-ai.log`，14:07:50 那轮）显示：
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
  各放大 5 倍、对比度 1.3，分四次发给不带系统提示、不带工具、不带历史的新请求；按位投票。
  （0.1.16 起只返回 `text` 和四路 `reads`，不再回 `agree`/`conflict`/`diff_positions`/`votes`。）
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
