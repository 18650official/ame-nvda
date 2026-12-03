# -*- coding: utf-8 -*-
"""验证码图像工程原子操作：裁剪、缩放、通道分离、均衡、边缘、去噪、编号网格。"""

from __future__ import annotations

import base64
import io
from typing import Any

import numpy as np

try:
    import cv2
except Exception:
    cv2 = None
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont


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


COLORBLIND_MATRICES = {
    "protan": ((0.567, 0.433, 0.0), (0.558, 0.442, 0.0), (0.0, 0.242, 0.758)),
    "deutan": ((0.625, 0.375, 0.0), (0.7, 0.3, 0.0), (0.0, 0.3, 0.7)),
    "tritan": ((0.95, 0.05, 0.0), (0.0, 0.433, 0.567), (0.0, 0.475, 0.525)),
}


def colorblind(image: Image.Image, mode: str = "deutan", strength: float = 1.0) -> Image.Image:
    """色盲模拟：压低容易混在一起的颜色，让笔画和背景分开。"""
    key = str(mode or "deutan").lower()
    matrix = COLORBLIND_MATRICES.get(key)
    if matrix is None:
        raise ValueError("colorblind 的 mode 只能是 protan、deutan、tritan")
    strength = max(0.0, min(1.0, float(strength)))
    base = np.asarray(image.convert("RGB"), dtype=np.float32)
    mapped = base @ np.array(matrix, dtype=np.float32).T
    if strength < 1.0:
        mapped = base * (1.0 - strength) + mapped * strength
    return Image.fromarray(np.clip(mapped, 0, 255).astype(np.uint8), "RGB")


def contrast(image: Image.Image, factor: float = 1.3) -> Image.Image:
    """按倍数拉对比度；验证码放大后常需要 1.2-1.5。"""
    from PIL import ImageEnhance

    return ImageEnhance.Contrast(image.convert("RGB")).enhance(max(0.1, min(4.0, float(factor))))


def invert(image: Image.Image) -> Image.Image:
    if image.mode == "L":
        return Image.eval(image, lambda v: 255 - v)
    return Image.eval(image, lambda v: 255 - v)


def channel(image: Image.Image, space: str = "hsv", index: int = 0, equalize: bool = False) -> Image.Image:
    space = str(space).lower()
    if isinstance(index, str):
        names = {"r": 0, "g": 1, "b": 2, "h": 0, "s": 1, "v": 2, "l": 0, "a": 1}
        index = names.get(index.lower(), 0)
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


def quantize(image: Image.Image, colors: int = 256) -> Image.Image:
    colors = max(8, min(256, int(colors)))
    return image.convert("P", palette=Image.ADAPTIVE, colors=colors).convert("RGB")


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
    label_fmt = "[{}]"
    try:
        if font.getlength("【1】") > 0:
            label_fmt = "【{}】"
    except Exception:
        pass
    for index, box in enumerate(boxes, start=1):
        x1, y1, x2, y2 = [int(v) * scale_up for v in box[:4]]
        draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=3)
        draw.text((x1 + 4, y1 + 2), label_fmt.format(index), font=font, fill=(255, 255, 0))
    return out


