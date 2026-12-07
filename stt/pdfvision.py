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
import io
import json
import re
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any

VISION_PROMPT_VERSION = 1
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
    "请把这一页转写成 Markdown：\n"
    "1. 行内公式用 $...$，独立成行的公式用 $$...$$，上下标用 _{{}}/^{{}}，"
    "希腊字母用 \\phi、\\Phi 这类命令；中文正文不要放进公式里。\n"
    "2. 重叠的行只写一次；段与段接缝处的半行，按上下文补全成完整的一行。\n"
    "3. 图里的箭头编号、节点名不要单独成段；公式里用得到的可以保留。\n"
    "4. 不要写“这是第 X 页”、不要解释、不要总结，只输出这一页的 Markdown。"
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
    }


def band_ranges() -> list[tuple[float, float]]:
    """三段：0-40%、30-70%、60-100%。"""
    start = BAND_RATIO - BAND_OVERLAP
    return [
        (0.0, BAND_RATIO),
        (start, start + BAND_RATIO),
        (1.0 - BAND_RATIO, 1.0),
    ]


def render_bands(page, width: int = BAND_WIDTH) -> list[tuple[str, bytes]]:
    """把一页渲成三段 PNG（不压缩到有损格式），返回 [(标签后缀, PNG 字节)]。"""
    bitmap = page.render(scale=300 / 72.0)  # 先按 300dpi 渲，再从里面裁
    try:
        full = bitmap.to_pil().convert("RGB")
    finally:
        try:
            bitmap.warn_on_close = False
            bitmap.close()
        except Exception:  # noqa: BLE001
            pass
    # 统一裁到“去页边”的内容区，左右各留 2%，避免把页码和书眉带进来
    out: list[tuple[str, bytes]] = []
    width_px, height_px = full.size
    for name, (top_ratio, bottom_ratio) in zip("abc", band_ranges()):
        top = int(height_px * top_ratio)
        bottom = int(height_px * bottom_ratio)
        crop = full.crop((0, top, width_px, bottom))
        scale = width / max(1, crop.size[0])
        resized = crop.resize((width, max(1, int(crop.size[1] * scale))))
        buffer = io.BytesIO()
        resized.save(buffer, format="PNG", optimize=False, compress_level=6)
        out.append((name, buffer.getvalue()))
    return out


def normalize_math(text: str) -> str:
    """模型常回 \\(...\\) / \\[...\\]，窗口里的定界符是 $ / $$，统一一下。"""
    out = text.replace("\\[", "$$").replace("\\]", "$$")
    out = out.replace("\\(", "$").replace("\\)", "$")
    out = re.sub(r"\${3,}", "$$", out)
    # 行内公式两边多余的空格收掉，读屏不会念出一串空格
    out = re.sub(r"\$\s+([^$]*?)\s+\$", r"$\1$", out)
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
        self, page_number: int, bands: list[tuple[str, bytes]], total: int = 0
    ) -> dict[str, Any]:
        if not self.available:
            raise RuntimeError("没有配置视觉模型（config.json 的 api.api_key / api.vision_model）")
        labels = "、".join(f"（P{page_number}.{name}）" for name, _ in bands)
        parts: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": INSTRUCTIONS.format(page=page_number, count=len(bands), labels=labels),
            }
        ]
        for name, data in bands:
            parts.append({"type": "text", "text": f"（P{page_number}.{name}）"})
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
        return {"markdown": text, "ms": elapsed, "usage": usage, "page": page_number}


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
