# -*- coding: utf-8 -*-
"""本地 CPU OCR：RapidOCR（ONNX Runtime），首次加载可能较慢，之后常驻内存。"""

from __future__ import annotations

import io
import time
from typing import Any

_ENGINE = None
_LOAD_MS = 0


def warm() -> int:
    global _ENGINE, _LOAD_MS
    if _ENGINE is not None:
        return _LOAD_MS
    from rapidocr_onnxruntime import RapidOCR

    started = time.monotonic()
    _ENGINE = RapidOCR()
    _LOAD_MS = int((time.monotonic() - started) * 1000)
    return _LOAD_MS


def recognize(data: bytes) -> dict[str, Any]:
    from PIL import Image, ImageOps
    if _ENGINE is None:
        warm()
    image = Image.open(io.BytesIO(data)).convert("RGB")
    if image.width < 600:
        factor = 600 / image.width
        image = image.resize((int(image.width * factor), int(image.height * factor)), Image.LANCZOS)
    import cv2
    import numpy as np

    arr = np.asarray(image)
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    variants = [ImageOps.grayscale(image).convert("RGB")]
    eq = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    variants.append(Image.fromarray(eq).convert("RGB"))
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    binary = cv2.medianBlur(binary, 3)
    variants.append(Image.fromarray(binary).convert("RGB"))
    best = ("", [], 0.0)
    started = time.monotonic()
    for variant in variants:
        result, _elapse = _ENGINE(variant)
        items = []
        for row in result or []:
            box, text, score = row[0], row[1], float(row[2])
            items.append({"text": text, "score": round(score, 3), "box": box})
        value = sum(item["score"] * len(item["text"]) for item in items)
        if value > best[2]:
            best = ("".join(item["text"] for item in items), items, value)
    # 整张图被转过（横排变竖排）时检测器会读空，补三次直角旋转再比一次。
    if len(best[0].strip()) < 2:
        for angle in (90, 180, 270):
            rotated = variants[0].rotate(angle, expand=True)
            result, _elapse = _ENGINE(rotated)
            items = []
            for row in result or []:
                box, text, score = row[0], row[1], float(row[2])
                items.append({"text": text, "score": round(score, 3), "box": box})
            value = sum(item["score"] * len(item["text"]) for item in items)
            if value > best[2]:
                best = ("".join(item["text"] for item in items), items, value)
    elapsed = int((time.monotonic() - started) * 1000)
    return {
        "text": best[0],
        "items": best[1],
        "load_ms": _LOAD_MS,
        "ms": elapsed,
    }


def info() -> dict[str, Any]:
    return {"loaded": _ENGINE is not None, "load_ms": _LOAD_MS}


