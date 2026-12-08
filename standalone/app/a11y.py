# -*- coding: utf-8 -*-
"""UIA 访问层：把 Windows UI Automation 控件包成 NVDA 对象的形状。

现有工具链（`tree.py`、`tools.py`、`reading_info`）按 NVDA 对象的鸭子类型写：
只要节点有 ``role.name``、``states``、``location``、``name``、``value``、``children``、
``setFocus()``、``doAction()``，它们就能原样工作。独立版只换这一层。

底层用 `uiautomation`（COM 封装，纯 Python），不依赖 NVDA。
"""

from __future__ import annotations

import ctypes
import time
from typing import Any

import uiautomation as auto

# UIA 控件类型 → 习惯叫法（尽量贴近 NVDA 的 role 名，工具提示词是按那些写的）
ROLE_NAMES = {
    auto.ControlType.ButtonControl: "BUTTON",
    auto.ControlType.CalendarControl: "CALENDAR",
    auto.ControlType.CheckBoxControl: "CHECKBOX",
    auto.ControlType.ComboBoxControl: "COMBOBOX",
    auto.ControlType.EditControl: "EDIT",
    auto.ControlType.HyperlinkControl: "LINK",
    auto.ControlType.ImageControl: "GRAPHIC",
    auto.ControlType.ListItemControl: "LISTITEM",
    auto.ControlType.ListControl: "LIST",
    auto.ControlType.MenuControl: "MENU",
    auto.ControlType.MenuBarControl: "MENUBAR",
    auto.ControlType.MenuItemControl: "MENUITEM",
    auto.ControlType.ProgressBarControl: "PROGRESSBAR",
    auto.ControlType.RadioButtonControl: "RADIOBUTTON",
    auto.ControlType.ScrollBarControl: "SCROLLBAR",
    auto.ControlType.SliderControl: "SLIDER",
    auto.ControlType.SpinnerControl: "SPINBOX",
    auto.ControlType.StatusBarControl: "STATUSBAR",
    auto.ControlType.TabControl: "TABCONTROL",
    auto.ControlType.TabItemControl: "PAGETAB",
    auto.ControlType.TextControl: "STATICTEXT",
    auto.ControlType.ToolBarControl: "TOOLBAR",
    auto.ControlType.ToolTipControl: "TOOLTIP",
    auto.ControlType.TreeControl: "TREEVIEW",
    auto.ControlType.TreeItemControl: "TREEVIEWITEM",
    auto.ControlType.CustomControl: "CUSTOM",
    auto.ControlType.GroupControl: "GROUPING",
    auto.ControlType.ThumbControl: "THUMB",
    auto.ControlType.DataGridControl: "DATAGRID",
    auto.ControlType.DataItemControl: "DATAITEM",
    auto.ControlType.DocumentControl: "DOCUMENT",
    auto.ControlType.SplitButtonControl: "SPLITBUTTON",
    auto.ControlType.WindowControl: "WINDOW",
    auto.ControlType.PaneControl: "PANE",
    auto.ControlType.HeaderControl: "HEADER",
    auto.ControlType.HeaderItemControl: "HEADERITEM",
    auto.ControlType.TableControl: "TABLE",
    auto.ControlType.TitleBarControl: "TITLEBAR",
    auto.ControlType.SeparatorControl: "SEPARATOR",
    auto.ControlType.SemanticZoomControl: "SEMANTICZOOM",
    auto.ControlType.AppBarControl: "APPBAR",
}


def _role_name(control_type: int) -> str:
    return ROLE_NAMES.get(control_type) or str(
        auto.ControlTypeNames.get(control_type, "UNKNOWN")
    ).replace("Control", "").upper()


class Role:
    """模仿 NVDA 的 controlTypes.Role：有 .name，也能当字符串比。"""

    __slots__ = ("controlType", "name")

    def __init__(self, control_type: int) -> None:
        self.controlType = int(control_type or 0)
        self.name = _role_name(self.controlType)

    def __str__(self) -> str:
        return self.name

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Role):
            return self.controlType == other.controlType
        if isinstance(other, str):
            return self.name == other.upper()
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.name)


class TextInfo:
    """极简 TextInfo：独立版没有 NVDA 的文本模型，只能到节点级。"""

    def __init__(self, text: str) -> None:
        self._text = text

    def expand(self, unit: Any = None) -> None:  # noqa: D401,ARG002
        return None

    @property
    def text(self) -> str:
        return self._text


