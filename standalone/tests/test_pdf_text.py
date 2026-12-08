# -*- coding: utf-8 -*-
"""单元测试：PDF 文本整理（康熙部首、汉字间空格、被拆开的西文）。

用户那份《诊断报告.pdf》的字体把汉字映射成了康熙部首码位（U+2F79=网），
页面上就是“视 2F79 膜”“O D: 0.32 m m H g”这种怪字符和怪空格。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "stt"))

import pdfdoc  # noqa: E402

TIDY = pdfdoc._tidy


def test_kangxi_radicals() -> None:
    cases = {
        "\u2f79": "网",
        "\u2f12": "力",
        "\u2f63": "生",
        "\u2f47": "日",
        "\u2f8e": "血",
        "\u2f6c": "目",
        "\u2f26": "子",
    }
    for raw, expected in cases.items():
        assert TIDY(raw) == expected, (hex(ord(raw)), TIDY(raw), expected)
    print(f"康熙部首还原 OK：{len(cases)} 个")


def test_supplement_radicals() -> None:
    """部首补充区没有 NFKC，靠 Unicode 名字 + 康熙名字表反查。"""
    cases = {
        "\u2ee9": "黄",   # CJK RADICAL SIMPLIFIED YELLOW
        "\u2ec5": "见",   # CJK RADICAL C-SIMPLIFIED SEE
        "\u2ee3": "骨",   # CJK RADICAL BONE
        "\u2ef0": "龙",   # CJK RADICAL C-SIMPLIFIED DRAGON
    }
    for raw, expected in cases.items():
        assert TIDY(raw) == expected, (hex(ord(raw)), TIDY(raw), expected)
    print(f"部首补充区还原 OK：{len(cases)} 个")


def test_cjk_spaces_removed() -> None:
    assert TIDY("视 \u2f79 膜病变") == "视网膜病变"
    assert TIDY("双 眼 黄 斑") == "双眼黄斑"
    assert TIDY("否认 高血压否认糖尿病") == "否认高血压否认糖尿病"
    assert TIDY("视力 下降 1 年") == "视力下降 1 年"
    assert TIDY("（ 本页 ）") == "（本页）"
    print("汉字之间空格清理 OK")


def test_latin_reglue() -> None:
    assert TIDY("O D: 0.32") == "OD: 0.32"
    assert TIDY("O S: 0.2") == "OS: 0.2"
    assert TIDY("OD: 15 m m H g OS: 13 m m H g") == "OD: 15 mmHg OS: 13 mmHg"
    # 小写接大写是两个词，不能粘
    assert TIDY("Hg OS") == "Hg OS"
    print("西文单词接续 OK")


def test_real_sentence() -> None:
    raw = "主诉: 双 眼 渐进 性 视 \u2f12 下 降 1 年。眼压: O D: 15 m m H g"
    expected = "主诉: 双眼渐进性视力下降 1 年。眼压: OD: 15 mmHg"
    actual = TIDY(raw)
    assert actual == expected, actual
    print("整句还原 OK：", actual)


if __name__ == "__main__":
    test_kangxi_radicals()
    test_supplement_radicals()
    test_cjk_spaces_removed()
    test_latin_reglue()
    test_real_sentence()
    print("ALL OK")
