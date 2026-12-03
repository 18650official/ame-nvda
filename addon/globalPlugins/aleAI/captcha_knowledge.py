# -*- coding: utf-8 -*-
"""验证码类型与图像工程路由知识（来自论文 2611.11355 与公开的验证码形态总结）。"""

CAPTCHA_TYPES = [
    ("依次点击图标", "提示图标很小、背景干扰强", "先裁提示行放大，再 quantize 256 色 + som_grid 九宫格 + mark_scene 编号", "一次给出编号顺序，click_sequence 批量点击"),
    ("扭曲字符/算术", "噪点、干扰线、粘连、字符被旋转", "先 read_captcha：原图加红/绿/蓝色盲滤镜、各放大加对比度，四次独立读数投票", "四次一致直接输入；1-2 位不同只复查那几位（verify_char，ocr_scene 保底）；完全不同就刷新验证码"),
    ("滑块拼图", "缺口与背景色差小", "canny 或 template_match 找缺口；scale 放大", "确认偏移后 drag_smooth，带过冲与回拉"),
    ("图标/文字按序点选", "低对比度、颜色混淆", "channel(lab/hsv)+equalize → som_boxes 编号", "让模型只回答编号序列，再按编号点击"),
    ("九宫格语义分类", "目标被网格切断", "som_grid 编号 → crop 放大候选格", "输出编号列表，按编号点击"),
    ("旋转对齐", "圆形裁剪、角度连续", "crop 圆区 → 多角度缩略图拼版", "选最正的编号，再做微调拖动"),
    ("拖动滑块匹配拼图", "缺口形状与阴影", "canny/template_match → overlay_boxes 标记候选", "选缺口后在小范围内拖动并回拉"),
]

RULES = """验证码处理规则：
- 先判断类型，再选一个图像技能；不要一上来就整图问模型。
- 坐标类问题优先用 template_match 或边缘检测得到数值，再让模型确认。
- 需要模型看多个候选时，用 som_boxes/som_grid 编号，让模型只回答编号。
- 图像处理最多 8 层变体；裁切深度仍受 3 层限制，处理不占用裁切深度。
- 滑块拖动用 drag_smooth，失败最多重试 3 次；每次重试前重新截图，不沿用旧坐标。
- 低对比度缺口：先 channel(lab)+equalize 或 canny，再考虑放大裁切。
- 文字类：先 read_captcha 四次独立读数；四次一致就直接输入，1-2 位不同才复查那几位，完全不同就刷新验证码。
- 易混字（0/D、O/Q、X/Y、4/A 等）用 verify_char 单个问第二意见；它和多数读数一致才输入。
- 看不清就回退到父图（revert_scene），不要在有损变体上反复叠加。
"""


def as_text() -> str:
    lines = ["【验证码技能表】"]
    for name, diff, ops, strategy in CAPTCHA_TYPES:
        lines.append(f"- {name}：难点 {diff}；图像技能 {ops}；推理方式 {strategy}")
    lines.append(RULES)
    return "\n".join(lines)
