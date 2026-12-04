# -*- coding: utf-8 -*-
"""场景工具：在截图树上做捕获、裁切、回退和鼠标动作。

与 NVDA/wx 解耦：截图函数、图片处理、鼠标执行器都从构造参数注入，
单元测试不需要 wx/NVDA。默认实现只在真正调用时才导入 screen/wx/actions。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import tempfile
from pathlib import Path
from typing import Any, Callable

import scene

IMAGE_SUFFIX = ".jpg"
MIN_TARGET_HEIGHT = 120
MAX_CLICK_HOLD_MS = 10000
MAX_DRAG_MS = 10000
MAX_SCROLL_CLICKS = 20
IMAGE_PORT = 37660
MAX_IMAGE_OPS = 24
IMAGE_TIMEOUT = 30.0
# 给模型看的图宽度上限。模型看不到真实像素数，图一旦比它以为的 1080p 还大，
# 它报出来的坐标就小一圈：3840x2160 的编号图，它按 1920x1080 读数，我们再按
# 3840 换算，点出去正好偏一半、飞到窗口外面。压到 1280 以内，模型看到多大就报多大。
MAX_IMAGE_WIDTH = 1280


def _wx():
    import wx

    return wx


def _wx_load(jpeg: bytes) -> Any:
    """把 JPEG 字节解码成 wx.Image。"""
    wx = _wx()
    fd, path = tempfile.mkstemp(suffix=".jpg", prefix="ale-scene-")
    os.close(fd)
    try:
        Path(path).write_bytes(jpeg)
        image = wx.Image(path, wx.BITMAP_TYPE_JPEG)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if not image.IsOk():
        raise RuntimeError("截图解码失败")
    return image


def _wx_dump(image: Any) -> bytes:
    """把 wx.Image 编码成 JPEG 字节。"""
    wx = _wx()
    fd, path = tempfile.mkstemp(suffix=".jpg", prefix="ale-scene-")
    os.close(fd)
    try:
        image.SetOption(wx.IMAGE_OPTION_QUALITY, "85")
        if not image.SaveFile(path, wx.BITMAP_TYPE_JPEG):
            raise RuntimeError("截图编码失败")
        return Path(path).read_bytes()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _local_image_request(
    payload: dict[str, Any], port: int = IMAGE_PORT, timeout: float = IMAGE_TIMEOUT
) -> dict[str, Any]:
    """把一条 JSON 命令发给本地语音/图像服务（127.0.0.1:37660）。"""
    line = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    with socket.create_connection(("127.0.0.1", int(port)), timeout=5.0) as sock:
        sock.settimeout(timeout)
        sock.sendall(line)
        buffer = b""
        while b"\n" not in buffer:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buffer += chunk
    if b"\n" not in buffer:
        raise RuntimeError("本地图像服务没有返回完整结果")
    try:
        reply = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("本地图像服务返回的不是 JSON") from exc
    if not isinstance(reply, dict):
        raise RuntimeError("本地图像服务返回格式无效")
    return reply


class WxImageOps:
    """用 wx 缩放、裁剪 JPEG。只在 NVDA 运行时使用。"""

    def size(self, jpeg: bytes) -> tuple[int, int]:
        image = _wx_load(jpeg)
        return int(image.GetWidth()), int(image.GetHeight())

    def scale_to_height(self, jpeg: bytes, height: int) -> tuple[bytes, tuple[int, int]]:
        image = _wx_load(jpeg)
        width, current = int(image.GetWidth()), int(image.GetHeight())
        if width <= 0 or current <= 0:
            raise RuntimeError("截图尺寸无效")
        if current <= height:
            return jpeg, (width, current)
        new_width = max(1, int(round(width * height / current)))
        scaled = image.Scale(new_width, int(height), _wx().IMAGE_QUALITY_HIGH)
        return _wx_dump(scaled), (int(scaled.GetWidth()), int(scaled.GetHeight()))

    def crop(self, jpeg: bytes, x1: int, y1: int, x2: int, y2: int) -> tuple[bytes, tuple[int, int]]:
        image = _wx_load(jpeg)
        rect = _wx().Rect(int(x1), int(y1), int(x2 - x1), int(y2 - y1))
        try:
            cropped = image.GetSubImage(rect)
        except AttributeError:  # 老版本 wx 没有 GetSubImage
            cropped = image.GetSubBitmap(rect).ConvertToImage()
        if not cropped.IsOk():
            raise RuntimeError("裁切失败")
        return _wx_dump(cropped), (int(cropped.GetWidth()), int(cropped.GetHeight()))


class SceneSession:
    """截图场景会话：捕获大图、裁切局部、回退、按图片坐标点击。"""

    def __init__(
        self,
        config_dir: Path,
        max_depth: int = 3,
        target_height: int = 720,
        *,
        max_nodes: int | None = None,
        max_variant_depth: int = 8,
        capture: Callable[[str], Any] | None = None,
        ops: Any | None = None,
        actions: Any | None = None,
        image: Callable[[bytes, list[dict[str, Any]]], tuple[bytes, dict[str, Any]]] | None = None,
        image_port: int = IMAGE_PORT,
    ) -> None:
        self.config_dir = Path(config_dir)
        self.shots_dir = self.config_dir / "shots"
        self.scene_path = self.config_dir / "scene.json"
        self.max_depth = max(1, int(max_depth))
        self.max_variant_depth = max(1, int(max_variant_depth))
        self.target_height = max(MIN_TARGET_HEIGHT, int(target_height))
        self.image_port = int(image_port)
        self._capture_callable = capture
        self._ops = ops
        self._actions = actions
        self._image = image
        self.stale: set[str] = set()
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.tree = self._load_tree(max_nodes)
        self.stale = self._load_stale()

    # ---------- 依赖 ----------

    @property
    def ops(self) -> Any:
        if self._ops is None:
            self._ops = WxImageOps()
        return self._ops

    @property
    def actions(self) -> Any:
        if self._actions is None:
            import actions as actions_mod

            self._actions = actions_mod
        return self._actions

    def configure(
        self,
        max_depth: int | None = None,
        target_height: int | None = None,
        max_variant_depth: int | None = None,
    ) -> None:
        """设置页保存后同步深度和缩放高度。"""
        if max_depth is not None:
            self.max_depth = max(1, int(max_depth))
            self.tree.max_depth = self.max_depth
        if max_variant_depth is not None:
            self.max_variant_depth = max(1, int(max_variant_depth))
            self.tree.max_variant_depth = self.max_variant_depth
        if target_height is not None:
            self.target_height = max(MIN_TARGET_HEIGHT, int(target_height))

    # ---------- 截图 ----------

    def capture(self, scope: str = "screen") -> dict[str, Any]:
        """截取屏幕（或窗口/焦点），缩到目标高度，保存为新的 master 节点。"""
        jpeg, rect, (width, height) = self._grab(scope)
        if height > self.target_height:
            jpeg, (width, height) = self.ops.scale_to_height(jpeg, self.target_height)
        jpeg, (width, height) = self._fit_view(jpeg, width, height)
        node = self.tree.add_master(rect, (width, height))
        if node.hash not in self.tree.nodes:
            raise RuntimeError("场景节点已满，无法保存新截图")
        filename = self._file_name(node.hash)
        (self.shots_dir / filename).write_bytes(jpeg)
        node.file = filename
        self.stale.clear()
        self._persist()
        self._cleanup_files()
        return self._payload(node, jpeg)

    def crop(self, hash: str, x1: int, y1: int, x2: int, y2: int) -> dict[str, Any]:
        """按图片像素坐标裁切出一块，生成子节点并返回新图。"""
        node = self._node(hash)
        x1, y1, x2, y2 = (int(value) for value in (x1, y1, x2, y2))
        if not (0 <= x1 < x2 <= node.image_width and 0 <= y1 < y2 <= node.image_height):
            raise RuntimeError(
                f"裁切矩形超出当前图片范围：{x1},{y1},{x2},{y2} 不在 "
                f"{node.image_width}x{node.image_height} 内"
            )
        # 裁切和缩放/增强都是“派生一层”，共用同一个上限。
        # 以前裁切单独用 max_depth（3），放大两次的图就再也裁不动了。
        if node.depth + 1 > self.tree.max_variant_depth:
            raise RuntimeError(
                f"截图层数超过上限 {self.tree.max_variant_depth}"
                "（裁切、放大、增强共用一层）；用 revert 回到上层，或直接 click_scene 点已有坐标"
            )
        parent_jpeg = self._read_jpeg(node)
        cropped, _size = self.ops.crop(parent_jpeg, x1, y1, x2, y2)
        child = self.tree.crop(node.hash, (x1, y1, x2, y2))
        if child.hash not in self.tree.nodes:
            raise RuntimeError("场景节点过多，新截图已被淘汰，请重新 capture_scene")
        filename = self._file_name(child.hash)
        (self.shots_dir / filename).write_bytes(cropped)
        child.file = filename
        self.stale.discard(child.hash)
        self._persist()
        self._cleanup_files()
        return self._payload(child, cropped)

    def process(self, hash: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
        """对场景截图做图像处理，结果保存成共享屏幕坐标的变体节点。"""
        node = self._node(hash)
        if node.depth + 1 > self.tree.max_variant_depth:
            raise RuntimeError(
                f"截图变体深度超过上限 {self.tree.max_variant_depth}，只能回退或点击"
            )
        normalized = self._normalize_ops(ops)
        jpeg = self._read_jpeg(node)
        processed, meta = self._run_image(jpeg, normalized)
        if not processed:
            raise RuntimeError("图像处理没有返回图片")
        try:
            width, height = int(meta.get("width", 0)), int(meta.get("height", 0))
        except Exception:  # noqa: BLE001
            width = height = 0
        if width <= 0 or height <= 0:
            width, height = self.ops.size(processed)
        # 超过模型能正确读坐标的尺寸就压回来；否则模型报的坐标会小一圈。
        fitted, (fit_width, fit_height) = self._fit_view(processed, width, height)
        shrunk = (fit_width, fit_height) != (int(width), int(height))
        if shrunk:
            processed, width, height = fitted, fit_width, fit_height
        applied = meta.get("ops")
        if not isinstance(applied, list) or not applied:
            applied = [str(op.get("op", "")) for op in normalized]
        if shrunk:
            applied = [str(value) for value in applied] + ["fit:1280"]
        child = self.tree.add_variant(node.hash, (width, height), "", [str(value) for value in applied])
        if child.hash not in self.tree.nodes:
            raise RuntimeError("场景节点过多，新变体已被淘汰，请重新 capture_scene")
        filename = self._file_name(child.hash)
        (self.shots_dir / filename).write_bytes(processed)
        child.file = filename
        self.stale.discard(child.hash)
        self._persist()
        self._cleanup_files()
        data = self._payload(child, processed)
        results = meta.get("results")
        if results:
            # 让上层拿到分析型操作的数据（例如 candidates 的候选框坐标）。
            data["results"] = results
        return data

    def candidates(self, hash: str, max_n: int = 6) -> dict[str, Any]:
        """自动找候选：先在原图上检测，再把候选框编号画回原图。

        之前只返回候选对照图，坐标被丢掉了，模型看得见编号却点不到，
        只能反复放大。现在编号仍然落在原图节点上，mark 会顺带给出
        图片坐标和屏幕坐标，click_mark 可以直接用。
        """
        probe = self.process(hash, [{"op": "candidates", "max_n": int(max_n)}])
        boxes: list[list[int]] = []
        for item in probe.get("results") or []:
            if item.get("op") == "candidates":
                boxes = [list(box) for box in item.get("boxes") or []]
        if not boxes:
            return probe
        return self.mark(hash, boxes)

    def mark(self, hash: str, boxes: list, scale_up: int = 2) -> dict[str, Any]:
        boxes = [[int(v) for v in box[:4]] for box in boxes or []]
        if not boxes:
            # 不给框就自动找候选，免得模型因为「不知道坐标」干脆不用编号。
            return self.candidates(hash)
        node = self._node(hash)
        scale = self._mark_scale(node, int(scale_up))
        data = self.process(
            hash,
            [{"op": "som_boxes", "boxes": boxes, "scale_up": scale}],
        )
        node = self.tree.nodes[data["hash"]]
        # 九宫格/montage 这类拼接图上编号，算出来的屏幕坐标是错的；先拦下来。
        self._check_ratio(node, "编号")
        marks = []
        for index, box in enumerate(boxes, start=1):
            cx = (box[0] + box[2]) / 2.0 * scale
            cy = (box[1] + box[3]) / 2.0 * scale
            sx, sy = self.tree.image_to_screen(node, cx, cy)
            marks.append(
                {
                    "n": index,
                    "x": int(round(cx)),
                    "y": int(round(cy)),
                    "screen": [sx, sy],
                    "box": box,
                }
            )
        data["marks"] = marks
        return data

    def revert(self, hash: str = "") -> dict[str, Any]:
        """回到上一级；给定哈希时回到指定节点。"""
        target = str(hash or "").strip()
        if target and target not in self.tree.nodes:
            raise RuntimeError("截图哈希不存在，请先 capture_scene")
        node = self.tree.revert(target)
        jpeg = self._read_jpeg(node)
        self._persist(swallow=True)
        return self._payload(node, jpeg)

    # ---------- 坐标与鼠标 ----------

    def image_size(self, hash: str) -> tuple[int, int]:
        """返回截图哈希对应图片的像素尺寸。"""
        node = self._node(hash)
        return int(node.image_width), int(node.image_height)

    def point(self, hash: str, x: float, y: float) -> tuple[int, int]:
        """图片坐标换算成屏幕坐标。"""
        node = self._node(hash)
        return self.tree.point_to_screen(node.hash, float(x), float(y))

    def click(
        self,
        hash: str,
        x: float,
        y: float,
        button: str = "left",
        count: int = 1,
        hold_ms: int = 0,
    ) -> dict[str, Any]:
        """映射图片坐标后点击，支持左/右/中键、1-3 连击和长按。"""
        node = self._node(hash)
        button = str(button or "left").lower()
        if button not in ("left", "right", "middle"):
            raise RuntimeError("按钮只能是 left、right 或 middle")
        count = int(count)
        if count < 1 or count > 3:
            raise RuntimeError("点击次数只能是 1、2 或 3")
        hold_ms = int(hold_ms)
        if hold_ms < 0 or hold_ms > MAX_CLICK_HOLD_MS:
            raise RuntimeError(f"按住时长必须在 0 到 {MAX_CLICK_HOLD_MS} 毫秒之间")
        # 先校验图片坐标，再做屏幕映射：越界时不该先算出一个屏幕点。
        self._check_point(node, x, y)
        screen_x, screen_y = self.tree.point_to_screen(node.hash, float(x), float(y))
        self._check_screen_point(screen_x, screen_y)
        if button == "left" and int(count) == 1 and int(hold_ms) == 0:
            self.actions.click_human(screen_x, screen_y)
        else:
            self.actions.mouse_click(screen_x, screen_y, button=button, count=count, hold_ms=hold_ms)
        stale = self._after_mouse()
        return {
            "ok": True,
            "screen": [screen_x, screen_y],
            "hash": node.hash,
            "button": button,
            "count": count,
            "hold_ms": hold_ms,
            "current": self.tree.current,
            "stale": stale,
            "note": "鼠标动作后屏幕可能已变化，请重新 capture_scene",
        }

    def drag(
        self,
        hash: str,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration_ms: int = 500,
    ) -> dict[str, Any]:
        """从图片坐标 (x1,y1) 按住左键拖到 (x2,y2)。"""
        node = self._node(hash)
        duration_ms = int(duration_ms)
        if duration_ms < 50 or duration_ms > MAX_DRAG_MS:
            raise RuntimeError(f"拖动时长必须在 50 到 {MAX_DRAG_MS} 毫秒之间")
        self._check_point(node, x1, y1)
        self._check_point(node, x2, y2)
        screen_x1, screen_y1 = self.tree.point_to_screen(node.hash, float(x1), float(y1))
        screen_x2, screen_y2 = self.tree.point_to_screen(node.hash, float(x2), float(y2))
        self._check_screen_point(screen_x1, screen_y1)
        self._check_screen_point(screen_x2, screen_y2)
        self.actions.mouse_drag(
            screen_x1, screen_y1, screen_x2, screen_y2, duration_ms=duration_ms
        )
        stale = self._after_mouse()
        return {
            "ok": True,
            "screen": [[screen_x1, screen_y1], [screen_x2, screen_y2]],
            "hash": node.hash,
            "duration_ms": duration_ms,
            "current": self.tree.current,
            "stale": stale,
            "note": "鼠标动作后屏幕可能已变化，请重新 capture_scene",
        }

    def scroll(self, hash: str, x: float, y: float, clicks: int) -> dict[str, Any]:
        """在图片坐标上滚动滚轮，clicks 正数向上、负数向下。"""
        node = self._node(hash)
        clicks = int(clicks)
        if clicks < -MAX_SCROLL_CLICKS or clicks > MAX_SCROLL_CLICKS:
            raise RuntimeError(f"滚动格数必须在 -{MAX_SCROLL_CLICKS} 到 {MAX_SCROLL_CLICKS} 之间")
        if clicks == 0:
            raise RuntimeError("滚动格数不能为 0")
        self._check_point(node, x, y)
        screen_x, screen_y = self.tree.point_to_screen(node.hash, float(x), float(y))
        self._check_screen_point(screen_x, screen_y)
        self.actions.mouse_scroll(screen_x, screen_y, clicks)
        stale = self._after_mouse()
        return {
            "ok": True,
            "screen": [screen_x, screen_y],
            "hash": node.hash,
            "clicks": clicks,
            "current": self.tree.current,
            "stale": stale,
            "note": "鼠标动作后屏幕可能已变化，请重新 capture_scene",
        }

    def _after_mouse(self) -> bool:
        """鼠标动作后回到 master，并把裁切图标记为过期；master 保留以便回退。"""
        master = self.tree.master
        for node_hash, node in self.tree.nodes.items():
            if node_hash != master and node.depth >= 2:
                self.stale.add(node_hash)
        if master:
            self.tree.current = master
        elif self.tree.root:
            self.tree.current = self.tree.root
        self._persist(swallow=True)
        return bool(self.stale)

    # ---------- 内部 ----------

    def _grab(self, scope: str) -> tuple[bytes, tuple[int, int, int, int], tuple[int, int]]:
        grab = self._capture_callable or self._default_capture
        return self._normalize_shot(grab(scope))

    def _normalize_shot(self, result: Any) -> tuple[bytes, tuple[int, int, int, int], tuple[int, int]]:
        size = None
        if isinstance(result, tuple):
            if len(result) == 3:
                jpeg, rect, size = result
            elif len(result) == 2:
                jpeg, rect = result
            else:
                raise RuntimeError("截图函数必须返回 (jpeg, rect) 或 (jpeg, rect, size)")
        elif hasattr(result, "jpeg"):
            jpeg = result.jpeg
            rect = (result.left, result.top, result.width, result.height)
            # 不要用 result.width/height：那是编码前的物理尺寸，screen._encode 可能
            # 已经把 JPEG 缩到 max_width，两者不一致时坐标换算的放大比例就错了。
            size = None
        else:
            raise RuntimeError("截图函数返回值无法识别")
        if not jpeg:
            raise RuntimeError("截图结果没有图片数据")
        try:
            left, top, width, height = (int(value) for value in rect)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("截图矩形不是四个整数") from exc
        if width <= 0 or height <= 0:
            raise RuntimeError("截图矩形宽高必须大于零")
        if size is None:
            width_px, height_px = self.ops.size(jpeg)
        else:
            width_px, height_px = int(size[0]), int(size[1])
        if width_px <= 0 or height_px <= 0:
            raise RuntimeError("截图尺寸无效")
        return jpeg, (left, top, width, height), (width_px, height_px)

    def _node(self, hash: str) -> Any:
        value = str(hash or "").strip() or self.tree.current
        node = self.tree.nodes.get(value)
        if node is None:
            raise RuntimeError("截图哈希不存在，请先 capture_scene")
        return node

    @staticmethod
    def _mark_scale(node: Any, wanted: int) -> int:
        """编号图的放大倍数：输出宽度不能超过 MAX_IMAGE_WIDTH。"""
        wanted = max(1, int(wanted))
        longest = max(int(node.image_width or 0), int(node.image_height or 0))
        if longest <= 0:
            return wanted
        return max(1, min(wanted, MAX_IMAGE_WIDTH // longest))

    def _fit_view(
        self, jpeg: bytes, width: int, height: int
    ) -> tuple[bytes, tuple[int, int]]:
        """把超过 MAX_IMAGE_WIDTH 的图等比压回来（长边为准）。"""
        longest = max(int(width), int(height))
        if longest <= MAX_IMAGE_WIDTH:
            return jpeg, (int(width), int(height))
        target_height = max(1, int(round(int(height) * MAX_IMAGE_WIDTH / longest)))
        return self.ops.scale_to_height(jpeg, target_height)

    @staticmethod
    def _check_ratio(node: Any, action: str = "坐标点击") -> None:
        """拼接图、九宫格的宽高比和屏幕矩形不一致，换算会按两个比例放，点出去能飞到屏幕外。"""
        if node.image_width and node.image_height and node.width and node.height:
            image_ratio = node.image_width / node.image_height
            rect_ratio = node.width / node.height
            if abs(image_ratio - rect_ratio) > max(0.02, rect_ratio * 0.02):
                raise RuntimeError(
                    f"这张图是拼接/变形图（图片 {node.image_width}x{node.image_height} 对应屏幕 "
                    f"{node.width}x{node.height}，宽高比不一致），不能用于{action}；"
                    "请改用原图或等比变体（contrast、quantize、colorblind），"
                    "som_grid、montage 只用来读，不要拿来编号"
                )

    @staticmethod
    def _check_point(node: Any, x: float, y: float) -> None:
        """点击/拖动/滚动前先校验图片坐标，越界要报清楚，不要先换算屏幕坐标。"""
        if not (0 <= float(x) < node.image_width and 0 <= float(y) < node.image_height):
            raise RuntimeError(
                f"坐标越界：{x},{y} 不在图片 {node.image_width}x{node.image_height} 内"
            )
        SceneSession._check_ratio(node)

    @staticmethod
    def _virtual_screen() -> tuple[int, int, int, int]:
        try:
            import screen as screen_mod

            values = screen_mod.virtual_screen()
            return (int(values[0]), int(values[1]), int(values[2]), int(values[3]))
        except Exception:  # noqa: BLE001
            return (0, 0, 0, 0)

    def _check_screen_point(self, sx: int, sy: int) -> None:
        """换算出来的屏幕坐标必须落在虚拟屏幕内，否则宁可报错也不要让鼠标飞出去。"""
        vx, vy, vw, vh = self._virtual_screen()
        if vw <= 0 or vh <= 0:
            return
        if not (vx <= sx < vx + vw and vy <= sy < vy + vh):
            raise RuntimeError(
                f"换算出的屏幕坐标 {sx},{sy} 不在屏幕范围 "
                f"({vx},{vy},{vw}x{vh}) 内，已放弃这次点击；请重新截图后再算坐标"
            )

    @staticmethod
    def _normalize_ops(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not isinstance(ops, (list, tuple)) or not ops:
            raise RuntimeError("图像处理至少需要一个操作")
        if len(ops) > MAX_IMAGE_OPS:
            raise RuntimeError(f"图像处理最多 {MAX_IMAGE_OPS} 个操作")
        normalized: list[dict[str, Any]] = []
        for item in ops:
            if isinstance(item, str):
                item = {"op": item}
            if not isinstance(item, dict):
                raise RuntimeError("每个图像操作必须是对象或操作名")
            name = str(item.get("op", "")).strip()
            if not name:
                raise RuntimeError("图像操作缺少 op 名称")
            if name == "crop":
                # 变体继承父图的屏幕矩形；图被裁小、矩形没变，坐标会被放大几倍。
                raise RuntimeError(
                    "process 不做裁切：裁小图后屏幕矩形还是整张父图，坐标会被放大几倍；"
                    "要裁切请用 crop()，裁完再 process()"
                )
            normalized.append({**item, "op": name})
        return normalized

    def _run_image(
        self, jpeg: bytes, ops: list[dict[str, Any]]
    ) -> tuple[bytes, dict[str, Any]]:
        if self._image is not None:
            return self._image(jpeg, ops)
        return self._default_image_process(jpeg, ops)

    def _default_image_process(
        self, jpeg: bytes, ops: list[dict[str, Any]]
    ) -> tuple[bytes, dict[str, Any]]:
        payload = {
            "cmd": "image",
            "image_b64": base64.b64encode(jpeg).decode("ascii"),
            "ops": ops,
        }
        try:
            reply = _local_image_request(payload, self.image_port)
        except (OSError, socket.timeout) as exc:
            raise RuntimeError(
                f"本地图像服务没有启动（127.0.0.1:{self.image_port}），请确认语音服务正在运行"
            ) from exc
        if not reply.get("ok"):
            raise RuntimeError(str(reply.get("error") or "本地图像处理失败"))
        encoded = str(reply.get("image_b64") or "")
        if not encoded:
            raise RuntimeError("本地图像服务没有返回图片")
        try:
            processed = base64.b64decode(encoded)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("本地图像服务返回的图片无法解码") from exc
        meta = reply.get("meta")
        return processed, dict(meta) if isinstance(meta, dict) else {}

    def image(self, hash: str) -> dict[str, Any]:
        """取回某个哈希的原图，不改变当前节点。"""
        node = self._node(hash)
        return self._payload(node, self._read_jpeg(node))

    def apply_image(self, jpeg: bytes, ops: list[dict[str, Any]]) -> tuple[bytes, dict[str, Any]]:
        """只做图像变换，不建场景节点；给临时预览/识别用。"""
        return self._run_image(jpeg, ops)

    def _read_jpeg(self, node: Any) -> bytes:
        if not node.file:
            raise RuntimeError("这张截图没有保存图片，请重新 capture_scene")
        path = self.shots_dir / node.file
        try:
            return path.read_bytes()
        except OSError as exc:
            raise RuntimeError("截图文件已丢失，请重新 capture_scene") from exc

    def _payload(self, node: Any, jpeg: bytes) -> dict[str, Any]:
        return {
            "hash": node.hash,
            "width": int(node.image_width),
            "height": int(node.image_height),
            "screen_rect": [int(node.left), int(node.top), int(node.width), int(node.height)],
            "jpeg": jpeg,
            "depth": int(node.depth),
            "kind": str(getattr(node, "kind", "capture") or "capture"),
            "ops": [str(value) for value in getattr(node, "ops", []) or []],
            "stale": node.hash in self.stale,
        }

    def _file_name(self, hash: str) -> str:
        return f"{hash}{IMAGE_SUFFIX}"

    def _load_tree(self, max_nodes: int | None) -> Any:
        tree = None
        if self.scene_path.is_file():
            try:
                tree = scene.SceneTree.load(
                    self.scene_path,
                    max_depth=self.max_depth,
                    max_variant_depth=self.max_variant_depth,
                )
            except Exception:  # noqa: BLE001
                tree = None
        if tree is None or not tree.root:
            tree = scene.SceneTree(
                max_depth=self.max_depth,
                max_variant_depth=self.max_variant_depth,
            )
        tree.max_depth = self.max_depth
        tree.max_variant_depth = self.max_variant_depth
        if max_nodes is not None:
            tree.max_nodes = max(1, int(max_nodes))
        return tree

    def _load_stale(self) -> set[str]:
        try:
            data = json.loads(self.scene_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return set()
        values = data.get("stale") if isinstance(data, dict) else None
        if not isinstance(values, list):
            return set()
        return {str(value) for value in values if str(value) in self.tree.nodes}

    def _persist(self, swallow: bool = False) -> None:
        data = self.tree.to_dict()
        data["stale"] = sorted(self.stale)
        try:
            self.scene_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.scene_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.scene_path)
        except Exception:  # noqa: BLE001
            if not swallow:
                raise

    def _cleanup_files(self) -> None:
        """删掉不再被任何节点引用的截图文件（节点淘汰后的清理）。"""
        referenced = {node.file for node in self.tree.nodes.values() if node.file}
        try:
            entries = list(self.shots_dir.iterdir())
        except OSError:
            return
        for path in entries:
            if not path.is_file() or path.suffix.lower() not in (".jpg", ".jpeg"):
                continue
            if path.name not in referenced:
                try:
                    path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _default_capture(scope: str = "screen") -> tuple[bytes, tuple[int, int, int, int], tuple[int, int]]:
        """没有注入截图函数时只截整个虚拟屏幕（必须在 NVDA 主线程调用）。"""
        import screen

        shot = screen.capture(None, max_width=100000)
        return (
            shot.jpeg,
            (shot.left, shot.top, shot.width, shot.height),
            (shot.width, shot.height),
        )