class A11yNode:
    """UIA 控件 → NVDA 样子的节点。"""

    def __init__(self, control: "auto.Control") -> None:
        self.control = control
        self._cached_states: set[str] | None = None

    # -- 基本属性 ---------------------------------------------------------
    @property
    def role(self) -> Role:
        try:
            return Role(int(_call(lambda: self.control.ControlType)))
        except Exception:  # noqa: BLE001
            return Role(0)

    @property
    def roleText(self) -> str:
        return ""

    @property
    def name(self) -> str:
        try:
            return str(_call(lambda: self.control.Name) or "")
        except Exception:  # noqa: BLE001
            return ""

    @property
    def value(self) -> str:
        try:
            pattern = _call(self.control.GetValuePattern)
            if pattern:
                return str(pattern.Value or "")
        except Exception:  # noqa: BLE001
            pass
        return ""

    @property
    def description(self) -> str:
        try:
            return str(_call(lambda: self.control.HelpText) or "")
        except Exception:  # noqa: BLE001
            return ""

    @property
    def location(self) -> tuple[int, int, int, int] | None:
        try:
            rect = _call(lambda: self.control.BoundingRectangle)
            width = int(rect.right) - int(rect.left)
            height = int(rect.bottom) - int(rect.top)
        except Exception:  # noqa: BLE001
            return None
        if width <= 0 or height <= 0:
            return None
        return (int(rect.left), int(rect.top), width, height)

    @property
    def states(self) -> set[str]:
        if self._cached_states is not None:
            return self._cached_states
        out: set[str] = set()
        try:
            if _call(lambda: self.control.IsEnabled):
                pass
            else:
                out.add("UNAVAILABLE")
            if _call(lambda: self.control.IsOffscreen):
                out.add("INVISIBLE")
            if _call(lambda: self.control.HasKeyboardFocus):
                out.add("FOCUSED")
            if _call(lambda: self.control.IsKeyboardFocusable):
                out.add("FOCUSABLE")
            if _call(lambda: self.control.IsPassword):
                out.add("PROTECTED")
            try:
                if _call(lambda: self.control.IsSelected):
                    out.add("SELECTED")
            except Exception:  # noqa: BLE001
                pass
            try:
                toggle = self.control.GetTogglePattern()
                if toggle:
                    state = int(toggle.ToggleState)
                    if state == 1:
                        out.add("CHECKED")
                    elif state == 2:
                        out.add("MIXED")
            except Exception:  # noqa: BLE001
                pass
            try:
                expand = self.control.GetExpandCollapsePattern()
                if expand:
                    if int(expand.ExpandCollapseState) == 1:
                        out.add("EXPANDED")
                    elif int(expand.ExpandCollapseState) == 0:
                        out.add("COLLAPSED")
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
        self._cached_states = out
        return out

    # -- 树 ---------------------------------------------------------------
    def _iter_children(self, limit: int = 200) -> list["A11yNode"]:
        out: list[A11yNode] = []
        try:
            for control in _call(self.control.GetChildren):
                out.append(A11yNode(control))
                if len(out) >= limit:
                    break
        except Exception:  # noqa: BLE001
            pass
        return out

    @property
    def children(self) -> list["A11yNode"]:
        return self._iter_children()

    @property
    def firstChild(self) -> "A11yNode | None":
        children = self._iter_children(1)
        return children[0] if children else None

    @property
    def parent(self) -> "A11yNode | None":
        try:
            control = _call(self.control.GetParentControl)
        except Exception:  # noqa: BLE001
            return None
        return A11yNode(control) if control else None

    # -- 动作 -------------------------------------------------------------
    def setFocus(self) -> None:
        try:
            _call(self.control.SetFocus)
        except Exception:  # noqa: BLE001
            pass

    def doAction(self, action: int = 0) -> None:  # noqa: ARG002
        """优先 Invoke，其次 Toggle/Select，最后退到 SetFocus。"""
        for attempt in (
            lambda: self.control.GetInvokePattern().Invoke(),
            lambda: self.control.GetTogglePattern().Toggle(),
            lambda: self.control.GetSelectionItemPattern().Select(),
            lambda: self.control.Click(),
        ):
            try:
                attempt()
                return
            except Exception:  # noqa: BLE001
                continue
        self.setFocus()

    def makeTextInfo(self, position: int = 0) -> TextInfo:  # noqa: ARG002
        return TextInfo(self.value or self.name)

    def __repr__(self) -> str:
        return "<A11yNode %s %r>" % (self.role.name, self.name[:30])




# -- UIA 线程 -----------------------------------------------------------
#
# 微软文档要求 UIA 调用不要放在界面线程上（访问自己的窗口会卡）。
# 这里起一个常驻线程，所有 UIA 访问都投递过去；在别的线程调用时同步等结果。