def _ink_mask(gray: Any) -> Any:
    """返回白字黑底的二值图：先按边框判断极性，再反转成字是白色。"""
    import cv2
    import numpy as np

    eq = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    _, mask = cv2.threshold(eq, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    height, width = mask.shape
    border = max(1, int(min(height, width) * 0.08))
    edge = np.concatenate(
        [
            mask[:border].ravel(),
            mask[-border:].ravel(),
            mask[:, :border].ravel(),
            mask[:, -border:].ravel(),
        ]
    )
    inner = mask[border : max(border + 1, height - border), border : max(border + 1, width - border)]
    if edge.mean() > inner.mean():
        mask = 255 - mask
    return cv2.medianBlur(mask, 3)


def _cell_boxes(mask: Any, count: int) -> list[tuple[int, int, int, int]]:
    """按等宽格切分字符，返回原图坐标 (x1,y1,x2,y2)。

    验证码的字符间距基本均匀，等宽切分比投影更稳：噪声会把投影连成一片，
    投影法容易切出互相重叠的大块，反而把相邻字符带进来。
    """
    import numpy as np

    height, width = mask.shape
    count = max(1, min(8, int(count)))
    ink = mask > 0
    columns = np.where(ink.sum(axis=0) > max(1, int(height * 0.02)))[0]
    rows = np.where(ink.sum(axis=1) > max(1, int(width * 0.02)))[0]
    left = int(columns[0]) if columns.size else 0
    right = int(columns[-1]) + 1 if columns.size else width
    top = int(rows[0]) if rows.size else 0
    bottom = int(rows[-1]) + 1 if rows.size else height
    if right - left < count * 4:
        left, right = 0, width
    span = max(count, right - left)
    boxes: list[tuple[int, int, int, int]] = []
    for index in range(count):
        x1 = left + int(span * index / count)
        x2 = left + int(span * (index + 1) / count)
        margin = max(1, int((x2 - x1) * 0.06))
        bx1 = max(0, x1 - margin)
        bx2 = min(width, x2 + margin)
        band = ink[:, x1:x2]
        band_rows = band.sum(axis=1)
        if band_rows.size and band_rows.max() > 0:
            keep = np.where(band_rows > max(2, int(band_rows.max() * 0.3)))[0]
        else:
            keep = np.empty(0, dtype=int)
        if keep.size:
            by1 = max(0, int(keep[0]) - margin)
            by2 = min(height, int(keep[-1]) + margin + 1)
        else:
            by1, by2 = top, bottom
        boxes.append((bx1, by1, bx2, by2))
    return boxes


def _pad(image: Any, ratio: float = 0.18) -> Any:
    from PIL import ImageOps

    width, height = image.size
    border = max(6, int(max(width, height) * ratio))
    corner = image.getpixel((0, 0))
    return ImageOps.expand(image, border=border, fill=corner)


def _run_engine(engine: Any, image: Any) -> list[tuple[str, float]]:
    """跑一次识别，返回（文本, 置信度）列表；引擎报错就当没有结果。"""
    texts: list[tuple[str, float]] = []
    try:
        result, _elapse = engine(image)
    except Exception:
        return texts
    for row in result or []:
        text = str(row[1]).strip()
        score = float(row[2])
        if text and len(text) <= 2 and score >= 0.3:
            texts.append((text, score))
    return texts


def _read_cell(engine: Any, cell: Any, deadline: float = 0.0) -> dict[str, Any]:
    """逐字识别：正反两种极性 + 逐级加大的旋转角。

    验证码每个字经常被单独旋转，固定 0 度会把 F 读成 7、H 读成 E。
    先试 0 度，够确定（>=0.85）就收手；不够才试 ±20 度，再不够才 ±40 度，
    并且受 deadline 约束，避免一个码把整轮时间耗光。
    """
    import time

    from PIL import Image, ImageOps

    candidates: list[dict[str, Any]] = []
    best_score = 0.0
    rounds = ((0,), (-20, 20), (-40, 40))
    for round_index, angles in enumerate(rounds):
        if round_index and (best_score >= 0.85 or (deadline and time.monotonic() > deadline)):
            break
        for base in (cell, ImageOps.invert(cell)):
            for angle in angles:
                image = base
                if angle:
                    corner = image.getpixel((0, 0))
                    image = image.rotate(
                        angle, resample=Image.BICUBIC, expand=True, fillcolor=corner
                    )
                if image.width < 24 or image.height < 24:
                    image = image.resize(
                        (max(24, image.width * 3), max(24, image.height * 3)), Image.LANCZOS
                    )
                for text, score in _run_engine(engine, _pad(image)):
                    candidates.append({"text": text, "score": round(score, 3)})
                    best_score = max(best_score, score)
    if not candidates:
        return {"text": "", "score": 0.0, "alts": []}
    best = max(candidates, key=lambda item: item["score"])
    alts = []
    for item in sorted(candidates, key=lambda item: item["score"], reverse=True):
        if item["text"] != best["text"] and item["text"] not in [alt["text"] for alt in alts]:
            alts.append(item)
    return {"text": best["text"], "score": best["score"], "alts": alts[:3]}


def recognize_cells(
    data: bytes,
    count: int | None = None,
    cells: list[list[int]] | None = None,
) -> dict[str, Any]:
    """逐字 OCR：按投影切分（或使用调用方给的格子），每个字符单独识别，供交叉验证。"""
    import io
    import time

    import numpy as np
    from PIL import Image
    if _ENGINE is None:
        warm()
    started = time.monotonic()
    image = Image.open(io.BytesIO(data)).convert("RGB")
    gray = np.asarray(image.convert("L"))
    mask = _ink_mask(gray)
    if cells:
        boxes = []
        for cell in cells:
            if not isinstance(cell, (list, tuple)) or len(cell) != 4:
                continue
            x1, y1, x2, y2 = [int(value) for value in cell]
            x1, x2 = sorted((max(0, x1), min(image.width, x2)))
            y1, y2 = sorted((max(0, y1), min(image.height, y2)))
            if x2 - x1 >= 4 and y2 - y1 >= 4:
                boxes.append((x1, y1, x2, y2))
        if not boxes:
            boxes = _cell_boxes(mask, int(count or 4))
    else:
        boxes = _cell_boxes(mask, int(count or 4))
    results = []
    deadline = started + 10.0
    for index, box in enumerate(boxes, start=1):
        cell = image.crop(box)
        minutes = 200.0 / max(1, cell.height)
        if minutes > 1:
            cell = cell.resize((max(8, int(cell.width * minutes)), 200), Image.LANCZOS)
        reading = _read_cell(_ENGINE, cell, deadline=deadline)
        results.append({"i": index, "box": list(box), **reading})
    text = "".join(item["text"] for item in results)
    elapsed = int((time.monotonic() - started) * 1000)
    return {"text": text, "cells": results, "ms": elapsed, "load_ms": _LOAD_MS}
