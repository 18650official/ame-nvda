# -*- coding: utf-8 -*-
"""AI 可调用的工具：读树、找控件、聚焦、执行、截图、归档检索。"""

from __future__ import annotations

import json
import time
from typing import Any

import actions
import screen
import tree


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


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
    },    {
        "type": "function",
        "function": {
            "name": "think",
            "description": "停下来用一句话写下当前判断：卡在哪、下一步怎么做。不超过 5 秒，结果会记录到本地 thinking.jsonl。",
            "parameters": {
                "type": "object",
                "properties": {"note": {"type": "string"}},
                "required": ["note"],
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
            "description": "按组合键，例如 ctrl+s、alt+f4、enter、win+r。",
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
            "description": "仅用于文字/字符类验证码：对截图哈希（可带裁切矩形）调用本地 CPU OCR，返回文本和置信度。图标、滑块、旋转类不要用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "x1": {"type": "integer"}, "y1": {"type": "integer"},
                    "x2": {"type": "integer"}, "y2": {"type": "integer"},
                },
                "required": ["hash"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_mark",
            "description": "按 mark_scene 返回的编号点击，坐标由插件换算，避免用错哈希。",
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
            "description": "按顺序连续点击多个点，一次调用完成，减少往返。points 为 [x,y] 数组或 mark_scene 的编号对象。",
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
            "description": "在截图哈希上给候选框画编号【1】【2】，返回带编号的图和“编号→图片坐标/屏幕坐标”的映射。",
            "parameters": {
                "type": "object",
                "properties": {
                    "hash": {"type": "string"},
                    "boxes": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                    "scale_up": {"type": "integer"},
                },
                "required": ["hash", "boxes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "process_scene",
            "description": (
                "对场景截图做图像处理，结果保存为共享同一屏幕矩形的变体节点，返回新哈希和图。"
                "ops 是操作数组，例如 [{\"op\":\"canny\",\"low\":50,\"high\":150}]、"
                "[{\"op\":\"threshold\",\"value\":120}]、[{\"op\":\"overlay_boxes\",\"boxes\":[[x1,y1,x2,y2]],"
                "\"labels\":[\"A\"]}]。可用操作：crop、scale、gray、invert、channel、equalize、edges、"
                "denoise、threshold、som_grid、som_boxes、canny、template_match、montage、overlay_boxes。"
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
        if isinstance(result, tuple):
            return result
        return _json({"ok": True, "result": result}), None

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
        if risky and not bool(args.get("confirmed", False)):
            self.plugin.pending_command = command
            return {
                "ok": False,
                "need_confirm": True,
                "message": "这条命令可能修改系统，需要用户明确确认后带 confirmed=true 再调用",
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

    def tool_search_files(self, args: dict[str, Any]) -> Any:
        import shutil
        import subprocess

        query = str(args.get("query", "")).strip()
        if not query:
            raise RuntimeError("没有给出文件名")
        limit = max(1, min(50, int(args.get("limit", 20))))
        config = self.plugin.settings.data.get("tools", {})
        if config.get("everything_enabled", False):
            exe = str(config.get("everything_path", "") or "es.exe")
            if not shutil.which(exe) and not (exe.lower().endswith(".exe") and shutil.os.path.isfile(exe)):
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
        script = (
            f'$q = "*{query}*"; '
            '$roots = @("$env:USERPROFILE\\Desktop", "$env:USERPROFILE\\Documents", "$env:USERPROFILE\\Downloads"); '
            f'Get-ChildItem -Path $roots -Recurse -Depth 4 -Filter $q -ErrorAction SilentlyContinue | '
            f'Select-Object -First {limit} -ExpandProperty FullName'
        )
        completed = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=30,
            creationflags=0x08000000,
        )
        files = [
            line.strip()
            for line in completed.stdout.decode("utf-8", "replace").splitlines()
            if line.strip()
        ]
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

        jpeg = self.plugin.call_main(work)
        return _json({"ok": True, "attached": True, "note": "截图已附在下一轮消息里"}), jpeg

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
        return _json(payload), jpeg

    def tool_capture_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        scope = str(args.get("scope", "screen") or "screen")
        data = session.capture(scope)
        note = (
            f"截图已附在下一轮消息里。场景哈希 {data['hash']}，"
            f"图片 {data['width']}x{data['height']}，屏幕矩形 {data['screen_rect']}。"
            "裁切和点击都用这个哈希。"
        )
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
        self.plugin.captcha_deadline = _time.monotonic() + 120
        try:
            self.plugin.say("进入验证码模式")
        except Exception:
            pass
        self.plugin.log_event("captcha_mode")
        return {"ok": True, "mode": "captcha", "budget_seconds": 120}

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
        payload = _json.dumps({"cmd": "ocr", "image_b64": base64.b64encode(data["jpeg"]).decode("ascii")}).encode() + b"\n"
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
        return reply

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
        note = (
            f"候选对照图 {data['hash']}，尺寸 {data['width']}x{data['height']}。"
            "图中编号对应候选；确认后按原图坐标点击。若候选不对，回退原图继续用 captcha_zoom/mark_scene。"
        )
        return _scene_image(data, note)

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
            f"屏幕矩形 {data['screen_rect']}。可以在这一层用 mark_scene 编号。"
        )
        return _scene_image(data, note)

    def tool_mark_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        data = session.mark(
            str(args.get("hash") or ""),
            list(args.get("boxes") or []),
            int(args.get("scale_up", 2)),
        )
        self.plugin.scene_marks = getattr(self.plugin, "scene_marks", {})
        self.plugin.scene_marks[data["hash"]] = data.get("marks", [])
        note = (
            f"已生成编号图 {data['hash']}，尺寸 {data['width']}x{data['height']}。"
            f"编号映射 {data['marks']}。让模型只回答编号，然后按映射里的 x/y 调用 click_scene。"
        )
        return _scene_image(data, note)

    def tool_process_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        hash = str(args.get("hash") or "")
        ops = args.get("ops")
        if not isinstance(ops, list) or not ops:
            raise RuntimeError("ops 必须是非空数组")
        data = session.process(hash, ops)
        note = (
            f"已处理并保存为变体 {data['hash']}，图片 {data['width']}x{data['height']}，"
            f"屏幕矩形 {data['screen_rect']}，操作 {data.get('ops')}。"
            "变体与父图共享屏幕坐标，可直接 click_scene/drag_scene。"
        )
        return self._scene_image(data, note)

    def tool_revert_scene(self, args: dict[str, Any]) -> tuple[str, bytes | None]:
        session = self._scene()
        data = session.revert(str(args.get("hash", "") or ""))
        note = (
            f"已回到截图 {data['hash']}，图片 {data['width']}x{data['height']}，"
            f"屏幕矩形 {data['screen_rect']}。"
        )
        return self._scene_image(data, note)

    def tool_click_sequence(self, args: dict[str, Any]) -> Any:
        session = self._scene()
        hash = str(args.get("hash") or "")
        delay = max(150, min(1200, int(args.get("delay_ms", 350))))
        points = list(args.get("points") or [])
        done = []
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                raise RuntimeError("points 里每一项都要是 [x,y]")
            session.click(hash, float(point[0]), float(point[1]))
            done.append([float(point[0]), float(point[1])])
            time.sleep(delay / 1000.0)
        return {"ok": True, "clicked": done, "hash": hash, "delay_ms": delay}

    def tool_click_scene(self, args: dict[str, Any]) -> Any:
        session = self._scene()
        hash = str(args.get("hash") or "")
        x = int(args.get("x", 0))
        y = int(args.get("y", 0))
        button = str(args.get("button", "left"))
        count = int(args.get("count", 1))
        hold_ms = int(args.get("hold_ms", 0))
        self.plugin.guard_action(f"场景点击 {hash} {x},{y}")
        self.plugin.mark_focus_moved()
        result = session.click(hash, x, y, button=button, count=count, hold_ms=hold_ms)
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