def _sobel(array: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """3x3 Sobel 梯度，返回 (gx, gy)，边界按边缘复制。"""
    padded = np.pad(array.astype(np.float32), 1, mode="edge")
    gx = (
        padded[:-2, 2:]
        + 2 * padded[1:-1, 2:]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2 * padded[1:-1, :-2]
        - padded[2:, :-2]
    )
    gy = (
        padded[2:, :-2]
        + 2 * padded[2:, 1:-1]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
    )
    return gx, gy


def canny(image: Image.Image, low: int = 50, high: int = 150, sigma: float = 1.2) -> Image.Image:
    if cv2 is not None:
        arr = np.asarray(image.convert("L"))
        out = cv2.Canny(arr, int(low), int(high))
        return Image.fromarray(out)
    return _canny_numpy(image, low, high, sigma)


def _canny_numpy(image: Image.Image, low: int = 50, high: int = 150, sigma: float = 1.2) -> Image.Image:
    """Canny 边缘检测：高斯模糊、Sobel、非极大值抑制、双阈值 + 简单滞后。

    只用 numpy + Pillow。返回 L 模式图片，边缘为 255、背景为 0。
    """
    low = max(0, min(255, int(low)))
    high = max(0, min(255, int(high)))
    if high < low:
        low, high = high, low
    sigma = max(0.0, float(sigma))
    gray = image.convert("L")
    if sigma > 0:
        blurred = gray.filter(ImageFilter.GaussianBlur(radius=sigma))
    else:
        blurred = gray
    array = np.asarray(blurred, dtype=np.float32)

    gx, gy = _sobel(array)
    magnitude = np.hypot(gx, gy)
    angle = np.degrees(np.arctan2(gy, gx)) % 180.0

    padded = np.pad(magnitude, 1, mode="constant")
    center = padded[1:-1, 1:-1]
    left = padded[1:-1, :-2]
    right = padded[1:-1, 2:]
    up = padded[:-2, 1:-1]
    down = padded[2:, 1:-1]
    up_left = padded[:-2, :-2]
    down_right = padded[2:, 2:]
    up_right = padded[:-2, 2:]
    down_left = padded[2:, :-2]

    keep = np.zeros_like(magnitude, dtype=bool)
    horizontal = ((angle >= 0.0) & (angle < 22.5)) | (angle >= 157.5)
    diagonal_down = (angle >= 22.5) & (angle < 67.5)
    vertical = (angle >= 67.5) & (angle < 112.5)
    diagonal_up = (angle >= 112.5) & (angle < 157.5)
    keep |= horizontal & (center >= left) & (center >= right)
    keep |= diagonal_down & (center >= up_left) & (center >= down_right)
    keep |= vertical & (center >= up) & (center >= down)
    keep |= diagonal_up & (center >= up_right) & (center >= down_left)
    suppressed = np.where(keep, magnitude, 0.0)

    strong = suppressed >= float(high)
    weak = (suppressed >= float(low)) & ~strong
    edges = strong.copy()
    # 滞后：从强边缘出发，把 8 邻域内连通的弱边缘也点亮。
    stack = [(int(y), int(x)) for y, x in zip(*np.nonzero(strong))]
    height, width = edges.shape
    while stack:
        y, x = stack.pop()
        for dy in (-1, 0, 1):
            ny = y + dy
            if ny < 0 or ny >= height:
                continue
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nx = x + dx
                if nx < 0 or nx >= width:
                    continue
                if weak[ny, nx] and not edges[ny, nx]:
                    edges[ny, nx] = True
                    stack.append((ny, nx))
    return Image.fromarray((edges.astype(np.uint8) * 255), mode="L")


def _as_image(value: Any, name: str = "图片") -> Image.Image:
    """接受 PIL 图片或编码后的字节（PNG/JPEG 等）。"""
    if isinstance(value, Image.Image):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _open(bytes(value))
    raise TypeError(f"{name}必须是 PIL 图片或图片字节")


def _decode_b64_image(value: Any) -> Image.Image:
    """解码 data URL 或纯 base64 图片，给 OPS/侧车参数用。"""
    if isinstance(value, Image.Image):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _open(bytes(value))
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("data:"):
            text = text.split(",", 1)[-1]
        try:
            return _open(base64.b64decode(text, validate=False))
        except Exception as exc:  # noqa: BLE001
            raise ValueError("图片 base64 无法解码") from exc
    raise TypeError("图片必须是 PIL 图片、bytes 或 base64 字符串")


def _region_box(region: Any, width: int, height: int) -> tuple[int, int, int, int]:
    """把 region 解析成 (x1, y1, x2, y2) 并校验在图片内。"""
    if isinstance(region, dict):
        x1 = region.get("x1", region.get("x", 0))
        y1 = region.get("y1", region.get("y", 0))
        x2 = region.get("x2", int(x1) + int(region.get("width", width)))
        y2 = region.get("y2", int(y1) + int(region.get("height", height)))
    else:
        values = list(region)
        if len(values) != 4:
            raise ValueError("region 必须是 x1,y1,x2,y2 四个整数")
        x1, y1, x2, y2 = values
    x1, y1, x2, y2 = max(0, int(x1)), max(0, int(y1)), int(x2), int(y2)
    x2, y2 = min(int(width), x2), min(int(height), y2)
    if x2 <= x1 or y2 <= y1:
        raise ValueError("region 超出图片范围或为空")
    return x1, y1, x2, y2


def template_match(
    haystack_bytes_or_image: Any,
    needle_image_or_bytes: Any,
    region: Any = None,
) -> dict[str, Any]:
    """零均值归一化互相关（NCC）模板匹配，只用 numpy 滑窗。

    返回最佳匹配的 ``{"x": int, "y": int, "score": float}``；坐标是 haystack
    （或 region 内部坐标加 region 左上角）的像素坐标。模板比搜索区域大时报错。
    """
    haystack = _as_image(haystack_bytes_or_image, "haystack").convert("L")
    needle = _as_image(needle_image_or_bytes, "needle").convert("L")
    offset_x = offset_y = 0
    if region is not None:
        x1, y1, x2, y2 = _region_box(region, haystack.width, haystack.height)
        haystack = haystack.crop((x1, y1, x2, y2))
        offset_x, offset_y = x1, y1

    hay = np.asarray(haystack, dtype=np.float64)
    needle_array = np.asarray(needle, dtype=np.float64)
    hay_h, hay_w = hay.shape
    needle_h, needle_w = needle_array.shape
    if needle_w > hay_w or needle_h > hay_h:
        raise ValueError("模板比搜索区域大，无法匹配")
    count = float(needle_h * needle_w)

    centered = needle_array - needle_array.mean()
    needle_norm = float(np.sqrt(np.sum(centered * centered)))
    if needle_norm < 1e-6:
        raise ValueError("模板没有明暗变化，无法匹配")

    # 积分图求滑窗和、滑窗平方和，避免重复求和。
    integral = np.pad(hay.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)), mode="constant")
    integral_sq = np.pad(
        (hay * hay).cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)), mode="constant"
    )
    window_sum = (
        integral[needle_h:, needle_w:]
        - integral[:-needle_h, needle_w:]
        - integral[needle_h:, :-needle_w]
        + integral[:-needle_h, :-needle_w]
    )
    window_sum_sq = (
        integral_sq[needle_h:, needle_w:]
        - integral_sq[:-needle_h, needle_w:]
        - integral_sq[needle_h:, :-needle_w]
        + integral_sq[:-needle_h, :-needle_w]
    )
    window_mean = window_sum / count
    window_var = np.maximum(window_sum_sq - count * window_mean * window_mean, 0.0)

    windows = np.lib.stride_tricks.sliding_window_view(hay, (needle_h, needle_w))
    # needle 已经零均值，所以 sum(window * needle) 等于 sum((window-mean)*needle)。
    # optimize=False 逐元素累加，避免 optimize=True 把滑窗视图复制成超大临时数组。
    numerator = np.einsum("ijkl,kl->ij", windows, centered, optimize=False)
    denominator = np.sqrt(window_var * (needle_norm * needle_norm))
    scores = np.divide(
        numerator,
        denominator,
        out=np.zeros_like(numerator),
        where=denominator > 1e-6,
    )
    scores = np.clip(scores, -1.0, 1.0)
    best_y, best_x = np.unravel_index(int(np.argmax(scores)), scores.shape)
    return {
        "x": int(best_x) + offset_x,
        "y": int(best_y) + offset_y,
        "score": float(scores[best_y, best_x]),
    }


