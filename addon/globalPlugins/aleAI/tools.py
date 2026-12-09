# -*- coding: utf-8 -*-
"""AI 可调用的工具：读树、找控件、聚焦、执行、截图、归档检索。"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import actions
import screen
import tree


# 验证码总时长：B 站这类点选验证码 60 秒不出结果就算失败。
CAPTCHA_SECONDS = 60

# 权威识别用的提示词：不给上下文、不给工具，只读字符，每个字带一个 1-5 的把握。
CAPTCHA_READ_PROMPT = (
    "图中的验证码由大写字母和数字组成，不区分大小写。逐位读出，注意区分 Y 和 X、D 和 0。"
    "每个字符写一行：先写字符，空一格，再写一个 1 到 5 的整数表示把握（5 最确定，1 最不确定）。"
    "例如：3 5 / A 4 / C 4 / 6 4。不要解释。"
)


def parse_captcha_answer(raw: str) -> tuple[str, int, list[tuple[str, int]]]:
    """解析读数，返回（整串、最低把握、逐字把握列表）。

    模型两种格式都会给：整串“3AC6 4”，或者逐行“3 5 / A 4 / C 4 / 6 4”。
    逐行的能吃得更细：按位比把握，平票再回原图。
    """
    raw = (raw or "").strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    chips: list[tuple[str, int]] = []
    if len(lines) >= 3:
        for line in lines:
            match = re.match(r"^([A-Za-z0-9])\s*[:：]?\s*([1-5])", line)
            if not match:
                chips = []
                break
            chips.append((match.group(1).upper(), int(match.group(2))))
    if chips:
        text = "".join(char for char, _conf in chips)
        return text, min(conf for _char, conf in chips), chips

    text = ""
    end = 0
    match = re.search(r"[A-Za-z0-9]{2,12}", raw)
    if match:
        text = match.group(0).upper()
        end = match.end()
    conf = 0
    labelled = re.search(r"置信度\s*[:：]?\s*([1-5])", raw)
    if labelled:
        conf = int(labelled.group(1))
    else:
        digits = re.findall(r"(?<![0-9])([1-5])(?![0-9])", raw[end:])
        if digits:
            conf = int(digits[-1])
    return text, conf, []


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


# 易混字符的结构差异，给 verify_char 当默认判断依据。
CHAR_HINTS: dict[tuple[str, ...], str] = {
    ("0", "D"): "0 是闭合椭圆，整圈都是弧，没有直边；D 有一条直边加一段弧，直边和弧相接处是尖角。",
    ("D", "O"): "O 是完整闭合的椭圆，没有直边；D 有一条直边加一段弧。",
    ("O", "Q"): "Q 有一条穿出外圈右下的短撇；O 是完整闭合的椭圆，没有尾巴。",
    ("X", "Y"): "Y 在交叉点下面还有一条单竖；X 是四条臂交叉，交叉点下面没有单独的竖。",
    ("4", "A"): "4 有一条横杠、顶部开口；A 有尖顶和封闭的三角。",
    ("8", "B"): "8 是两个封闭圈上下叠；B 有一条直边加两个封闭圈。",
    ("5", "S"): "5 顶部有横杠和直角；S 上下都是弧。",
    ("2", "Z"): "2 顶部是弧、底部是横线；Z 顶部和底部都是直线。",
    ("1", "I"): "1 顶部有斜起笔、底部有横线；I 是上下带横线的单竖。",
    ("6", "G"): "6 下方是封闭圈、上方是弧；G 是开口的圆加右侧短横。",
}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_focus",
            "description": "读取当前焦点控件的角色、名称、值和所属程序。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_tree",
            "description": (
                "读取控件树。scope=focus 读焦点子树，window 读前台窗口，desktop 读整个桌面。"
                "每行格式：路径 角色 『名称』 值=… [状态] @x,y 宽x高。路径用于后续 focus_node/invoke_node。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "enum": ["focus", "window", "desktop"]},
                    "depth": {"type": "integer", "minimum": 1, "maximum": 10},
                    "max_nodes": {"type": "integer", "minimum": 20, "maximum": 400},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": (
                "读网页/文档的阅读位置：返回当前是浏览模式还是焦点模式、当前行和所在段落。"
                "浏览模式（蓝框）下方向键走的是文档，不能直接 focus_node；"
                "需要操作控件时请提示用户按 NVDA+空格 切到焦点模式。"
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_state",
            "description": "查询 Ale AI 对话窗是否显示、是否最小化、位置，以及当前前台窗口。判断有没有被遮挡时先查这个，再决定是否截图。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_nvda_docs",
            "description": "在 NVDA 2026.3 用户指南里检索：某个功能怎么用、快捷键是什么、浏览模式/焦点模式怎么切换。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },    {
        "type": "function",
        "function": {
            "name": "run_powershell",
            "description": "执行一条 PowerShell 命令，用来查进程、窗口、服务、文件信息。危险命令需要用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "confirmed": {"type": "boolean", "description": "用户已明确确认危险命令时传 true"},
                },
                "required": ["command"],
            },
        },
    },    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": "列出插件支持的技能（读屏、浏览器、视觉、系统、无障碍、文件、文档），含适用范围和触发条件。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "按文件名找文件。设置里启用 Everything 时优先用它，否则回退系统搜索。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_datetime",
            "description": "获取当前日期、时间、星期。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_windows_shortcuts",
            "description": "查 Windows 快捷键（通知中心、快速设置、任务栏、虚拟桌面、辅助功能等）。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "windows_action",
            "description": "用 Windows 快捷键执行系统动作：通知中心、快速设置、设置、任务视图、剪贴板、表情、投影、任务栏、锁屏。锁屏等敏感动作需要 confirmed=true。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "confirmed": {"type": "boolean"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_node",
            "description": "在前台窗口的控件树里按名称/值/描述查找控件，返回候选和路径。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "role": {"type": "string", "description": "可选，按角色过滤，例如 button、edit"},
                    "scope": {"type": "string", "enum": ["window", "chat", "focus", "desktop"]},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "focus_node",
            "description": "把键盘焦点移动到指定路径的控件上。执行后请告诉用户焦点在哪。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "name": {"type": "string", "description": "可选，用于校验控件没有被换掉"},
                    "role": {"type": "string"},
                    "scope": {"type": "string", "enum": ["window", "chat", "focus", "desktop"]},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invoke_node",
            "description": "对指定控件执行默认动作（相当于回车/点击按钮）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "name": {"type": "string"},
                    "role": {"type": "string"},
                    "scope": {"type": "string", "enum": ["window", "chat", "focus", "desktop"]},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "向当前焦点控件输入文字（中文也可以）。输入前先确认焦点在正确的编辑框。",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "press_keys",
            "description": (
                "按组合键，例如 ctrl+s、alt+f4、enter、win+r。"
                "如果当前前台是 AleAI 自己的文档渲染窗口，不要用这个："
                "读位置/目录/正文/翻页用 document_view，改字号用 render_document。"
            ),
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": "在屏幕坐标上点击（仅在控件树找不到目标时使用）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "double": {"type": "boolean"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "截屏并把图片附在下一轮消息里，用来读验证码、看界面、确认结果。",
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "enum": ["focus", "window", "chat", "screen"]},
                    "max_width": {"type": "integer", "minimum": 400, "maximum": 1920},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_scene",
            "description": (
                "截屏并建立场景树，返回场景哈希和图。需要精确坐标时用它，不要用 screenshot 估算。"
                "后续 crop_scene/click_scene/drag_scene/scroll_scene 都用这个哈希。"
                "它同时会返回当前窗口的控件树（tree 字段）：找按钮、输入框优先用树里的名字和 bounds。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "enum": ["focus", "window", "chat", "screen"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crop_scene",
            "description": (
                "从已有场景截图里裁出一块放大查看，返回新哈希。坐标是这张图片内的像素，"
                "左上角是 0,0。不确定点哪里时先裁切再点。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string", "description": "capture_scene 或 crop_scene 返回的哈希"},
                    "x1": {"type": "integer"},
                    "y1": {"type": "integer"},
                    "x2": {"type": "integer"},
                    "y2": {"type": "integer"},
                },
                "required": ["hash", "x1", "y1", "x2", "y2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "revert_scene",
            "description": "回到上一级截图；给定 hash 时回到指定截图。用于看错了层。",
            "parameters": {
                "type": "object",
                "properties": {"hash": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "restore_chat",
            "description": "把 Ale AI 对话窗从最小化恢复出来。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "minimize_window",
            "description": "最小化窗口。target=app 最小化用户原来的应用；target=chat 最小化对话窗自己（当对话框挡住内容时用）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["app", "chat"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "enter_captcha_mode",
            "description": "确认屏幕上真的出现了验证码后调用：本轮超时延长到 120 秒，并提示进入验证码模式。下一轮需重新确认。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_scene",
            "description": (
                "仅用于文字/字符类验证码：对截图哈希（可带裁切矩形）调用本地 CPU OCR，返回文本和置信度。"
                "带 split=N 时按 N 个字符切开逐个识别，返回每个字的读数和候选；"
                "逐字结果只用于交叉验证，不能直接决定，识别以你自己看整图的结构为准。图标、滑块、旋转类不要用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "x1": {"type": "integer"}, "y1": {"type": "integer"},
                    "x2": {"type": "integer"}, "y2": {"type": "integer"},
                    "split": {"type": "integer", "minimum": 2, "maximum": 8, "description": "字符个数；给了就逐字识别"},
                    "cells": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "integer"}},
                        "description": "可选：每个字的裁切框 [[x1,y1,x2,y2],...]",
                    },
                },
                "required": ["hash"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "verify_char",
            "description": (
                "对验证码里一个拿不准的字符要第二意见：把那个字裁出来，交给视觉模型按结构在候选字符里选一个。"
                "0/D、O/Q、X/Y、4/A、8/B 这类易混组合，在输入前用；整串不要每个字都问。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "split": {"type": "integer", "minimum": 2, "maximum": 8, "description": "验证码一共几个字；给了就按等分格取字"},
                    "index": {"type": "integer", "minimum": 1, "description": "第几个字，从 1 开始"},
                    "x1": {"type": "integer"}, "y1": {"type": "integer"},
                    "x2": {"type": "integer"}, "y2": {"type": "integer"},
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "候选字符，2-4 个，例如 [\"D\",\"0\"]",
                    },
                    "question": {"type": "string", "description": "可选：额外的判断提示"},
                },
                "required": ["hash", "options"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_captcha",
            "description": (
                "文字验证码的权威读数：只把验证码区域交给不带上下文的新请求，"
                "用原图加红/绿/蓝色盲滤镜分别读一次，返回多数一致的字符串。"
                "hash 可以直接是裁好的验证码小图；也可以再给 x1/y1/x2/y2 从大图里裁。"
                "输入验证码前用它做最终校准。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "x1": {"type": "integer"}, "y1": {"type": "integer"},
                    "x2": {"type": "integer"}, "y2": {"type": "integer"},
                    "count": {"type": "integer", "minimum": 2, "maximum": 8, "description": "验证码字符个数"},
                },
                "required": ["hash"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_mark",
            "description": "按 mark_scene 返回的编号点击，坐标由插件换算，避免用错哈希。动作之后必须重新截图确认结果。",
            "parameters": {"type": "object", "properties": {"hash": {"type": "string"}, "n": {"type": "integer"}}, "required": ["hash", "n"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "captcha_candidates",
            "description": "仅用于“依次点击/找图标”类验证码：本地找候选图形，裁切放大拼成带编号的对照图，返回编号图和映射。失败就继续用原图。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "max_n": {"type": "integer"},
                },
                "required": ["hash"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "captcha_zoom",
            "description": "验证码模式：对截图里的验证码区域裁切并放大 3 倍，返回新哈希和高清图。先用它放大提示区，再编号辨认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "x1": {"type": "integer"},
                    "y1": {"type": "integer"},
                    "x2": {"type": "integer"},
                    "y2": {"type": "integer"},
                    "factor": {"type": "number"},
                },
                "required": ["hash", "x1", "y1", "x2", "y2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_sequence",
            "description": "按顺序连续点击多个点，一次调用完成，减少往返。points 为 [x,y] 数组或 mark_scene 的编号对象。动作之后必须重新截图确认结果，不许用同一个哈希再点一遍。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                    "delay_ms": {"type": "integer"},
                },
                "required": ["hash", "points"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_scene",
            "description": "在截图哈希上给候选框画编号【1】【2】，返回带编号的图和“编号→图片坐标/屏幕坐标”的映射。不给 boxes 时自动检测候选。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "boxes": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                    "scale_up": {"type": "integer"},
                },
                "required": ["hash"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "process_scene",
            "description": (
                "对场景截图做图像处理，结果保存为共享同一屏幕矩形的变体节点，返回新哈希和图。"
                "ops 是操作数组，例如 [{\"op\":\"contrast\",\"factor\":1.6},{\"op\":\"quantize\",\"colors\":256}]、"
                "[{\"op\":\"colorblind\",\"mode\":\"protan\"}]、[{\"op\":\"threshold\",\"value\":120}]、"
                "[{\"op\":\"canny\",\"low\":50,\"high\":150}]、[{\"op\":\"overlay_boxes\",\"boxes\":[[x1,y1,x2,y2]],"
                "\"labels\":[\"A\"]}]。可用操作：contrast、quantize、colorblind、scale、gray、invert、"
                "channel、equalize、edges、denoise、threshold、som_grid、som_boxes、canny、template_match、"
                "montage、overlay_boxes。裁切不要用这里，用 crop_scene（裁切会换屏幕矩形，这里的变体只改图）。"
                "图标颜色相近先用 contrast 加 quantize，再不行用 colorblind；"
                "处理后的变体坐标仍用同一哈希映射屏幕坐标。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string", "description": "父截图哈希"},
                    "ops": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "图像操作数组，每个元素必须包含 op 字段",
                    },
                },
                "required": ["hash", "ops"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_scene",
            "description": (
                "在场景图片坐标上点击，自动换算成屏幕坐标。支持左/右/中键、单击/双击/三连击和长按。"
                "动作后屏幕可能已变化，下一步请重新 capture_scene。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "count": {"type": "integer", "minimum": 1, "maximum": 3},
                    "hold_ms": {"type": "integer", "minimum": 0, "maximum": 10000},
                },
                "required": ["hash", "x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "drag_scene",
            "description": "在场景图片坐标上按住左键拖动：从 x1,y1 拖到 x2,y2。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "x1": {"type": "integer"},
                    "y1": {"type": "integer"},
                    "x2": {"type": "integer"},
                    "y2": {"type": "integer"},
                    "duration_ms": {"type": "integer", "minimum": 50, "maximum": 10000},
                },
                "required": ["hash", "x1", "y1", "x2", "y2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll_scene",
            "description": "在场景图片坐标上滚动鼠标滚轮：clicks 正数向上、负数向下，一格一格滚。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "clicks": {"type": "integer", "minimum": -20, "maximum": 20},
                },
                "required": ["hash", "x", "y", "clicks"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_archive",
            "description": "在已经压缩归档的早期对话里检索，用于回忆很久以前说过的内容。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wait",
            "description": "等待若干毫秒，让界面加载。",
            "parameters": {
                "type": "object",
                "properties": {"ms": {"type": "integer", "minimum": 50, "maximum": 5000}},
                "required": ["ms"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "render_document",
            "description": (
                "在本地文档窗口里实时渲染一个 Markdown 文件（.md/.txt）。"
                "file 可以只给文件名或片段，会自动在桌面、文档、下载里找到它；"
                "窗口会一直跟着文件变化，写完文件不需要重复调用。"
                "action=open 打开/切换文件，status 查当前文件和句柄，"
                "history 列最近渲染过的 10 个文件，screenshot 返回窗口画面，"
                "read 返回页面正文（公式用 TeX 表示，复述内容时用它），"
                "zoom_in/zoom_out/zoom_reset 调字号，zoom 配合 zoom=百分比，close 关窗口。"
                "reload 把窗口切回文档页面（界面万一被顶掉时用）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "文件路径或文件名片段"},
                    "action": {
                        "type": "string",
                        "enum": [
                            "open",
                            "status",
                            "history",
                            "screenshot",
                            "read",
                            "reload",
                            "zoom_in",
                            "zoom_out",
                            "zoom_reset",
                            "zoom",
                            "close",
                        ],
                    },
                    "zoom": {
                        "type": "integer",
                        "minimum": 70,
                        "maximum": 200,
                        "description": "action=zoom 时的字号百分比",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_document",
            "description": (
                "往当前渲染的 Markdown 文件里写内容，窗口会自动刷新。"
                "mode=append 追加到末尾（默认）；replace 整个覆盖；prepend 插到最前；"
                "heading 配合 heading 参数写进某个标题所在的小节，"
                "where=section_end 写在该节末尾（默认），where=after 紧跟标题行之后。"
                "不传 file 就写当前窗口正在显示的文件。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "要写入的 Markdown"},
                    "mode": {
                        "type": "string",
                        "enum": ["append", "prepend", "replace", "heading"],
                    },
                    "heading": {"type": "string", "description": "mode=heading 时的目标标题"},
                    "where": {"type": "string", "enum": ["section_end", "after"]},
                    "file": {"type": "string", "description": "不传就用当前文件"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "convert_document",
            "description": (
                "把 Word / Excel / PPT（docx、doc、pptx、ppt、xlsx、xls、odt、rtf、epub、csv）"
                "转成 Markdown，写进一个临时缓冲区并实时渲染。"
                "第一次调用会转换整份文档（图片、OCR 都在这一步完成，可能要几秒），"
                "然后把 start_page 到 end_page 这一段写进缓冲区（默认两页），窗口会自动刷新；"
                "返回里的 next_page 就是下一次该传的 start_page，一直写到 0 为止。"
                "probe=true 只报告总页数、图片数，不写缓冲区。"
                "图片一律保留成图片（存在缓冲区的 images 目录），只有公式或很短的一行字才会被转成文字。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "文件路径或文件名"},
                    "start_page": {"type": "integer", "minimum": 1},
                    "end_page": {"type": "integer", "minimum": 0},
                    "page_chars": {
                        "type": "integer",
                        "minimum": 400,
                        "maximum": 4000,
                        "description": "每页大约多少字符，默认 1200（≈一屏）",
                    },
                    "mode": {"type": "string", "enum": ["append", "replace"]},
                    "probe": {"type": "boolean"},
                },
                "required": ["file"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "document_view",
            "description": (
                "直接读写 AleAI 渲染窗口内部状态，不模拟按键，没有焦点问题。"
                "action=position：读到哪了——百分比、第几页/共几页、当前标题和级别、缩放、总标题数；"
                "action=outline：目录树（层级、标题、所在百分比）；"
                "action=text：正文，scope=page 这一屏、section 当前标题这一节、all 整篇（公式给 TeX）；"
                "action=find：在已经渲染出来的文字里找关键词，query 是要找的字，"
                "返回命中块、所在页（PDF 页序号）和前后文；"
                "action=scroll：滚动，to=top/bottom/percent/page/heading/delta，value 是百分比、页码或标题文字。"
                "读论文、翻页、跳到某一节都用它，不要往窗口里注入按键或滚轮。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["position", "outline", "text", "scroll", "find"],
                    },
                    "query": {"type": "string", "description": "find 要找的关键词"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 60},
                    "scope": {"type": "string", "enum": ["page", "section", "all"]},
                    "to": {
                        "type": "string",
                        "enum": ["top", "bottom", "percent", "page", "heading", "delta"],
                    },
                    "value": {
                        "type": ["number", "string"],
                        "description": "滚动目标：百分比/页码/标题文字；delta 时是页数（可为负）",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_pdf",
            "description": (
                "打开 PDF 并左右对照着读：左边是这一页的原样画面，右边是这一页的可重排文字"
                "（文字层直接取，扫描页用本地 OCR，书里带书签的标题直接当目录）。"
                "action=open 打开文件（file 给路径或书名）；status 看当前页/总页数/有没有就绪；"
                "next/prev 翻一页；go 配合 page 跳到某一页；heading 配合 heading 按目录标题跳；"
                "outline 给这本书大概的目录章节（有书签用书签，扫描本自动去 OCR 目录页）；"
                "toc 给这次会话已经确认过的目录页（书本目录）及其内容；找不到目录时用 find_toc 去扫前 24 页；text 取当前页文字；"
                "zoom 调原页大小（in/out/reset 或 value=宽像素）；"
                "pane 调左边的宽度（in/out/reset 或 value=百分比，20-75）；"
                "raw 取某一页现在的文字（校对前先看原文，可给 page）；"
                "apply 把校对后的整页 Markdown 写回去（给 page 和 markdown），之后这一页就用这份；"
                "revert 撤销校对，回到 OCR 结果。"
                "用户说“PDF 区域宽一点/窄一点”就用 pane；说“字大一点”用 render_document(zoom)。"
                "不要用 convert_document 处理 PDF；也不要猜页码，先用 status/toc 看清再跳。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "open",
                            "status",
                            "next",
                            "prev",
                            "go",
                            "heading",
                            "outline",
                            "toc",
                            "find_toc",
                            "text",
                            "zoom",
                            "pane",
                            "raw",
                            "apply",
                            "revert",
                            "close",
                        ],
                    },
                    "file": {"type": "string", "description": "PDF 路径或书名（open 用）"},
                    "page": {"type": "integer", "minimum": 1, "description": "页码，从 1 起"},
                    "heading": {"type": "string", "description": "目录里的标题，可只给一部分"},
                    "markdown": {
                        "type": "string",
                        "description": "apply 时要写入的整页 Markdown（公式用 $...$ / $$...$$）",
                    },
                    "value": {
                        "type": "integer",
                        "description": "zoom 时是原页渲染宽度（像素 600-2400）；pane 时是左窗格宽度百分比（20-75）",
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_volume",
            "description": (
                "读取或调整系统音量。action=get 读当前音量（默认）；"
                "set 配合 value=0-100 直接设到某个值；up/down 配合 steps 微调（每格 2%）；"
                "mute/unmute 静音。返回调整前后的实测音量。"
                "调音量只能用这个工具：模拟音量键在这台机器上不生效。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["get", "set", "up", "down", "mute", "unmute"],
                    },
                    "value": {"type": "integer", "minimum": 0, "maximum": 100},
                    "steps": {"type": "integer", "minimum": 1, "maximum": 50},
                },
            },
        },
    },
]


# 每个工具都必须带一句给用户的短提示（brief），由插件朗读，不进入对话记录。
for _tool in TOOL_SCHEMAS:
    _params = _tool["function"].setdefault("parameters", {})
    _props = _params.setdefault("properties", {})
    _props["brief"] = {
        "type": "string",
        "description": "给用户的一句短提示，不超过10个汉字或20个英文字符",
    }


class ToolRunner:
    def __init__(self, plugin: Any, scene_session: Any = None) -> None:
        self.plugin = plugin
        self.scene_session = scene_session

    # ---------- 入口 ----------

    def run(self, name: str, arguments: str) -> tuple[str, bytes | None]:
        try:
            args = json.loads(arguments) if arguments.strip() else {}
        except Exception:
            return _json({"ok": False, "error": "参数不是合法 JSON"}), None
        handler = getattr(self, "tool_" + name, None)
        if handler is None:
            return _json({"ok": False, "error": f"没有这个工具：{name}"}), None
        try:
            result = handler(args)
        except Exception as exc:  # noqa: BLE001
            return _json({"ok": False, "error": str(exc)}), None
        if name in self.HINT_TOOLS:
            result = self._apply_hint(result)
        if isinstance(result, tuple):
            return result
        return _json({"ok": True, "result": result}), None

    # 这些工具一旦作用在我们自己的渲染窗口上，就把“该用 document_view”这句塞回去，
    # 否则模型会一路截图、找控件、按键，绕一大圈还没改到字号。
    HINT_TOOLS = {
        "read_tree",
        "get_focus",
        "find_node",
        "press_keys",
        "click",
        "click_scene",
        "scroll_scene",
        "capture_scene",
    }

    def _renderer_hint(self) -> str:
        import ctypes

        try:
            foreground = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        except Exception:
            return ""
        if not foreground:
            return ""
        state = self._renderer_state()
        if not state or int(state.get("hwnd") or 0) != foreground:
            return ""
        return (
            "【别在这里按键盘】前台是 AleAI 文档渲染窗口，它是网页，控件树里没有缩放按钮，"
            "按 Ctrl+= / 滚轮也只会把焦点搞乱。要读位置、目录、这一页正文、翻页："
            "document_view(action=position|outline|text|scroll)；要改字号："
            "render_document(action=zoom_in|zoom_out|zoom_reset)。"
        )

    def _apply_hint(self, result: Any) -> Any:
        hint = self._renderer_hint()
        if not hint:
            return result
        try:
            self.plugin.log_event("renderer_hint")
        except Exception:
            pass
        if isinstance(result, tuple):
            text, image = result[0], result[1] if len(result) > 1 else None
            try:
                payload = json.loads(text)
                if isinstance(payload, dict):
                    payload["hint"] = hint
                    return _json(payload), image
            except (ValueError, TypeError):
                pass
            return str(text) + "\n" + hint, image
        if isinstance(result, dict):
            merged = dict(result)
            merged["hint"] = hint
            return merged
        if isinstance(result, str):
            return result + "\n" + hint
        return result

    # ---------- 读取 ----------

    def tool_get_focus(self, _args: dict[str, Any]) -> Any:
        def work() -> str:
            import api

            info = self.plugin.reading_info()
            text = tree.describe(api.getFocusObject())
            text += f"\n模式：{info['mode']}（{info['mode_hint']}）"
            if info.get("line"):
                text += "；当前阅读行：" + info["line"]
            return text

        return self.plugin.call_main(work)

    def tool_read_document(self, args: dict[str, Any]) -> Any:
        info = self.plugin.call_main(self.plugin.reading_info)
        if info.get("mode") != "browse":
            return {
                "mode": info.get("mode"),
                "note": "当前不是浏览模式。应用窗口请用 read_tree 和 focus_node。",
                "focus": info.get("focus_name"),
            }
        return info

    def tool_read_tree(self, args: dict[str, Any]) -> Any:
        scope = args.get("scope", "window")
        depth = int(args.get("depth", 6))
        max_nodes = int(args.get("max_nodes", self.plugin.settings.behavior.get("max_tree_nodes", 220)))

        def work() -> str:
            root = self.plugin.scope_root(scope)
            data = tree.serialize(root, max_depth=depth, max_nodes=max_nodes)
            lines = tree.to_lines(data)
            info = self.plugin.reading_info()
            header = (
                f"模式：{info['mode']}（{info['mode_hint']}）。"
                f"共 {data.get('count')} 个节点（上限 {max_nodes}）"
            )
            if info.get("line"):
                header += "\n当前阅读行：" + info["line"]
            return header + "\n" + "\n".join(lines)

        return self.plugin.call_main(work)

    def tool_find_node(self, args: dict[str, Any]) -> Any:
        query = str(args.get("query", ""))
        role = args.get("role")
        scope = args.get("scope", "window")

        def work() -> list[dict[str, Any]]:
            root = self.plugin.scope_root(scope)
            data = tree.serialize(root, max_depth=8, max_nodes=400)
            matches = tree.find(data, query, role=role, limit=15)
            return [
                {
                    "path": node.get("p"),
                    "role": node.get("role"),
                    "name": node.get("name"),
                    "value": node.get("value", ""),
                    "bounds": node.get("b"),
                }
                for node in matches
            ]

        matches = self.plugin.call_main(work)
        return {"count": len(matches), "matches": matches}

    # ---------- 操作 ----------

    def tool_focus_node(self, args: dict[str, Any]) -> Any:
        return self._node_action(args, "focus")

    def tool_invoke_node(self, args: dict[str, Any]) -> Any:
        return self._node_action(args, "invoke")

    def _node_action(self, args: dict[str, Any], kind: str) -> Any:
        path = str(args.get("path", ""))
        expected_name = str(args.get("name", "") or "")
        expected_role = str(args.get("role", "") or "")
        scope = args.get("scope", "window")

        def work() -> str:
            root = self.plugin.scope_root(scope)
            target = tree.resolve_live(root, path)
            if target is None:
                raise RuntimeError("路径对应的控件已经不存在")
            if expected_name and str(getattr(target, "name", "")) != expected_name:
                raise RuntimeError("控件名称已经变化，请重新读树")
            if expected_role and tree.role_name(target).lower() != expected_role.lower():
                raise RuntimeError("控件角色已经变化，请重新读树")
            if kind == "focus":
                self.plugin.mark_focus_moved()
                if scope == "chat" and self.plugin.window is not None:
                    label = str(getattr(target, "name", "") or "")

                    def focus_chat() -> str:
                        window = self.plugin.window
                        if "输入" in label:
                            control = window.input
                        elif "消息列表" in label:
                            control = window.message_list
                        elif "当前消息" in label:
                            control = window.detail
                        else:
                            control = window.input
                        control.SetFocus()
                        return "已聚焦：" + (label or "对话窗控件")

                    return self.plugin.call_main(focus_chat)
                message = actions.set_focus(target)
                try:
                    import api

                    current = api.getFocusObject()
                    actual = (
                        getattr(current, "name", "") or ""
                    ) + " / " + tree.role_name(current)
                    if getattr(current, "name", "") != getattr(target, "name", ""):
                        raise RuntimeError("聚焦没有生效，当前焦点是：" + actual)
                    message += "；当前焦点是：" + actual
                except RuntimeError:
                    raise
                except Exception:
                    pass
                return message
            return actions.do_action(target)

        return self.plugin.call_main(work)

    def tool_type_text(self, args: dict[str, Any]) -> Any:
        text = str(args.get("text", ""))
        if not text:
            raise RuntimeError("要输入的文字是空的")
        self.plugin.guard_action('输入文字')
        self.plugin.mark_focus_moved()
        actions.type_text(text)
        return "已输入 " + str(len(text)) + " 个字符"

    def tool_press_keys(self, args: dict[str, Any]) -> Any:
        keys = str(args.get("keys", ""))
        self.plugin.guard_action('按键 ' + keys)
        self.plugin.mark_focus_moved()
        actions.press_keys(keys)
        return "已按下 " + keys

    RISKY_COMMAND_WORDS = (
        "remove-item",
        "del ",
        "rmdir",
        "format ",
        "shutdown",
        "restart-computer",
        "stop-computer",
        "stop-process",
        "taskkill",
        "reg add",
        "reg delete",
        "set-executionpolicy",
        "sc config",
        "net user",
        "diskpart",
        "cipher /w",
    )

    def tool_run_powershell(self, args: dict[str, Any]) -> Any:
        command = str(args.get("command", "")).strip()
        if not command:
            raise RuntimeError("命令为空")
        lowered = command.lower()
        risky = any(word in lowered for word in self.RISKY_COMMAND_WORDS)
        if risky:
            # 绝不信任模型自行传入的 confirmed=true：高风险命令必须由插件侧经用户显式确认。
            self.plugin.pending_command = command
            confirmer = getattr(self.plugin, "confirm_risky_command", None)
            if not callable(confirmer):
                return {
                    "ok": False,
                    "need_confirm": True,
                    "message": "这条命令可能修改系统，但当前环境无法弹出用户确认窗口，已拒绝执行。",
                    "command": command,
                }
            if not bool(confirmer(command)):
                return {
                    "ok": False,
                    "cancelled": True,
                    "need_confirm": True,
                    "message": "用户未确认或拒绝了这条高风险命令，已取消执行。",
                    "command": command,
                }
        import subprocess

        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                command,
            ],
            capture_output=True,
            timeout=25,
            creationflags=0x08000000,
        )
        output = (completed.stdout + completed.stderr).decode("utf-8", "replace")[:4000]
        self.plugin.pending_command = None
        return {"ok": completed.returncode == 0, "exit": completed.returncode, "output": output}
    def tool_list_skills(self, _args: dict[str, Any]) -> Any:
        import skills

        return {"skills": skills.SKILLS}

    @staticmethod
    def _is_link_or_junction(entry: Any) -> bool:
        try:
            if entry.is_symlink():
                return True
            is_junc = getattr(entry, "is_junction", None)
            if callable(is_junc) and is_junc():
                return True
        except OSError:
            return True
        return False

    @classmethod
    def _search_files_python(
        cls,
        query: str,
        roots: list[Path],
        limit: int,
        max_depth: int = 4,
        timeout_sec: float = 10.0,
        cancel_event: Any = None,
    ) -> list[str]:
        import fnmatch
        import os

        folded = query.casefold()
        pattern = folded if any(ch in folded for ch in "*?[") else f"*{folded}*"
        deadline = time.monotonic() + timeout_sec
        results: list[str] = []
        seen: set[str] = set()

        def walk(directory: Path, depth: int) -> None:
            if len(results) >= limit or time.monotonic() >= deadline:
                return
            if cancel_event is not None and cancel_event.is_set():
                return
            try:
                with os.scandir(directory) as it:
                    entries = list(it)
            except OSError:
                return
            subdirs: list[Path] = []
            for entry in entries:
                if len(results) >= limit or time.monotonic() >= deadline:
                    return
                if cancel_event is not None and cancel_event.is_set():
                    return
                name = entry.name
                if fnmatch.fnmatchcase(name.casefold(), pattern):
                    full = entry.path
                    key = full.casefold()
                    if key not in seen:
                        seen.add(key)
                        results.append(full)
                        if len(results) >= limit:
                            return
                if depth < max_depth:
                    if cls._is_link_or_junction(entry):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            subdirs.append(Path(entry.path))
                    except OSError:
                        continue
            for sub in subdirs:
                walk(sub, depth + 1)
                if len(results) >= limit or time.monotonic() >= deadline:
                    return

        for root in roots:
            if len(results) >= limit or time.monotonic() >= deadline:
                break
            if root.is_dir():
                walk(root, 0)
        return results

    def tool_search_files(self, args: dict[str, Any]) -> Any:
        import os
        import shutil
        import subprocess

        query = str(args.get("query", "")).strip()
        if not query:
            raise RuntimeError("没有给出文件名")
        limit = max(1, min(50, int(args.get("limit", 20))))
        config = self.plugin.settings.data.get("tools", {})
        # 拒绝以 - 或 / 开头的查询传给 es.exe，防止参数注入（如 -export-csv）。
        if config.get("everything_enabled", False) and not query.startswith(("-", "/")):
            exe = str(config.get("everything_path", "") or "es.exe")
            if not shutil.which(exe) and not (exe.lower().endswith(".exe") and os.path.isfile(exe)):
                exe = "es.exe"
            try:
                completed = subprocess.run(
                    [exe, "-n", str(limit), query],
                    capture_output=True,
                    timeout=15,
                    creationflags=0x08000000,
                )
                lines = [
                    line.strip()
                    for line in completed.stdout.decode("utf-8", "replace").splitlines()
                    if line.strip()
                ]
                if completed.returncode == 0 and lines:
                    return {"source": "everything", "count": len(lines), "files": lines[:limit]}
            except Exception:
                pass
        userprofile = os.environ.get("USERPROFILE")
        home = Path(userprofile) if userprofile else Path.home()
        roots = [home / "Desktop", home / "Documents", home / "Downloads"]
        cancel_event = getattr(self.plugin, "cancel", None)
        files = self._search_files_python(
            query=query,
            roots=roots,
            limit=limit,
            max_depth=4,
            timeout_sec=10.0,
            cancel_event=cancel_event,
        )
        return {"source": "windows", "count": len(files), "files": files}
    WINDOWS_ACTIONS = {
        "notification_center": ("win+n", False),
        "quick_settings": ("win+a", False),
        "settings": ("win+i", False),
        "task_view": ("win+tab", False),
        "clipboard": ("win+v", False),
        "emoji": ("win+.", False),
        "display_mode": ("win+p", False),
        "taskbar": ("win+b", False),
        "lock": ("win+l", True),
        "signout": ("ctrl+alt+delete", True),
    }

    def tool_get_datetime(self, _args: dict[str, Any]) -> Any:
        import datetime

        now = datetime.datetime.now()
        return {
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%S"),
            "weekday": "一二三四五六日"[now.weekday()],
        }

    def tool_search_windows_shortcuts(self, args: dict[str, Any]) -> Any:
        import windows_docs

        query = str(args.get("query", "")).strip()
        return {"query": query, "results": windows_docs.search(query, 8)}

    def tool_windows_action(self, args: dict[str, Any]) -> Any:
        import actions

        action = str(args.get("action", "")).strip().lower()
        if action not in self.WINDOWS_ACTIONS:
            raise RuntimeError("不支持的 Windows 动作：" + action)
        keys, dangerous = self.WINDOWS_ACTIONS[action]
        if dangerous and not bool(args.get("confirmed", False)):
            return {
                "ok": False,
                "need_confirm": True,
                "action": action,
                "keys": keys,
                "message": "这个动作会影响当前会话，需要用户明确确认后带 confirmed=true 再调用",
            }
        actions.press_keys(keys)
        return {"ok": True, "action": action, "keys": keys}

    def tool_think(self, args: dict[str, Any]) -> Any:
        note = str(args.get("note", "")).strip()
        if not note:
            raise RuntimeError("think 内容为空")
        self.plugin.record_thought(note)
        return {"ok": True, "recorded": note[:200]}

    def tool_click(self, args: dict[str, Any]) -> Any:
        x = int(args.get("x", 0))
        y = int(args.get("y", 0))
        button = str(args.get("button", "left"))
        double = bool(args.get("double", False))
        self.plugin.guard_action(f'点击 {x},{y}')
        self.plugin.mark_focus_moved()
        actions.click(x, y, button=button, double=double)
        return f"已在 {x},{y} 点击"

    def tool_wait(self, args: dict[str, Any]) -> Any:
        ms = max(50, min(5000, int(args.get("ms", 300))))
        time.sleep(ms / 1000.0)
        return f"等待了 {ms} 毫秒"

    def tool_window_state(self, _args: dict[str, Any]) -> Any:
        import ctypes

        info: dict[str, Any] = {}
        window = self.plugin.window
        if window is not None:
            info["chat_shown"] = bool(window.IsShown())
            info["chat_iconic"] = bool(window.IsIconized())
            info["chat_rect"] = screen.window_rect(int(window.GetHandle()))
            info["chat_foreground"] = ctypes.windll.user32.GetForegroundWindow() == int(window.GetHandle())
        try:
            import api

            info["foreground"] = str(getattr(api.getForegroundObject(), "name", "") or "")
        except Exception:
            info["foreground"] = ""
        info["user_app"] = str(getattr(self.plugin.user_foreground, "name", "") or "")
        return info
    def tool_search_nvda_docs(self, args: dict[str, Any]) -> Any:
        import nvda_docs

        query = str(args.get("query", ""))
        hits = nvda_docs.search(query, limit=3)
        return {"count": len(hits), "results": hits}
    def tool_screenshot(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        scope = args.get("scope", "window")
        max_width = int(args.get("max_width", 1280))

        def work() -> bytes:
            if scope == "focus":
                import api

                target = self.plugin.user_focus or api.getFocusObject()
                rect = screen.rect_for_object(target)
                return screen.capture(rect, max_width=max_width).jpeg
            if scope == "chat" and self.plugin.window is not None:
                rect = screen.window_rect(int(self.plugin.window.GetHandle()))
                if rect is None:
                    raise RuntimeError("对话窗当前不在屏幕上（可能已收起）")
                return screen.capture(rect, max_width=max_width).jpeg
            if scope == "window":
                import api

                target = self.plugin.user_foreground or api.getForegroundObject()
                rect = screen.rect_for_object(target)
                return screen.capture(rect, max_width=max_width).jpeg
            return screen.capture(None, max_width=max_width).jpeg

        # scope=chat 是要拍自己，这时候当然不能先把自己收起来。
        if scope == "chat":
            notes, foreground = [], 0
        else:
            notes, foreground = self._prepare_screen()
        jpeg = self.plugin.call_main(work)
        payload = {"ok": True, "attached": True, "note": "截图已附在下一轮消息里"}
        extra = self._document_context(payload, foreground)
        text = " ".join(notes + ([extra] if extra else [])).strip()
        if text:
            payload["note"] = payload["note"] + " " + text
        return _json(payload), jpeg

    # ---------- Office 文档转 Markdown ----------

    OFFICE_SUFFIXES = (
        ".docx",
        ".doc",
        ".pptx",
        ".ppt",
        ".xlsx",
        ".xls",
        ".odt",
        ".odp",
        ".ods",
        ".rtf",
        ".epub",
        ".csv",
    )

    def _docmd_paths(self) -> tuple[str, Path]:
        """返回（侧车 Python, docmd.py 路径）。两者都在侧车目录里。"""
        voice = self.plugin.settings.voice or {}
        python = str(voice.get("local_python") or "")
        server = str(voice.get("local_server") or "")
        if not python or not Path(python).is_file():
            raise RuntimeError("没有配置本地 Python（侧车），无法转换 Office 文档")
        script = Path(server).parent / "docmd.py"
        if not script.is_file():
            raise RuntimeError("侧车里没有 docmd.py：" + str(script))
        return python, script

    def _docmd_run(self, python: str, script: Path, arguments: list[str], timeout: float = 300.0) -> dict:
        import subprocess

        command = [python, str(script)] + arguments
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=timeout,
            creationflags=0x08000000,
            cwd=str(script.parent),
        )
        text = completed.stdout.decode("utf-8", "replace").strip()
        if "\ufffd" in text:
            # docmd 说好输出 UTF-8；万一碰上老版本按系统代码页输出，这里兜一下，
            # 免得中文路径变成乱码再传给渲染窗口。
            import locale

            try:
                fallback = completed.stdout.decode(
                    locale.getpreferredencoding(False), "replace"
                ).strip()
                if fallback and "\ufffd" not in fallback:
                    text = fallback
            except Exception:
                pass
        if not text:
            detail = completed.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError("文档转换没有输出：" + detail[-300:])
        try:
            return json.loads(text.splitlines()[-1])
        except ValueError:
            raise RuntimeError("文档转换返回的不是 JSON：" + text[-300:])

    def _doc_work_dir(self, source: Path) -> Path:
        import hashlib

        import document_viewer

        root = document_viewer.data_dir() / "doc-buffer"
        digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:8]
        safe = "".join(ch for ch in source.stem if ch.isalnum() or ch in " -_")[:40].strip() or "doc"
        return root / f"{safe}-{digest}"

    def tool_convert_document(self, args: dict[str, Any]) -> Any:
        module, viewer = self._viewer()
        reference = str(args.get("file") or "").strip()
        if not reference:
            raise RuntimeError("没有给出要转换的文件")

        known = self._known_documents(viewer, module)
        path, candidates = module.resolve_document(reference, known)
        if not path:
            if candidates:
                raise RuntimeError("找到好几个可能是它的文件：" + "；".join(candidates[:6]))
            raise RuntimeError(f"没有找到「{reference}」")
        source = Path(path)
        if not source.is_file():
            raise RuntimeError("文件不存在：" + str(source))
        if source.suffix.lower() == ".pdf":
            # 说清楚该走哪条路，别让模型拿 PDF 去试 docmd，最后报一堆看不懂的错。
            raise RuntimeError(
                "PDF 要用 read_pdf（action=open）打开，不是 convert_document。"
                "read_pdf 会开一个左右对照的窗口：左边原页、右边这一页的文字。"
            )
        if source.suffix.lower() not in self.OFFICE_SUFFIXES:
            raise RuntimeError(
                "这条路只处理 Word/Excel/PPT 这类文档，"
                f"现在给的是 {source.suffix or '没有扩展名'}。Markdown 直接用 render_document。"
            )

        python, script = self._docmd_paths()
        work = self._doc_work_dir(source)
        page_chars = max(400, min(4000, int(args.get("page_chars") or 1200)))

        prepared = self._docmd_run(
            python,
            script,
            ["prepare", "--file", str(source), "--work", str(work), "--page-chars", str(page_chars)],
        )
        if not prepared.get("ok"):
            raise RuntimeError(str(prepared.get("error") or "转换失败"))
        pages = int(prepared.get("pages") or 0)
        if bool(args.get("probe")):
            return {
                "ok": True,
                "file": str(source),
                "format": prepared.get("format"),
                "pages": pages,
                "images": prepared.get("images"),
                "ocr_inline": prepared.get("ocr_inline"),
                "page_chars": page_chars,
                "buffer": str(work / "doc.md"),
                "note": "这是探测，还没有写缓冲区。要开始渲染就给 start_page。",
            }

        start = max(1, int(args.get("start_page") or 1))
        end = int(args.get("end_page") or 0) or min(pages, start + 1)
        mode = "append"
        if start <= 1 or str(args.get("mode") or "").lower() == "replace":
            mode = "replace"

        written = self._docmd_run(
            python,
            script,
            ["write", "--work", str(work), "--start", str(start), "--end", str(end), "--mode", mode],
        )
        if not written.get("ok"):
            raise RuntimeError(str(written.get("error") or "写入缓冲区失败"))

        buffer_path = Path(str(written.get("buffer")))
        if not buffer_path.is_file():
            raise RuntimeError("转换完成但没有生成缓冲区：" + str(buffer_path))
        state = viewer.ensure(str(buffer_path))
        result = {
            "ok": True,
            "file": str(source),
            "buffer": str(buffer_path),
            "format": prepared.get("format"),
            "from": written.get("from"),
            "to": written.get("to"),
            "pages": pages,
            "next_page": written.get("next_page") or 0,
            "chars": written.get("chars"),
            "images": prepared.get("images"),
            "ocr_inline": prepared.get("ocr_inline"),
            "hwnd_hex": state.get("hwnd_hex"),
            "window_title": state.get("window_title"),
        }
        if result["next_page"]:
            result["note"] = (
                f"已写入第 {result['from']}-{result['to']} 页（共 {pages} 页），窗口在跟着刷新。"
                f"继续就再调用 start_page={result['next_page']}，每次两页，直到 next_page 为 0。"
            )
        else:
            result["note"] = f"已经写到最后一页（共 {pages} 页）。"
        return result

    # ---------- PDF：左原页、右文字 ----------

    PDF_SUFFIXES = (".pdf",)

    def _pdf_worker_paths(self) -> tuple[str, str]:
        """侧车的 Python 和 pdfworker.py。两个都得在，缺一个就别装作能用。"""
        server = self.plugin._stt_server_path()
        python = self.plugin._stt_python(server)
        if not server or not python:
            raise RuntimeError(
                "找不到侧车的 Python 或 server.py，PDF 解析要它俩。"
                "先跑一次安装程序，或者在设置里指定本地 Python。"
            )
        worker = Path(server).parent / "pdfworker.py"
        if not worker.is_file():
            raise RuntimeError("侧车目录里没有 pdfworker.py：" + str(worker))
        return python, str(worker)

    def _pdf_work_dir(self, source: Path) -> Path:
        import hashlib

        import document_viewer

        root = document_viewer.data_dir() / "pdf"
        digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:8]
        safe = "".join(ch for ch in source.stem if ch.isalnum() or ch in " -_")[:40].strip() or "pdf"
        return root / f"{safe}-{digest}"

    def _find_pdf(self, reference: str, known: list[str]) -> Path:
        import os

        reference = (reference or "").strip().strip('"').strip("'")
        if not reference:
            raise RuntimeError("没有给出要打开的 PDF")
        direct = Path(os.path.expandvars(os.path.expanduser(reference)))
        if direct.is_file():
            return direct
        stem = Path(reference).stem.lower()
        needle = Path(reference).name.lower()
        candidates: list[Path] = []
        for item in known:
            path = Path(str(item))
            if path.suffix.lower() in self.PDF_SUFFIXES and path.is_file():
                if path.name.lower() == needle or path.stem.lower() == stem:
                    return path
        home = Path.home()
        for root in ("Desktop", "Documents", "Downloads"):
            folder = home / root
            if not folder.is_dir():
                continue
            try:
                for path in folder.rglob("*.pdf"):
                    name = path.name.lower()
                    if name == needle or path.stem.lower() == stem:
                        return path
                    if stem and stem in path.stem.lower():
                        candidates.append(path)
            except OSError:
                continue
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            raise RuntimeError(
                "找到好几个可能是它的 PDF：" + "；".join(str(item) for item in candidates[:6])
            )
        raise RuntimeError(f"没有找到 PDF：「{reference}」")

    def _pdf_open(self, source: Path) -> dict:
        import document_viewer

        python, worker = self._pdf_worker_paths()
        viewer = self._viewer()[1]
        state = viewer.ensure()
        port = int(state["port"])
        work = self._pdf_work_dir(source)
        work.mkdir(parents=True, exist_ok=True)
        payload = {
            "source": str(source),
            "work": str(work),
            "python": python,
            "worker": worker,
        }
        raw = document_viewer.request(port, "/api/pdfopen", payload, timeout=30)
        import json as _json

        opened = _json.loads(raw.decode("utf-8"))
        # 解析进程要算文件摘要、读书签，几十兆的扫描本要一两秒。
        # 这里等它把总页数报上来，别让模型拿到一个“正在打开”就去猜。
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            current = self._pdf_state(port)
            if current.get("error"):
                return current
            if int(current.get("total") or 0) > 0:
                return current
            time.sleep(0.4)
        return opened

    def _pdf_state(self, port: int, with_toc: bool = False) -> dict:
        import document_viewer

        raw = document_viewer.request(
            port, "/api/pdfstate" + ("?toc=1" if with_toc else ""), None, timeout=10
        )
        import json as _json

        return _json.loads(raw.decode("utf-8"))

    def tool_read_pdf(self, args: dict[str, Any]) -> Any:
        import document_viewer

        module, viewer = self._viewer()
        action = str(args.get("action") or "status").strip().lower()

        if action == "open":
            known = self._known_documents(viewer, module)
            source = self._find_pdf(str(args.get("file") or ""), known)
            opened = self._pdf_open(source)
            if not opened.get("total"):
                raise RuntimeError(
                    "PDF 没有打开成功：" + str(opened.get("error") or opened.get("status") or "未知原因")
                )
            state = viewer.state() or {}
            port = int(state.get("port") or 0)
            # 打开发起后可以直接跳页：open 给了 page/heading 就先跳过去。
            page = int(args.get("page") or 0)
            heading = str(args.get("heading") or "").strip()
            if page or heading:
                body = {"page": page} if page else {"heading": heading}
                raw = document_viewer.request(port, "/api/pdfgo", body, timeout=30)
                import json as _json

                opened = _json.loads(raw.decode("utf-8"))
            return self._pdf_payload(port, opened, note="PDF 已打开，左边是原页、右边是文字。")

        state = viewer.state()
        if not state:
            raise RuntimeError("渲染窗口没有在运行，先用 action=open 打开一本 PDF")
        port = int(state["port"])
        current = self._pdf_state(port)
        if not current.get("pdf"):
            raise RuntimeError("当前窗口里没有 PDF，先用 action=open 打开一本")

        if action == "status":
            return self._pdf_payload(port, current)
        if action == "zoom":
            body: dict[str, Any] = {}
            if args.get("value") is not None:
                body["value"] = int(args["value"])
            raw = document_viewer.request(port, "/api/pdfzoom", body, timeout=15)
            import json as _json

            return self._pdf_payload(port, _json.loads(raw.decode("utf-8")))
        if action == "pane":
            body = {}
            if args.get("value") is not None:
                body["value"] = int(args["value"])
            raw = document_viewer.request(port, "/api/pdfpane", body, timeout=15)
            import json as _json

            return self._pdf_payload(port, _json.loads(raw.decode("utf-8")))
        if action == "toc":
            import json as _json

            raw = document_viewer.request(port, "/api/pdftoc", {}, timeout=120)
            data = _json.loads(raw.decode("utf-8"))
            if data.get("ok") and data.get("pages"):
                data["note"] = (
                    "这是这次会话里已经确认过的目录页（书本目录），页码是 PDF 页序号。"
                    "按它定位章节，不要自己猜页码。"
                )
                return data
            # 尚未确认目录页时，不直接报错，顺带返回 PDF 内嵌书签作为兜底参考。
            full = self._pdf_state(port, with_toc=True)
            bookmarks = full.get("toc") or []
            limit = int(args.get("limit") or 40)
            page_now = int(full.get("page") or 1)
            near = [item for item in bookmarks if int(item.get("page") or 0) <= page_now + 30]
            picked = (near or bookmarks)[:limit]
            return {
                "ok": True,
                "pages": data.get("pages") or [],
                "total": full.get("total"),
                "page": page_now,
                "entries": len(bookmarks),
                "fallback_bookmarks": picked,
                "note": (
                    "尚未确认过目录页，以下是 PDF 内嵌书签（fallback_bookmarks，page 为 PDF 页序号）；"
                    "若书签为空或这是扫描本，请用 action=find_toc 查找目录页。"
                ),
            }
        if action == "find_toc":
            import json as _json

            raw = document_viewer.request(port, "/api/pdftoc", {"scan": "1"}, timeout=180)
            data = _json.loads(raw.decode("utf-8"))
            if not data.get("ok"):
                raise RuntimeError(str(data.get("error") or "没找到目录页"))
            data["note"] = (
                "扫到了目录页并记住了（toc_pages）。双栏和点线会有噪声，"
                "整理成“篇章标题 + 书上页码”再回答，并说明哪些看不清。"
            )
            return data
        if action == "outline":
            import json as _json

            raw = document_viewer.request(port, "/api/pdfoutline", {}, timeout=120)
            data = _json.loads(raw.decode("utf-8"))
            if not data.get("ok"):
                raise RuntimeError(str(data.get("error") or "取目录失败"))
            state = self._pdf_state(port)
            if data.get("source") == "bookmarks":
                entries = data.get("entries") or []
                data["entries_count"] = len(entries)
                data["entries"] = entries[: int(args.get("limit") or 60)]
            data["page_now"] = state.get("page") or 1
            data.setdefault("note", "")
            data["note"] = (
                data["note"] + " 这些都是 PDF 页序号，跳到它用 action=go。"
            ).strip()
            return data
        if action == "raw":
            import json as _json

            page = int(args.get("page") or 0)
            path = "/api/pdftext" + (f"?n={page}" if page > 0 else "")
            raw = document_viewer.request(port, path, {}, timeout=90)
            data = _json.loads(raw.decode("utf-8"))
            if not data.get("ok"):
                raise RuntimeError(str(data.get("error") or "取这一页文字失败"))
            return {
                "ok": True,
                "page": data.get("page"),
                "kind": data.get("kind"),
                "edited": bool(data.get("edited")),
                "markdown": data.get("markdown") or "",
                "math": data.get("math"),
                "note": (
                    "这是渲染器现在用的这一页文字。要改就用 action=apply 把整页写回去："
                    "公式用 $...$（行内）和 $$...$$（独立成行），上下标用 _{}/^{}。"
                    "只改看得清的地方，看不清就保留原样并说明。"
                ),
            }
        if action == "apply":
            import json as _json

            page = int(args.get("page") or 0)
            markdown = str(args.get("markdown") or "")
            if page <= 0 or not markdown.strip():
                raise RuntimeError("apply 要给 page 和 markdown")
            raw = document_viewer.request(
                port, "/api/pdfapply", {"page": page, "markdown": markdown}, timeout=60
            )
            data = _json.loads(raw.decode("utf-8"))
            if not data.get("ok"):
                raise RuntimeError(str(data.get("error") or "写回失败"))
            result = self._pdf_payload(port, self._pdf_state(port))
            result["applied_page"] = page
            result["note"] = f"第 {page} 页已用校对稿替换，翻回来也是这份；要撤回用 action=revert。"
            return result
        if action == "revert":
            import json as _json

            page = int(args.get("page") or 0)
            if page <= 0:
                raise RuntimeError("revert 要给 page")
            raw = document_viewer.request(port, "/api/pdfrevert", {"page": page}, timeout=60)
            data = _json.loads(raw.decode("utf-8"))
            if not data.get("ok"):
                raise RuntimeError(str(data.get("error") or "撤销失败"))
            return {"ok": True, "page": page, "note": "已回到 OCR 结果。"}
        if action == "close":
            return viewer.close()

        body = {}
        if action == "next":
            body["delta"] = 1
        elif action == "prev":
            body["delta"] = -1
        elif action == "go":
            page = int(args.get("page") or 0)
            if page <= 0:
                raise RuntimeError("go 要给 page（从 1 起）")
            body["page"] = page
        elif action == "heading":
            heading = str(args.get("heading") or "").strip()
            if not heading:
                raise RuntimeError("heading 要给标题文字")
            body["heading"] = heading
        elif action == "text":
            # 只取文字，不动页码。
            return self._pdf_payload(port, current)
        else:
            raise RuntimeError("不认识的 action：" + action)

        raw = document_viewer.request(port, "/api/pdfgo", body, timeout=30)
        import json as _json

        result = _json.loads(raw.decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError(str(result.get("error") or "跳转失败"))
        return self._pdf_payload(port, result)

    def _pdf_payload(self, port: int, state: dict, note: str = "") -> dict:
        """把窗口里的 PDF 状态和这一页的文字一起交给模型。"""
        import document_viewer

        page = int(state.get("page") or 1)
        total = int(state.get("total") or 0)
        ready = list(state.get("ready") or [])
        pending = list(state.get("pending") or [])
        payload: dict[str, Any] = {
            "ok": True,
            "page": page,
            "total": total,
            "page_ready": page in ready,
            "pending": pending,
            "status": state.get("status") or "",
            "source": state.get("source") or "",
            "pane": state.get("pane"),
            "page_zoom": state.get("width"),
            "text_zoom": state.get("text_zoom"),
        }
        if state.get("error"):
            payload["error"] = state["error"]
        try:
            raw = document_viewer.request(
                port, "/api/view", {"action": "text", "scope": "section"}, timeout=10
            )
            import json as _json

            view = _json.loads(raw.decode("utf-8"))
            if view.get("ok"):
                payload["heading"] = view.get("heading")
                payload["text"] = (view.get("text") or "")[:8000]
                payload["chars"] = view.get("length")
        except Exception as exc:  # noqa: BLE001
            payload["text_error"] = str(exc)
        if pending:
            payload["note"] = (
                "第 " + "、".join(str(item) for item in pending) + " 页还在识别，"
                "过一会儿用 status 再看一次；已经就绪的页可以直接读。"
            )
        elif note:
            payload["note"] = note
        return payload



    # ---------- 截图前后的自身处理 ----------

    def _chat_handle(self) -> int:
        try:
            if self.plugin.window is not None:
                return int(self.plugin.window.GetHandle())
        except Exception:
            pass
        return 0

    def _renderer_state(self) -> dict:
        try:
            module, viewer = self._viewer()
            return viewer.state() or {}
        except Exception:
            return {}

    def _prepare_screen(self) -> tuple[list[str], int]:
        """截图前先处理“自己的窗口挡在前面”。

        只有对话窗是自己的时候才自动收起，别的程序一概不碰。
        """
        import ctypes

        notes: list[str] = []
        user32 = ctypes.windll.user32
        chat = self._chat_handle()
        foreground = int(user32.GetForegroundWindow() or 0)
        if chat and foreground == chat:
            user32.ShowWindow(chat, 6)
            time.sleep(0.35)
            notes.append("对话窗刚才在最前面，已自动收起，看到的是它后面的界面。")
            foreground = int(user32.GetForegroundWindow() or 0)
        return notes, foreground

    def _document_context(self, data: dict[str, Any], foreground: int) -> str:
        """如果前台是我们自己开的渲染窗口，把页面正文一起交给模型。"""
        state = self._renderer_state()
        hwnd = int(state.get("hwnd") or 0)
        if not hwnd or not foreground or hwnd != foreground:
            return ""
        try:
            module, viewer = self._viewer()
            raw = module.request(int(state["port"]), "/api/text", timeout=8)
            info = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return "前台是 AleAI 渲染窗口，但取正文失败：" + str(exc)[:80]
        data["document_text"] = info.get("text", "")
        data["document_file"] = info.get("file", "")
        data["document_zoom"] = info.get("zoom")
        try:
            raw_pos = module.request(int(state["port"]), "/api/view", {"action": "position"}, timeout=8)
            pos = json.loads(raw_pos.decode("utf-8"))
            data["document_position"] = {
                key: pos.get(key)
                for key in ("percent", "page", "pages", "heading", "level", "headings_count")
            }
        except Exception:
            data["document_position"] = None
        return (
            "前台是 AleAI 文档渲染窗口，页面正文已放在 document_text 字段里"
            "（公式用 TeX 原文表示），阅读位置在 document_position（百分比、第几页、当前标题）。"
            "要翻页、跳节或看目录，直接用 document_view，别往窗口里注入按键。"
        )

    def _zoom_applied(self, port: int, wanted: int, module: Any, timeout: float = 2.5) -> int:
        """问页面自己现在是多少字号，等它跟上；返回页面实际报告的值。"""
        deadline = time.monotonic() + timeout
        last = -1
        while time.monotonic() < deadline:
            try:
                raw = module.request(port, "/api/view", {"action": "position"}, timeout=6)
                last = int(json.loads(raw.decode("utf-8")).get("zoom") or 0)
            except Exception:
                last = -1
            if last == wanted:
                return last
            time.sleep(0.2)
        return last

    def tool_document_view(self, args: dict[str, Any]) -> Any:
        """直接读写渲染窗口的内部状态：位置、目录、正文、滚动。不碰键盘鼠标。"""
        module, viewer = self._viewer()
        state = viewer.state()
        if not state:
            raise RuntimeError("渲染窗口没有打开，先 render_document 打开一个文件")
        viewer.wait_ready()

        action = str(args.get("action") or "position").strip().lower()
        payload: dict[str, Any] = {"action": action}
        if action == "text":
            payload["scope"] = str(args.get("scope") or "page")
        if action == "find":
            query = str(args.get("query") or "").strip()
            if not query:
                raise RuntimeError("find 要给 query（要找的文字）")
            payload["query"] = query
            payload["limit"] = int(args.get("limit") or 20)
        if action == "scroll":
            payload["to"] = str(args.get("to") or "percent")
            payload["value"] = args.get("value")

        raw = module.request(int(state["port"]), "/api/view", payload, timeout=15)
        result = json.loads(raw.decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError(str(result.get("error") or "渲染窗口没有回应"))
        return result

    def tool_control_volume(self, args: dict[str, Any]) -> Any:
        import subprocess

        action = str(args.get("action") or "get").strip().lower()
        if action not in ("get", "set", "up", "down", "mute", "unmute"):
            raise RuntimeError(f"不支持的音量操作：{action}")
        script = Path(__file__).resolve().parent / "scripts" / "volume.ps1"
        if not script.is_file():
            raise RuntimeError("缺少音量脚本：" + str(script))
        command = [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-Action",
            action,
        ]
        if action == "set":
            if args.get("value") is None:
                raise RuntimeError("set 必须给 value（0-100）")
            command += ["-Value", str(max(0, min(100, int(args["value"]))))]
        if action in ("up", "down"):
            command += ["-Steps", str(max(1, min(50, int(args.get("steps", 1) or 1))))]

        completed = subprocess.run(
            command, capture_output=True, timeout=45, creationflags=0x08000000
        )
        text = completed.stdout.decode("utf-8", "replace").strip()
        if not text:
            detail = completed.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError("音量脚本没有输出：" + detail[:160])
        try:
            payload = json.loads(text.splitlines()[-1])
        except ValueError:
            raise RuntimeError("音量脚本返回的不是 JSON：" + text[:160])
        if not payload.get("ok"):
            raise RuntimeError(str(payload.get("error") or "音量操作失败"))
        payload["note"] = (
            f"音量 {payload.get('before')}% → {payload.get('level')}%"
            + ("，已静音" if payload.get("mute") else "")
        )
        return payload

    # ---------- 场景（截图 + 坐标） ----------

    def _scene(self) -> Any:
        if self.scene_session is None:
            raise RuntimeError("截图场景未初始化")
        return self.scene_session

    @staticmethod
    def _scene_image(data: dict[str, Any], note: str) -> tuple[str, bytes | None]:
        jpeg = data.get("jpeg") or b""
        payload = {
            "ok": True,
            "attached": bool(jpeg),
            "note": note,
            "hash": data.get("hash"),
            "width": data.get("width"),
            "height": data.get("height"),
            "screen_rect": data.get("screen_rect"),
            "depth": data.get("depth"),
            "kind": data.get("kind"),
            "ops": data.get("ops"),
            "stale": data.get("stale", False),
        }
        if data.get("tree"):
            payload["tree"] = data["tree"]
        # 前台是渲染窗口时，页面正文也一并给出去，模型据此复述比看像素可靠。
        if data.get("document_text"):
            payload["document_text"] = data["document_text"]
            payload["document_file"] = data.get("document_file", "")
            payload["document_zoom"] = data.get("document_zoom")
        return _json(payload), jpeg

    def tool_capture_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        scope = str(args.get("scope", "screen") or "screen")
        notes, foreground = self._prepare_screen()
        data = session.capture(scope)
        note = (
            f"截图已附在下一轮消息里。场景哈希 {data['hash']}，"
            f"图片 {data['width']}x{data['height']}，屏幕矩形 {data['screen_rect']}。"
            "裁切和点击都用这个哈希。"
        )
        # 截图和控件树一起给，免得模型看完图还要再要一次树；按钮（确定、登录、刷新）
        # 在树里有名字和位置，比在裁小的验证码图上估坐标可靠。
        try:
            data["tree"] = str(
                self.tool_read_tree({"scope": "window", "depth": 6, "max_nodes": 160})
            )
        except Exception as exc:  # noqa: BLE001
            data["tree"] = "控件树读取失败：" + str(exc)[:120]
        extra = self._document_context(data, foreground)
        if notes or extra:
            note = note + " " + "".join(notes + ([extra] if extra else []))
        return self._scene_image(data, note)

    def tool_crop_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        data = session.crop(
            str(args.get("hash", "")),
            int(args.get("x1", 0)),
            int(args.get("y1", 0)),
            int(args.get("x2", 0)),
            int(args.get("y2", 0)),
        )
        note = (
            f"已裁切并附在下一轮消息里。新哈希 {data['hash']}，"
            f"图片 {data['width']}x{data['height']}，屏幕矩形 {data['screen_rect']}。"
            "点这个局部图时用新哈希。"
        )
        return self._scene_image(data, note)

    def tool_minimize_window(self, args: dict[str, Any]) -> Any:
        import ctypes

        user32 = ctypes.windll.user32
        target = str(args.get("target", "app")).lower()
        chat = 0
        try:
            if self.plugin.window is not None:
                chat = int(self.plugin.window.GetHandle())
        except Exception:
            chat = 0
        if target == "chat":
            if not chat:
                raise RuntimeError("对话窗还没有打开")
            user32.ShowWindow(chat, 6)
            return {"ok": True, "minimized": chat, "target": "chat"}
        app = getattr(self.plugin, "user_foreground", None)
        hwnd = int(getattr(app, "windowHandle", 0) or 0)
        if not hwnd or hwnd == chat:
            raise RuntimeError("找不到要最小化的应用窗口")
        user32.ShowWindow(hwnd, 6)
        return {"ok": True, "minimized": hwnd, "target": "app"}

    def tool_restore_chat(self, _args: dict[str, Any]) -> Any:
        import ctypes

        if self.plugin.window is None:
            raise RuntimeError("对话窗还没有打开")
        hwnd = int(self.plugin.window.GetHandle())
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        return {"ok": True, "restored": hwnd}

    def tool_enter_captcha_mode(self, _args: dict[str, Any]) -> Any:
        import time as _time

        self.plugin.captcha_mode = True
        self.plugin.captcha_deadline = _time.monotonic() + CAPTCHA_SECONDS
        self.plugin._captcha_urge20 = False
        self.plugin._captcha_urge8 = False
        self.plugin._captcha_forced = False
        try:
            self.plugin.say("进入验证码模式")
        except Exception:
            pass
        self.plugin.log_event("captcha_mode", seconds=CAPTCHA_SECONDS)
        return {
            "ok": True,
            "mode": "captcha",
            "budget_seconds": CAPTCHA_SECONDS,
            "rule": (
                f"总共 {CAPTCHA_SECONDS} 秒，B 站这类点选验证码超时即失败。"
                "剩 20 秒会被强制催点，剩 8 秒截图/放大/编号全部停用，只留 click_sequence。"
                "所以：提示行看清一次就 mark_scene 编号，一次给顺序，立刻点；不要反复放大。"
            ),
        }

    def tool_ocr_scene(self, args: dict[str, Any]) -> Any:
        import base64
        import json as _json
        import socket

        session = self._scene()
        hash = str(args.get("hash") or "")
        if all(key in args for key in ("x1", "y1", "x2", "y2")):
            data = session.crop(hash, int(args["x1"]), int(args["y1"]), int(args["x2"]), int(args["y2"]))
        else:
            data = session.revert(hash)
        split = args.get("split")
        cells = args.get("cells")
        command: dict[str, Any] = {
            "image_b64": base64.b64encode(data["jpeg"]).decode("ascii"),
        }
        if split or cells:
            command["cmd"] = "ocr_chars"
            if split:
                command["count"] = max(2, min(8, int(split)))
            if cells:
                command["cells"] = cells
        else:
            command["cmd"] = "ocr"
        payload = _json.dumps(command).encode() + b"\n"
        with socket.create_connection(("127.0.0.1", 37660), timeout=30) as sock:
            sock.settimeout(60)
            sock.sendall(payload)
            buffer = b""
            while b"\n" not in buffer:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buffer += chunk
        reply = _json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
        if not reply.get("ok"):
            raise RuntimeError(str(reply.get("error", "OCR 失败")))
        if command["cmd"] == "ocr_chars":
            reply["note"] = "逐字 OCR 只作交叉验证：和你读的不一致时，回到整串干净视图复查那个字的结构，不要直接采用 OCR。"
        return reply

    def _vision_client(self) -> Any:
        from providers import ChatClient

        api = getattr(self.plugin, "settings", None)
        api = dict(api.data.get("api", {})) if api is not None else {}
        return ChatClient(
            base_url=str(api.get("base_url") or ""),
            api_key=str(api.get("api_key") or ""),
            model=str(api.get("vision_model") or "deepseek-chat"),
            timeout=40,
            proxy=str(api.get("proxy") or ""),
            temperature=0.0,
            max_tokens=40,
        )

    def _vision_text(
        self, jpeg: bytes, prompt: str, max_tokens: int = 40
    ) -> tuple[str, int, list[tuple[str, int]], str]:
        """不带系统提示、不带工具，只发一张图和一句话。

        返回（整串、最低把握、逐字把握、模型）。
        """
        from providers import image_part

        client = self._vision_client()
        result = client.chat(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        image_part(jpeg),
                    ],
                }
            ],
            max_tokens=max_tokens,
            temperature=0.0,
        )
        raw = str(result.content or "")
        text, conf, chips = parse_captcha_answer(raw)
        return text, conf, chips, client.model

    def tool_read_captcha(self, args: dict[str, Any]) -> Any:
        """原图加三种色盲滤镜，各自在不带上下文的新请求里读一次，逐位投票。

        两次踩过的坑都在这里兜住：
        1. 模型自己框的矩形常常把首尾字符切掉一半（3FC6 被读成 3FCG/3FCC6），
           所以先给框加一圈边再裁，宁可多留背景也不要切字。
        2. 平票时不要让它刷新或继续猜：直接采用原图那一票，并明确告诉它就用这个。
        """
        session = self._scene()
        hash = str(args.get("hash") or "")
        count = int(args.get("count") or 0)
        if all(key in args for key in ("x1", "y1", "x2", "y2")):
            x1, y1, x2, y2 = (int(args[key]) for key in ("x1", "y1", "x2", "y2"))
            try:
                width, height = session.image_size(hash)
            except Exception:  # noqa: BLE001
                width = height = 0
            # 验证码的字经常被拉长、旋转，模型框边常常正好切在笔画上。
            # 观察到的实例：它框到 x=1035，验证码元素实际到 x=1063，最后一个字
            # 整块被切掉；16 像素不够，按 30% 且至少 24 像素留边才盖得住。
            pad_x = max(24, int((x2 - x1) * 0.30))
            pad_y = max(18, int((y2 - y1) * 0.30))
            if width and height:
                x1, x2 = max(0, x1 - pad_x), min(width, x2 + pad_x)
                y1, y2 = max(0, y1 - pad_y), min(height, y2 + pad_y)
            data = session.crop(hash, x1, y1, x2, y2)
        else:
            data = self._padded_crop_of_crop(session, hash) or session.image(hash)
        height = int(data.get("height") or 0)
        if height and height < 300:
            pre_scale = [{"op": "scale", "factor": 2.0}, {"op": "scale", "factor": 2.5}]
        elif height and height < 600:
            pre_scale = [{"op": "scale", "factor": 2.0}]
        else:
            pre_scale = []
        variants = [("原图", [])]
        variants.extend(
            [
                ("红色盲", [{"op": "colorblind", "mode": "protan"}]),
                ("绿色盲", [{"op": "colorblind", "mode": "deutan"}]),
                ("蓝色盲", [{"op": "colorblind", "mode": "tritan"}]),
            ]
        )
        reads: dict[str, str] = {}
        scores: dict[str, int] = {}
        chips_by_label: dict[str, list[tuple[str, int]]] = {}
        model = ""
        errors: list[str] = []
        for label, head in variants:
            ops = list(head) + list(pre_scale) + [{"op": "contrast", "factor": 1.3}]
            try:
                jpeg, _meta = session.apply_image(data["jpeg"], ops)
                value, conf, chips, model = self._vision_text(jpeg, CAPTCHA_READ_PROMPT)
            except Exception as exc:  # noqa: BLE001
                value, conf, chips = "", 0, []
                errors.append(f"{label}: {exc}")
            reads[label] = value
            scores[label] = conf
            chips_by_label[label] = chips
        values = [value for value in reads.values() if value]
        if count:
            same_length = [value for value in values if len(value) == count]
            values = same_length or values
        if not values:
            detail = "；".join(errors[:2]) if errors else "四次请求都没有返回字符"
            raise RuntimeError("权威识别失败：" + detail)

        counter = Counter(values)
        agree = len(values) >= 2 and len(set(values)) == 1
        base_read = reads.get("原图", "")
        base_chips = chips_by_label.get("原图") or []
        usable = [
            label
            for label, value in reads.items()
            if value and (not count or len(value) == count)
        ] or [label for label, value in reads.items() if value]
        tie = False
        conflict = False
        diff_positions: list[int] = []
        if len({len(value) for value in values}) == 1:
            diff_positions = [
                index + 1
                for index in range(len(values[0]))
                if len({value[index] for value in values}) > 1
            ]

        chip_lengths = {len(chips_by_label.get(label) or []) for label in usable}
        per_char = (
            len(usable) >= 2
            and len(chip_lengths) == 1
            and next(iter(chip_lengths)) >= 2
            and (not count or next(iter(chip_lengths)) == count)
        )
        if per_char:
            # 每个通道都逐字给了把握：按位加总，最高分那个字胜出；
            # 该位打平就无条件用原图这一位。
            length = next(iter(chip_lengths))
            picked = []
            for index in range(length):
                totals: Counter = Counter()
                for label in usable:
                    char, conf = chips_by_label[label][index]
                    totals[char] += max(1, int(conf))
                best_score = max(totals.values())
                winners = [char for char, score in totals.items() if score == best_score]
                if len(winners) == 1:
                    picked.append(winners[0])
                else:
                    tie = True
                    picked.append(base_chips[index][0] if len(base_chips) == length else sorted(winners)[0])
            text = "".join(picked)
        else:
            best = max((scores.get(label, 0) for label in usable), default=0)
            if best > 0:
                top_labels = [label for label in usable if scores.get(label, 0) == best]
                texts = {reads[label] for label in top_labels}
                if len(texts) == 1:
                    text = next(iter(texts))
                else:
                    usable_base = base_read and (not count or len(base_read) == count)
                    text = base_read if usable_base else sorted(texts)[0]
                    tie = True
            else:
                # 模型没给把握：退回多数票。
                text = counter.most_common(1)[0][0]
                top_hits = counter.most_common(1)[0][1]
                if len(counter) >= 3 and top_hits <= 1:
                    conflict = True
                elif len(counter) > 1 and top_hits * 2 == len(values):
                    tie = True
                    text = base_read or text

        if agree:
            advice = "四次独立读数一致：直接把 text 输入，不要再复查、不要改字。"
        elif conflict:
            advice = "四次读数彼此都不一样，也没有把握分：不要猜，刷新验证码重来。"
        elif tie:
            advice = (
                "有几位打平：已经无条件采用原图那一位的读数，text 就是最终答案；"
                "直接输入，不要再 verify_char、不要裁字复查，也不要刷新。"
            )
        elif per_char:
            advice = "按逐字把握加总后给了 text：这就是最终答案，直接输入，不要再复查。"
        elif best > 0:
            advice = (
                f"取了把握最高（{best}/5）的那一票：text 就是最终答案，直接输入，"
                "不要再 verify_char、不要自己裁字看。"
            )
        else:
            advice = "没有把握分，按多数票给了 text：直接输入，不要再复查、不要改字。"
        try:
            self.plugin.log_event(
                "captcha_read",
                text=text,
                scores=scores,
                reads=reads,
                tie=tie,
                conflict=conflict,
            )
        except Exception:  # noqa: BLE001
            pass
        return {
            "ok": True,
            "text": text,
            "agree": agree,
            "tie": tie,
            "conflict": conflict,
            "diff_positions": diff_positions,
            "votes": dict(counter),
            "scores": scores,
            "reads": reads,
            "model": model,
            "note": advice,
        }

    @staticmethod
    def _padded_crop_of_crop(session: Any, hash_value: str) -> dict[str, Any] | None:
        """模型常常先 crop_scene 再 read_captcha：从父图重新裁一圈，别用它切过的边。

        crop 节点的屏幕矩形有记录，能换算回父图的像素坐标；悄悄多留 16 像素，
        首尾字符就不会被切掉一半（3FC6 读成 3FCG 就是这么来的）。
        """
        try:
            node = session._node(hash_value)
            parent = session.tree.nodes.get(node.parent) if node.parent else None
            if parent is None or getattr(parent, "kind", "") != "capture":
                return None
            if not parent.width or not parent.height or not parent.image_width:
                return None
            if node.width >= parent.width or node.height >= parent.height:
                return None
            sx = parent.image_width / float(parent.width)
            sy = parent.image_height / float(parent.height)
            pad_x = max(24, int(node.image_width * 0.30))
            pad_y = max(18, int(node.image_height * 0.30))
            x1 = int((node.left - parent.left) * sx) - pad_x
            y1 = int((node.top - parent.top) * sy) - pad_y
            x2 = int((node.left + node.width - parent.left) * sx) + pad_x
            y2 = int((node.top + node.height - parent.top) * sy) + pad_y
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(int(parent.image_width), x2), min(int(parent.image_height), y2)
            if x2 <= x1 or y2 <= y1:
                return None
            return session.crop(parent.hash, x1, y1, x2, y2)
        except Exception:  # noqa: BLE001
            return None

    def tool_verify_char(self, args: dict[str, Any]) -> Any:
        """把单个可疑字符交给视觉模型做第二意见，降低主模型自说自话的概率。"""
        from providers import image_part

        session = self._scene()
        hash = str(args.get("hash") or "")
        options = [str(item).strip() for item in (args.get("options") or []) if str(item).strip()]
        options = [item[:2] for item in options][:4]
        if len(options) < 2:
            raise RuntimeError("options 至少给两个候选字符，例如 [\"D\",\"0\"]")
        split = int(args.get("split") or 0)
        if split >= 2:
            width, height = session.image_size(hash)
            index = max(1, min(split, int(args.get("index") or 1)))
            band = width / split
            margin = max(2, int(band * 0.05))
            left = max(0, int(band * (index - 1)) - margin)
            right = min(width, int(band * index) + margin)
            data = session.crop(hash, left, 0, right, height)
        else:
            if not all(key in args for key in ("x1", "y1", "x2", "y2")):
                raise RuntimeError("要么给 split/index，要么给 x1/y1/x2/y2")
            data = session.crop(hash, int(args["x1"]), int(args["y1"]), int(args["x2"]), int(args["y2"]))
        pair = tuple(sorted(item.upper() for item in options))
        hint = str(args.get("question") or "").strip()
        if not hint:
            hint = CHAR_HINTS.get(
                pair,
                "先看外圈有没有直的边、交叉点下面有没有单独的竖线，再在候选里选。",
            )
        prompt = (
            f"这是一个验证码里的单个字符，候选是：{'、'.join(options)}。"
            f"{hint} 只回答其中一个字符，不要解释。"
        )
        client = self._vision_client()
        result = client.chat(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        image_part(data["jpeg"]),
                    ],
                }
            ],
            max_tokens=40,
            temperature=0.0,
        )
        answer = str(result.content or "").strip()
        if not answer:
            raise RuntimeError("视觉模型没有给出答案，换一种裁切再试一次")
        return {
            "ok": True,
            "answer": answer,
            "options": options,
            "model": client.model,
            "note": "这是第二意见；和你的结构判断冲突时，重新裁大一点再问一次，仍冲突就刷新。",
        }

    def tool_click_mark(self, args: dict[str, Any]) -> Any:
        hash = str(args.get("hash") or "")
        marks = getattr(self.plugin, "scene_marks", {}).get(hash)
        if not marks:
            raise RuntimeError("这个哈希没有编号，先调用 mark_scene")
        n = int(args.get("n", 0))
        if n < 1 or n > len(marks):
            raise RuntimeError("编号超出范围")
        mark = marks[n - 1]
        self._scene().click(hash, mark["x"], mark["y"])
        return {"ok": True, "n": n, "screen": mark.get("screen")}

    def tool_captcha_candidates(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        data = session.candidates(str(args.get("hash") or ""), int(args.get("max_n", 6)))
        marks = list(data.get("marks") or [])
        if marks:
            self.plugin.scene_marks = getattr(self.plugin, "scene_marks", {})
            self.plugin.scene_marks[data["hash"]] = marks
            note = (
                f"已自动编号 {len(marks)} 个候选，图 {data['hash']}，尺寸 {data['width']}x{data['height']}。"
                f"编号映射 {marks}。只回答编号；点击用 click_mark(hash, n) 或 "
                "click_sequence(points=[编号…])，坐标由插件换算，不要自己填。"
                "候选是主图上检测到的全部图标，可能比题目多：先读提示行，题目要几个就点几个。"
            )
        else:
            note = (
                f"没有检测到候选，图 {data['hash']}。可以调大 max_n 重试，"
                "或回原图用 captcha_zoom 裁出图标区，再 mark_scene（不传 boxes 会自动找候选）。"
            )
        return self._scene_image(data, note)

    def tool_captcha_zoom(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        cropped = session.crop(
            str(args.get("hash") or ""),
            int(args["x1"]),
            int(args["y1"]),
            int(args["x2"]),
            int(args["y2"]),
        )
        factor = float(args.get("factor", 3.0))
        data = session.process(
            cropped["hash"], [{"op": "scale", "factor": max(1.5, min(4.0, factor))}]
        )
        note = (
            f"验证码区域已放大：新哈希 {data['hash']}，尺寸 {data['width']}x{data['height']}，"
            f"屏幕矩形 {data['screen_rect']}。已经能看清就不要再放大："
            "直接 mark_scene（不传 boxes 会自动找候选）拿编号，再 click_mark。"
        )
        return self._scene_image(data, note)

    def tool_mark_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        data = session.mark(
            str(args.get("hash") or ""),
            list(args.get("boxes") or []),
            int(args.get("scale_up", 2)),
        )
        self.plugin.scene_marks = getattr(self.plugin, "scene_marks", {})
        self.plugin.scene_marks[data["hash"]] = data.get("marks", [])
        marks = data.get("marks") or []
        note = (
            f"已编号 {len(marks)} 个框，图 {data['hash']}，尺寸 {data['width']}x{data['height']}。"
            f"编号映射 {marks}。只回答编号；点击用 click_mark(hash, n)，"
            "或 click_sequence(points=[编号…])。marks 里的 screen 是屏幕坐标，"
            "不要当图片像素传给 click_scene。编号只是主图上检测到的全部图标，"
            "可能比题目多：题目要几个就点几个，多余的是干扰项，不要点。"
        )
        return self._scene_image(data, note)

    def tool_process_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        hash = str(args.get("hash") or "")
        ops = args.get("ops")
        if not isinstance(ops, list) or not ops:
            raise RuntimeError("ops 必须是非空数组")
        for item in ops:
            name = str((item or {}).get("op", "") if isinstance(item, dict) else item).strip()
            if name == "crop":
                # 变体继承的是父图的屏幕矩形，图被裁小、矩形没变，坐标会被放大好几倍。
                # 裁切必须走 crop_scene，那里会把新的屏幕矩形一起算出来。
                raise RuntimeError(
                    "process_scene 不做裁切：裁小图后屏幕矩形还是整张父图，坐标会被放大几倍、"
                    "点出去就是乱飞。要裁切请用 crop_scene，裁完再 process_scene 做增强。"
                )
        data = session.process(hash, ops)
        note = (
            f"已处理并保存为变体 {data['hash']}，图片 {data['width']}x{data['height']}，"
            f"屏幕矩形 {data['screen_rect']}，操作 {data.get('ops')}。"
            "变体与父图共享屏幕坐标，可直接 click_scene/drag_scene。"
        )
        if getattr(self.plugin, "captcha_mode", False):
            if data["width"] > 1600 or data["height"] > 1600:
                note += " 这张图已经放大过头，细节不会增加，只会在模糊的笔画上猜；回整串视图看结构。"
            elif data["width"] < 120 or data["height"] < 60:
                note += " 这块裁得太小，脱离上下文容易把直边看成弧；先回整串视图，只在单字有疑问时才看这么大。"
        return self._scene_image(data, note)

    def tool_revert_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        data = session.revert(str(args.get("hash", "") or ""))
        note = (
            f"已回到截图 {data['hash']}，图片 {data['width']}x{data['height']}，"
            f"屏幕矩形 {data['screen_rect']}。"
        )
        return self._scene_image(data, note)

    def _marks_for(self, hash_value: str) -> list:
        marks = getattr(self.plugin, "scene_marks", None) or {}
        return list(marks.get(hash_value) or [])

    def _mark_center(self, marks: list, n: int) -> tuple[float, float]:
        for mark in marks:
            if int(mark.get("n", 0)) == int(n):
                return float(mark["x"]), float(mark["y"])
        raise RuntimeError(
            f"编号 {n} 不存在；这张图上的编号是 {[m.get('n') for m in marks]}"
        )

    def _nearest_mark(self, marks: list, x: float, y: float) -> tuple[float, float] | None:
        """点和某个编号的屏幕坐标对得上，就返回那个编号的图片坐标。"""
        for mark in marks:
            screen = mark.get("screen") or []
            if len(screen) >= 2:
                if abs(float(x) - float(screen[0])) <= 16 and abs(float(y) - float(screen[1])) <= 16:
                    return float(mark["x"]), float(mark["y"])
        return None

    def _point_to_mark(self, hash_value: str, point: Any) -> tuple[float, float] | None:
        """把“编号”或“编号的屏幕坐标”换算成这张图的像素坐标；都不是就返回 None。

        规则 58 让模型直接拿 marks 里的 screen 坐标去 click_sequence，但 screen 是
        屏幕像素，click_sequence 要的是图片像素；图一旦放大过（编号图），两边差好几倍，
        点出去就飞到窗口外面。这里认一下：点和某个编号的屏幕坐标对得上，就按那个编号点。
        """
        if isinstance(point, bool):
            return None
        marks = self._marks_for(hash_value)
        if not marks:
            return None
        if isinstance(point, (int, float)):
            return self._mark_center(marks, int(point))
        if isinstance(point, dict):
            n = point.get("n", point.get("mark"))
            if n is not None:
                return self._mark_center(marks, int(n))
            screen = point.get("screen")
            if isinstance(screen, (list, tuple)) and len(screen) >= 2:
                return self._nearest_mark(marks, float(screen[0]), float(screen[1]))
            return None
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            return self._nearest_mark(marks, float(point[0]), float(point[1]))
        return None

    def _log_click(self, name: str, hash_value: str, clicked: list, screens: list) -> None:
        try:
            node = self._scene().tree.nodes.get(hash_value)
            self.plugin.log_event(
                name,
                hash=hash_value,
                image=[int(node.image_width), int(node.image_height)] if node else None,
                rect=[int(node.left), int(node.top), int(node.width), int(node.height)] if node else None,
                clicked=clicked,
                screen=screens,
            )
        except Exception:  # noqa: BLE001
            pass

    def tool_click_sequence(self, args: dict[str, Any]) -> Any:
        session = self._scene()
        hash = str(args.get("hash") or "")
        delay = max(150, min(1200, int(args.get("delay_ms", 350))))
        points = list(args.get("points") or [])
        if not points:
            raise RuntimeError("points 不能为空")
        # 先把所有点校验完再开始点：否则第 3 个点越界时，前两个已经点出去了。
        node = session._node(hash)
        resolved: list[tuple[float, float]] = []
        for index, point in enumerate(points, start=1):
            mapped = self._point_to_mark(hash, point)
            if mapped is not None:
                x, y = mapped
            elif isinstance(point, (list, tuple)) and len(point) >= 2:
                x, y = float(point[0]), float(point[1])
            else:
                raise RuntimeError(
                    f"第 {index} 个点看不懂：要 [x,y] 图片坐标、编号数字，或 {{\"n\": 编号}}"
                )
            try:
                session._check_point(node, x, y)
            except RuntimeError as exc:
                raise RuntimeError(f"第 {index} 个点无法点击：{exc}") from exc
            resolved.append((x, y))
        clicked = []
        screens = []
        for x, y in resolved:
            result = session.click(hash, x, y)
            clicked.append([x, y])
            screens.append(list(result["screen"]))
            time.sleep(delay / 1000.0)
        self._log_click("click_sequence", hash, clicked, screens)
        payload: dict[str, Any] = {
            "ok": True,
            "clicked": clicked,
            "screen": screens,
            "hash": hash,
            "delay_ms": delay,
        }
        if getattr(self.plugin, "captcha_mode", False):
            payload["note"] = (
                f"已点 {len(clicked)} 个。题目要几个就点几个：数量不相等就别点确定，先刷新重来。"
            )
        return payload

    def tool_click_scene(self, args: dict[str, Any]) -> Any:
        session = self._scene()
        hash = str(args.get("hash") or "")
        x = int(args.get("x", 0))
        y = int(args.get("y", 0))
        # 和 click_sequence 一样：如果给的是某个编号的屏幕坐标，按编号点。
        mapped = self._point_to_mark(hash, [x, y])
        if mapped is not None:
            x, y = int(round(mapped[0])), int(round(mapped[1]))
        button = str(args.get("button", "left"))
        count = int(args.get("count", 1))
        hold_ms = int(args.get("hold_ms", 0))
        self.plugin.guard_action(f"场景点击 {hash} {x},{y}")
        self.plugin.mark_focus_moved()
        result = session.click(hash, x, y, button=button, count=count, hold_ms=hold_ms)
        self._log_click("click_scene", hash, [[x, y]], [list(result["screen"])])
        result["note"] = (
            f"已在屏幕 {result['screen'][0]},{result['screen'][1]} 点击（{button}，{count} 次）。"
            "屏幕可能已变化，请重新 capture_scene。"
        )
        return result

    def tool_drag_scene(self, args: dict[str, Any]) -> Any:
        session = self._scene()
        hash = str(args.get("hash") or "")
        x1 = int(args.get("x1", 0))
        y1 = int(args.get("y1", 0))
        x2 = int(args.get("x2", 0))
        y2 = int(args.get("y2", 0))
        duration_ms = int(args.get("duration_ms", 500))
        self.plugin.guard_action(f"场景拖动 {hash} {x1},{y1}->{x2},{y2}")
        self.plugin.mark_focus_moved()
        result = session.drag(hash, x1, y1, x2, y2, duration_ms=duration_ms)
        result["note"] = (
            f"已从屏幕 {result['screen'][0][0]},{result['screen'][0][1]} "
            f"拖到 {result['screen'][1][0]},{result['screen'][1][1]}。"
            "屏幕可能已变化，请重新 capture_scene。"
        )
        return result

    def tool_scroll_scene(self, args: dict[str, Any]) -> Any:
        session = self._scene()
        hash = str(args.get("hash") or "")
        x = int(args.get("x", 0))
        y = int(args.get("y", 0))
        clicks = int(args.get("clicks", 0))
        self.plugin.guard_action(f"场景滚动 {hash} {x},{y} {clicks}")
        self.plugin.mark_focus_moved()
        result = session.scroll(hash, x, y, clicks)
        result["note"] = (
            f"已在屏幕 {result['screen'][0]},{result['screen'][1]} 滚动 {clicks} 格。"
            "屏幕可能已变化，请重新 capture_scene。"
        )
        return result

    def tool_search_archive(self, args: dict[str, Any]) -> Any:
        query = str(args.get("query", ""))
        hits = self.plugin.context.search_archive(query, limit=6)
        return {"count": len(hits), "hits": hits}

    # ---------- 文档渲染 ----------

    def _viewer(self):
        import document_viewer

        config = self.plugin.settings.data.get("document", {}) or {}
        exe = str(config.get("viewer_exe", "") or "")
        return document_viewer, document_viewer.Viewer(exe)

    def _known_documents(self, viewer, module) -> list[str]:
        known: list[str] = []
        state = viewer.state() or {}
        if state.get("file"):
            known.append(str(state["file"]))
        try:
            known += [str(item.get("path", "")) for item in viewer.history()]
        except Exception:
            pass
        return [item for item in known if item]

    @staticmethod
    def _viewer_summary(state: dict) -> dict:
        return {
            "running": True,
            "file": state.get("file", ""),
            "name": state.get("name", ""),
            "rev": state.get("rev"),
            "hwnd": state.get("hwnd"),
            "hwnd_hex": state.get("hwnd_hex", ""),
            "pid": state.get("pid"),
            "window_title": state.get("window_title", ""),
            "updated": state.get("updated", ""),
        }

    def tool_render_document(self, args: dict[str, Any]) -> Any:
        module, viewer = self._viewer()
        action = str(args.get("action") or "open").strip().lower()
        reference = str(args.get("file") or "").strip()

        if action in ("status", "state"):
            state = viewer.state()
            if not state:
                return {"running": False, "note": "渲染窗口没有打开"}
            summary = self._viewer_summary(state)
            summary["history"] = [item.get("path", "") for item in viewer.history()][:10]
            return summary

        if action == "history":
            return {"history": viewer.history()}

        if action == "close":
            return viewer.close()

        if action == "screenshot":
            state = viewer.ensure()
            png = viewer.screenshot()
            payload = {
                "ok": True,
                "file": state.get("file", ""),
                "rev": state.get("rev"),
                "bytes": len(png),
            }
            return _json(payload), png

        if action == "reload":
            state = viewer.state()
            if not state:
                raise RuntimeError("渲染窗口没有打开")
            raw = module.request(int(state["port"]), "/api/reload", {}, timeout=6)
            info = json.loads(raw.decode("utf-8"))
            info["note"] = "已把渲染窗口切回文档页面"
            return info

        if action in ("zoom_in", "zoom_out", "zoom_reset", "zoom"):
            state = viewer.state()
            if not state:
                raise RuntimeError("渲染窗口没有打开")
            port = int(state["port"])
            payload: dict[str, Any] = {}
            if action == "zoom_in":
                payload = {"delta": 10}
            elif action == "zoom_out":
                payload = {"delta": -10}
            elif action == "zoom_reset":
                payload = {"action": "reset"}
            else:
                payload = {"value": int(args.get("zoom") or 100)}
            raw = module.request(port, "/api/zoom", payload, timeout=6)
            info = json.loads(raw.decode("utf-8"))
            wanted = int(info.get("zoom") or 0)
            page_zoom = self._zoom_applied(port, wanted, module)
            info["page_zoom"] = page_zoom
            info["applied"] = page_zoom == wanted
            if not info["applied"]:
                # 宿主记下了新字号，但页面没跟上——这时候绝不能报成功。
                raise RuntimeError(
                    f"设置成了 {wanted}%，但窗口里还是 {page_zoom}%：页面没有跟上。"
                    "先 document_view(action=position) 看实际字号，再重试一次；不要报告成功。"
                )
            info["note"] = f"字号已生效：{page_zoom}%（页面确认过）"
            return info

        if action == "read":
            state = viewer.state()
            if not state:
                raise RuntimeError("渲染窗口没有打开")
            raw = module.request(int(state["port"]), "/api/text", timeout=12)
            return json.loads(raw.decode("utf-8"))

        if not reference:
            state = viewer.state()
            if not state:
                raise RuntimeError("没有给出要渲染的文件，窗口也还没打开")
            return self._viewer_summary(state)

        known = self._known_documents(viewer, module)
        path, candidates = module.resolve_document(reference, known)
        if not path:
            if candidates:
                raise RuntimeError(
                    "找到好几个可能是它的文件，请给更具体的名字：" + "；".join(candidates[:6])
                )
            raise RuntimeError(f"没有找到「{reference}」。可以给完整路径，或者先 search_files。")
        if not Path(path).is_file():
            raise RuntimeError(f"文件不存在：{path}")

        state = viewer.ensure(path)
        summary = self._viewer_summary(state)
        summary["note"] = (
            f"已在渲染窗口打开 {summary['name']}，窗口会一直跟随文件变化。"
            f"窗口句柄 {summary['hwnd_hex']}，标题「{summary['window_title']}」。"
            "以后要动这个窗口：读位置/目录/正文、翻页、跳节用 document_view，"
            "改字号用 render_document(action=zoom_in/zoom_out)，"
            "不要在这个窗口上按 Ctrl+=、发送方向键或滚鼠标——它是网页，按键只会把焦点弄乱。"
        )
        return summary

    def tool_write_document(self, args: dict[str, Any]) -> Any:
        module, viewer = self._viewer()
        text = str(args.get("text") or "")
        if not text.strip():
            raise RuntimeError("没有内容可写")

        mode = str(args.get("mode") or "append").strip().lower()
        heading = str(args.get("heading") or "").strip()
        where = str(args.get("where") or "section_end").strip().lower()
        reference = str(args.get("file") or "").strip()

        state = viewer.state() or {}
        target = str(state.get("file") or "")

        if reference:
            known = self._known_documents(viewer, module)
            path, candidates = module.resolve_document(reference, known)
            if not path:
                if candidates:
                    raise RuntimeError(
                        "找到好几个可能是它的文件，请给更具体的名字："
                        + "；".join(candidates[:6])
                    )
                raise RuntimeError(f"没有找到「{reference}」")
            target = path

        if not target:
            raise RuntimeError(
                "现在没有正在渲染的文件。先用 render_document 打开一个，"
                "或者给 write_document 传 file。"
            )

        before_rev = state.get("rev")
        info = module.write_document(target, text, mode=mode, heading=heading, where=where)

        refreshed = False
        if state.get("port"):
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                time.sleep(0.2)
                latest = viewer.state() or {}
                if latest.get("rev") != before_rev:
                    info["rev"] = latest.get("rev")
                    refreshed = True
                    break
        info["rendered"] = refreshed
        info["note"] = (
            "已写入并刷新渲染窗口。"
            if refreshed
            else "已写入文件；窗口会在半秒内自动刷新。"
        )
        return info
