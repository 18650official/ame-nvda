# -*- coding: utf-8 -*-
"""技能注册表：给 AI 一张“会什么、什么时候用、靠什么实现”的表。"""

from __future__ import annotations

SKILLS = [
    {
        "name": "tree",
        "category": "读屏",
        "purpose": "读控件树、找控件、移动焦点、执行默认动作",
        "scope": "焦点模式（普通应用）",
        "trigger": "任何操作前先确认界面；用户说“聚焦/点击某个控件”",
        "condition": "控件树里能找到目标；浏览模式下改用 read_document",
        "impl": "tools.py + NVDA api",
    },
    {
        "name": "document",
        "category": "读屏",
        "purpose": "读网页/文档的当前行、段落和阅读位置",
        "scope": "浏览模式（蓝框）",
        "trigger": "用户问网页内容、当前读到哪",
        "condition": "焦点对象有 treeInterceptor；NVDA+空格 可切换模式",
        "impl": "read_document",
    },
    {
        "name": "vision",
        "category": "视觉",
        "purpose": "截图、看验证码、看界面、确认操作结果",
        "scope": "控件树不够用时",
        "trigger": "用户提到图片/验证码/颜色；操作前后自动截图",
        "condition": "受截图策略和预算限制",
        "impl": "screenshot + 视觉模型",
    },
    {
        "name": "browser_keys",
        "category": "浏览器",
        "purpose": "用键盘操作浏览器外壳（标签、地址栏、菜单、刷新）",
        "scope": "Chrome / Edge / Firefox",
        "trigger": "用户提到浏览器、标签页、地址栏、前进后退",
        "condition": "优先键盘，其次控件树，最后才用鼠标",
        "impl": "press_keys + browser 快捷键知识",
    },
    {
        "name": "powershell",
        "category": "系统",
        "purpose": "查进程、窗口、服务、文件；执行系统命令",
        "scope": "命令行",
        "trigger": "需要定位应用、查系统状态",
        "condition": "删除/管理员/关机/断网等必须先经用户确认",
        "impl": "run_powershell",
    },
    {
        "name": "accessibility",
        "category": "无障碍",
        "purpose": "颜色滤镜、反色、放大镜等 Windows 辅助功能",
        "scope": "系统级显示辅助",
        "trigger": "用户明确要求“反色/滤镜/放大”",
        "condition": "没明确要求时先征询，不要擅自开启",
        "impl": "系统快捷键（Win+Ctrl+I / Win+Ctrl+C / Win+Plus）",
    },
    {
        "name": "file_search",
        "category": "文件",
        "purpose": "按名字找文件",
        "scope": "磁盘",
        "trigger": "用户说“帮我找 xxx 文件”",
        "condition": "优先 Everything；未启用或未安装则回退系统搜索",
        "impl": "search_files",
    },
    {
        "name": "desktop_apps",
        "category": "桌面应用",
        "purpose": "Electron 应用（QQ 9.7+、微信、钉钉等）的双控件树与进入列表",
        "scope": "聊天/办公类 Electron 应用",
        "trigger": "用户提到 QQ、微信、聊天窗口、联系人、群聊",
        "condition": "先读整体控件树；列表/聊天记录要先聚焦整块再按 Enter 进入内部；可配合地标键 D、编辑框 E、按钮 B",
        "impl": "tree + press_keys + 应用经验归档",
    },
    {
        "name": "office_render",
        "category": "文档",
        "purpose": "把 Word/Excel/PPT 转成 Markdown，分段写进缓冲区并实时渲染",
        "scope": "docx/doc/pptx/ppt/xlsx/xls/odt/odp/ods/rtf/epub/csv",
        "trigger": "用户说“渲染/读一下/转成 md 这个 Word/PPT/Excel”",
        "condition": "第一次转换会建缓冲区并打开窗口；之后按 next_page 每次两页写下去；图一律留图，只有公式和很短的一行字才 OCR",
        "impl": "convert_document（stt/docmd.py + anydoc）",
    },
    {
        "name": "md_render",
        "category": "文档",
        "purpose": "把 Markdown 文件实时渲染成可读的文档窗口（公式、代码、表格、HTML）",
        "scope": "本地 .md/.txt 文件；窗口独立于 NVDA 存活；自带位置/目录/正文/滚动接口",
        "trigger": "用户说“本地渲染/显示/给我看某个 md”，或要边写边看论文笔记",
        "condition": "窗口会自己跟随文件变化，写完文件不用反复调用；读位置、翻页、跳节用 document_view，不要注入按键",
        "impl": "render_document + write_document + document_view（viewer/AleAIDoc.exe）",
    },
    {
        "name": "nvda_docs",
        "category": "知识",
        "purpose": "查 NVDA 官方指南里的功能和快捷键",
        "scope": "NVDA 使用",
        "trigger": "用户问某个键/功能怎么用",
        "condition": "先查文档再回答，不凭记忆",
        "impl": "search_nvda_docs",
    },
]

BROWSER_KEYS = [
    ("Ctrl+T", "新标签页"),
    ("Ctrl+W", "关闭当前标签"),
    ("Ctrl+Shift+T", "恢复刚关闭的标签"),
    ("Ctrl+Tab / Ctrl+Shift+Tab", "下一个/上一个标签"),
    ("Ctrl+1..9", "跳到第 1..9 个标签"),
    ("Ctrl+L / F6 / Alt+D", "聚焦地址栏"),
    ("Ctrl+F", "页内查找"),
    ("F5 / Ctrl+R", "刷新"),
    ("Alt+Left / Alt+Right", "后退/前进"),
    ("F10 / Alt", "打开浏览器菜单"),
    ("Ctrl+D", "收藏当前页"),
    ("Ctrl+H", "历史记录"),
    ("Ctrl+J", "下载"),
    ("Ctrl+Shift+N", "无痕窗口"),
]

A11Y_KEYS = [
    ("Win+Ctrl+I", "颜色反转（放大镜）"),
    ("Win+Ctrl+C", "颜色滤镜开关"),
    ("Win+Plus / Win+Esc", "打开/关闭放大镜"),
    ("Win+U", "打开辅助功能设置"),
]

# 调音量这类“没有命令行入口”的操作，走界面最稳：先到托盘或快速设置，
# 鼠标把焦点点上去，再用方向键加减。
SOUND_KEYS = [
    ("Win+B", "焦点跳到任务栏通知区域，方向键在图标间移动，Enter 打开扬声器面板"),
    ("Win+A", "快速设置（Win11：音量/亮度/网络/蓝牙都在这一屏；Win10 项目较少）"),
    ("Win+K", "投放与连接面板"),
    ("Tab / 方向键 / Enter", "面板内移动与确认；Esc 关闭面板"),
]


def as_text() -> str:
    lines = ["【技能表】"]
    for skill in SKILLS:
        lines.append(
            f"- {skill['name']}（{skill['category']}）：{skill['purpose']}；"
            f"触发：{skill['trigger']}；条件：{skill['condition']}；实现：{skill['impl']}"
        )
    lines.append("浏览器常用键：" + "；".join(f"{k}={v}" for k, v in BROWSER_KEYS))
    lines.append("无障碍系统键：" + "；".join(f"{k}={v}" for k, v in A11Y_KEYS))
    lines.append("音量/托盘路径：" + "；".join(f"{k}={v}" for k, v in SOUND_KEYS))
    return "\n".join(lines)