_QUEUE = None
_WORKER_THREAD = None
_ABANDONED = 0


def start_worker() -> None:
    global _QUEUE, _WORKER_THREAD
    if _QUEUE is not None:
        return
    import queue
    import threading

    q: "queue.Queue" = queue.Queue()

    def loop() -> None:
        try:
            import comtypes

            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001
            pass
        while True:
            func, box, done = q.get()
            box["started"] = __import__("time").monotonic()
            try:
                box["value"] = func()
            except Exception as exc:  # noqa: BLE001
                box["error"] = exc
            finally:
                done.set()

    thread = threading.Thread(target=loop, name="aleai-uia", daemon=True)
    thread.start()
    _QUEUE = q
    _WORKER_THREAD = thread


def _call(func, timeout: float = 8.0):
    """把 UIA 调用丢给专用线程执行，并记录慢调用/超时（不再静默返回 None）。"""
    import logging
    import threading
    import time as _time

    log = logging.getLogger("AleAI")

    if _QUEUE is None or threading.current_thread() is _WORKER_THREAD:
        return func()
    box: dict = {}
    done = threading.Event()
    box["queued"] = _time.monotonic()
    _QUEUE.put((func, box, done))
    if not done.wait(timeout):
        log.warning(
            "UIA 超时：%s 超过 %.1f 秒（目标程序可能正忙），丢弃结果并换一条 UIA 线程",
            getattr(func, "__name__", "uia"),
            timeout,
        )
        _abandon_worker()
        raise TimeoutError("UIA 调用超时")
    cost = _time.monotonic() - box["queued"]
    if cost > 1.0:
        log.warning(
            "UIA 慢调用：%s 共 %.2f 秒（排队 %.2f 秒）",
            getattr(func, "__name__", "uia"),
            cost,
            box.get("started", box["queued"]) - box["queued"],
        )
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _abandon_worker() -> None:
    """UIA 线程卡死时抛弃它，换一条新线程。

    ``GetFocusedControl`` 在 Chromium/Electron 里被目标进程拖住时会一直不返回；
    如果继续用这条线程，后面所有读控件树、截图全都排在它后面一起超时。
    卡住的那条是 daemon 线程，抛掉即可（最多抛 5 次，避免线程泄漏失控）。
    """
    global _QUEUE, _WORKER_THREAD, _ABANDONED
    import logging

    _ABANDONED += 1
    if _ABANDONED > 5:
        logging.getLogger("AleAI").error("UIA 线程已经卡死 %d 次，停止重建", _ABANDONED)
        return
    logging.getLogger("AleAI").warning("丢弃卡住的 UIA 线程，新建一条（第 %d 次）", _ABANDONED)
    _QUEUE = None
    _WORKER_THREAD = None
    start_worker()

# -- 入口函数 -----------------------------------------------------------

def focused() -> A11yNode | None:
    """当前焦点。Chromium/Electron 偶尔会把 GetFocusedControl 拖到超时，
    这时退一步用前台窗口（至少不会让整个读屏流程卡死）。"""
    import logging

    log = logging.getLogger("AleAI")
    try:
        control = _call(auto.GetFocusedControl, timeout=3.0)
    except Exception as exc:  # noqa: BLE001
        log.warning("读焦点失败（%s），退回到前台窗口", exc)
        try:
            control = _call(auto.GetForegroundControl, timeout=3.0)
        except Exception:  # noqa: BLE001
            return None
    return A11yNode(control) if control else None


def foreground() -> A11yNode | None:
    try:
        control = _call(auto.GetForegroundControl, timeout=3.0)
    except Exception:  # noqa: BLE001
        return None
    return A11yNode(control) if control else None


def desktop() -> A11yNode | None:
    try:
        control = _call(auto.GetRootControl)
    except Exception:  # noqa: BLE001
        return None
    return A11yNode(control) if control else None


def navigator() -> A11yNode | None:
    """独立版没有审阅光标，用“焦点”顶上——语义上就是“用户此刻在听的东西”。"""
    return focused()


def from_handle(hwnd: int) -> A11yNode | None:
    try:
        control = auto.ControlFromHandle(int(hwnd))
    except Exception:  # noqa: BLE001
        return None
    return A11yNode(control) if control else None


def from_point(x: int, y: int) -> A11yNode | None:
    try:
        control = auto.ControlFromPoint(int(x), int(y))
    except Exception:  # noqa: BLE001
        return None
    return A11yNode(control) if control else None
