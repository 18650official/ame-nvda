# -*- coding: utf-8 -*-
"""把 NVDA 对象树序列化成 AI 能读的结构，并提供查找/定位。

这里刻意不 import 任何 NVDA 模块：所有函数只依赖鸭子类型，
这样可以在 NVDA 之外用假对象做单元测试。
"""

from __future__ import annotations

from typing import Any, Iterable

MAX_NAME = 160
MAX_VALUE = 200
MAX_DESC = 120

_PASSWORD_ROLES = {"PASSWORDEDIT", "PASSWORD"}


def role_name(obj: Any) -> str:
    role = getattr(obj, "role", None)
    name = getattr(role, "name", None)
    if name:
        return str(name)
    text = getattr(obj, "roleText", None)
    if text:
        return str(text)
    if role is None:
        return "UNKNOWN"
    return str(role).split(".")[-1]


def state_names(obj: Any) -> list[str]:
    states = getattr(obj, "states", None)
    if not states:
        return []
    out: list[str] = []
    try:
        for state in states:  # set / frozenset of enums
            name = getattr(state, "name", None)
            out.append(str(name) if name else str(state).split(".")[-1])
    except TypeError:
        name = getattr(states, "name", None)
        if name:
            out.append(str(name))
    return sorted(set(out))


def is_protected(obj: Any) -> bool:
    if role_name(obj).upper() in _PASSWORD_ROLES:
        return True
    return "PROTECTED" in state_names(obj)


def bounds(obj: Any) -> list[int] | None:
    try:
        loc = getattr(obj, "location", None)
    except Exception:
        return None
    if not loc:
        return None
    try:
        left = int(getattr(loc, "left", 0))
        top = int(getattr(loc, "top", 0))
        right = int(getattr(loc, "right", left))
        bottom = int(getattr(loc, "bottom", top))
        width = int(getattr(loc, "width", right - left))
        height = int(getattr(loc, "height", bottom - top))
    except Exception:
        return None
    if width <= 0 or height <= 0:
        return None
    return [left, top, width, height]


def _text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ").strip()
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def describe(obj: Any) -> str:
    parts = [role_name(obj)]
    name = _text(getattr(obj, "name", ""), MAX_NAME)
    if name:
        parts.append(name)
    if not is_protected(obj):
        value = _text(getattr(obj, "value", ""), MAX_VALUE)
        if value and value != name:
            parts.append("值 " + value)
        desc = _text(getattr(obj, "description", ""), MAX_DESC)
        if desc:
            parts.append(desc)
    else:
        parts.append("密码框（内容不读）")
    states = state_names(obj)
    if states:
        parts.append("/".join(states[:6]))
    loc = bounds(obj)
    if loc:
        parts.append(f"[{loc[0]},{loc[1]},{loc[2]}x{loc[3]}]")
    return "，".join(parts)


def serialize(
    root: Any,
    *,
    max_depth: int = 6,
    max_nodes: int = 220,
    include_bounds: bool = True,
) -> dict[str, Any]:
    counter = {"n": 0}

    def walk(obj: Any, path: str, depth: int) -> dict[str, Any] | None:
        if counter["n"] >= max_nodes:
            return None
        counter["n"] += 1
        protected = is_protected(obj)
        node: dict[str, Any] = {
            "p": path,
            "role": role_name(obj),
            "name": _text(getattr(obj, "name", ""), MAX_NAME),
        }
        if not protected:
            value = _text(getattr(obj, "value", ""), MAX_VALUE)
            if value:
                node["value"] = value
            desc = _text(getattr(obj, "description", ""), MAX_DESC)
            if desc:
                node["desc"] = desc
        states = state_names(obj)
        if states:
            node["states"] = states[:8]
        if include_bounds:
            loc = bounds(obj)
            if loc:
                node["b"] = loc
        children: list[dict[str, Any]] = []
        if depth < max_depth:
            for index, child in enumerate(_children(obj)):
                child_node = walk(child, f"{path}.{index}", depth + 1)
                if child_node is None:
                    break
                children.append(child_node)
        if children:
            node["c"] = children
        return node

    tree = walk(root, "0", 0)
    if tree is None:
        tree = {"p": "0", "role": role_name(root), "name": _text(getattr(root, "name", ""), MAX_NAME)}
    tree["count"] = counter["n"]
    return tree


def _children(obj: Any) -> list[Any]:
    try:
        children = getattr(obj, "children", None)
        if children is None:
            return []
        return list(children)
    except Exception:
        return []


def to_lines(tree: dict[str, Any], *, indent: str = "  ") -> list[str]:
    """把树压成紧凑文本，给模型看；路径用来后续定位。"""
    lines: list[str] = []

    def walk(node: dict[str, Any], depth: int) -> None:
        parts = [f"{indent * depth}{node.get('p')} {node.get('role')}"]
        name = node.get("name")
        if name:
            parts.append(f"『{name}』")
        if node.get("value"):
            parts.append(f"值={node['value']}")
        if node.get("states"):
            parts.append("[" + "/".join(node["states"]) + "]")
        if node.get("b"):
            b = node["b"]
            parts.append(f"@{b[0]},{b[1]} {b[2]}x{b[3]}")
        lines.append(" ".join(parts))
        for child in node.get("c") or []:
            walk(child, depth + 1)

    walk(tree, 0)
    return lines


def walk_tree(tree: dict[str, Any]) -> Iterable[dict[str, Any]]:
    yield tree
    for child in tree.get("c") or []:
        yield from walk_tree(child)


def find(
    tree: dict[str, Any],
    query: str,
    *,
    role: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    needle = (query or "").strip().casefold()
    role_needle = (role or "").strip().casefold()
    scored: list[tuple[int, dict[str, Any]]] = []
    for node in walk_tree(tree):
        if node.get("p") == "0":
            continue
        node_role = str(node.get("role", "")).casefold()
        if role_needle and role_needle not in node_role:
            continue
        haystack = " ".join(
            str(node.get(key, "")) for key in ("name", "value", "desc")
        ).casefold()
        if not needle:
            score = 1
        elif haystack == needle:
            score = 100
        elif haystack.startswith(needle):
            score = 70
        elif needle in haystack:
            score = 40
        else:
            continue
        scored.append((score, node))
    scored.sort(key=lambda item: (-item[0], len(str(item[1].get("p")))))
    return [node for _score, node in scored[:limit]]


def resolve_live(root: Any, path: str) -> Any | None:
    """按序列化时的路径回到活的 NVDA 对象。"""
    if not path:
        return None
    parts = path.split(".")
    if parts[0] != "0":
        return None
    current = root
    for part in parts[1:]:
        try:
            index = int(part)
            children = getattr(current, "children", None)
            if not children:
                return None
            current = list(children)[index]
        except Exception:
            return None
    return current


def fingerprint(node: Any) -> dict[str, str]:
    return {"role": role_name(node), "name": _text(getattr(node, "name", ""), MAX_NAME)}


def matches(node: Any, expected_role: str, expected_name: str) -> bool:
    current = fingerprint(node)
    if expected_role and current["role"] != expected_role:
        return False
    if expected_name and current["name"] != expected_name:
        return False
    return True
