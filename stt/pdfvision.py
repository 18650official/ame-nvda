# -*- coding: utf-8 -*-
"""渲染器自己的“看图排版”会话：把一页切成三段发给模型，换回 Markdown。

和助手无关——助手只通过套接字翻页、缩放、取状态；这一层由渲染器的解析进程
自己维护，包括：
  * 每页切三段（上 40%、中 40%、下 40%，相邻重叠 10%），每段 1280 宽、不压缩；
  * 每段带编号（P209.a / P209.b / P209.c），请求里按顺序说明，重叠行只写一次；
  * 会话只保留最近两页的文字作为上下文（不重发旧图），术语和符号前后一致；
  * 只接受“图上有的内容”，看不清就写 ⌷，不许编；
  * 公式必须回 $...$ / $$...$$，交给窗口里的 KaTeX 渲染。

成本参考（第 209 页实测）：一张 1280x730 的 PNG 约 660 提示词 token，
一页三段约 4k token，2.9 秒。所以只在“扫描页”上用它，文字层能取的不看。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any

VISION_PROMPT_VERSION = 3
# 模型在“这一页是书的目录”时输出的第一行标记；解析器看到就记住这一页。
TOC_MARK = "<<TOC>>"
BAND_WIDTH = 1280
BAND_RATIO = 0.40
BAND_OVERLAP = 0.10
MAX_HISTORY = 2

SYSTEM = (
    "你是这台电脑上 PDF 阅读器的排版助手。读者用读屏软件（NVDA）读这本书，"
    "所以你的输出会直接变成可朗读的 Markdown。"
    "只写图里真实存在的内容：看不清的单个字符写成 ⌷，整行看不清就写一行"
    "“（此处约一行看不清）”。绝对不要凭常识补内容，也不要改写原文用词。"
)

INSTRUCTIONS = (
    "下面是同一页（第 {page} 页）从上到下切成的 {count} 段图，"
    "每段占页面高度的 40%，相邻两段有 10% 重叠。按顺序是：{labels}。\n"
    "每段图后面都写了它自己的哈希，插图标记里要用这个哈希。\n"
    "请把这一页转写成 Markdown：\n"
    "1. 行内公式用 $...$，独立成行的公式用 $$...$$，上下标用 _{{}}/^{{}}，"
    "希腊字母用 \\phi、\\Phi 这类命令；中文正文不要放进公式里。\n"
    "2. 重叠的行只写一次；段与段接缝处的半行，按上下文补全成完整的一行。\n"
    "3. 图里的箭头编号、节点名不要单独成段；公式里用得到的可以保留。\n"
    "4. 不要写“这是第 X 页”、不要解释、不要总结，只输出这一页的 Markdown。\n"
    "{figure_rules}"
)

FIGURE_RULES = (
    "\n插图规则（不符合就宁可留空）：\n"
    "如果这一页有**无法用 Markdown 或 TeX 表达**的图——函数曲线、几何图、电路图、"
    "数据结构示意图、位域/编码表、统计图——并且它在你收到的某一段图里完整可见，"
    "就在正文里它本来该在的位置插入一行：\n"
    "    ![图号或一句说明](shot:<那一段图的哈希>:<左>,<上>,<右>,<下>)\n"
    "坐标是**那一段图内部的像素坐标**（左上角是 0,0），要把整张图连边框框进去，"
    "不要只截一半，也不要把正文框进去。\n"
    "只在下面情况截：理工科教材的图、解释性示意图、原书标了图号（如图 7.1.1）"
    "或图注的图或表。**漫画、照片、装饰性插图、整页扫描图一概不要截**，"
    "英语课本里那种配图也不要截。同一页最多 {max_figures} 张；拿不准就不截。\n"
    "\n目录页规则：\n"
    "如果这一页**本身就是书的目录**（标题写着“目录/Contents”，下面是一串"
    "“章节名 + 页码”的条目），就在整篇 Markdown 的**第一行**单独写一行标记：\n"
    "    {toc_mark}\n"
    "后面照常写目录内容。不是目录页就绝对不要写这个标记。"
)


def shot_pattern() -> "re.Pattern[str]":
    return re.compile(
        r"!\[([^\]\n]{0,120})\]\(\s*shot:([0-9a-fA-F]{6,16})\s*:"
        r"\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*\)"
    )


def _config_path() -> Path:
    base = Path.home() / "AppData" / "Roaming" / "nvda" / "ale-ai"
    return base / "config.json"


def load_api_settings() -> dict[str, Any]:
    """从插件配置里读 API 设置；没有就返回空，让调用方明确报错。"""
    try:
        data = json.loads(_config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    api = data.get("api") or {}
    vision = data.get("pdf") or {}
    return {
        "base_url": str(api.get("base_url") or "https://api.deepseek.com/v1").rstrip("/"),
        "api_key": str(api.get("api_key") or ""),
        "model": str(api.get("vision_model") or api.get("model") or "deepseek-chat"),
        "timeout": int(vision.get("vision_timeout") or 180),
        "enabled": bool(vision.get("vision", True)),
        # all=文字版和扫描版都走模型（默认）；auto=只有扫描页走；off=全本地
        "mode": str(vision.get("vision_mode") or "all").strip().lower(),
        "band_width": int(vision.get("band_width") or 1280),
    }


def band_ranges() -> list[tuple[float, float]]:
    """三段：0-40%、30-70%、60-100%。"""
    start = BAND_RATIO - BAND_OVERLAP
    return [
        (0.0, BAND_RATIO),
        (start, start + BAND_RATIO),
        (1.0 - BAND_RATIO, 1.0),
    ]


def render_bands(page, width: int = BAND_WIDTH):
    """把一页渲成三段 PNG（不压缩到有损格式）。

    返回 (bands, page_image, offsets)：
      bands     [(名字, PNG 字节, 该段在“段坐标”里的上边界)]
      page_image 整页 PIL 图（300dpi）——裁图时从它上面裁，这样扩边不会撞到段边界
      offsets   {名字: 段上边界（以 1280 宽的段坐标计）}
    """
    bitmap = page.render(scale=300 / 72.0)  # 先按 300dpi 渲，再从里面裁
    try:
        full = bitmap.to_pil().convert("RGB")
    finally:
        try:
            bitmap.warn_on_close = False
            bitmap.close()
        except Exception:  # noqa: BLE001
            pass
    width_px, height_px = full.size
    ratio = width / max(1, width_px)
    bands: list[tuple[str, bytes]] = []
    offsets: dict[str, int] = {}
    for name, (top_ratio, bottom_ratio) in zip("abc", band_ranges()):
        top = int(height_px * top_ratio)
        bottom = int(height_px * bottom_ratio)
        crop = full.crop((0, top, width_px, bottom))
        resized = crop.resize((width, max(1, int(crop.size[1] * ratio))))
        buffer = io.BytesIO()
        resized.save(buffer, format="PNG", optimize=False, compress_level=6)
        bands.append((name, buffer.getvalue()))
        offsets[name] = int(top * ratio)
    return bands, full, offsets


class FigureManager:
    """插图坐标管理器：把模型给的 (哈希, 坐标) 换成一张真的本地图片。

    模型只“指位置”，不产图：它说“这张图里 120,340 到 880,620 是图 7.1.1”，
    我们从当初上传的那份字节里裁出来存盘，再把 Markdown 里的标记改成
    `![图 7.1.1](images/fig-p0209-1.png)`。

    约束（防止漫画书被截成几百张图）：
      * 一页最多 max_per_page 张；
      * 每张至少 min_side 像素宽高，面积不超过该段图的 max_area 比例；
      * 所有截图加起来不超过整页 max_total 比例；
      * 只有带图号/图注的说明文字才给替代文本，其余用“插图”。
    """

    def __init__(
        self,
        work_dir: Path,
        *,
        max_per_page: int = 3,
        min_side: int = 120,
        max_area: float = 0.55,
        max_total: float = 0.75,
        margin: float = 0.10,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.images_dir = self.work_dir / "images"
        self.max_per_page = max_per_page
        self.min_side = min_side
        self.max_area = max_area
        self.max_total = max_total
        # 模型给的框通常比图本身小一圈（它只框“看得清的内容”），每一侧至少放 10%。
        self.margin = margin

    def _crop_from_page(self, page_image, offsets, digest, box, band_width: int):
        """把“段坐标”换成“整页坐标”再从整页上裁；没有整页图就返回 None。"""
        if page_image is None or not offsets:
            return None
        offset = offsets.get(digest)
        if offset is None:
            return None
        try:
            scale = page_image.width / max(1, band_width)
            x0, y0, x1, y1 = box
            page_box = (
                int(x0 * scale),
                int((y0 + offset) * scale),
                int(x1 * scale),
                int((y1 + offset) * scale),
            )
            width, height = page_image.size
            page_box = (
                max(0, min(width, page_box[0])),
                max(0, min(height, page_box[1])),
                max(0, min(width, page_box[2])),
                max(0, min(height, page_box[3])),
            )
            if page_box[2] - page_box[0] < 8 or page_box[3] - page_box[1] < 8:
                return None
            return page_image.crop(page_box).convert("RGB")
        except Exception:  # noqa: BLE001
            return None

    def _snap_to_whitespace(
        self, page_image, box, *, max_grow: float = 0.30, sides: str = "top"
    ):
        """把框往外扩到最近的空白行为止（默认只补上边）。

        模型框“看得清的内容”时经常从图形内部开始，10% 的边不一定够——
        这一页的圆就被切掉了顶。真正的上边界是排版里的空白行，所以往上吸到
        第一条空白；下边不吸（下面紧跟着正文，吸下去会把整段话吞进来），
        左右也不吸（图文并排时左右就是正文）。
        """
        import numpy as np

        try:
            mask = np.asarray(page_image.convert("L")) < 200
        except Exception:  # noqa: BLE001
            return box
        height, width = mask.shape
        x0, y0, x1, y1 = [int(value) for value in box]
        grow_y = int((y1 - y0) * max_grow)

        def blank_rows(top: int, bottom: int) -> np.ndarray:
            top = max(0, top)
            bottom = min(height, bottom)
            if bottom <= top:
                return np.zeros(0)
            band = mask[top:bottom, max(0, x0) : min(width, x1)]
            return band.mean(axis=1) if band.size else np.zeros(0)

        ink = 0.008      # 一行里墨迹少于 0.8% 才算空白
        gap = 5          # 连续几行空白才算“离开这张图”
        new_left, new_top, new_right, new_bottom = x0, y0, x1, y1

        if "top" in sides:
            rows = blank_rows(y0 - grow_y, y0)
            count = 0
            for index in range(len(rows) - 1, -1, -1):
                if rows[index] <= ink:
                    count += 1
                    if count >= gap:
                        new_top = y0 - grow_y + index
                        break
                else:
                    count = 0
                    new_top = y0 - grow_y + index + 1

        if "bottom" in sides:
            rows = blank_rows(y1, y1 + grow_y)
            count = 0
            for index in range(len(rows)):
                if rows[index] <= ink:
                    count += 1
                    if count >= gap:
                        new_bottom = y1 + index - count + 1
                        break
                else:
                    count = 0
                    new_bottom = y1 + index + 1

        return (
            max(0, min(width, new_left)),
            max(0, min(height, new_top)),
            max(0, min(width, new_right)),
            max(0, min(height, new_bottom)),
        )

    def _bottom_to_first_blank(self, page_image, box, *, reach: float = 0.10):
        """下边加不加边，取决于下面那块是不是空白。

        图下面通常紧跟图注和正文；如果扩出去的范围里大部分是字，就不扩——
        否则同一段话会在图里和正文里各念一遍。确实是空白就扩，白得有用。
        """
        import numpy as np

        try:
            mask = np.asarray(page_image.convert("L")) < 200
        except Exception:  # noqa: BLE001
            return box
        height, width = mask.shape
        x0, y0, x1, y1 = [int(value) for value in box]
        limit = min(height, y1 + int((y1 - y0) * reach))
        if limit <= y1 + 4:
            return box
        band = mask[y1:limit, max(0, x0) : min(width, x1)]
        if not band.size:
            return box
        rows = band.mean(axis=1)
        blank_ratio = float((rows <= 0.005).mean())
        return (x0, y0, x1, limit) if blank_ratio >= 0.7 else (x0, y0, x1, y1)

    def _image_path(self, page: int, index: int) -> Path:
        self.images_dir.mkdir(parents=True, exist_ok=True)
        return self.images_dir / f"fig-p{page:04d}-{index}.png"

    def apply(
        self,
        markdown: str,
        uploads: dict[str, bytes],
        page: int,
        page_image=None,
        offsets: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """把 markdown 里的 shot 标记换成真实图片路径。返回统计信息。

        有整页图（page_image）时，从整页上裁：模型给的坐标是“段坐标”，
        加上该段的纵向偏移换算到整页，再按 margin 往外扩——这样即使图正好压在
        两段的接缝上，扩出来的那圈也不会被段边界截断。
        """
        import io as _io

        from PIL import Image

        pattern = shot_pattern()
        kept: list[dict[str, Any]] = []
        dropped: list[str] = []
        total_area = 0.0
        counter = 0
        offsets = offsets or {}

        def replace(match: re.Match) -> str:
            nonlocal counter, total_area
            caption = (match.group(1) or "").strip()
            digest = match.group(2).lower()
            box = tuple(int(match.group(index)) for index in range(3, 7))
            raw = uploads.get(digest) or uploads.get(digest[:8])
            if raw is None:
                dropped.append(f"哈希 {digest} 不在本次上传的图里")
                return caption and f"*（插图没有取到：{caption}）*" or "*（插图没有取到）*"
            if len(kept) >= self.max_per_page:
                dropped.append("超过每页张数上限")
                return caption and f"*（插图 {caption} 没有截取：这一页图太多）*" or ""
            x0, y0, x1, y1 = box
            try:
                with Image.open(_io.BytesIO(raw)) as image:
                    image = image.convert("RGB")
                    width, height = image.size
                    # 模型给的框通常只框住“看得清的内容”：左右各放 10% 的边，
                    # 上面也放 10% 再按空白行吸（补回被切掉的图形顶部）。
                    # 下面**不放边**——图注和正文紧跟着，放边会把整段话吞进来。
                    pad_x = max(10, int((x1 - x0) * self.margin))
                    pad_top = max(10, int((y1 - y0) * self.margin))
                    if y0 <= max(4, height * 0.02):
                        # 框贴着段上边界：图被切在这条缝上，多探半个框。
                        pad_top = max(pad_top, int((y1 - y0) * 0.5))
                    x0, x1 = sorted((max(0, x0 - pad_x), min(width, x1 + pad_x)))
                    y0 = max(0, y0 - pad_top)
                    y1 = min(height, y1)
                    if x1 - x0 < self.min_side or y1 - y0 < self.min_side:
                        dropped.append("坐标框太小")
                        return caption and f"*（插图 {caption} 没有截取：框太小）*" or ""
                    area_ratio = (x1 - x0) * (y1 - y0) / max(1, width * height)
                    if area_ratio > self.max_area:
                        dropped.append("坐标框太大，像整页或正文")
                        return caption and f"*（插图 {caption} 没有截取：框太大）*" or ""
                    if total_area + area_ratio > self.max_total:
                        dropped.append("整页截图面积超限")
                        return caption and f"*（插图 {caption} 没有截取：这一页图太多）*" or ""
                    counter += 1
                    # 优先从整页图上裁：段边界之外的内容还在，扩边不会被截断。
                    crop = self._crop_from_page(
                        page_image, offsets, digest, (x0, y0, x1, y1), width
                    )
                    if crop is None:
                        crop = image.crop((x0, y0, x1, y1))
                    elif page_image is not None and offsets:
                        # 上面按空白行吸一次（补回被模型漏掉的图形顶部），
                        # 下面只扩到第一条空白（别把图注下面的正文吞进来）。
                        scale = page_image.width / max(1, width)
                        offset = offsets.get(digest, 0)
                        page_box = (
                            int(x0 * scale),
                            int((y0 + offset) * scale),
                            int(x1 * scale),
                            int((y1 + offset) * scale),
                        )
                        snapped = self._snap_to_whitespace(page_image, page_box, sides="top")
                        snapped = self._bottom_to_first_blank(page_image, snapped)
                        try:
                            candidate = page_image.crop(snapped).convert("RGB")
                            # 吸附不能把半页正文都吞进来
                            if candidate.width * candidate.height <= (x1 - x0) * (y1 - y0) * scale * scale * 4:
                                crop = candidate
                        except Exception:  # noqa: BLE001
                            pass
                    target = self._image_path(page, counter)
                    crop.save(target, format="PNG", optimize=True)
                    # 白底黑线的图在深色窗口里是一块刺眼的白。这里顺手存一份反色版，
                    # 由窗口按“当前是不是反色显示”决定用哪张；彩色照片不反色。
                    dark_src = ""
                    if mostly_white(crop):
                        try:
                            from PIL import ImageOps

                            dark_target = target.with_name(target.stem + "-dark.png")
                            ImageOps.invert(crop.convert("RGB")).save(
                                dark_target, format="PNG", optimize=True
                            )
                            dark_src = f"images/{dark_target.name}"
                        except Exception:  # noqa: BLE001
                            dark_src = ""
                    total_area += area_ratio
                    kept.append(
                        {
                            "path": str(target),
                            "src": f"images/{target.name}",
                            "dark": dark_src,
                            "box": [x0, y0, x1, y1],
                            "band": digest,
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                dropped.append(f"裁图失败：{exc}")
                return caption and f"*（插图 {caption} 没有截取）*" or ""
            label = caption or f"第 {page} 页的插图"
            return f"![{label}](images/{target.name})"

        result = pattern.sub(replace, markdown)
        return {
            "markdown": result,
            "figures": kept,
            "dropped": dropped,
            "count": len(kept),
        }


def mostly_white(image, ratio: float = 0.62, bright: int = 232) -> bool:
    """这张图是不是“白底黑字/白底黑线”。

    是的话，深色窗口里要反色显示，否则一块白底在暗环境里晃眼；
    照片、彩色插图不是白底，保持原色。
    """
    try:
        gray = image.convert("L")
        # 抽稀：每 4 个像素取一个就够判断了，别为一张图跑几十万次比较
        small = gray.resize((max(1, gray.width // 4), max(1, gray.height // 4)))
        histogram = small.histogram()
        total = sum(histogram) or 1
        white = sum(histogram[bright:])
        return (white / total) >= ratio
    except Exception:  # noqa: BLE001
        return False


def normalize_math(text: str) -> str:
    """模型常回 \\(...\\) / \\[...\\]，窗口里的定界符是 $ / $$，统一一下。"""
    out = text.replace("\\[", "$$").replace("\\]", "$$")
    out = out.replace("\\(", "$").replace("\\)", "$")
    out = re.sub(r"\${3,}", "$$", out)
    return out.strip()


class VisionSession:
    """渲染器内部维护的看图会话：短记忆 + 每页一次请求。"""

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self.settings = settings if settings is not None else load_api_settings()
        self.history: deque[str] = deque(maxlen=MAX_HISTORY)
        self.loaded = False

    @property
    def available(self) -> bool:
        return bool(self.settings.get("api_key")) and bool(self.settings.get("enabled", True))

    def _post(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        body = json.dumps(
            {
                "model": self.settings["model"],
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": 2000,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self.settings["base_url"] + "/chat/completions",
            data=body,
            headers={
                "Authorization": "Bearer " + self.settings["api_key"],
                "Content-Type": "application/json",
                "User-Agent": "AleAI-Viewer/0.1",
            },
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request.ssl = None
        with opener.open(request, timeout=int(self.settings.get("timeout") or 180)) as response:
            return json.loads(response.read().decode("utf-8"))

    def page_markdown(
        self,
        page_number: int,
        bands: list[tuple[str, bytes]],
        total: int = 0,
        max_figures: int = 3,
        text_hint: str = "",
    ) -> dict[str, Any]:
        if not self.available:
            raise RuntimeError("没有配置视觉模型（config.json 的 api.api_key / api.vision_model）")
        digests = {name: hashlib.sha1(data).hexdigest()[:8] for name, data in bands}
        labels = "、".join(f"（P{page_number}.{name}）" for name, _ in bands)
        parts: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": INSTRUCTIONS.format(
                    page=page_number,
                    count=len(bands),
                    labels=labels,
                    figure_rules=FIGURE_RULES.format(max_figures=max_figures, toc_mark=TOC_MARK),
                ),
            }
        ]
        if text_hint.strip():
            # 文字层只当“符号字典”：认字认得准，但顺序和层级经常是乱的。
            # 让它进提示词、但不进图片，模型可以用它校正符号，不能拿它替代看图。
            parts.append(
                {
                    "type": "text",
                    "text": (
                        "这一页 PDF 自带的文字层（由生成软件输出，**顺序和标题层级可能乱**，"
                        "只用来核对符号、数字和上下标；和图片冲突时以图片为准）：\n"
                        "```\n" + text_hint.strip()[:4000] + "\n```"
                    ),
                }
            )
        for name, data in bands:
            parts.append({"type": "text", "text": f"（P{page_number}.{name}，哈希 {digests[name]}）"})
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": "data:image/png;base64," + base64.b64encode(data).decode("ascii")
                    },
                }
            )

        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM}]
        for previous in self.history:
            messages.append({"role": "assistant", "content": previous})
        messages.append({"role": "user", "content": parts})

        started = time.time()
        reply = self._post(messages)
        elapsed = int((time.time() - started) * 1000)
        choice = (reply.get("choices") or [{}])[0]
        text = normalize_math(((choice.get("message") or {}).get("content") or "").strip())
        usage = reply.get("usage") or {}
        if not text:
            raise RuntimeError(
                "模型没有返回内容（finish_reason=%s）" % choice.get("finish_reason")
            )
        self.history.append(f"（第 {page_number} 页的转写，供后文术语参考）\n{text[:1200]}")
        return {
            "markdown": text,
            "ms": elapsed,
            "usage": usage,
            "page": page_number,
            # 这一段图的“上传记录”：哈希 → 原图字节。插图标记就按这个找图。
            "uploads": {digests[name]: data for name, data in bands},
            "labels": {digests[name]: name for name, data in bands},
        }


def probe(image_path: str) -> None:
    """命令行自检：pdfvision.py <某张图>"""
    import sys

    import pdfdoc

    session = VisionSession()
    print("settings:", {k: v for k, v in session.settings.items() if k != "api_key"})
    data = Path(image_path).read_bytes()
    print("图片", len(data) // 1024, "KB")
    result = session.page_markdown(209, [("b", data)])
    print(result["markdown"][:800])
    print("usage", result["usage"], result["ms"], "ms")


if __name__ == "__main__":
    import sys

    probe(sys.argv[1] if len(sys.argv) > 1 else r"D:\Dev\Rust\ALE\_probe\math-bands\p0209-b-1280.png")

