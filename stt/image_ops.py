# -*- coding: utf-8 -*-
"""验证码图像工程原子操作：裁剪、缩放、通道分离、均衡、边缘、去噪、编号网格。"""

from __future__ import annotations

import io
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    return image


def _dump(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.convert("RGB").save(out, format="JPEG", quality=88)
    return out.getvalue()


def crop(image: Image.Image, x1: int, y1: int, x2: int, y2: int) -> Image.Image:
    x1, y1 = max(0, int(x1)), max(0, int(y1))
    x2, y2 = min(image.width, int(x2)), min(image.height, int(y2))
    if x2 <= x1 or y2 <= y1:
        raise ValueError("裁剪区域为空")
    return image.crop((x1, y1, x2, y2))


def scale(image: Image.Image, factor: float = 1.0, height: int = 0) -> Image.Image:
    if height:
        factor = height / image.height
    factor = max(0.1, min(4.0, float(factor)))
    if abs(factor - 1.0) < 0.01:
        return image
    return image.resize(
        (max(1, int(image.width * factor)), max(1, int(image.height * factor))),
        Image.LANCZOS,
    )


def to_gray(image: Image.Image) -> Image.Image:
    return image.convert("L")


def invert(image: Image.Image) -> Image.Image:
    if image.mode == "L":
        return Image.eval(image, lambda v: 255 - v)
    return Image.eval(image, lambda v: 255 - v)


def channel(image: Image.Image, space: str = "hsv", index: int = 0, equalize: bool = False) -> Image.Image:
    space = str(space).lower()
    mode = {"hsv": "HSV", "lab": "LAB", "rgb": "RGB"}.get(space)
    if not mode:
        raise ValueError("space 只能是 hsv、lab、rgb")
    bands = image.convert(mode).split()
    index = max(0, min(len(bands) - 1, int(index)))
    out = bands[index].convert("L")
    if equalize:
        out = equalize_image(out)
    return out


def equalize_image(image: Image.Image) -> Image.Image:
    array = np.asarray(image.convert("L"), dtype=np.uint8)
    hist, _ = np.histogram(array, bins=256, range=(0, 256))
    cdf = hist.cumsum()
    if cdf[-1] == 0:
        return image
    lut = ((cdf - cdf.min()) * 255 / max(1, cdf[-1] - cdf.min())).astype(np.uint8)
    return Image.fromarray(lut[array])


def edges(image: Image.Image, mode: str = "sobel", threshold: int = 0) -> Image.Image:
    array = np.asarray(image.convert("L"), dtype=np.float32)
    mode = str(mode).lower()
    if mode == "sobel":
        kx = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float32)
        ky = kx.T
    else:
        kx = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float32)
        ky = kx.T
    padded = np.pad(array, 1, mode="edge")
    gx = np.zeros_like(array)
    gy = np.zeros_like(array)
    for y in range(array.shape[0]):
        for x in range(array.shape[1]):
            window = padded[y : y + 3, x : x + 3]
            gx[y, x] = float((window * kx).sum())
            gy[y, x] = float((window * ky).sum())
    magnitude = np.hypot(gx, gy)
    magnitude = np.clip(magnitude, 0, 255)
    if threshold:
        magnitude = np.where(magnitude >= threshold, 255, 0)
    return Image.fromarray(magnitude.astype(np.uint8))


def denoise(image: Image.Image, size: int = 3) -> Image.Image:
    size = max(3, int(size) | 1)
    if size > 9:
        size = 9
    return image.filter(__import__("PIL.ImageFilter", fromlist=["MedianFilter"]).MedianFilter(size))


def threshold(image: Image.Image, value: int = 128) -> Image.Image:
    gray = image.convert("L")
    return gray.point(lambda v: 255 if v >= int(value) else 0)


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def som_grid(image: Image.Image, rows: int, cols: int, scale_up: int = 2) -> Image.Image:
    rows, cols = max(1, int(rows)), max(1, int(cols))
    if scale_up > 1:
        image = image.resize(
            (image.width * scale_up, image.height * scale_up), Image.LANCZOS
        )
    out = image.copy()
    draw = ImageDraw.Draw(out)
    width = out.width / cols
    height = out.height / rows
    font = _font(max(14, int(min(width, height) * 0.45)))
    number = 1
    for row in range(rows):
        for col in range(cols):
            x1, y1 = int(col * width), int(row * height)
            x2, y2 = int((col + 1) * width) - 1, int((row + 1) * height) - 1
            draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=3)
            text = str(number)
            tx = x1 + 6
            ty = y1 + 4
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                draw.text((tx + dx, ty + dy), text, font=font, fill=(255, 255, 255))
            draw.text((tx, ty), text, font=font, fill=(255, 0, 0))
            number += 1
    return out


def som_boxes(image: Image.Image, boxes: list[list[int]], scale_up: int = 2) -> Image.Image:
    if scale_up > 1:
        image = image.resize(
            (image.width * scale_up, image.height * scale_up), Image.LANCZOS
        )
    out = image.copy()
    draw = ImageDraw.Draw(out)
    font = _font(20)
    for index, box in enumerate(boxes, start=1):
        x1, y1, x2, y2 = [int(v) * scale_up for v in box[:4]]
        draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=3)
        draw.text((x1 + 4, y1 + 2), str(index), font=font, fill=(255, 255, 0))
    return out


OPS = {
    "crop": lambda img, p: crop(img, p["x1"], p["y1"], p["x2"], p["y2"]),
    "scale": lambda img, p: scale(img, p.get("factor", 1.0), p.get("height", 0)),
    "gray": lambda img, p: to_gray(img),
    "invert": lambda img, p: invert(img),
    "channel": lambda img, p: channel(img, p.get("space", "hsv"), p.get("index", 0), p.get("equalize", False)),
    "equalize": lambda img, p: equalize_image(img),
    "edges": lambda img, p: edges(img, p.get("mode", "sobel"), p.get("threshold", 0)),
    "denoise": lambda img, p: denoise(img, p.get("size", 3)),
    "threshold": lambda img, p: threshold(img, p.get("value", 128)),
    "som_grid": lambda img, p: som_grid(img, p.get("rows", 3), p.get("cols", 3), p.get("scale_up", 2)),
    "som_boxes": lambda img, p: som_boxes(img, p.get("boxes", []), p.get("scale_up", 2)),
}


def apply(data: bytes, ops: list[dict[str, Any]]) -> tuple[bytes, dict[str, Any]]:
    image = _open(data)
    applied = []
    for op in ops or []:
        name = str(op.get("op", "")).strip()
        if name not in OPS:
            raise ValueError("不支持的图像操作：" + name)
        image = OPS[name](image, op)
        applied.append(name)
    return _dump(image), {"width": image.width, "height": image.height, "ops": applied}
