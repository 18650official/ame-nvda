# -*- coding: utf-8 -*-
"""插图坐标管理器的测试：模型只给 (哈希, 坐标)，图必须由我们自己裁出来。

这些规则是“防止漫画书被截成几百张图”的闸门，写错了在界面上看不出来，
所以用固定输入盯住：漏一张、错一张、多截一张都要被这里拦住。
"""

from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "stt"))

import pdfvision


def band(width: int = 1280, height: int = 730) -> tuple[str, bytes]:
    """白底黑线的“一页”：像教材里的一张线图，不是照片。"""
    image = Image.new("RGB", (width, height), "white")
    for y in range(120, 400, 40):
        for x in range(120, 880):
            image.putpixel((x, y), (20, 20, 20))
            image.putpixel((x, y + 1), (20, 20, 20))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    data = buffer.getvalue()
    return hashlib.sha1(data).hexdigest()[:8], data


def test_marker_becomes_local_image(tmp_path: Path):
    digest, data = band()
    markdown = f"正文\n\n![图 7.1.1](shot:{digest}:100,100,900,400)\n\n继续"
    manager = pdfvision.FigureManager(tmp_path)
    result = manager.apply(markdown, {digest: data}, 209)
    assert result["count"] == 1
    assert "shot:" not in result["markdown"]
    assert "images/fig-p0209-1.png" in result["markdown"]
    saved = tmp_path / "images" / "fig-p0209-1.png"
    assert saved.is_file()
    with Image.open(saved) as crop:
        # 边距会把框放大一点，但不能大到把整段图都带进来
        assert crop.width >= 800
        assert crop.height >= 300


def test_unknown_hash_is_refused(tmp_path: Path):
    digest, _data = band()
    markdown = f"![图](shot:deadbeef:100,100,900,400)"
    result = pdfvision.FigureManager(tmp_path).apply(markdown, {digest: b""}, 209)
    assert result["count"] == 0
    assert result["dropped"]
    assert "没有取到" in result["markdown"]


def test_too_small_box_is_refused(tmp_path: Path):
    digest, data = band()
    markdown = f"![图](shot:{digest}:100,100,150,150)"
    result = pdfvision.FigureManager(tmp_path).apply(markdown, {digest: data}, 209)
    assert result["count"] == 0
    assert any("太小" in reason for reason in result["dropped"])


def test_full_page_box_is_refused(tmp_path: Path):
    digest, data = band()
    markdown = f"![图](shot:{digest}:0,0,1280,730)"
    result = pdfvision.FigureManager(tmp_path).apply(markdown, {digest: data}, 209)
    assert result["count"] == 0
    assert any("太大" in reason for reason in result["dropped"])


def test_at_most_three_figures_per_page(tmp_path: Path):
    digest, data = band()
    markdown = "\n\n".join([f"![图](shot:{digest}:100,100,500,300)"] * 5)
    result = pdfvision.FigureManager(tmp_path).apply(markdown, {digest: data}, 209)
    assert result["count"] == 3
    assert any("张数上限" in reason for reason in result["dropped"])


def test_math_and_text_untouched(tmp_path: Path):
    digest, data = band()
    markdown = "公式 $v_1$ 和 $\\varphi(G)$ 不受影响。"
    result = pdfvision.FigureManager(tmp_path).apply(markdown, {digest: data}, 209)
    assert result["markdown"] == markdown


def test_normalize_math_converts_latex_delimiters():
    assert pdfvision.normalize_math(r"\(v_1\) 和 \[E(G)\]") == "$v_1$ 和 $$E(G)$$"


def test_mostly_white_detects_line_art():
    white = Image.new("RGB", (400, 300), "white")
    for x in range(50, 350):
        white.putpixel((x, 150), (0, 0, 0))
    assert pdfvision.mostly_white(white)

    dark = Image.new("RGB", (400, 300), (30, 40, 50))
    assert not pdfvision.mostly_white(dark)


def test_white_figure_gets_a_dark_twin(tmp_path: Path):
    digest, data = band()
    markdown = f"![图 7.1.1](shot:{digest}:100,100,900,400)"
    result = pdfvision.FigureManager(tmp_path).apply(markdown, {digest: data}, 209)
    assert result["count"] == 1
    light = tmp_path / "images" / "fig-p0209-1.png"
    dark = tmp_path / "images" / "fig-p0209-1-dark.png"
    assert light.is_file()
    # 白底黑线的图必须有一份反色版，深色窗口才不会跳出一块白
    assert dark.is_file()
    with Image.open(dark) as image:
        corner = image.convert("L").getpixel((2, 2))
    assert corner < 40, "反色版应该是深底"


def test_colored_photo_has_no_dark_twin(tmp_path: Path):
    digest, data = band()
    result = pdfvision.FigureManager(tmp_path).apply(
        f"![照片](shot:{digest}:100,100,900,400)", {digest: data}, 209
    )
    # band() 是白底，这里把“照片”造出来：整段换成彩色渐变
    image = Image.new("RGB", (1280, 730))
    for x in range(0, 1280, 8):
        for y in range(0, 730, 8):
            image.paste((x % 255, y % 255, 120), (x, y, x + 8, y + 8))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    photo = buffer.getvalue()
    photo_digest = hashlib.sha1(photo).hexdigest()[:8]
    result = pdfvision.FigureManager(tmp_path).apply(
        f"![照片](shot:{photo_digest}:100,100,900,400)", {photo_digest: photo}, 210
    )
    assert result["count"] == 1
    assert not (tmp_path / "images" / "fig-p0210-1-dark.png").is_file()
