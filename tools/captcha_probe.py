"""验证码识别的离线体检工具（开发用，不随插件发布）。

做三件事：
1. 用一张已知内容的合成验证码图，检查 read_captcha 用的视觉模型到底能不能看见图；
2. 打印每次请求的 finish_reason / usage / 有没有 reasoning_content（即是否在 think）；
3. 把 read_captcha 实际会发给模型的几路变体图存下来，肉眼确认图像工程没把图弄坏。

用法：
    python tools/captcha_probe.py            # 只测配置里的两个模型
    python tools/captcha_probe.py --dump DIR # 同时把变体图写到 DIR
"""

from __future__ import annotations

import base64
import io
import json
import os
import random
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "stt"))

import image_ops  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

CONFIG = Path(os.environ["APPDATA"]) / "NVDA" / "ale-ai" / "config.json"
DEFAULT_BASE = "https://api.deepseek.com/v1"
PROMPT = (
    "图中的验证码由大写字母和数字组成，不区分大小写。"
    "逐位读出，注意区分 Y 和 X、D 和 0。只回答字符，不要解释。"
)
EXPECTED = "K7Q2"


def settings() -> tuple[str, str, str]:
    api: dict[str, str] = {}
    if CONFIG.is_file():
        api = (json.loads(CONFIG.read_text(encoding="utf-8")).get("api") or {})
    key = api.get("api_key") or os.environ.get("DEEPSEEK_API_KEY", "")
    base = (api.get("base_url") or DEFAULT_BASE).rstrip("/")
    model = api.get("model") or "deepseek-flash"
    vision = api.get("vision_model") or "deepseek-chat"
    return key, base, f"{vision}|{model}"


def make_captcha() -> bytes:
    """合成一张 K7Q2：灰底、字符有轻微倾斜和噪点，接近 B 站那种干扰度。"""
    random.seed(7)
    width, height = 240, 90
    image = Image.new("RGB", (width, height), (238, 236, 232))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 46)
    except Exception:
        font = ImageFont.load_default()
    for _ in range(6):
        draw.line(
            (random.randint(0, width), random.randint(0, height),
             random.randint(0, width), random.randint(0, height)),
            fill=(150, 160, 170), width=1,
        )
    for index, char in enumerate(EXPECTED):
        glyph = Image.new("RGBA", (56, 64), (0, 0, 0, 0))
        ImageDraw.Draw(glyph).text((6, 2), char, font=font, fill=(40, 46, 60, 255))
        glyph = glyph.rotate(random.uniform(-12, 12), resample=Image.BICUBIC)
        image.paste(glyph, (14 + index * 54, 14), glyph)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue()


def call(key: str, base: str, model: str, jpeg: bytes) -> dict:
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(),
                        },
                    },
                ],
            }
        ],
        "temperature": 0.0,
        "max_tokens": 40,
        "stream": False,
    }
    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode())


def describe(model: str, data: dict) -> str:
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = message.get("content") or ""
    reasoning = message.get("reasoning_content") or ""
    usage = data.get("usage") or {}
    return (
        f"{model:<16} finish={choice.get('finish_reason', '?'):<10} "
        f"content={content!r} "
        f"reasoning={'有(' + str(len(reasoning)) + '字)' if reasoning else '无'} "
        f"tok={usage.get('completion_tokens')}/{usage.get('prompt_tokens')}"
    )


def main() -> int:
    dump = ""
    if "--dump" in sys.argv:
        dump = sys.argv[sys.argv.index("--dump") + 1]
    key, base, models = settings()
    if not key:
        print("没有 API Key，跳过网络部分")
        return 1
    vision_model, chat_model = models.split("|")
    jpeg = make_captcha()
    print(f"基准图：{len(jpeg)} 字节，内容应为 {EXPECTED}")
    print()

    variants = {
        "原图": [],
        "红色盲": [{"op": "colorblind", "mode": "protan"}, {"op": "scale", "factor": 2.0},
                   {"op": "contrast", "factor": 1.3}],
        "绿色盲": [{"op": "colorblind", "mode": "deutan"}, {"op": "scale", "factor": 2.0},
                   {"op": "contrast", "factor": 1.3}],
        "蓝色盲": [{"op": "colorblind", "mode": "tritan"}, {"op": "scale", "factor": 2.0},
                   {"op": "contrast", "factor": 1.3}],
    }
    if dump:
        Path(dump).mkdir(parents=True, exist_ok=True)
        (Path(dump) / "base.jpg").write_bytes(jpeg)

    for label, ops in variants.items():
        encoded = jpeg
        if ops:
            encoded, meta = image_ops.apply(jpeg, ops)
            if dump:
                (Path(dump) / f"{label}.jpg").write_bytes(encoded)
            if label == "红色盲":
                print(f"op 链：{meta.get('ops')} -> {meta['width']}x{meta['height']}")
        for model in (vision_model, chat_model):
            try:
                data = call(key, base, model, encoded)
                print(f"[{label}] " + describe(model, data))
            except Exception as exc:  # noqa: BLE001
                print(f"[{label}] {model:<16} 请求失败：{exc}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
