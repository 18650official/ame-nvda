# -*- coding: utf-8 -*-
"""把 Word / PowerPoint / Excel（以及 odt/rtf/epub/csv）转成 Markdown，
分段写进一个可以实时渲染的缓冲区。

为什么单独一个进程：转换和 OCR 是重活，跑在侧车 Python 里，崩了也不影响
NVDA 与渲染窗口。插件每次只要求“第 3 到第 4 页”，这里就把缓存里的那两页
返回去，窗口自己刷新——用户看到的就是一段一段往外长。

两条规则来自需求：
  1. 图片（照片、统计图、热力图……）一律保留成图片，写进 images 目录，
     文件名用内容哈希，md 里只放相对路径；缓冲目录最多 500 张。
  2. 只有“纯公式”或“很短的纯文本”才做 OCR 文字转译，其余一律留图。
     否则一张统计图会被 OCR 成一堆数字，反而更难读。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

DEFAULT_PAGE_CHARS = 1200
MAX_IMAGES = 500
CACHE_VERSION = 2             # 改了转换规则就加一，旧缓存自动作废
OCR_MAX_AREA = 500_000        # 比这个还大的图，不去 OCR，直接当图
OCR_MAX_HEIGHT = 120          # 只有“又宽又扁”的小图才可能是公式或一行字
OCR_TIME_BUDGET_MS = 20_000   # 一份文档最多花 20 秒在 OCR 上，超了全留图
OCR_MAX_IMAGES = 12           # 最多 OCR 12 张
OCR_SHORT_CHARS = 24          # “很短的纯文本”上限
MATH_HINTS = set("=+×÷±∑∏∫√≈≠≤≥^_∞πθαβγλμσΔ∂→←⇒")


def _now() -> float:
    return time.time()


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:16]


# ---------------------------------------------------------------- 图片


def _image_size(data: bytes) -> tuple[int, int]:
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            return int(image.width), int(image.height)
    except Exception:
        return 0, 0


def _looks_math(text: str) -> bool:
    return any(ch in MATH_HINTS for ch in text)


def _inline_candidate(text: str, width: int, height: int) -> str | None:
    """只有“纯公式”或“很短的纯文本”才值得转成文字，其它一律留图。"""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned or len(cleaned) > OCR_SHORT_CHARS:
        return None
    if height > OCR_MAX_HEIGHT:
        return None
    if _looks_math(cleaned):
        return "$" + cleaned + "$"
    if len(cleaned) <= 16 and height <= 96 and width > height:
        return cleaned
    return None


def _ocr_candidate(width: int, height: int) -> bool:
    """判断这张图有没有可能是“公式或很短的一行字”。

    手机截图、照片、统计图动辄几百上千像素高，一律不 OCR——先看形状再花时间，
    否则一份带 28 张截图的文档要跑三分钟。
    """
    if width <= 0 or height <= 0:
        return False
    if height > OCR_MAX_HEIGHT:
        return False
    if width < height:
        return False
    if width * height > OCR_MAX_AREA:
        return False
    return True


def _save_image(asset: Any, alt: str, images_dir: Path, ctx: dict[str, Any] | None = None) -> tuple[str, str | None]:
    """写进图片缓冲区，返回 (markdown 片段, OCR 文本或 None)。"""
    media = (getattr(asset, "media_type", "") or "image/png").lower()
    ext = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/gif": ".gif",
        "image/bmp": ".bmp",
        "image/webp": ".webp",
        "image/tiff": ".tif",
        "image/svg+xml": ".svg",
        "image/x-emf": ".emf",
        "image/x-wmf": ".wmf",
    }.get(media, ".bin")
    data = bytes(asset.data)
    name = _sha1(data) + ext
    target = images_dir / name
    images_dir.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        target.write_bytes(data)

    width, height = _image_size(data)
    ocr_text = None
    budget_left = True
    if ctx is not None:
        budget_left = ctx.get("ocr_ms", 0) < OCR_TIME_BUDGET_MS and ctx.get("ocr_done", 0) < OCR_MAX_IMAGES
    if (
        media.startswith("image/")
        and ext not in (".emf", ".wmf", ".svg", ".bin")
        and budget_left
        and _ocr_candidate(width, height)
    ):
        started = _now()
        try:
            import ocr

            result = ocr.recognize(data)
            ocr_text = str(result.get("text") or "").strip()
        except Exception:
            ocr_text = None
        if ctx is not None:
            ctx["ocr_ms"] = ctx.get("ocr_ms", 0) + int((_now() - started) * 1000)
            ctx["ocr_done"] = ctx.get("ocr_done", 0) + 1
        if ocr_text:
            inline = _inline_candidate(ocr_text, width, height)
            if inline:
                return inline, ocr_text

    label = (alt or "").strip() or (ocr_text or "").strip()
    label = re.sub(r"\s+", " ", label)[:80]
    if not label:
        label = f"图片 {name}"
    return f"![{label}](images/{name})", ocr_text


# ---------------------------------------------------------------- 渲染


def _style(text: str, style: Any) -> str:
    if not text:
        return ""
    if style is None:
        return text
    out = text
    if getattr(style, "code", False):
        out = "`" + out + "`"
    if getattr(style, "bold", False):
        out = "**" + out + "**"
    if getattr(style, "italic", False):
        out = "*" + out + "*"
    if getattr(style, "strike", False):
        out = "~~" + out + "~~"
    return out


def _style_key(style: Any) -> tuple[bool, bool, bool, bool]:
    if style is None:
        return (False, False, False, False)
    return (
        bool(getattr(style, "bold", False)),
        bool(getattr(style, "italic", False)),
        bool(getattr(style, "strike", False)),
        bool(getattr(style, "code", False)),
    )


def _inlines(items: Any, ctx: dict[str, Any]) -> str:
    # 同一段文字常被拆成好几个同样式的小片段（Word 里的 run），
    # 如果逐个加粗就会写出 **甲****乙** 这种反斜杠地狱，先合并再输出。
    merged: list[Any] = []
    pending_text = ""
    pending_key = None
    for item in items or []:
        if item.kind == "text":
            key = _style_key(item.style)
            if pending_key is not None and key != pending_key:
                merged.append(("text", pending_text, pending_key))
                pending_text = ""
            pending_key = key
            pending_text += item.text or ""
            continue
        if pending_key is not None:
            merged.append(("text", pending_text, pending_key))
            pending_text = ""
            pending_key = None
        merged.append(item)
    if pending_key is not None:
        merged.append(("text", pending_text, pending_key))

    parts: list[str] = []
    for item in merged:
        if isinstance(item, tuple):
            _tag, text, key = item
            if not text:
                continue
            # 强调标记两边不能有空格，否则 **粗 ** 不会被当成加粗，先把空格挪出去。
            core = text.strip()
            if not core:
                parts.append(text)
                continue
            lead = text[: len(text) - len(text.lstrip())]
            trail = text[len(text.rstrip()) :]
            # 用 HTML 标签而不是 ** / *：中文里 `**班级：**数字媒体` 这种写法
            # 在 CommonMark 里不是强调（右界标点+字母），会原样显示成星号。
            out = core
            bold, italic, strike, code = key
            if code:
                out = "`" + out + "`"
            if bold:
                out = "<b>" + out + "</b>"
            if italic:
                out = "<i>" + out + "</i>"
            if strike:
                out = "<s>" + out + "</s>"
            parts.append(lead + out + trail)
            continue
        kind = item.kind
        if kind == "link":
            label = _inlines(item.content, ctx)
            url = item.target.value if item.target else ""
            # Word 的目录/交叉引用在 anydoc 里是“相对链接” `_Toc123`（没有 #），
            # 浏览器会把它当路径去请求，整页就被顶掉了。凡是不带斜杠、也不带
            # 扩展名的相对目标，都当成页内锚点处理——至少点了不会把文档弄丢。
            if url and not url.startswith("#") and "://" not in url:
                # 不带斜杠、不带扩展名的相对目标就是 Word 的书签名（_Toc123）。
                if "/" not in url and "." not in url:
                    url = "#" + url
            parts.append(f"[{label}]({url})")
        elif kind == "image":
            alt = (item.alt or "").strip()
            source = item.source
            if source is None or source.kind == "unavailable":
                parts.append("*（原文有一张图，没能取出来）*")
            elif source.kind == "external":
                parts.append(f"![{alt}]({source.url})")
            else:
                asset = ctx["assets"][source.asset_id]
                snippet, ocr_text = _save_image(asset, alt, ctx["images_dir"], ctx)
                ctx["images"].append(snippet)
                if ocr_text:
                    ctx["ocr_texts"].append(ocr_text)
                parts.append(snippet)
        elif kind == "math":
            parts.append("$" + (item.text or "").strip() + "$")
        elif kind == "line_break":
            parts.append("  \n")
        elif kind == "note_ref":
            parts.append(f"[^{item.note_id}]")
        elif kind == "checkbox":
            parts.append("- [x] " if item.checked else "- [ ] ")
        # anchor 之类的零宽标记直接丢掉
    return "".join(parts)


def _table(table: Any, ctx: dict[str, Any]) -> str:
    rows = []
    header_rows = max(1, int(getattr(table, "header_rows", 0) or 0))
    for grid_row in table.grid:
        cells = []
        for slot in grid_row:
            if slot.kind != "origin" or slot.cell is None:
                cells.append("")
                continue
            body = " ".join(
                _block(block, ctx).replace("\n", " ") for block in slot.cell.blocks
            ).strip()
            cells.append(body.replace("|", "\\|"))
        rows.append(cells)
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    for row in rows:
        row.extend([""] * (width - len(row)))
    header_rows = min(header_rows, len(rows))
    lines = ["| " + " | ".join(rows[0]) + " |"]
    lines.append("| " + " | ".join(["---"] * width) + " |")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _list(node: Any, ctx: dict[str, Any], depth: int = 0) -> str:
    if node is None:
        return ""
    marker = getattr(node, "marker", "bullet")
    start = int(getattr(node, "start", 1) or 1)
    lines: list[str] = []
    for index, item in enumerate(node.items or []):
        if marker == "bullet":
            prefix = "- "
        else:
            prefix = f"{start + index}. "
        pad = "  " * depth
        body_parts = []
        for block in item.blocks or []:
            if block.kind == "list":
                body_parts.append("")
                body_parts.append(_list(block.list, ctx, depth + 1))
            else:
                body_parts.append(_block(block, ctx))
        body = "\n".join(body_parts).strip("\n")
        lines.append(pad + prefix + body.replace("\n", "\n" + pad + "  ").strip())
    return "\n".join(lines)


def _block(block: Any, ctx: dict[str, Any]) -> str:
    kind = block.kind
    if kind == "heading":
        level = max(1, min(6, int(block.level or 1)))
        line = "#" * level + " " + _inlines(block.content, ctx).strip()
        anchor = re.sub(r"[^A-Za-z0-9_\-:.]", "", str(getattr(block, "anchor", "") or ""))
        if anchor:
            # Word 的交叉引用（#_Toc123456）就靠这个落点，否则点了没反应。
            return f'<a id="{anchor}"></a>\n\n{line}'
        return line
    if kind == "paragraph":
        return _inlines(block.content, ctx).strip()
    if kind == "list":
        return _list(block.list, ctx)
    if kind == "table":
        return _table(block.table, ctx)
    if kind == "block_quote":
        inner = "\n\n".join(_block(item, ctx) for item in block.blocks or [])
        return "\n".join("> " + line if line.strip() else ">" for line in inner.splitlines())
    if kind == "code_block":
        lang = (block.lang or "").strip()
        return "```" + lang + "\n" + (block.text or "") + "\n```"
    if kind == "math":
        return "$$\n" + (block.text or "") + "\n$$"
    if kind == "rule":
        return "---"
    return ""


# ---------------------------------------------------------------- 分页


def _paginate(chunks: list[str], page_chars: int) -> list[str]:
    pages: list[str] = []
    current: list[str] = []
    size = 0
    for chunk in chunks:
        text = chunk.strip("\n")
        if not text:
            continue
        if current and size + len(text) > page_chars:
            pages.append("\n\n".join(current))
            current = []
            size = 0
        current.append(text)
        size += len(text)
    if current:
        pages.append("\n\n".join(current))
    return pages or [""]


# ---------------------------------------------------------------- 入口


def prepare(source: Path, work: Path, page_chars: int, force: bool = False) -> dict[str, Any]:
    cache_path = work / "pages.json"
    stat = source.stat()
    if cache_path.is_file() and not force:
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                cached.get("version") == CACHE_VERSION
                and cached.get("source") == str(source)
                and cached.get("size") == stat.st_size
                and cached.get("mtime") == int(stat.st_mtime)
                and cached.get("page_chars") == page_chars
            ):
                return {**cached, "cached": True}
        except Exception:
            pass

    import anydoc

    started = _now()
    data = source.read_bytes()
    fmt = anydoc.format_from_bytes(data) or anydoc.format_from_extension(source.suffix) or ""
    if fmt == "pdf":
        raise RuntimeError("PDF 走另一条路（还没接），这一轮只处理 Office 文档")

    document = anydoc.to_document(data, fmt or None)
    work.mkdir(parents=True, exist_ok=True)
    images_dir = work / "images"
    # 先把所有标题锚点收集起来，链接才知道哪些该变成页内跳转。
    anchors = set()
    for block in document.blocks:
        for candidate in [block] + list(getattr(block, "blocks", None) or []):
            anchor = getattr(candidate, "anchor", None)
            if anchor:
                anchors.add(str(anchor))
    ctx: dict[str, Any] = {
        "assets": document.assets,
        "images_dir": images_dir,
        "images": [],
        "ocr_texts": [],
        "anchors": anchors,
    }

    chunks: list[str] = []
    for block in document.blocks:
        chunks.append(_block(block, ctx))
    for note in getattr(document, "notes", []) or []:
        body = "\n\n".join(_block(item, ctx) for item in note.blocks or [])
        chunks.append(f"[^{note.id}]: {body}")

    pages = _paginate(chunks, page_chars)
    _prune_images(images_dir)

    payload = {
        "ok": True,
        "version": CACHE_VERSION,
        "source": str(source),
        "format": fmt,
        "size": stat.st_size,
        "mtime": int(stat.st_mtime),
        "page_chars": page_chars,
        "pages": len(pages),
        "images": len(ctx["images"]),
        "ocr_inline": len(ctx["ocr_texts"]),
        "chars": sum(len(page) for page in pages),
        "ms": int((_now() - started) * 1000),
        "chunks": pages,
        "cached": False,
    }
    cache_path.write_text(
        json.dumps({k: v for k, v in payload.items() if k != "cached"}, ensure_ascii=False),
        encoding="utf-8",
    )
    return payload


def _prune_images(images_dir: Path) -> None:
    if not images_dir.is_dir():
        return
    files = sorted(
        (item for item in images_dir.iterdir() if item.is_file()),
        key=lambda item: item.stat().st_mtime,
    )
    for item in files[: max(0, len(files) - MAX_IMAGES)]:
        try:
            item.unlink()
        except OSError:
            pass


def write(work: Path, start: int, end: int, mode: str) -> dict[str, Any]:
    cache_path = work / "pages.json"
    if not cache_path.is_file():
        raise RuntimeError("还没有转换过这个文档，先调用 document_to_markdown 转换")
    data = json.loads(cache_path.read_text(encoding="utf-8"))
    pages: list[str] = list(data.get("chunks") or [])
    if not pages:
        raise RuntimeError("缓存里没有内容")
    start = max(1, min(int(start), len(pages)))
    end = max(start, min(int(end), len(pages)))
    body = "\n\n".join(pages[start - 1 : end])

    buffer_path = work / "doc.md"
    if mode == "replace":
        buffer_path.write_text(body + "\n", encoding="utf-8")
    else:
        existing = buffer_path.read_text(encoding="utf-8") if buffer_path.is_file() else ""
        if existing and not existing.endswith("\n"):
            existing += "\n"
        buffer_path.write_text(existing + ("\n" if existing.strip() else "") + body + "\n", encoding="utf-8")

    return {
        "ok": True,
        "buffer": str(buffer_path),
        "from": start,
        "to": end,
        "pages": len(pages),
        "next_page": end + 1 if end < len(pages) else 0,
        "chars": len(body),
    }


def main(argv: list[str] | None = None) -> int:
    # Windows 上 Python 的 stdout 默认按系统代码页（中文机器是 cp936）编码，
    # 插件按 UTF-8 读就会把中文路径读成乱码，再把这个乱码路径丢给渲染窗口。
    # 所以这里强制 UTF-8，输出永远是同一套字节。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prepare = sub.add_parser("prepare")
    p_prepare.add_argument("--file", required=True)
    p_prepare.add_argument("--work", required=True)
    p_prepare.add_argument("--page-chars", type=int, default=DEFAULT_PAGE_CHARS)
    p_prepare.add_argument("--force", action="store_true")

    p_write = sub.add_parser("write")
    p_write.add_argument("--work", required=True)
    p_write.add_argument("--start", type=int, default=1)
    p_write.add_argument("--end", type=int, default=2)
    p_write.add_argument("--mode", default="append")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "prepare":
            result = prepare(Path(args.file), Path(args.work), args.page_chars, args.force)
            result.pop("chunks", None)
        else:
            result = write(Path(args.work), args.start, args.end, args.mode)
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
