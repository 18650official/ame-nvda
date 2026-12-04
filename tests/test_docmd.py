"""Office 文档转 Markdown 的测试。

这里只测纯逻辑：分页、图片该留图还是该转文字、图片缓冲区的清理。
真文档转换要 anydoc 和真实文件，放在集成用例里（有文件才跑）。
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "stt"))

import docmd  # noqa: E402


def test_paginate_splits_at_block_boundaries():
    blocks = [("A" * 400), ("B" * 400), ("C" * 400), ("D" * 400)]
    pages = docmd._paginate(blocks, 1000)
    assert len(pages) == 2
    assert pages[0].startswith("AAA")
    assert "C" in pages[1]


def test_paginate_keeps_oversized_block_whole():
    pages = docmd._paginate(["短", "Z" * 3000, "短"], 1000)
    assert any(len(page) >= 3000 for page in pages)
    assert all("短" in page or len(page) >= 3000 for page in pages)


def test_inline_candidate_turns_formula_into_math():
    inline = docmd._inline_candidate("a^2 + b^2 = c^2", 300, 40)
    assert inline == "$a^2 + b^2 = c^2$"


def test_inline_candidate_keeps_short_text():
    assert docmd._inline_candidate("注意安全", 200, 30) == "注意安全"


def test_inline_candidate_rejects_long_or_tall():
    assert docmd._inline_candidate("这是一段比较长的文字，不能被当成插图文字处理", 300, 40) is None
    assert docmd._inline_candidate("abc", 300, 400) is None


def test_ocr_candidate_only_wide_and_short():
    assert docmd._ocr_candidate(400, 60) is True
    assert docmd._ocr_candidate(347, 737) is False   # 手机截图
    assert docmd._ocr_candidate(100, 200) is False   # 竖图
    assert docmd._ocr_candidate(2000, 200) is False  # 太大


def test_merge_adjacent_runs_does_not_emit_double_markers():
    # 模拟 Word 把一句话拆成同样式的多个 run
    class Style:
        bold = True
        italic = False
        strike = False
        code = False

    class Inline:
        kind = "text"
        style = Style()
        text = ""

        def __init__(self, text):
            self.text = text

    ctx = {"assets": [], "images_dir": Path("."), "images": [], "ocr_texts": []}
    html = docmd._inlines([Inline("第二章"), Inline("：用户需求")], ctx)
    # 用 HTML 标签而不是 **：中文里 **甲：**乙 不是强调，会原样显示星号
    assert html == "<b>第二章：用户需求</b>"


def test_prune_images_keeps_capacity(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    for index in range(docmd.MAX_IMAGES + 5):
        target = images / f"{index:05d}.png"
        target.write_bytes(b"x")
        target.touch()
    docmd._prune_images(images)
    assert len(list(images.iterdir())) == docmd.MAX_IMAGES


def test_cli_round_trip_on_xlsx(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "成绩"
    sheet.append(["姓名", "分数"])
    sheet.append(["张三", 92])
    source = tmp_path / "sample.xlsx"
    book.save(source)

    work = tmp_path / "work"
    prepared = docmd.prepare(source, work, 1200)
    assert prepared["ok"] is True
    assert prepared["format"] == "xlsx"
    assert prepared["pages"] >= 1

    written = docmd.write(work, 1, prepared["pages"], "replace")
    assert written["ok"] is True
    body = Path(written["buffer"]).read_text(encoding="utf-8")
    assert "| 姓名 | 分数 |" in body
    assert "| 张三 | 92 |" in body
    assert written["next_page"] == 0

    # 第二次读缓存，不再重新转换
    again = docmd.prepare(source, work, 1200)
    assert again.get("cached") is True