def candidates(image: Image.Image, max_n: int = 6, min_area: float = 0.0008, max_area: float = 0.12):
    if cv2 is None:
        raise RuntimeError("需要 OpenCV 才能生成候选")
    arr = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 40, 120)
    kernel = np.ones((5, 5), np.uint8)
    grown = cv2.dilate(edges, kernel, iterations=2)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(grown, 8)
    height, width = gray.shape
    total = float(height * width)
    boxes = []
    for index in range(1, count):
        x, y, w, h, area = [int(v) for v in stats[index]]
        if w < 12 or h < 12:
            continue
        ratio = area / total
        if ratio < min_area or ratio > max_area:
            continue
        aspect = w / float(h)
        if aspect < 0.4 or aspect > 2.5:
            continue
        boxes.append((x, y, w, h, area))
    boxes.sort(key=lambda b: -b[4])
    boxes = boxes[: max(1, int(max_n))]
    tiles = []
    for n, (x, y, w, h, _area) in enumerate(boxes, start=1):
        pad = 4
        crop = image.crop((max(0, x - pad), max(0, y - pad), min(width, x + w + pad), min(height, y + h + pad)))
        crop = crop.resize((180, 180), Image.LANCZOS)
        canvas = Image.new("RGB", (200, 220), (255, 255, 255))
        canvas.paste(crop, (10, 30))
        draw = ImageDraw.Draw(canvas)
        draw.rectangle([0, 0, 199, 219], outline=(255, 0, 0), width=3)
        draw.text((8, 4), "[{}]".format(n), font=_font(24), fill=(255, 0, 0))
        tiles.append(canvas)
    if not tiles:
        return image, []
    cols = min(3, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 200, rows * 220), (255, 255, 255))
    for i, tile in enumerate(tiles):
        sheet.paste(tile, ((i % cols) * 200, (i // cols) * 220))
    return sheet, boxes


def montage(
    images: list[bytes],
    labels: list[str] | None = None,
    cols: int | None = None,
    height: int = 240,
) -> Image.Image:
    """把多张图缩到同一高度，排成带标签的网格（标签用红字）。"""
    if not images:
        raise ValueError("montage 至少需要一张图片")
    height = max(1, int(height))
    items: list[Image.Image] = []
    for value in images:
        image = _as_image(value).convert("RGB")
        if image.height <= 0 or image.width <= 0:
            raise ValueError("montage 图片尺寸无效")
        new_width = max(1, int(round(image.width * height / image.height)))
        items.append(image.resize((new_width, height), Image.LANCZOS))

    total = len(items)
    if cols is None:
        cols = max(1, int(np.ceil(np.sqrt(total))))
    cols = max(1, min(total, int(cols)))
    rows = int(np.ceil(total / cols))
    cell_width = max(image.width for image in items)
    has_labels = bool(labels)
    label_texts = ["" for _ in items]
    if has_labels:
        label_texts = [str(labels[index]) if index < len(labels) else "" for index in range(total)]
    label_height = 24 if has_labels else 0
    cell_height = height + label_height

    canvas = Image.new("RGB", (cols * cell_width, rows * cell_height), (28, 28, 28))
    draw = ImageDraw.Draw(canvas)
    font = _font(max(12, min(18, label_height - 6))) if label_height else None
    for index, image in enumerate(items):
        row, col = divmod(index, cols)
        cell_x = col * cell_width
        cell_y = row * cell_height
        if has_labels:
            draw.rectangle(
                [cell_x, cell_y, cell_x + cell_width - 1, cell_y + label_height - 1],
                fill=(18, 18, 18),
            )
            if label_texts[index] and font is not None:
                draw.text((cell_x + 5, cell_y + 3), label_texts[index], font=font, fill=(255, 40, 40))
        paste_x = cell_x + (cell_width - image.width) // 2
        paste_y = cell_y + label_height + (height - image.height) // 2
        canvas.paste(image, (paste_x, paste_y))
    return canvas


def _parse_color(color: Any) -> tuple[int, int, int]:
    if color is None:
        return (255, 0, 0)
    if isinstance(color, str):
        try:
            return tuple(int(v) for v in ImageColor.getrgb(color)[:3])  # type: ignore[return-value]
        except Exception as exc:  # noqa: BLE001
            raise ValueError("颜色无法识别：" + color) from exc
    if isinstance(color, (list, tuple)) and len(color) >= 3:
        return tuple(max(0, min(255, int(v))) for v in color[:3])  # type: ignore[return-value]
    raise ValueError("颜色必须是 RGB 三元组或颜色名")


def overlay_boxes(
    image: Image.Image,
    boxes: list[list[int]],
    color: Any = (255, 0, 0),
    labels: list[str] | None = None,
) -> Image.Image:
    """在图片上画矩形和标签，不缩放图片。

    只在矩形内部合成，保证框外的像素完全不变（标签超出框时会被裁掉）。
    """
    if not boxes:
        return image.convert("RGB")
    rgb = image.convert("RGB")
    width, height = rgb.width, rgb.height
    rgb_color = _parse_color(color)
    label_texts = [str(labels[index]) if labels is not None and index < len(labels) else "" for index in range(len(boxes))]
    overlay = rgb.copy()
    draw = ImageDraw.Draw(overlay)
    mask = Image.new("L", (width, height), 0)
    mask_draw = ImageDraw.Draw(mask)
    font = _font(15)
    for index, box in enumerate(boxes):
        values = list(box)
        if len(values) < 4:
            raise ValueError("每个框必须包含 x1,y1,x2,y2")
        x1, y1, x2, y2 = (int(v) for v in values[:4])
        x1, x2 = sorted((max(0, min(width - 1, x1)), max(0, min(width - 1, x2))))
        y1, y2 = sorted((max(0, min(height - 1, y1)), max(0, min(height - 1, y2))))
        if x2 <= x1 or y2 <= y1:
            continue
        draw.rectangle([x1, y1, x2, y2], outline=rgb_color, width=2)
        mask_draw.rectangle([x1, y1, x2, y2], fill=255)
        if label_texts[index]:
            draw.text((x1 + 3, y1 + 2), label_texts[index], font=font, fill=rgb_color)
    return Image.composite(overlay, rgb, mask)


def _ops_montage(image: Image.Image, params: dict[str, Any]) -> Image.Image:
    values = params.get("images") or []
    items: list[Any] = [_decode_b64_image(value) for value in values]
    if params.get("include_current") or not items:
        items.insert(0, image)
    labels = params.get("labels")
    if labels is not None:
        labels = [str(value) for value in labels]
        if len(labels) == len(items) - 1 and params.get("include_current"):
            labels.insert(0, "now")
    return montage(
        items,
        labels,
        params.get("cols"),
        params.get("height", 240),
    )


def _ops_template_match(image: Image.Image, params: dict[str, Any]) -> dict[str, Any]:
    needle = params.get("needle")
    if needle is None:
        needle = params.get("needle_b64", params.get("template", params.get("template_b64")))
    if needle is None:
        raise ValueError("template_match 需要 needle 或 needle_b64 参数")
    return template_match(image, _decode_b64_image(needle), params.get("region"))


def _ops_crop(image: Image.Image, params: dict[str, Any]) -> Image.Image:
    """crop 同时接受 x1,y1,x2,y2、x,y,width,height 和嵌套的 region。

    以前这里直接取 p["x1"]，模型按 x/y/width/height 传就会抛 KeyError: 'x1'，
    报错信息里看不出到底缺什么。
    """
    region = params.get("region", params)
    if isinstance(region, dict) and not any(
        key in region for key in ("x1", "x2", "x", "y", "width", "height")
    ):
        raise ValueError("crop 需要 x1,y1,x2,y2 或 x,y,width,height")
    x1, y1, x2, y2 = _region_box(region, image.width, image.height)
    return crop(image, x1, y1, x2, y2)


def _ops_candidates(image: Image.Image, params: dict[str, Any]) -> tuple[Image.Image, dict[str, Any]]:
    """返回候选对照图，同时把候选框回传，否则编号只看得见、点不到。

    注意 cv2 的 stats 是 (x, y, w, h)，这里统一转成 som_boxes/mark 要的
    (x1, y1, x2, y2)，不然编号框会画偏、点击坐标也会错。
    """
    sheet, boxes = candidates(image, int(params.get("max_n", 6)))
    rects = []
    for box in boxes:
        x, y, w, h = [int(v) for v in box[:4]]
        rects.append([x, y, x + w, y + h])
    return sheet, {"boxes": rects}


OPS = {
    "crop": _ops_crop,
    "scale": lambda img, p: scale(img, p.get("factor", 1.0), p.get("height", 0)),
    "gray": lambda img, p: to_gray(img),
    "invert": lambda img, p: invert(img),
    "channel": lambda img, p: channel(img, p.get("space") or ("rgb" if p.get("channel") in ("r","g","b") else "hsv"), p.get("index", p.get("channel", 0)), p.get("equalize", False)),
    "equalize": lambda img, p: equalize_image(img),
    "edges": lambda img, p: edges(img, p.get("mode", "sobel"), p.get("threshold", 0)),
    "denoise": lambda img, p: denoise(img, p.get("size", 3)),
    "threshold": lambda img, p: threshold(img, p.get("value", 128)),
    "quantize": lambda img, p: quantize(img, p.get("colors", 256)),
    "colorblind": lambda img, p: colorblind(img, p.get("mode", "deutan"), p.get("strength", 1.0)),
    "contrast": lambda img, p: contrast(img, p.get("factor", 1.3)),
    "som_grid": lambda img, p: som_grid(img, p.get("rows", 3), p.get("cols", 3), p.get("scale_up", 2)),
    "candidates": _ops_candidates,
    "som_boxes": lambda img, p: som_boxes(img, p.get("boxes", []), p.get("scale_up", 2)),
    "canny": lambda img, p: canny(img, p.get("low", 50), p.get("high", 150), p.get("sigma", 1.2)),
    "template_match": _ops_template_match,
    "montage": _ops_montage,
    "overlay_boxes": lambda img, p: overlay_boxes(
        img,
        p.get("boxes", []),
        p.get("color", (255, 0, 0)),
        p.get("labels"),
    ),
}


def apply(data: bytes, ops: list[dict[str, Any]]) -> tuple[bytes, dict[str, Any]]:
    image = _open(data)
    applied = []
    results: list[dict[str, Any]] = []
    for op in ops or []:
        name = str(op.get("op", "")).strip()
        if name not in OPS:
            raise ValueError("不支持的图像操作：" + name)
        output = OPS[name](image, op)
        applied.append(name)
        if isinstance(output, tuple) and len(output) == 2 and isinstance(output[1], dict):
            # 既产生新图、又带回数据（例如 candidates 的候选框坐标）。
            image, extra = output
            results.append({"op": name, **extra})
            continue
        if isinstance(output, dict):
            # 分析型操作（例如 template_match）不产生新图，把结果放进 meta。
            results.append({"op": name, **output})
            continue
        image = output
    meta: dict[str, Any] = {"width": image.width, "height": image.height, "ops": applied}
    if results:
        meta["results"] = results
    return _dump(image), meta
