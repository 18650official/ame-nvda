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
    image = Image.new("RGB", (width, height), "white")
    for x in range(100, 900):
        for y in range(100, 400):
            image.putpixel((x, y), (30, 30, 30))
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
