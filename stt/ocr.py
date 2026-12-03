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
    try:
        import ddddocr

        started = time.monotonic()
        _ENGINE = ddddocr.DdddOcr(show_ad=False)
        _LOAD_MS = int((time.monotonic() - started) * 1000)
        return _LOAD_MS
    except Exception:
        pass
    from rapidocr_onnxruntime import RapidOCR

    started = time.monotonic()
    _ENGINE = RapidOCR()
    _LOAD_MS = int((time.monotonic() - started) * 1000)
    return _LOAD_MS


def recognize(data: bytes) -> dict[str, Any]:
    from PIL import Image, ImageOps

    global _ENGINE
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
    if hasattr(_ENGINE, "classification"):
        text = _ENGINE.classification(data)
        return {"text": str(text), "items": [], "load_ms": _LOAD_MS, "ms": int((time.monotonic() - started) * 1000)}
    for variant in variants:
        result, _elapse = _ENGINE(variant)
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
