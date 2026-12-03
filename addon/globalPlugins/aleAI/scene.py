# -*- coding: utf-8 -*-
"""截图场景树：master 大图 + 裁剪子图，哈希、坐标映射、回退、持久化。

与 NVDA 解耦，可独立单元测试。图片像素本身由调用方保存，这里只存元数据。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any


@dataclass
class SceneNode:
    hash: str
    parent: str
    left: int
    top: int
    width: int
    height: int
    image_width: int
    image_height: int
    depth: int
    created: float
    file: str = ""
    children: list[str] = field(default_factory=list)
    kind: str = "capture"
    ops: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hash": self.hash,
            "parent": self.parent,
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "depth": self.depth,
            "created": self.created,
            "file": self.file,
            "children": self.children,
            "kind": self.kind,
            "ops": self.ops,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SceneNode":
        allowed = {item.name for item in fields(cls)}
        payload = {key: value for key, value in (data or {}).items() if key in allowed}
        # 兼容旧版 scene.json：没有 kind/ops 时按 capture 处理。
        if not payload.get("kind"):
            payload["kind"] = "capture"
        if payload.get("ops") is None:
            payload["ops"] = []
        else:
            payload["ops"] = [str(value) for value in payload["ops"]]
        return cls(**payload)


class SceneTree:
    def __init__(
        self,
        max_nodes: int = 100,
        max_depth: int = 3,
        root_dir: Path | None = None,
        max_variant_depth: int = 8,
    ) -> None:
        self.max_nodes = max_nodes
        self.max_depth = max_depth
        self.max_variant_depth = max(1, int(max_variant_depth))
        self.root_dir = Path(root_dir) if root_dir else Path(".")
        self.nodes: dict[str, SceneNode] = {}
        self.queue: list[str] = []  # 按创建时间，最老在前
        self.root: str = ""
        self.master: str = ""
        self.current: str = ""
        self.counter = 0

    # ---------- 节点 ----------

    def add_root(self) -> SceneNode:
        node = SceneNode(
            hash=self._new_hash(),
            parent="",
            left=0,
            top=0,
            width=0,
            height=0,
            image_width=0,
            image_height=0,
            depth=0,
            created=time.time(),
        )
        self.nodes[node.hash] = node
        self.root = node.hash
        return node

    def add_master(self, screen_rect: tuple[int, int, int, int], image_size: tuple[int, int], file: str = "") -> SceneNode:
        left, top, width, height = screen_rect
        iw, ih = image_size
        if not self.root:
            self.add_root()
        node = SceneNode(
            hash=self._new_hash(),
            parent=self.root,
            left=left,
            top=top,
            width=width,
            height=height,
            image_width=iw,
            image_height=ih,
            depth=1,
            created=time.time(),
            file=file,
        )
        self.nodes[node.hash] = node
        self.queue.append(node.hash)
        self.nodes[self.root].children.append(node.hash)
        self.master = node.hash
        self.current = node.hash
        self._evict()
        return node

    def crop(self, parent_hash: str, rect: tuple[int, int, int, int]) -> SceneNode:
        parent = self.nodes[parent_hash]
        # 裁切、放大、增强都是“派生一层”，共用一个上限。
        # 以前这里用 max_depth（3），放大两次的图就再也裁不动。
        if parent.depth + 1 > self.max_variant_depth:
            raise RuntimeError(
                f"截图层数超过上限 {self.max_variant_depth}"
                "（裁切、放大、增强共用一层）；用 revert 回到上层，或直接 click_scene"
            )
        x1, y1, x2, y2 = rect
        if not (0 <= x1 < x2 <= parent.image_width and 0 <= y1 < y2 <= parent.image_height):
            raise RuntimeError("裁切矩形超出父图范围")
        sx1, sy1 = self.image_to_screen(parent, x1, y1)
        sx2, sy2 = self.image_to_screen(parent, x2 - 1, y2 - 1)
        node = SceneNode(
            hash=self._new_hash(),
            parent=parent_hash,
            left=sx1,
            top=sy1,
            width=max(1, sx2 - sx1 + 1),
            height=max(1, sy2 - sy1 + 1),
            image_width=x2 - x1,
            image_height=y2 - y1,
            depth=parent.depth + 1,
            created=time.time(),
            kind="crop",
        )
        parent.children.append(node.hash)
        self.nodes[node.hash] = node
        self.queue.append(node.hash)
        self.current = node.hash
        self._evict()
        return node

    def add_variant(
        self,
        parent_hash: str,
        image_size: tuple[int, int],
        file: str,
        ops: list[str],
    ) -> SceneNode:
        """为处理后的图片创建变体节点：屏幕矩形与父节点完全相同。

        变体与裁切共用 max_variant_depth 限制。
        """
        parent = self.nodes.get(parent_hash)
        if parent is None:
            raise RuntimeError("截图哈希不存在")
        depth = parent.depth + 1
        if depth > self.max_variant_depth:
            raise RuntimeError(f"截图变体深度超过上限 {self.max_variant_depth}，只能回退或点击")
        iw, ih = int(image_size[0]), int(image_size[1])
        if iw <= 0 or ih <= 0:
            raise RuntimeError("变体图片尺寸无效")
        node = SceneNode(
            hash=self._new_hash(),
            parent=parent_hash,
            left=parent.left,
            top=parent.top,
            width=parent.width,
            height=parent.height,
            image_width=iw,
            image_height=ih,
            depth=depth,
            created=time.time(),
            file=file,
            kind="variant",
            ops=[str(value) for value in (ops or [])],
        )
        parent.children.append(node.hash)
        self.nodes[node.hash] = node
        self.queue.append(node.hash)
        self.current = node.hash
        self._evict()
        return node

    def revert(self, target: str = "") -> SceneNode:
        if target and target in self.nodes:
            self.current = target
            return self.nodes[target]
        node = self.nodes.get(self.current)
        if node and node.parent and node.parent != self.root:
            self.current = node.parent
            return self.nodes[node.parent]
        if self.master:
            self.current = self.master
            return self.nodes[self.master]
        raise RuntimeError("没有可回退的截图")

    # ---------- 坐标 ----------

    @staticmethod
    def image_to_screen(node: SceneNode, x: float, y: float) -> tuple[int, int]:
        sx = node.left + x * node.width / node.image_width
        sy = node.top + y * node.height / node.image_height
        return int(round(sx)), int(round(sy))

    def point_to_screen(self, hash: str, x: float, y: float) -> tuple[int, int]:
        if hash not in self.nodes:
            raise RuntimeError("截图哈希不存在")
        return self.image_to_screen(self.nodes[hash], x, y)

    # ---------- 生命周期 ----------

    def _new_hash(self) -> str:
        self.counter += 1
        return f"{int(time.time()*1000)}-{self.counter}-{uuid.uuid4().hex[:6]}"

    def _evict(self) -> None:
        while len(self.queue) > self.max_nodes:
            oldest = self.queue.pop(0)
            self._remove(oldest, keep_children=False)

    def _remove(self, hash: str, keep_children: bool = False) -> None:
        node = self.nodes.get(hash)
        if not node:
            return
        for child in list(node.children):
            self._remove(child)
        node.children.clear()
        if node.parent and node.parent in self.nodes:
            parent = self.nodes[node.parent]
            if hash in parent.children:
                parent.children.remove(hash)
        self.nodes.pop(hash, None)
        if hash in self.queue:
            self.queue.remove(hash)
        if self.root == hash:
            return
        if self.master == hash:
            self.master = ""
        if self.current == hash:
            self.current = self.master

    # ---------- 持久化 ----------

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_nodes": self.max_nodes,
            "max_depth": self.max_depth,
            "max_variant_depth": self.max_variant_depth,
            "root": self.root,
            "master": self.master,
            "current": self.current,
            "counter": self.counter,
            "queue": self.queue,
            "nodes": {h: n.to_dict() for h, n in self.nodes.items()},
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path, max_depth: int = 3, max_variant_depth: int = 8) -> "SceneTree":
        tree = cls(max_depth=max_depth, max_variant_depth=max_variant_depth)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return tree
        tree.max_nodes = int(data.get("max_nodes", 100))
        tree.root = data.get("root", "")
        tree.master = data.get("master", "")
        tree.current = data.get("current", "")
        tree.counter = int(data.get("counter", 0))
        tree.queue = list(data.get("queue", []))
        tree.nodes = {h: SceneNode.from_dict(n) for h, n in (data.get("nodes") or {}).items()}
        return tree
