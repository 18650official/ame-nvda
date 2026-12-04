"""验证"整屏缩图是不是把验证码读废了"的实验（开发用）。

背景：`capture_scene` 会把整屏从 1937x1097 缩到高 720（0.656 倍），
验证码那块裁出来只剩 90x44，每个字约 20 像素高；之后 read_captcha 再放大 5 倍，
但放大只是插值。这个脚本用同一批合成验证码对比两条路：

  A 现状：先缩到 0.656，裁出来，再放大 5 倍
  B 原生：不缩放，裁出来，再放大 4 倍

如果 B 明显更准，就说明"缩放导致丢字"是事实，值得做原生分辨率抓取。

用法：
    python tools/captcha_resolution_probe.py [样本数]
"""

from __future__ import annotations

import io
import json
import os
import random
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "stt"))
sys.path.insert(0, str(ROOT / "tools"))

import image_ops  # noqa: E402
from captcha_probe import PROMPT, call, settings  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

CONFIG = Path(os.environ["APPDATA"]) / "NVDA" / "ale-ai" / "config.json"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXY3467"
NATIVE_W, NATIVE_H = 137, 67  # 屏幕上真实的验证码尺寸
SCALE = 720 / 1097  # capture_scene 的缩放比


def settings_for_probe() -> tuple[str, str, str]:
    api: dict[str, str] = {}
    if CONFIG.is_file():
        api = json.loads(CONFIG.read_text(encoding="utf-8")).get("api") or {}
    key = api.get("api_key") or os.environ.get("DEEPSEEK_API_KEY", "")
    base = (api.get("base_url") or "https://api.deepseek.com/v1").rstrip("/")
    vision = api.get("vision_model") or "deepseek-chat"
    return key, base, vision


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arialbd.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)
        except Exception:
            continue
    return ImageFont.load_default()


def _wave(image: Image.Image, amp: float, period: float, phase: float) -> Image.Image:
    """按行做正弦位移，模拟验证码那种扭曲：直线被拱弯，直角被拖斜。"""
    width, height = image.size
    out = Image.new(image.mode, (width, height))
    for y in range(height):
        offset = int(round(amp * __import__("math").sin(2 * 3.1415926 * y / period + phase)))
        out.paste(image.crop((0, y, width, y + 1)), (offset, y))
    return out


def make_native(code: str, seed: int, level: int = 2) -> bytes:
    """画一块和实测那种差不多的验证码：暗底色、强噪声、字互相重叠、每个字单独扭曲。

    level 用来配难度：1 是干净的，2/3 逐级加大模糊、压紧字距、压低对比。
    只有 level 2/3 能让"现状路径"复现真实的误读（F→7、H→E），实验才有意义。
    """
    random.seed(seed)
    font_size = {1: 26, 2: 22, 3: 20}[level]
    spacing = {1: 0.90, 2: 0.80, 3: 0.74}[level]
    blur = {1: 0.9, 2: 1.5, 3: 1.9}[level]
    ink = {1: 206, 2: 188, 3: 176}[level]
    image = Image.new("RGB", (NATIVE_W, NATIVE_H), (118, 122, 52))
    draw = ImageDraw.Draw(image)
    for _ in range(160 + level * 120):
        x, y = random.randint(0, NATIVE_W - 1), random.randint(0, NATIVE_H - 1)
        tone = random.randint(70, 190)
        draw.point((x, y), fill=(tone, tone, random.randint(40, 110)))
    for _ in range(3 + level):
        draw.line(
            (random.randint(0, NATIVE_W), random.randint(0, NATIVE_H),
             random.randint(0, NATIVE_W), random.randint(0, NATIVE_H)),
            fill=(random.randint(120, 170),) * 3, width=1,
        )
    font = _font(font_size)
    step = NATIVE_W / 4 * spacing
    for index, char in enumerate(code):
        glyph = Image.new("RGBA", (46, 44), (0, 0, 0, 0))
        ImageDraw.Draw(glyph).text(
            (6, 0), char, font=font, fill=(ink, ink, ink - 10, 255)
        )
        glyph = glyph.rotate(random.uniform(-22, 22), resample=Image.BICUBIC)
        glyph = _wave(
            glyph,
            random.uniform(1.0, 1.4 + level * 0.5),
            random.uniform(16, 30),
            random.uniform(0, 6),
        )
        x = int(step * index + random.randint(0, 6))
        image.paste(glyph, (x, 13 + random.randint(-2, 2)), glyph)
    image = image.filter(ImageFilter.GaussianBlur(blur))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()


def path_a(native: bytes) -> bytes:
    """现状：整屏缩到 0.656，裁验证码，再放大 5 倍。"""
    image = Image.open(io.BytesIO(native)).convert("RGB")
    small = image.resize((round(image.width * SCALE), round(image.height * SCALE)), Image.LANCZOS)
    buffer = io.BytesIO()
    small.save(buffer, format="JPEG", quality=88)
    out, _meta = image_ops.apply(
        buffer.getvalue(),
        [{"op": "colorblind", "mode": "deutan"},
         {"op": "scale", "factor": 2.0}, {"op": "scale", "factor": 2.5},
         {"op": "contrast", "factor": 1.3}],
    )
    return out


def path_b(native: bytes) -> bytes:
    """原生：不缩放，直接放大 4 倍。"""
    out, _meta = image_ops.apply(
        native,
        [{"op": "scale", "factor": 4.0}, {"op": "contrast", "factor": 1.3}],
    )
    return out


def read(key: str, base: str, model: str, jpeg: bytes) -> str:
    data = call(key, base, model, jpeg)
    message = ((data.get("choices") or [{}])[0].get("message") or {})
    raw = str(message.get("content") or "")
    return "".join(ch for ch in raw.upper() if ch.isalnum())[:6]


def main() -> int:
    samples = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    key, base, model = settings_for_probe()
    if not key:
        print("没有 API Key")
        return 1
    exact = {"A": 0, "B": 0}
    chars = {"A": 0, "B": 0}
    total = 0
    for index in range(samples):
        random.seed(index * 17 + 5)
        code = "".join(random.choice(ALPHABET) for _ in range(4))
        native = make_native(code, index * 31 + 7)
        got_a = read(key, base, model, path_a(native))
        got_b = read(key, base, model, path_b(native))
        total += 4
        exact["A"] += int(got_a == code)
        exact["B"] += int(got_b == code)
        for pos in range(4):
            chars["A"] += int(pos < len(got_a) and got_a[pos] == code[pos])
            chars["B"] += int(pos < len(got_b) and got_b[pos] == code[pos])
        print(f"{index + 1:>2}. 正确 {code}   A(缩放) {got_a:<6} B(原生) {got_b:<6}")
    print()
    print(f"整串全对： A {exact['A']}/{samples}   B {exact['B']}/{samples}")
    print(f"单字准确率：A {chars['A'] / total:.0%}   B {chars['B'] / total:.0%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
