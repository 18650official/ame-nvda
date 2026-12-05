# -*- coding: utf-8 -*-
"""pdfdoc 的单元测试：不碰真 PDF、不跑 OCR，只测“把字符变成可读 Markdown”的规则。

这些东西的错法很难在界面上看出来——多一个假标题、正文被插图里的数字切碎，
在窗口里都只是“读起来怪”，所以必须用固定输入盯住。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "stt"))

import pdfdoc


def chars(text: str, *, x: float = 60.0, y: float = 700.0, size: float = 10.0, step: float | None = None):
    """把一段文字摊成“逐字符框”，模拟 pdfium 的取字结果。"""
    step = size * 0.5 if step is None else step
    out = []
    for index, ch in enumerate(text):
        out.append(
            {
                "ch": ch,
                "x0": x + index * step,
                "x1": x + index * step + step * 0.9,
                "y0": y,
                "y1": y + size,
                "s": size,
            }
        )
    return out


def test_join_keeps_chinese_tight_and_splits_words():
    line = pdfdoc._join(chars("中文English混合", step=5.0, size=10.0))
    assert "中文" in line and "English" in line


def test_join_drops_spaces_inside_numbers():
    # “1 6 位”是 PDF 把 16 拆成两个字符的结果，不能读成“一 六”。
    raw = chars("16位", step=12.0, size=10.0)
    assert pdfdoc._join(raw) == "16位"


def test_lines_group_by_baseline():
    first = chars("第一行", y=700.0)
    second = chars("第二行", y=680.0)
    lines = pdfdoc._lines_of(first + second)
    assert [line["text"] for line in lines] == ["第一行", "第二行"]


def test_page_number_is_not_a_heading():
    line = {"text": "18", "s": 10.0, "x0": 60, "x1": 70, "y0": 780, "y1": 790, "chars": [], "center": 785}
    assert pdfdoc._heading_level(line, 10.0, [1.2]) == 0


def test_running_numbered_sentence_is_not_a_heading():
    text = "32 的代码变得更加难懂（参见第 29 页图 2.10）"
    line = {"text": text, "s": 10.0, "x0": 60, "x1": 400, "y0": 700, "y1": 710, "chars": [], "center": 705}
    assert pdfdoc._heading_level(line, 10.0, [1.2]) == 0


def test_chapter_sentence_in_body_is_not_a_heading():
    text = "第七章介绍了可选的压缩扩展 RV32C，它是 RISC-V 优雅性的一个绝佳例子"
    line = {"text": text, "s": 10.0, "x0": 60, "x1": 500, "y0": 700, "y1": 710, "chars": [], "center": 705}
    assert pdfdoc._heading_level(line, 10.0, [1.2]) == 0


def test_real_numbered_heading_levels():
    def make(text: str, size: float):
        return {
            "text": text,
            "s": size,
            "x0": 60,
            "x1": 300,
            "y0": 700,
            "y1": 700 + size,
            "chars": [],
            "center": 700,
        }

    assert pdfdoc._heading_level(make("1.3.1 设计原则", 12.0), 10.0, [1.2]) == 3
    assert pdfdoc._heading_level(make("第2章 计算机指令集结构", 14.0), 10.0, [1.4]) == 1


def test_symbol_heavy_line_is_not_a_heading():
    text = "imm[11:0] rs 1010 rd 000011 I flw"
    line = {"text": text, "s": 12.0, "x0": 60, "x1": 300, "y0": 700, "y1": 712, "chars": [], "center": 706}
    assert pdfdoc._heading_level(line, 10.0, [1.2]) == 0


def row(cells, *, y: float = 700.0, size: float = 10.0):
    """一行里若干“分开的格子”：每格从自己的 x 起，格与格之间留大断口。"""
    out = []
    for x, text in cells:
        out.extend(chars(text, x=x, y=y, size=size, step=size * 0.55))
    return {
        "chars": out,
        "s": size,
        "x0": min(item["x0"] for item in out),
        "x1": max(item["x1"] for item in out),
        "y0": y,
        "y1": y + size,
        "center": y + size / 2,
        "text": " ".join(text for _x, text in cells),
    }


def test_table_needs_meaningful_cells():
    dotted = [row([(60, ". . .")], y=700), row([(60, ". . .")], y=686)]
    assert pdfdoc._table_rows(dotted) is None

    rows = [
        row([(60, "名称"), (160, "数量"), (240, "价格")], y=700),
        row([(60, "苹果"), (160, "3"), (240, "5")], y=686),
        row([(60, "香蕉"), (160, "7"), (240, "9")], y=672),
    ]
    table = pdfdoc._table_rows(rows)
    assert table is not None
    assert table[0][0] == "名称"
    assert table[1][1] == "3"


def test_margin_labels_are_dropped():
    body = []
    for index in range(6):
        body.extend(chars("这是一行正文，一直写到右边。", y=700 - index * 14, size=10.0))
    margin = chars("图注", x=430.0, y=695.0, size=6.0)
    kept, dropped = pdfdoc._drop_side_labels(body + margin, width=520.0)
    assert dropped >= 1
    assert all(item["s"] >= 8.5 or item["x1"] < 430 for item in kept)


def test_toc_match_ignores_spaces():
    heads = [{"title": "1.3 定量分析技术", "norm": pdfdoc._normalize("1.3 定量分析技术"), "level": 2}]
    assert pdfdoc._match_toc("1.3定量分析技术", heads) == 2
    assert pdfdoc._match_toc("完全无关的一行", heads) == 0


def test_ocr_boxes_become_paragraphs_and_headings():
    items = [
        {"text": "第一章 绪论", "x0": 40, "y0": 40, "x1": 300, "y1": 70},
        {"text": "这是正文第一行，一直写到右边。", "x0": 40, "y0": 90, "x1": 560, "y1": 105},
        {"text": "这是正文第二行。", "x0": 40, "y0": 110, "x1": 300, "y1": 125},
    ]

    class FakeOcr:
        def lines(self, _image):
            return items

    original = pdfdoc.OCR
    pdfdoc.OCR = FakeOcr()
    try:
        blocks = pdfdoc._ocr_blocks(object(), 600.0, heads=[], toc_authoritative=False)
    finally:
        pdfdoc.OCR = original
    kinds = [block["kind"] for block in blocks]
    assert "heading" in kinds
    assert "para" in kinds
