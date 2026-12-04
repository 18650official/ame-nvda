# B 站图片点选验证码：封存说明

**状态：封存（frozen）。0.1.15 起不再改动。**
实测从进入验证码模式到点完三个图标 **16 秒**（2026-12-04 14:22:52 → 14:23:08）。

这份文件不是教程，是"别再把它改坏"的记录。下面每一处都是踩过坑之后定下来的，
改动前请先把最后一节的回归点读完。

---

## 一、封存范围

只要改动落在下面这些位置，就算动了这个模块，必须按第四节走流程。

| 文件 | 具体位置 |
| --- | --- |
| `addon/globalPlugins/aleAI/prompts.py` | 规则 45、46、50、51、58、58b、58c、59；常量 `CAPTCHA_URGE_20`、`CAPTCHA_URGE_8`、`CAPTCHA_FORCE_NOW` |
| `addon/globalPlugins/aleAI/__init__.py` | `CAPTCHA_TOOL_LIMITS`、`_captcha_tool_guard()`、`prune_images(..., keep=2)`、`captcha_auto`/`captcha_urge`/`captcha_force`/`captcha_tool_cap` 四个日志事件 |
| `addon/globalPlugins/aleAI/tools.py` | `CAPTCHA_SECONDS`、`enter_captcha_mode`、`captcha_zoom`、`captcha_candidates`、`mark_scene`、`click_mark`、`click_sequence` |
| `addon/globalPlugins/aleAI/scene_tools.py` | `_check_point()`、`_check_ratio()`、`_check_screen_point()`、`mark()`、`candidates()` |
| `stt/image_ops.py` | `candidates` 返回 boxes、`som_boxes`、`quantize`、`colorblind`、`contrast`、`som_grid` |
| `addon/globalPlugins/aleAI/captcha_knowledge.py` | 类型表与规则文本 |
| `tests/test_prompts.py`、`tests/test_scene_tools.py`（`CoordinateGuardTests`） | 守门测试，改代码必须同时改这里 |

---

## 二、最终流程（规则 50 的三步）

1. **认顺序**
   `captcha_zoom` 只裁顶部提示行，放大 2–3 倍；把顺序**用文字写下来**（"1 绿色菱形、2 蓝色骰子…"）。
   写文字不是啰嗦：`prune_images` 会清掉旧截图，只有写进对话的文字能活到点击那一步。

2. **增强再编号**
   主图先做一次图像工程：`process_scene(ops=[{"op":"contrast","factor":1.6},{"op":"quantize","colors":256}])`。
   颜色分不开再加 `{"op":"colorblind","mode":"protan"}`（绿弱 deutan、蓝黄弱 tritan）；
   图标挤在一起才加 `{"op":"som_grid","rows":3,"cols":3,"scale_up":2}`。
   然后 `captcha_candidates` 或 `mark_scene`（不传 boxes 自动检测）拿"编号 → 坐标"映射。

3. **点**
   一次给出编号顺序，`click_sequence` 或 `click_mark(hash, n)` 批量点；点完重新截一次图确认。

坐标只有一个合法来源：**工具返回的 marks 里的 `screen`**。规则 58 明令禁止目测。

---

## 三、硬参数（改这些等于改行为）

| 参数 | 值 | 位置 |
| --- | --- | --- |
| `CAPTCHA_SECONDS` | 60 | `tools.py` |
| 催点阈值 | 剩 20 秒 / 剩 8 秒 | `__init__.py` |
| 回合内截图上限 | `capture_scene` 3 | `CAPTCHA_TOOL_LIMITS` |
| 回合内放大上限 | `captcha_zoom` 4、`crop_scene` 4 | 同上 |
| 回合内增强上限 | `process_scene` 5 | 同上 |
| 保留图片数 | `keep=2`（提示行 + 编号图） | `prune_images` |
| 编号换算校验 | 宽高比差 > 2% 判为拼接图，拒绝点击与编号 | `_check_ratio` |

---

## 四、实测记录

2026-12-04 14:22:43 回合（`%APPDATA%\NVDA\ale-ai\ale-ai.log`）：

```
14:22:52  captcha_mode / enter_captcha_mode
14:22:52  captcha_zoom        放大提示行
14:22:55  captcha_zoom        裁主图
14:23:01  captcha_candidates  自动编号候选
14:23:08  click_sequence      按序点三个图标  [450,240] [290,262] [428,110]
14:23:12  click_scene         点确定提交
14:23:14  captcha_tool_cap    第 4 次 capture_scene 被限额拦下
```

`captcha_mode` → `click_sequence` 共 **16 秒**。同回合只截了 3 次屏，
第 4 次被限额挡住——限额生效，没有再滑回"截八次屏"的老路。

对照：0.1.14 的 14:07:50 回合是 21 步、8 次 `capture_scene`、9 次 `captcha_zoom`、
1 次 `captcha_candidates`，然后 4 次点击用了 3 个不同哈希、互相矛盾的坐标。

### 0.1.16 补记（2026-12-04，文字验证码那一版）

0.1.16 改的是**文字**验证码，本文件封存的部分没有变。逐项核对过：

- `prompts.py` 规则 45、46、50、51、58、58b、58c、59：**零改动**（`git diff` 无删除行）。
- `CAPTCHA_TOOL_LIMITS`（B 站那四条限额）与 `_captcha_tool_guard()`：**逐字节未变**。
  文字验证码的限额另开了一张 `TEXT_CAPTCHA_LIMITS` 表，走 `_text_captcha_guard()`，
  两张表互不引用——所以 0.1.15 的 16 秒行为不受影响。
- `scene_tools.py`、`stt/image_ops.py`、`captcha_knowledge.py`、`tests/test_scene_tools.py`：
  本次完全没有改动。
- 以后要加新的验证码策略，请同样另开表/另开函数，不要往上面这几处塞东西。

---

## 五、回归点：别把这些"优化"回来

| 提交 | 当时看起来在优化 | 实际后果 |
| --- | --- | --- |
| `89ec414`（0.1.11） | 规则 50 改成"直接 mark_scene 自动检测"，删掉 `quantize 256 + som_grid` | 模型不再做任何图像增强，只会反复截屏放大，最后凭记忆乱点 |
| `efc7029`（0.1.12） | 加"编号两次不准就允许直接点算出的坐标"、58c"直接用已有坐标" | 把"没有依据也要点"写成指令，正好变成乱点 |
| `126c03c`（0.1.13） | 验证码回合 `prune_images(keep=1)` 省 token | 编号图一到就把提示行图删掉，再截一次全没，模型只能凭记忆点 |
| 同批 | 催点话术"看不清也要点""宁可点错也得点" | 明确授权盲目点击 |

一句话：**"省一步"和"催着点"都会直接退化成乱点。**
真缺时间就调 `CAPTCHA_SECONDS`，不要删图像工程那一步，也不要放开坐标来源。

---

## 六、真要改动的流程

1. 先看日志里最近一个验证码回合：`captcha_mode` 到 `click_sequence` 多少秒、
   `capture_scene` 几次、有没有 `captcha_tool_cap`。
2. 跑 `python -m pytest tests/test_prompts.py tests/test_scene_tools.py`，必须全绿。
3. 版本号 +1，并在本文件"实测记录"里补一条新的时间戳与工具序列。
4. 若删掉了规则 50 的任何一步、把 `keep` 改回 1、或放开"禁止目测"，
   `tests/test_prompts.py` 会红——那是故意的，不要改测试去迁就代码。
