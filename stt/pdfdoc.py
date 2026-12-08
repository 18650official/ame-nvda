# -*- coding: utf-8 -*-
"""PDF → 每页一段 Markdown，外加一页原样图片。

设计前提（都是硬约束，别改）：

* 不碰显卡。只用 pdfium 的 CPU 光栅化 + RapidOCR 的 ONNX 模型，
  和老机器上那套依赖完全一致（onnxruntime + opencv + numpy）。
* 一页一算、一页一存。谁要第几页就算第几页，不做“整本预渲染”：
  428 页的扫描本整本 OCR 要一个多小时，那是用户按了“下一页”才该付的钱。
* 缓存键是 (文件内容 sha1, 页码)。文件换了、页换了，键就换了，
  不会出现“第 4 页显示的是上一本书第 4 页”这种事。

对外只有两件事：`Pdf.open()` 拿元数据，`Pdf.page(n)` 拿这一页。
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

CACHE_VERSION = 4


def _code_stamp() -> str:
    """本文件的摘要，作为缓存键的一部分。

    改了取词/分栏/标题规则，旧缓存必须自动作废；人工记得改版本号是不可靠的。
    """
    try:
        return hashlib.sha1(Path(__file__).read_bytes()).hexdigest()[:10]
    except OSError:
        return f"v{CACHE_VERSION}"


CODE_STAMP = _code_stamp()
MIN_TEXT_CHARS = 40          # 少于此数就当成扫描页走 OCR
RENDER_DPI = 150             # 扫描页 OCR 的基准分辨率
MAX_RENDER_WIDTH = 1700      # 单页栅格最大宽度：4061px 宽的页面光内存就 68MB
IMAGE_MIN_AREA = 0.012       # 小于页面 1.2% 的图不当插图
FULL_PAGE_AREA = 0.80        # 超过 80% 面积的图 = 整页扫描，不当插图

CJK = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")
# 只认“真的像标题编号”的：1.2 / 1.2.3 必须有小数点，否则“32 的代码……”会被当成标题。
HEADING_NUM = re.compile(
    r"^(?:第[一二三四五六七八九十百千零〇\d]+[章节篇部编]"
    r"|(?:附录|附表|附图)[A-Z\d一二三四五六七八九十]?"
    r"|(?:Chapter|Section|Part)\s+[\dIVXLC]+"
    r"|\d{1,2}(?:\.\d{1,2}){1,3}[.、]?\s)",
    re.IGNORECASE,
)
# 页眉页脚：只有数字、“第 12 页”、“Page 12”这种，且在页边。
FURNITURE = re.compile(r"^(?:第\s*\d+\s*页(?:\s*[/，,]?\s*共\s*\d+\s*页)?|Page\s*\d+(?:\s*of\s*\d+)?|[-–—\s]*\d{1,4}[-–—\s]*)$", re.I)
# 图表题注：图 1.5 / 表 2-1 / Figure 3 / Table 4。
CAPTION = re.compile(r"^(?:图|表|圖|Figure|Fig\.|Table)\s*[A-Z]?\d", re.I)


def _now() -> float:
    return time.perf_counter()


def _log(message: str) -> None:
    """工人把 stdout 当协议通道，日志只能走 stderr。"""
    import sys

    try:
        print(message, file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001
        pass


def _sha1_file(path: Path, limit: int = 0) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
            if limit and digest.digest():
                pass
    return digest.hexdigest()


# ---------------------------------------------------------------- 文本行


def _chars_of(textpage) -> list[dict]:
    """逐字符取框：坐标是 PDF 点（1/72 英寸），字号用框高近似。"""
    out: list[dict] = []
    total = textpage.count_chars()
    for index in range(total):
        try:
            left, bottom, right, top = textpage.get_charbox(index)
        except Exception:  # noqa: BLE001
            continue
        ch = textpage.get_text_range(index, 1)
        if not ch:
            continue
        height = top - bottom
        if height <= 0:
            continue
        out.append(
            {
                "ch": ch,
                "x0": left,
                "x1": right,
                "y0": bottom,
                "y1": top,
                "s": height,
            }
        )
    return out


def _lines_of(chars: list[dict]) -> list[dict]:
    """按纵坐标归并成行；同一行内按 x 排序。"""
    if not chars:
        return []
    sizes = sorted(item["s"] for item in chars)
    typical = sizes[len(sizes) // 2]
    tolerance = max(0.6, typical * 0.45)

    ordered = sorted(chars, key=lambda c: (-(c["y0"] + c["y1"]) / 2, c["x0"]))
    lines: list[dict] = []
    for item in ordered:
        center = (item["y0"] + item["y1"]) / 2
        if lines and abs(center - lines[-1]["center"]) <= tolerance:
            line = lines[-1]
            line["chars"].append(item)
            line["center"] = (line["center"] * (len(line["chars"]) - 1) + center) / len(line["chars"])
            line["y0"] = min(line["y0"], item["y0"])
            line["y1"] = max(line["y1"], item["y1"])
            line["x0"] = min(line["x0"], item["x0"])
            line["x1"] = max(line["x1"], item["x1"])
            line["s"] = max(line["s"], item["s"])
        else:
            lines.append(
                {
                    "chars": [item],
                    "center": center,
                    "x0": item["x0"],
                    "x1": item["x1"],
                    "y0": item["y0"],
                    "y1": item["y1"],
                    "s": item["s"],
                }
            )
    for line in lines:
        line["chars"].sort(key=lambda c: c["x0"])
        line["text"] = _join(line["chars"])
    return [line for line in lines if line["text"].strip()]


def _join(chars: list[dict]) -> str:
    """拼接一行：中文之间不加空格，西文之间补空格，行尾连字符去掉。"""
    out: list[str] = []
    previous: dict | None = None
    for item in chars:
        ch = item["ch"]
        if previous is not None:
            gap = item["x0"] - previous["x1"]
            if previous["ch"] == "-" and ch.isalpha() and out and out[-1] == "-":
                out.pop()
            elif _needs_space(previous["ch"], ch, gap, item["s"]):
                if not out or out[-1] != " ":
                    out.append(" ")
        out.append(ch)
        previous = item
    return _tidy(re.sub(r"[ \t]{2,}", " ", "".join(out)).strip())


# 有些 PDF（尤其是国内厂商导出的报告）字体 ToUnicode 不完整，
# 把汉字写成了“康熙部首”码位：U+2F79 本该是“网”，显示出来就是怪字符，
# 而且 pdfium 会在这些码位之间塞空格。Unicode 的 NFKC 正好能把部首还原成汉字。
_RADICAL_RANGES = ((0x2F00, 0x2FD5), (0x2E80, 0x2EFF))

_CJK = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_CJK_PUNCT = "，。、；：！？）》】」』"
_CJK_OPEN = "（【《「『"


def _fix_glyphs(text: str) -> str:
    """康熙部首 / CJK 部首补充 → 对应汉字。

    康熙部首（U+2F00–U+2FD5）Unicode 自带 NFKC 映射，直接还原；
    部首补充区（U+2E80–U+2EFF）没有映射，但字符名里写着是哪个部首
    （"CJK RADICAL SIMPLIFIED YELLOW" 就是"黄"），用康熙区的名字表反查。
    """
    if not any(
        _RADICAL_RANGES[0][0] <= ord(ch) <= _RADICAL_RANGES[0][1]
        or _RADICAL_RANGES[1][0] <= ord(ch) <= _RADICAL_RANGES[1][1]
        for ch in text
    ):
        return text
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if _RADICAL_RANGES[0][0] <= code <= _RADICAL_RANGES[0][1]:
            out.append(unicodedata.normalize("NFKC", ch) or ch)
        elif _RADICAL_RANGES[1][0] <= code <= _RADICAL_RANGES[1][1]:
            out.append(_supplement_to_cjk(ch))
        else:
            out.append(ch)
    return "".join(out)


_RADICAL_NAME_CACHE: dict[str, str] = {}

#: 部首补充区里常见的简体部首，康熙名字表给的是繁体，这里人工对一下
_SUPPLEMENT_OVERRIDES = {
    "SIMPLIFIED YELLOW": "黄",
    "C-SIMPLIFIED SEE": "见",
    "C-SIMPLIFIED DRAGON": "龙",
    "C-SIMPLIFIED HORSE": "马",
    "C-SIMPLIFIED BIRD": "鸟",
    "C-SIMPLIFIED FISH": "鱼",
    "C-SIMPLIFIED DOOR": "门",
    "C-SIMPLIFIED PAGE": "页",
    "C-SIMPLIFIED WIND": "风",
    "C-SIMPLIFIED FLY": "飞",
    "C-SIMPLIFIED LONG": "长",
    "C-SIMPLIFIED CART": "车",
    "C-SIMPLIFIED SHELL": "贝",
    "BONE": "骨",
}


def _kangxi_name_table() -> dict[str, str]:
    """康熙部首的“名字 → 汉字”表（由 Unicode 自动生成，不用手抄）。"""
    if _RADICAL_NAME_CACHE:
        return _RADICAL_NAME_CACHE
    for code in range(0x2F00, 0x2FD6):
        char = chr(code)
        name = unicodedata.name(char, "")
        if not name.startswith("KANGXI RADICAL "):
            continue
        core = name[len("KANGXI RADICAL "):]
        _RADICAL_NAME_CACHE[core] = unicodedata.normalize("NFKC", char) or char
    return _RADICAL_NAME_CACHE


def _supplement_to_cjk(char: str) -> str:
    name = unicodedata.name(char, "")
    if not name.startswith("CJK RADICAL "):
        return char
    core = name[len("CJK RADICAL "):]
    if core in _SUPPLEMENT_OVERRIDES:
        return _SUPPLEMENT_OVERRIDES[core]
    base = core
    for prefix in ("C-SIMPLIFIED ", "T-SIMPLIFIED ", "L-SIMPLIFIED ", "SIMPLIFIED "):
        if base.startswith(prefix):
            base = base[len(prefix):]
            break
    return _kangxi_name_table().get(base, char)


def _tidy(text: str) -> str:
    """把抽取出来的文本收拾干净：还原被错映射的字、去掉汉字之间多余的空格、
    把被字距拆开的西文单词（O D / m m H g）接回去。"""
    if not text:
        return text
    text = _fix_glyphs(text)
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = re.sub(r"[ \t]{2,}", " ", text)
    # 汉字之间、汉字与全角标点之间的空格都是排版缝，不是词间隔
    text = re.sub(rf"(?<=[{_CJK}]) +(?=[{_CJK}])", "", text)
    text = re.sub(rf"(?<=[{_CJK}]) +(?=[{_CJK_PUNCT}])", "", text)
    text = re.sub(rf"(?<=[{_CJK_OPEN}]) +(?=[{_CJK}])", "", text)
    # 被字距拆开的单个字母/数字：O D → OD，m m H g → mm Hg；
    # 但小写后接大写通常是两个词（"Hg OS"），不要粘在一起。
    def _glue(match: re.Match) -> str:
        left, right = match.group(1), match.group(2)
        if left.islower() and right.isupper():
            return match.group(0)
        return left + right

    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\b([A-Za-z0-9]) +([A-Za-z0-9])\b", _glue, text)
    # 医学报告里的血压单位常被拆成 “m m H g”，按惯例写回 mmHg
    text = text.replace("mm Hg", "mmHg")
    return text


_NO_SPACE_BEFORE = set(")]}，。、；：！？）》】%‰℃,.;:!?")
_NO_SPACE_AFTER = set("([{（【《,.")


def _needs_space(previous: str, ch: str, gap: float, size: float) -> bool:
    """PDF 里的字距不等于空格：数字被拆成“1 6”、小数点前后有缝都要收掉。"""
    if gap <= size * 0.18:
        return False
    if previous.isdigit() and ch.isdigit():
        return False
    if ch == "." and (previous.isdigit() or previous.isalpha()):
        return False
    if previous == "." and ch.isdigit():
        return False
    if ch == "-" and previous.isalnum():
        return False
    if ch in _NO_SPACE_BEFORE or previous in _NO_SPACE_AFTER:
        return False
    if CJK.match(previous) and CJK.match(ch):
        return False
    # 中文和数字/西文之间留一个空格，读起来更清楚：“第 3 章”“RV32G 省略”。
    return True


def _body_size(lines: list[dict]) -> float:
    counter: dict[float, int] = {}
    for line in lines:
        key = round(line["s"] * 2) / 2
        counter[key] = counter.get(key, 0) + len(line["text"])
    if not counter:
        return 10.0
    return max(counter.items(), key=lambda kv: kv[1])[0]


def _columns(lines: list[dict], width: float) -> list[list[dict]]:
    """双栏判断：以中线为界，两侧都有整行落在自己那半，才算两栏。"""
    mid = width / 2
    left = [ln for ln in lines if ln["x1"] < mid + width * 0.02]
    right = [ln for ln in lines if ln["x0"] > mid - width * 0.02]
    both = len(lines) - len(left) - len(right)
    if len(left) >= 3 and len(right) >= 3 and both <= max(2, len(lines) * 0.2):
        return [sorted(left, key=lambda ln: -ln["center"]), sorted(right, key=lambda ln: -ln["center"])]
    return [sorted(lines, key=lambda ln: -ln["center"])]


def _heading_level(line: dict, body: float, scale: list[float]) -> int:
    text = line["text"].strip()
    size = line["s"]
    # 纯数字、纯标点一律不是标题：那是页码和图表里的数字。
    if not text or len(text) < 2 or not re.search(r"[^\W\d_]", text):
        return 0
    if FURNITURE.match(text):
        return 0
    numbered = HEADING_NUM.match(text)
    bigger = size >= body * 1.18
    if not bigger and not numbered:
        return 0
    if len(text) > 60 and not bigger:
        return 0
    if not numbered:
        # 没有编号的“标题”必须像一句话：编码表、寄存器图里那种
        # “imm[11:0] rs 1010 rd 000011 I flw”符号占大半，不能算标题。
        letters = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", text))
        visible = len(re.sub(r"\s", "", text)) or 1
        if letters / visible < 0.5:
            return 0
        if len(text) > 40:
            return 0
    if numbered:
        # “第七章介绍了可选的压缩扩展……”是正文，不是标题：
        # 带“第 N 章”的标题必须短。
        token = numbered.group(0)
        if re.match(r"^(?:第[一二三四五六七八九十百千零〇\d]+[章节篇部编]|(?:附录|附表|附图)|(?:Chapter|Section|Part))", token, re.I):
            limit = 30 if size >= body * 1.15 else 22
        else:
            limit = 40
        if len(text) > limit:
            return 0
        if re.match(r"^\d{1,2}(\.\d{1,2})+", token):
            return min(6, token.count(".") + 1)
        return 1 if size >= body * 1.15 else 2
    # 纯靠字号：在“比正文大”的几档里排位。
    level = 1
    for index, bound in enumerate(scale):
        if size >= bound * body:
            level = index + 1
            break
    return max(1, min(4, level))


def _is_furniture(line: dict, height: float) -> bool:
    """页边那几行：页码、页眉。留着会打断朗读，还会被当成标题。"""
    text = line["text"].strip()
    if len(text) > 24:
        return False
    if not (line["y1"] > height * 0.93 or line["y0"] < height * 0.07):
        return False
    return bool(FURNITURE.match(text))


def _is_cjk(text: str) -> bool:
    return bool(CJK.search(text))


def _paragraph_text(parts: list[str]) -> str:
    out = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if not out:
            out = part
            continue
        if _is_cjk(out[-1:]) or _is_cjk(part[:1]):
            out += part
        elif out.endswith("-") and part[:1].islower():
            out = out[:-1] + part
        else:
            out += " " + part
    return out


def _render_pil(page, scale: float):
    """渲一页成 PIL 图。渲染缓冲要立刻还回去——8G 内存的老机器经不起几张。

    pypdfium2 默认给的是“外来位图”，显式关闭会打一条警告；我们已经把像素
    拷进 PIL 了，关掉警告再关是安全的，也是必要的。
    """
    bitmap = page.render(scale=scale, rotation=0)
    try:
        image = bitmap.to_pil()
    finally:
        try:
            bitmap.warn_on_close = False
            bitmap.close()
        except Exception:  # noqa: BLE001
            pass
    return image


def _drop_inside(chars: list[dict], regions: list[tuple[float, float, float, float]]) -> list[dict]:
    """摘掉落在位图区域里的字符。

    图里的坐标数字、箭头说明在 PDF 里是真实文字，按 y 排序会和正文交错。
    但如果一张图盖住了大半页（水印、整页扫描），摘掉它就等于什么都没了，
    这种情况宁可不摘。
    """
    if not regions or not chars:
        return chars
    kept = []
    for item in chars:
        cx = (item["x0"] + item["x1"]) / 2
        cy = (item["y0"] + item["y1"]) / 2
        inside = False
        for left, bottom, right, top in regions:
            if left - 3 <= cx <= right + 3 and bottom - 3 <= cy <= top + 3:
                inside = True
                break
        if not inside:
            kept.append(item)
    if len(kept) < len(chars) * 0.5:
        return chars
    return kept


def _drop_side_labels(chars: list[dict], width: float) -> tuple[list[dict], int]:
    """摘掉“正文边界之外的小字”。

    插图里的坐标、代码清单、图例在 PDF 里是真文字，字号比正文小一档，
    而且经常紧贴正文同一行——按 y 归并时会直接粘进正文句子中间
    （“……唯一的解决” + 图里的“令 ldmia eq” + “方案是先用 16 位指令”）。
    判据两条同时满足：字号明显小于正文，位置在正文块的左右边界之外。
    """
    if not chars:
        return chars, 0
    heights = sorted(item["s"] for item in chars)
    body = heights[len(heights) // 2]
    if body <= 0:
        return chars, 0
    lines = _lines_of(chars)
    body_lines = [line for line in lines if line["s"] >= body * 0.9]
    if len(body_lines) < 3:
        return chars, 0
    lefts = sorted(line["x0"] for line in body_lines)
    rights = sorted(line["x1"] for line in body_lines)
    left = lefts[len(lefts) // 2]
    right = rights[len(rights) // 2]
    pad = max(4.0, width * 0.015)
    keep: list[dict] = []
    dropped = 0
    for item in chars:
        small = item["s"] < body * 0.92
        outside = item["x1"] < left - pad or item["x0"] > right + pad
        if small and outside:
            dropped += 1
            continue
        keep.append(item)
    if len(keep) < len(chars) * 0.6:
        return chars, 0
    return keep, dropped


def _normalize(text: str) -> str:
    """去掉所有空白，全角转半角，统一大小写，用来和书签标题比对。"""
    out = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            ch = chr(code - 0xFEE0)
        elif code == 0x3000:
            ch = " "
        if not ch.isspace():
            out.append(ch.lower())
    return "".join(out)


def _match_toc(text: str, heads: list[dict]) -> int:
    """这一行是不是书签里登记过的标题？是就返回它的层级。

    比对的是“去掉空白后的前缀”：扫描本 OCR 出来的标题常有空格和错字，
    但开头那七八个字一般是对的。
    """
    if not heads:
        return 0
    norm = _normalize(text)
    if len(norm) < 3:
        return 0
    for head in heads:
        title = head["norm"]
        if len(title) < 3:
            continue
        shorter = min(len(norm), len(title))
        if shorter < 4:
            continue
        probe = min(8, shorter)
        if norm[:probe] == title[:probe] or title.startswith(norm) or norm.startswith(title):
            return head["level"]
    return 0


def _title_like(text: str) -> bool:
    """像不像一个标题：至少几个汉字或几个字母，不能是散开的字母汤。

    文字层里被拆散的西文（“o a o re”“a n co nve n o n”）会被字号规则选中，
    读屏念出来是一串字母，比没有标题更糟。
    """
    text = (text or "").strip()
    if not text:
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    letters = len(re.findall(r"[A-Za-z]", text))
    if cjk >= 2 or letters >= 4:
        pass
    else:
        return False
    spaces = text.count(" ")
    visible = len(text.replace(" ", "")) or 1
    if spaces / visible > 0.34:
        return False
    return True


# ---------------------------------------------------------------- 数学

# 扫描件里的数学符号：OCR 认出来常常是“长得像”的错字（∅ 认成 の、× 认成 x），
# 而 KaTeX 只认 ASCII 宏，不认绝大多数 Unicode 符号。所以两头都要翻一次：
# 先把常见的错字改回来，再换成 TeX 宏，交给页面上的 KaTeX 渲染。
MATH_SYMBOLS = {
    "×": r"\times", "÷": r"\div", "±": r"\pm", "∓": r"\mp",
    "≤": r"\leq", "≥": r"\geq", "≠": r"\neq", "≈": r"\approx",
    "≡": r"\equiv", "∼": r"\sim", "≅": r"\cong", "∝": r"\propto",
    "∈": r"\in", "∉": r"\notin", "⊂": r"\subset", "⊆": r"\subseteq",
    "⊃": r"\supset", "⊇": r"\supseteq", "∪": r"\cup", "∩": r"\cap",
    "∅": r"\emptyset", "∞": r"\infty", "∀": r"\forall", "∃": r"\exists",
    "→": r"\to", "←": r"\leftarrow", "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow", "⇐": r"\Leftarrow", "⇔": r"\Leftrightarrow",
    "∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∮": r"\oint",
    "√": r"\sqrt", "∂": r"\partial", "∇": r"\nabla", "⋅": r"\cdot",
    "∘": r"\circ", "…": r"\dots", "⋯": r"\cdots", "°": r"^{\circ}",
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\epsilon", "ζ": r"\zeta", "η": r"\eta", "θ": r"\theta",
    "λ": r"\lambda", "μ": r"\mu", "π": r"\pi", "ρ": r"\rho",
    "σ": r"\sigma", "τ": r"\tau", "φ": r"\phi", "ϕ": r"\phi",
    "χ": r"\chi", "ψ": r"\psi", "ω": r"\omega",
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Π": r"\Pi", "Σ": r"\Sigma", "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega",
}

# OCR 在数学里最容易认错的几个（只在公式里改，正文里不动）。
MATH_LITERAL_FIXES = (
    ("の", "∅"),          # 念作“空集”的那个符号
    ("ø", "∅"),
    ("∞", "φ"),           # 这页把 φ 认成了 ∞；只在公式块里改
    ("é", "e"),
    ("ê", "e"),
    ("（", "("), ("）", ")"),   # 公式里的全角括号一律转半角
    ("，", ","), ("；", ";"), ("：", ":"),
    ("＜", "<"), ("＞", ">"),
)

MATH_CHARS = set(MATH_SYMBOLS) | set("=+<>^_/|()[]{},")
MATH_TEXT = re.compile(r"[=<>+\-×÷±≤≥≠≈∈∉⊂⊆∪∩∅∞∀∃→←↔⇒⇔∑∏∫√∂∇α-ωΑ-Ω]")

# 只匹配真正的汉字（不含全角标点）：公式里允许出现“，”“（”，句子里的汉字才要排除。
IDEOGRAPH = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def _looks_math(text: str) -> bool:
    """一句话里有没有数学：符号、或者 a=b 这种等式、或者 f(x) 这种函数。"""
    if MATH_TEXT.search(text):
        return True
    if re.search(r"[A-Za-zα-ω]\s*[=<>≈≤≥]\s*[A-Za-z0-9(]", text):
        return True
    return bool(re.search(r"\b[A-Za-z]\s*\(\s*[A-Za-z0-9]", text))


def _to_tex(text: str, *, block: bool = False) -> str:
    """把一段数学换成 TeX 源码（不负责加 $ 号）。"""
    out = text
    for wrong, right in MATH_LITERAL_FIXES:
        out = out.replace(wrong, right)
    # 编程式的写法先收掉：-> <= >= != 和“字母 x 字母”的乘号。
    out = out.replace("->", "→").replace("<-", "←")
    out = out.replace("<=", "≤").replace(">=", "≥").replace("!=", "≠")
    out = re.sub(r"(?<=[A-Za-z0-9])x(?=[A-Za-z0-9])", "×", out)
    out = re.sub(r"(?<=[A-Za-z0-9])\*(?=[A-Za-z0-9])", "·", out)
    for symbol, macro in MATH_SYMBOLS.items():
        out = out.replace(symbol, macro + " ")
    # 公式块里把“字母 + 数字”当作下标（v1 → v_{1}）；正文里不动，免得 RV32G 被拆。
    if block:
        out = re.sub(r"(?<=[A-Za-z])(\d{1,2})(?![\d.])", r"_{\1}", out)
    # “\phi (G)” 里的空格没必要留
    out = re.sub(r"(\\[A-Za-z]+)\s+(?=[(){}\[\],=<>])", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out


def _mathify(text: str) -> tuple[str, int]:
    """把正文里的数学片段包进 $...$，返回（新文本, 包了几段）。

    规矩只有一条：**宁可不包，也不能把英文单词当公式**。
    片段必须带严格数学符号（= < > 或 ∑ ∫ 之类），括号要成对；
    “(graph)G”“(vertex set)”这种就不该进公式模式。
    """
    if not text or not _looks_math(text):
        return text, 0
    strict = "=<>×÷±≤≥≠≈∈∉∪∩∅∞→⇒⇔∑∏∫√∂" + "αβγδεζηθλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ"
    spans = 0

    def replace(match: re.Match) -> str:
        nonlocal spans
        piece = match.group(0).strip()
        # 中文标点（，。；）不算汉字，公式里可以用；只有真正的汉字才说明这是句子。
        tail = ""
        while piece and piece[-1] in "，,。.；;":
            tail = piece[-1] + tail
            piece = piece[:-1]
        if len(piece) < 3 or len(piece) > 120:
            return match.group(0)
        if IDEOGRAPH.search(piece):
            return match.group(0)
        if any(ch in piece for ch in "。！？；"):
            return match.group(0)
        if piece.startswith("$") or piece.endswith("$"):
            return match.group(0)
        if piece.count("(") != piece.count(")") or piece.count("{") != piece.count("}"):
            return match.group(0)
        if not any(ch in strict for ch in piece):
            return match.group(0)
        if not re.search(r"[A-Za-z0-9]", piece):
            return match.group(0)
        spans += 1
        return " $" + _to_tex(piece) + "$ " + tail.replace(",", "，")

    # 候选：一整串不含汉字的字符。中文逗号允许出现（公式里常用“，”“（”），
    # 但句号叹号问号一出现就说明那是句子，不是公式。
    pattern = re.compile(r"[^\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9_.]{0,4}[^\u3400-\u4dbf\u4e00-\u9fff]{3,120}")
    result = pattern.sub(replace, text)
    result = re.sub(r"\s{2,}", " ", result).strip()
    return result, spans


def _display_math(line) -> bool:
    """整行是不是一条独立公式：短、没有汉字、以等号或箭头为主。

    line 可以是一段文字，也可以是带 text 的 dict（两种取词路径都调它）。
    """
    text = line if isinstance(line, str) else str(line.get("text") or "")
    text = text.strip()
    if not text or len(text) > 90:
        return False
    if CJK.search(text):
        return False
    letters = len(re.findall(r"[A-Za-z0-9]", text))
    symbols = len(re.findall(r"[=<>+\-×÷±≤≥≠≈∈∉∪∩∅∞→⇒⇔∑∏∫√∂Φφ]", text)) + len(MATH_TEXT.findall(text))
    if symbols < 1 or letters < 1:
        return False
    visible = len(text.replace(" ", "")) or 1
    return (letters + symbols) >= visible * 0.5


def _blocks_to_markdown(blocks: list[dict]) -> str:
    chunks: list[str] = []
    for block in blocks:
        kind = block["kind"]
        if kind == "heading":
            chunks.append("#" * block["level"] + " " + block["text"])
        elif kind == "para":
            text, spans = _mathify(block["text"])
            block["math"] = spans
            chunks.append(text)
        elif kind == "formula":
            chunks.append("$$" + _to_tex(block["text"], block=True) + "$$")
        elif kind == "table":
            rows = block["rows"]
            if len(rows) < 2:
                chunks.append("\n".join(" ".join(row) for row in rows))
                continue
            width = max(len(row) for row in rows)
            norm = [row + [""] * (width - len(row)) for row in rows]
            lines = ["| " + " | ".join(cell or " " for cell in norm[0]) + " |"]
            lines.append("| " + " | ".join(["---"] * width) + " |")
            for row in norm[1:]:
                lines.append("| " + " | ".join(cell or " " for cell in row) + " |")
            chunks.append("\n".join(lines))
        elif kind == "image":
            chunks.append(f"![{block.get('alt') or '插图'}]({block['src']})")
        elif kind == "note":
            chunks.append("*" + block["text"] + "*")
    return _tidy("\n\n".join(chunk.strip() for chunk in chunks if chunk.strip()))


# ---------------------------------------------------------------- 表格


def _table_rows(lines: list[dict]) -> list[list[str]] | None:
    """连续几行、每行都有 2 个以上对齐的空白断口，就当表格。

    只做最常见的三线表：宁可不识别，也不要把正文错切成表格——
    错的那种在 NVDA 里比没表格更难受（T 键跳进去读到一堆碎词）。
    """
    if len(lines) < 2:
        return None
    rows: list[list[str]] = []
    for line in lines:
        cells: list[str] = []
        current: list[str] = []
        last_x1 = None
        for item in line["chars"]:
            if last_x1 is not None and item["x0"] - last_x1 > line["s"] * 1.6:
                cells.append("".join(current).strip())
                current = []
            current.append(item["ch"])
            last_x1 = item["x1"]
        cells.append("".join(current).strip())
        cells = [cell for cell in cells if cell]
        if len(cells) < 2:
            return None
        # 只有“· . … —”这类标点的格子说明这不是表格，是图里的坐标轴或点线。
        if not all(re.search(r"[0-9A-Za-z\u4e00-\u9fff]", cell) for cell in cells):
            return None
        rows.append(cells)
    widths = {len(row) for row in rows}
    if len(widths) > 2:
        return None
    return rows


# ---------------------------------------------------------------- OCR


OCR_BUDGET_S = 40.0          # 一页 OCR 最多花这么久，超了把认到的先交出去


class _Ocr:
    """RapidOCR 的“只识别不检测”用法：行切分我们自己用投影做。

    检测模型是整页 OCR 里最贵的一步（一页 6~10 秒），而书页的行分布
    是一维投影就能分出来的，没必要每页都让模型重新找一遍。
    """

    def __init__(self) -> None:
        self._engine = None
        self.load_ms = 0

    def ready(self) -> None:
        if self._engine is not None:
            return
        from rapidocr_onnxruntime import RapidOCR

        started = _now()
        self._engine = RapidOCR()
        self.load_ms = int((_now() - started) * 1000)

    def lines(self, image) -> list[dict]:
        """返回 [{text, x0, y0, x1, y1}]，按阅读顺序（先栏后行）。

        三层护栏，都是为了“不许把用户的机器烤干”：
          * 行数太少（封面、整页截图、整页插图）直接判成“没有文字”，不 OCR；
          * 单行太高（一大块墨迹）不做“只识别”，改用整页检测兜底；
          * 全过程有时限，超了就把已经认到的交出去，剩下说“没认完”。

        另外先分栏再切行。双栏页（教材目录、论文正文）如果按整页宽度切行，
        左右两栏同一高度的文字会被拼进同一行，读出来是两句话交错。
        """
        import numpy as np
        from PIL import ImageOps

        self.ready()
        gray = ImageOps.grayscale(image)
        arr = np.asarray(gray)
        mask = arr < 160  # 纸白为 0，墨为 1
        height, width = mask.shape

        started = _now()
        out: list[dict] = []
        for left_edge, right_edge in self._column_regions(mask):
            sub = mask[:, left_edge:right_edge]
            bands = self._bands(sub)
            if len(bands) < 2:
                continue
            if len(bands) > 220:
                out.extend(self._full_page(image))
                continue
            typical = sorted(bottom - top for top, bottom in bands)[len(bands) // 2]
            if typical > height * 0.25:
                continue
            for top, bottom in bands:
                if (_now() - started) > OCR_BUDGET_S:
                    out.append(
                        {
                            "text": "（本页文字太多，后面的行没有识别）",
                            "x0": left_edge,
                            "y0": top,
                            "x1": right_edge,
                            "y1": bottom,
                        }
                    )
                    return out
                line = self._read_band(
                    gray, sub, left_edge, top, bottom, typical, width, height
                )
                if line:
                    out.append(line)
        return out

    @staticmethod
    def _bands(mask) -> list[tuple[int, int]]:
        """水平投影切行。"""
        import numpy as np

        height, width = mask.shape
        rows = mask.sum(axis=1)
        threshold = max(3, int(width * 0.004))
        bands: list[tuple[int, int]] = []
        start = None
        for y in range(height):
            if rows[y] > threshold:
                if start is None:
                    start = y
            elif start is not None:
                if y - start >= 6:
                    bands.append((start, y))
                start = None
        if start is not None and height - start >= 6:
            bands.append((start, height))
        return bands

    @staticmethod
    def _column_regions(mask) -> list[tuple[int, int]]:
        """找一条“几乎没墨”的竖沟，把页面切成左右两栏。

        沟必须够窄（不超过页宽 6%）、位置在中段、两侧都有足够多的字，
        否则宁可当单栏——把单栏强行切开，读出来的顺序反而更乱。
        """
        import numpy as np

        height, width = mask.shape
        ink = mask.sum(axis=0)
        limit = max(1, int(height * 0.004))
        low = width * 0.28
        high = width * 0.72
        best = None
        run_start = None
        for x in range(int(low), int(high)):
            if ink[x] <= limit:
                if run_start is None:
                    run_start = x
            else:
                if run_start is not None:
                    if best is None or (x - run_start) > (best[1] - best[0]):
                        best = (run_start, x)
                    run_start = None
        if run_start is not None:
            if best is None or (int(high) - run_start) > (best[1] - best[0]):
                best = (run_start, int(high))
        if best is None:
            return [(0, width)]
        gap = best[1] - best[0]
        if gap < width * 0.015 or gap > width * 0.06:
            return [(0, width)]
        left_ink = int(mask[:, : best[0]].sum())
        right_ink = int(mask[:, best[1] :].sum())
        total = max(1, int(mask.sum()))
        if left_ink / total < 0.2 or right_ink / total < 0.2:
            return [(0, width)]
        return [(0, (best[0] + best[1]) // 2), ((best[0] + best[1]) // 2, width)]

    def _read_band(self, gray, mask, left_edge, top, bottom, typical, width, height):
        """一行：左右裁到实际墨迹范围，放大到够识别的高度，交给识别模型。"""
        import numpy as np

        sub = mask[top:bottom]
        columns = sub.sum(axis=0)
        keep = np.where(columns > 0)[0]
        if keep.size == 0:
            return None
        left = left_edge + int(keep[0])
        right = left_edge + int(keep[-1]) + 1
        pad = max(2, int((bottom - top) * 0.25))
        crop = gray.crop(
            (
                max(0, left - pad),
                max(0, top - pad),
                min(width, right + pad),
                min(height, bottom + pad),
            )
        )
        if crop.height < 8 or crop.width < 8:
            return None
        # 一行超过它该有的高度：说明若干行粘成一块，单行识别不再可靠。
        if crop.height > typical * 2.5:
            return None
        if crop.height < 40:
            scale = 40 / crop.height
            crop = crop.resize((int(crop.width * scale), 40))
        try:
            result, _elapse = self._engine(crop, use_det=False, use_cls=False, use_rec=True)
        except Exception:  # noqa: BLE001
            return None
        # 只识别时返回的是 (文字, 置信度)；整页检测时是 (框, 文字, 置信度)。
        pieces = []
        for row in result or []:
            if len(row) >= 3:
                pieces.append(str(row[1]).strip())
            elif len(row) == 2:
                pieces.append(str(row[0]).strip())
        text = _tidy(" ".join(piece for piece in pieces if piece).strip())
        if not text:
            return None
        return {"text": text, "x0": left, "y0": top, "x1": right, "y1": bottom}

    def _full_page(self, image) -> list[dict]:
        result, _elapse = self._engine(image)
        out = []
        for row in result or []:
            if len(row) < 3:
                continue
            box, text = row[0], str(row[1]).strip()
            if not text:
                continue
            xs = [point[0] for point in box]
            ys = [point[1] for point in box]
            out.append(
                {"text": text, "x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys)}
            )
        return out


OCR = _Ocr()


def _ocr_blocks(
    image, width: float, heads: list[dict] | None = None, toc_authoritative: bool = False
) -> list[dict]:
    items = OCR.lines(image)
    if not items:
        return [
            {
                "kind": "note",
                "text": "这一页没有可提取的文字（整页是插图、封面，或者扫描太淡）。",
            }
        ]
    heads = heads or []
    heights = sorted(item["y1"] - item["y0"] for item in items)
    typical = heights[len(heights) // 2]
    mid = width / 2
    left = [item for item in items if item["x1"] < mid + width * 0.03]
    right = [item for item in items if item["x0"] > mid - width * 0.03]
    both = len(items) - len(left) - len(right)
    columns = (
        [left, right]
        if len(left) >= 3 and len(right) >= 3 and both <= max(2, len(items) * 0.25)
        else [items]
    )

    blocks: list[dict] = []
    for column in columns:
        column.sort(key=lambda item: (item["y0"], item["x0"]))
        left_edge = min(item["x0"] for item in column) if column else 0
        buffer: list[str] = []
        last_bottom = None
        for item in column:
            size = item["y1"] - item["y0"]
            gap = 0 if last_bottom is None else item["y0"] - last_bottom
            text = item["text"].strip()
            # 书签里登记过的标题最可信：层级是作者自己标的，不用猜字号。
            toc_level = _match_toc(text, heads)
            # 标题：比正文高一大截、短、且不以逗号句号收尾。
            # 书里自带目录时只认目录——OCR 出来的行高不可靠，目录是作者标的。
            heading = (
                not toc_authoritative
                and size >= typical * 1.35
                and len(text) <= 28
                and not text.endswith(("，", "。", "；", "、", ",", ".", ";", "：", ":"))
            )
            # 中文书的段首缩进：比栏内左边界缩进两个字以上，就是新段落。
            indented = item["x0"] > left_edge + typical * 1.2
            if toc_level or heading:
                if buffer:
                    blocks.append({"kind": "para", "text": _paragraph_text(buffer)})
                    buffer = []
                blocks.append({"kind": "heading", "level": toc_level or 2, "text": text})
            elif _display_math(text) and not buffer:
                # 独立一行的公式（扫描本里很常见：居中、没有汉字、以等号为主）。
                blocks.append({"kind": "formula", "text": text})
            else:
                if buffer and (gap > typical * 1.1 or indented):
                    blocks.append({"kind": "para", "text": _paragraph_text(buffer)})
                    buffer = []
                buffer.append(text)
            last_bottom = item["y1"]
        if buffer:
            blocks.append({"kind": "para", "text": _paragraph_text(buffer)})
    return blocks


# ---------------------------------------------------------------- 主体


class Pdf:
    def __init__(self, path: str | Path, work: str | Path | None = None) -> None:
        import pypdfium2 as pdfium

        self.path = Path(path)
        self.work = Path(work) if work else self.path.parent / (
            self.path.stem + ".aleai-pdf"
        )
        self.work.mkdir(parents=True, exist_ok=True)
        self._images_dir = self.work / "images"
        self._cache_dir = self.work / "cache"

        started = _now()
        self._doc = pdfium.PdfDocument(self.path)
        self.open_ms = int((_now() - started) * 1000)
        self.total = len(self._doc)
        self.digest = _sha1_file(self.path)

        started = _now()
        self.toc = self._read_toc()
        self.toc_ms = int((_now() - started) * 1000)
        self.labels = self._read_labels()
        self._kind_cache: dict[int, str] = {}
        self._vision_session = None
        self._vision_note: dict[int, str] = {}
        self._toc_pages: set[int] = set()
        # 每段图的宽度：1280 是实测“看图能读清下标、又不会被传输层缩小”的值。
        self.band_width = 1280
        self.vision_mode = "all"
        try:
            import pdfvision

            settings = pdfvision.load_api_settings()
            self.band_width = max(960, min(1600, int(settings.get("band_width") or 1280)))
            self.vision_mode = str(settings.get("mode") or "all")
        except Exception:  # noqa: BLE001
            pass

    # -- 元数据 -----------------------------------------------------------

    def _read_toc(self) -> list[dict]:
        out: list[dict] = []
        try:
            for bookmark in self._doc.get_toc(max_depth=4):
                try:
                    title = (bookmark.get_title() or "").strip()
                except Exception:  # noqa: BLE001
                    title = ""
                page = None
                try:
                    dest = bookmark.get_dest()
                    if dest is not None:
                        page = dest.get_index()
                except Exception:  # noqa: BLE001
                    page = None
                if not title or page is None:
                    continue
                out.append({"level": int(bookmark.level), "title": title, "page": int(page) + 1})
        except Exception:  # noqa: BLE001
            return []
        return out

    def _toc_heads(self, index: int) -> list[dict]:
        """这一页上、书签里登记过的标题（页码从 0 起）。"""
        page = index + 1
        out: list[dict] = []
        for entry in self.toc:
            if entry["page"] != page:
                continue
            norm = _normalize(entry["title"])
            if len(norm) < 3:
                continue
            out.append(
                {
                    "title": entry["title"],
                    "norm": norm,
                    "level": max(1, min(6, int(entry["level"]) + 1)),
                }
            )
        return out

    def _read_labels(self) -> dict[int, str]:
        out: dict[int, str] = {}
        try:
            for index in range(min(self.total, 40)):
                label = ""
                try:
                    label = str(self._doc.get_page_label(index) or "").strip()
                except Exception:  # noqa: BLE001
                    label = ""
                if label:
                    out[index + 1] = label
        except Exception:  # noqa: BLE001
            pass
        return out

    def meta(self) -> dict:
        return {
            "ok": True,
            "file": str(self.path),
            "name": self.path.name,
            "total": self.total,
            "digest": self.digest[:16],
            "open_ms": self.open_ms,
            "toc_ms": self.toc_ms,
            "toc": self.toc,
            "labels": self.labels,
        }

    def kind(self, index: int) -> str:
        """文字页还是扫描页——只看这一页，不猜全本。"""
        if index in self._kind_cache:
            return self._kind_cache[index]
        page = self._doc[index]
        try:
            textpage = page.get_textpage()
            try:
                chars = textpage.count_chars()
            finally:
                textpage.close()
        finally:
            page.close()
        value = "text" if chars >= MIN_TEXT_CHARS else "scan"
        self._kind_cache[index] = value
        return value

    # -- 单页 -------------------------------------------------------------

    def render(self, index: int, width: int = 0) -> bytes:
        """把第 index 页（0 起）渲成 PNG。宽度按像素算，默认按页宽铺满。"""
        import pypdfium2 as pdfium

        page = self._doc[index]
        try:
            page_width = float(page.get_width()) or 1.0
            target = max(420, min(MAX_RENDER_WIDTH, width or MAX_RENDER_WIDTH))
            scale = target / page_width
            image = _render_pil(page, scale)
        finally:
            page.close()
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=False, compress_level=6)
        return buffer.getvalue()

    def page(self, index: int, width: int = 0, force: str = "") -> dict:
        """第 index 页（0 起）的 Markdown。结果按 (文件, 页, 版本) 缓存。"""
        index = max(0, min(self.total - 1, int(index)))
        kind = force or self.kind(index)

        # 人（或助手）校对过的整页优先：OCR 再准也不如把错字改正一次。
        edited = self._edited_path(index)
        if edited.is_file():
            try:
                text = edited.read_text(encoding="utf-8")
            except OSError:
                text = ""
            if text.strip():
                return {
                    "ok": True,
                    "page": index + 1,
                    "total": self.total,
                    "kind": kind,
                    "label": self.labels.get(index + 1, ""),
                    "markdown": text,
                    "images": 0,
                    "math": {"formulas": text.count("$$"), "spans": text.count("$") // 2},
                    "edited": True,
                    "ms": 0,
                    "cached": True,
                }

        cached = self._cache_get(index, kind)
        if cached is not None:
            return {**cached, "cached": True}

        started = _now()
        heads = self._toc_heads(index)

        # 看图转写：扫描页用它把上下标、∅、φ 读对；文字版也走它，但额外把这一页的
        # 文字层当“符号字典”一起发过去——统一两条路，避免生成软件差异带来的格式漂移。
        # 本地 OCR / 文字层提取退居兜底：没 key、断网、模型抽风时仍然能读。
        if not force and self._vision_allowed(kind):
            cached_vision = self._vision_cached(index)
            if cached_vision:
                return cached_vision
            try:
                return self._vision_page(index, kind)
            except Exception as exc:  # noqa: BLE001
                vision_error = str(exc)
                self._vision_note[index] = vision_error
                _log("vision 失败，退回本地解析：%s" % vision_error)

        blocks: list[dict] = []
        images = 0
        if kind == "text":
            blocks, images = self._text_blocks(index, heads)
            if not blocks:
                kind = "scan"
        if kind == "scan":
            blocks = self._scan_blocks(index, heads, len(self.toc) >= 5)
        markdown = _blocks_to_markdown(blocks)
        if not markdown.strip():
            markdown = "*这一页没有可提取的内容。*"
        formulas = sum(1 for block in blocks if block["kind"] == "formula")
        spans = sum(int(block.get("math") or 0) for block in blocks)
        payload = {
            "ok": True,
            "page": index + 1,
            "total": self.total,
            "kind": kind,
            "label": self.labels.get(index + 1, ""),
            "markdown": markdown,
            "images": images,
            "math": {"formulas": formulas, "spans": spans},
            "ms": int((_now() - started) * 1000),
        }
        self._cache_put(index, kind, payload)
        return {**payload, "cached": False}

    def _text_blocks(self, index: int, heads: list[dict] | None = None) -> tuple[list[dict], int]:
        heads = heads or []
        page = self._doc[index]
        try:
            width = float(page.get_width())
            height = float(page.get_height())
            # 先把位图区域量出来：落在图里的文字是图里的标签（“杂，因为当它分支时它”
            # 这种），按 y 排进去会把正文切得七零八落，必须先摘掉。
            images, regions = self._page_images(page, index, width, height)
            textpage = page.get_textpage()
            try:
                chars = _chars_of(textpage)
            finally:
                textpage.close()
            chars = _drop_inside(chars, regions)
            chars, side_labels = _drop_side_labels(chars, width)
            lines = [line for line in _lines_of(chars) if not _is_furniture(line, height)]
            body = _body_size(lines)
            sizes = sorted({round(line["s"], 1) for line in lines if line["s"] >= body * 1.18}, reverse=True)
            scale_factors = [round(size / body, 2) for size in sizes[:3]]
        finally:
            page.close()

        if not lines:
            return [], 0

        # 整页都是“大字”的页面（编码表、示意图、引文页）里，字号不能当标题用：
        # 那种页面按字号判会造出十几个假标题，读屏按 H 跳就全是碎片。
        candidates = [ln for ln in lines if _heading_level(ln, body, scale_factors)]
        headings_trusted = len(candidates) <= max(4, int(len(lines) * 0.2))

        blocks: list[dict] = []
        for column in _columns(lines, width):
            index_line = 0
            while index_line < len(column):
                line = column[index_line]
                # 书签登记过的标题优先：层级是作者标的，比猜字号可靠。
                toc_level = _match_toc(line["text"], heads)
                level = toc_level or (_heading_level(line, body, scale_factors) if headings_trusted else 0)
                if level:
                    blocks.append({"kind": "heading", "level": level, "text": line["text"]})
                    index_line += 1
                    continue
                # 独立成行的公式：单独一段，用 $$ 显示，交给 KaTeX。
                if _display_math(line["text"]):
                    blocks.append({"kind": "formula", "text": line["text"]})
                    index_line += 1
                    continue
                if CAPTION.match(line["text"]):
                    # 题注常常连占好几行，字号比正文小一档：一起收进这一段，
                    # 读屏念到“图 1.5”就知道要停了。
                    caption = [line["text"]]
                    cursor = index_line + 1
                    while cursor < len(column):
                        nxt = column[cursor]
                        smaller = nxt["s"] <= body * 0.95
                        close = (line["y0"] - nxt["y1"]) < max(2.0, line["s"] * 0.8)
                        if not smaller or not close or (
                            headings_trusted and _heading_level(nxt, body, scale_factors)
                        ):
                            break
                        caption.append(nxt["text"])
                        line = nxt
                        cursor += 1
                    blocks.append({"kind": "note", "text": _paragraph_text(caption)})
                    index_line = cursor
                    continue
                # 表格：往回最多 8 行找连续的“多断口”行
                table = None
                run = []
                probe = index_line
                while probe < len(column) and probe - index_line < 12:
                    candidate = column[probe]
                    if headings_trusted and _heading_level(candidate, body, scale_factors):
                        break
                    run.append(candidate)
                    probe += 1
                    if len(run) >= 2:
                        rows = _table_rows(run)
                        if rows and len(rows) >= 3:
                            table = rows
                if table:
                    blocks.append({"kind": "table", "rows": table})
                    index_line += len(table)
                    continue
                # 段落：同栏、字号相近、行距正常的连续行
                paragraph = [line["text"]]
                cursor = index_line + 1
                while cursor < len(column):
                    nxt = column[cursor]
                    gap = line["y0"] - nxt["y1"]
                    same_size = abs(nxt["s"] - line["s"]) <= max(0.8, line["s"] * 0.16)
                    if headings_trusted and _heading_level(nxt, body, scale_factors):
                        break
                    if not same_size or gap > line["s"] * 0.9 or gap < -line["s"] * 0.5:
                        break
                    paragraph.append(nxt["text"])
                    line = nxt
                    cursor += 1
                blocks.append({"kind": "para", "text": _paragraph_text(paragraph)})
                index_line = cursor

        for image in images:
            blocks.append(image)
        if side_labels:
            blocks.append(
                {"kind": "note", "text": f"（本页有 {side_labels} 处图内小字没有转写）"}
            )
        return blocks, len(images)

    def _page_images(
        self, page, index: int, width: float, height: float
    ) -> tuple[list[dict], list[tuple[float, float, float, float]]]:
        """把页内的位图对象取出来存盘。整页扫描图不当插图。

        返回 (要插入 Markdown 的插图块, 所有位图的矩形)。矩形给调用方用来
        把“图里的文字”从正文里摘掉。
        """
        import pypdfium2 as pdfium

        out: list[dict] = []
        regions: list[tuple[float, float, float, float]] = []
        page_area = max(1.0, width * height)
        count = 0
        try:
            objects = list(page.get_objects(filter=(pdfium.raw.FPDF_PAGEOBJ_IMAGE,), max_depth=2))
        except Exception:  # noqa: BLE001
            return [], []
        for obj in objects:
            try:
                left, bottom, right, top = obj.get_bounds()
            except Exception:  # noqa: BLE001
                continue
            if right <= left or top <= bottom:
                continue
            region = (left, bottom, right, top)
            regions.append(region)
            area = max(0.0, (right - left) * (top - bottom))
            if area / page_area >= FULL_PAGE_AREA:
                continue
            if area / page_area < IMAGE_MIN_AREA:
                continue
            count += 1
            try:
                data, suffix = self._image_bytes(obj)
            except Exception:  # noqa: BLE001
                continue
            if not data:
                continue
            name = f"p{index + 1:04d}-{count}" + (suffix or ".png")
            self._images_dir.mkdir(parents=True, exist_ok=True)
            (self._images_dir / name).write_bytes(data)
            out.append({"kind": "image", "src": f"images/{name}", "alt": f"第 {index + 1} 页的插图 {count}"})
        return out, regions

    @staticmethod
    def _image_bytes(obj) -> tuple[bytes, str]:
        try:
            raw = obj.get_data()
            if raw[:3] == b"\xff\xd8\xff":
                return raw, ".jpg"
            if raw[:8] == b"\x89PNG\r\n\x1a\n":
                return raw, ".png"
        except Exception:  # noqa: BLE001
            pass
        bitmap = obj.get_bitmap()
        try:
            image = bitmap.to_pil()
        finally:
            try:
                bitmap.close()
            except Exception:  # noqa: BLE001
                pass
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="PNG")
        return buffer.getvalue(), ".png"

    def _scan_blocks(
        self, index: int, heads: list[dict] | None = None, toc_authoritative: bool = False
    ) -> list[dict]:
        page = self._doc[index]
        try:
            page_width = float(page.get_width())
            scale = min(RENDER_DPI / 72.0, MAX_RENDER_WIDTH / max(page_width, 1.0))
            image = _render_pil(page, scale).convert("RGB")
        finally:
            page.close()
        # 注意：这里要传“像素宽度”，不是 PDF 点宽度——识别出来的框是像素坐标，
        # 拿点宽度当中线会把两栏判断错，读出来的目录就是两栏交错。
        return _ocr_blocks(image, float(image.width), heads, toc_authoritative)

    # -- 看图会话 ---------------------------------------------------------

    def _vision_dir(self) -> Path:
        folder = self.work / "vision" / self.digest[:16]
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _vision_allowed(self, kind: str) -> bool:
        """哪些页交给看图会话。

        `vision_mode`：
          * "all"（默认）——文字版和扫描版都走模型，统一标准；
          * "auto"——只有扫描页走模型，文字版用本地文字层（快、省钱）；
          * "off"——全本地。
        文字版这一路会把文字层当参考一起发送，所以比纯扫描版多几百个 token。
        """
        if kind not in ("text", "scan"):
            return False
        mode = (self.vision_mode or "all").strip().lower()
        if mode == "off":
            return False
        if mode == "auto" and kind != "scan":
            return False
        try:
            return self._vision().available
        except Exception:  # noqa: BLE001
            return False

    def _vision(self):
        """渲染器自己的看图会话，惰性创建；不可用就抛错，让调用方退回本地解析。"""
        import pdfvision

        if self._vision_session is None:
            self._vision_session = pdfvision.VisionSession()
        if not self._vision_session.available:
            raise RuntimeError("没有配置视觉模型")
        return self._vision_session

    def _vision_cached(self, index: int) -> dict | None:
        import pdfvision

        path = self._vision_dir() / f"{index + 1:05d}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("v") != pdfvision.VISION_PROMPT_VERSION or not data.get("markdown"):
            return None
        return {
            "ok": True,
            "page": index + 1,
            "total": self.total,
            "kind": "vision",
            "label": self.labels.get(index + 1, ""),
            "markdown": data["markdown"],
            "images": int(data.get("figures") or 0),
            "figures": int(data.get("figures") or 0),
            "figures_dropped": data.get("figures_dropped") or [],
            "math": {"formulas": data["markdown"].count("$$") // 2, "spans": data["markdown"].count("$") // 2},
            "vision": {"cached": True, "ms": data.get("ms"), "usage": data.get("usage")},
            "ms": 0,
            "cached": True,
        }

    def _text_layer(self, index: int, max_chars: int = 4000) -> str:
        """这一页自带的文字层，原样交给模型当符号字典。

        文字层的好处是字符准确、上下标常在（只是顺序和标题层级不可信）；
        正好补看图时“符号长得像但读不准”的短板。
        """
        page = self._doc[index]
        try:
            textpage = page.get_textpage()
            try:
                chars = textpage.count_chars()
                if chars <= 0:
                    return ""
                text = textpage.get_text_range(0, min(chars, max_chars)) or ""
            finally:
                textpage.close()
        finally:
            page.close()
        text = text.replace("\r", "\n")
        lines = [line.strip() for line in text.splitlines()]
        return _tidy("\n".join(line for line in lines if line).strip())

    def _vision_page(self, index: int, kind: str = "") -> dict:
        """渲三段 → 交给会话 → 把插图标记换成真图片 → 存下来。"""
        import pdfvision

        page = self._doc[index]
        page_image = None
        offsets: dict[str, int] = {}
        try:
            bands, page_image, offsets = pdfvision.render_bands(page, width=self.band_width)
        finally:
            page.close()
        # 文字版：把这一页的文字层一起发过去当参考。扫描版没有文字层，传空串。
        hint = ""
        if kind == "text":
            try:
                hint = self._text_layer(index)
            except Exception as exc:  # noqa: BLE001
                _log("取文字层失败：%s" % exc)
        session = self._vision()
        result = session.page_markdown(
            index + 1, bands, total=self.total, text_hint=hint
        )
        markdown = result["markdown"]
        # 模型说“这一页就是书的目录”：记在内存里（并落盘），以后找章节不用再猜。
        try:
            if pdfvision.TOC_MARK in markdown:
                markdown = markdown.replace(pdfvision.TOC_MARK, "").lstrip()
                self.remember_toc(index + 1)
                result["is_toc"] = True
        except Exception:  # noqa: BLE001
            pass
        # 插图坐标管理器：模型只给“哪张图、哪块坐标”，图由我们从上传的那份里裁。
        figures = 0
        dropped: list[str] = []
        try:
            manager = pdfvision.FigureManager(self.work, max_per_page=3)
            # 段名 → 哈希，好把模型给的哈希换回它在整页上的纵向偏移
            name_of = result.get("labels") or {}
            digest_offsets = {
                digest: offsets.get(name, 0) for digest, name in name_of.items()
            }
            applied = manager.apply(
                markdown,
                result.get("uploads") or {},
                index + 1,
                page_image=page_image,
                offsets=digest_offsets,
            )
            markdown = applied["markdown"]
            figures = int(applied["count"])
            dropped = applied["dropped"]
        except Exception as exc:  # noqa: BLE001
            _log("插图处理失败：%s" % exc)
        payload = {
            "v": pdfvision.VISION_PROMPT_VERSION,
            "page": index + 1,
            "markdown": markdown,
            "ms": result["ms"],
            "usage": result.get("usage") or {},
            "bands": self.band_width,
            "figures": figures,
            "figures_dropped": dropped,
        }
        path = self._vision_dir() / f"{index + 1:05d}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        _log("vision ok page=%d %dms" % (index + 1, result["ms"]))
        return {
            "ok": True,
            "page": index + 1,
            "total": self.total,
            "kind": "vision",
            "label": self.labels.get(index + 1, ""),
            "markdown": markdown,
            "images": figures,
            "figures": figures,
            "figures_dropped": dropped,
            "math": {"formulas": markdown.count("$$") // 2, "spans": markdown.count("$") // 2},
            "vision": {"cached": False, "ms": result["ms"], "usage": result.get("usage")},
            "ms": result["ms"],
            "cached": False,
        }

    # -- 校对过的页 -------------------------------------------------------

    def _edited_path(self, index: int) -> Path:
        folder = self.work / "edited"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{index + 1:05d}.md"

    def apply_page(self, index: int, markdown: str) -> dict:
        """把校对过的整页写下来，之后这一页永远用这份。"""
        index = max(0, min(self.total - 1, int(index)))
        text = (markdown or "").strip()
        if not text:
            raise ValueError("没有给要写入的内容")
        target = self._edited_path(index)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(text + "\n", encoding="utf-8")
        tmp.replace(target)
        return {"ok": True, "page": index + 1, "chars": len(text), "path": str(target)}

    def revert_page(self, index: int) -> dict:
        """撤销校对，回到 OCR 结果。"""
        index = max(0, min(self.total - 1, int(index)))
        target = self._edited_path(index)
        if target.is_file():
            target.unlink()
        return {"ok": True, "page": index + 1, "reverted": True}

    def search_cached(self, query: str, limit: int = 20) -> list[dict]:
        """在已经算过的页里找关键词（不重新 OCR、不调模型）。

        Ctrl+F 要能“全书找”，但扫描本重新识别一页要几秒，所以只搜缓存：
        已经翻过的页立刻有结果，没翻过的等翻到再搜。
        """
        needle = (query or "").strip()
        if len(needle) < 1:
            return []
        lowered = needle.lower()
        hits: list[dict] = []
        sources = [
            (self._vision_dir(), "*.json", "markdown"),
            (self._cache_dir / self.digest[:16], "*.json", "markdown"),
            (self.work / "edited", "*.md", None),
        ]
        seen: set[int] = set()
        for folder, pattern, key in sources:
            if not folder.is_dir():
                continue
            for path in folder.glob(pattern):
                try:
                    page = int(path.stem.split("-")[0])
                except ValueError:
                    continue
                if page in seen or not 1 <= page <= self.total:
                    continue
                try:
                    raw = path.read_text(encoding="utf-8")
                except OSError:
                    continue
                if key:
                    try:
                        text = json.loads(raw).get(key) or ""
                    except ValueError:
                        continue
                else:
                    text = raw
                index = text.lower().find(lowered)
                if index < 0:
                    continue
                seen.add(page)
                start = max(0, index - 30)
                snippet = text[start : index + len(needle) + 40].replace("\n", " ")
                hits.append({"page": page, "snippet": ("…" if start else "") + snippet + "…"})
                if len(hits) >= limit:
                    return sorted(hits, key=lambda item: item["page"])
        return sorted(hits, key=lambda item: item["page"])

    # -- 目录 -------------------------------------------------------------

    def outline(self, toc_pages: int = 2) -> dict:
        """这本书大概的目录、章节。

        顺序是“先信作者、再信读过的、最后才去猜”：
          1. 书签里有像样标题的 → 直接用；
          2. 这次会话里已经**读到过**目录页（看图时标出来的）→ 用那几页；
          3. 都没有 → 找目录页（书签标题像“目录”，否则扫前若干页），OCR 出来。
        """
        import re as _re

        def meaningful(title: str) -> bool:
            letters = _re.sub(r"[\W\d_]", "", title or "")
            return len(letters) >= 2

        real = [entry for entry in self.toc if meaningful(entry["title"])]
        if len(real) >= 8:
            return {
                "ok": True,
                "source": "bookmarks",
                "entries": real,
                "toc_pages": [],
                "total": self.total,
                "note": "page 是 PDF 页序号（从 1 起），不是书上印的页码。",
            }

        known = self.toc_pages()
        if known:
            pages = [self._page_brief(number) for number in known]
            return {
                "ok": True,
                "source": "remembered_toc",
                "toc_pages": sorted(known),
                "pages": pages,
                "total": self.total,
                "note": (
                    "这几页是这次会话里已经确认过的目录页（书本目录）。"
                    "直接用它们定位章节，不要再去猜页码。"
                ),
            }

        # 没书签，但有文字层：全书扫一遍字号就能把标题捞出来（一页几毫秒）。
        sample = [self.kind(index) for index in range(0, self.total, max(1, self.total // 12))]
        if sample and sample.count("text") >= max(1, int(len(sample) * 0.7)):
            entries = self._text_outline()
            if len(entries) >= 5:
                return {
                    "ok": True,
                    "source": "font_sizes",
                    "entries": entries,
                    "toc_pages": [],
                    "total": self.total,
                    "note": (
                        "这本书没有书签，标题是按字号和编号规则从文字层推出来的，"
                        "page 是 PDF 页序号；位置可能有几页偏差，跳过去后请核对标题。"
                    ),
                }

        found = self.find_toc(limit=2)
        if found.get("ok") and found.get("pages"):
            return {
                "ok": True,
                "source": "toc_pages",
                "bookmarks": len(self.toc),
                "toc_pages": found["toc_pages"],
                "pages": found["pages"],
                "total": self.total,
                "note": (
                    "这是目录页的原始识别结果，双栏和点线容易带噪声。"
                    "请把它整理成“篇章标题 + 书上页码”，并说明哪些是识别不清的。"
                ),
            }
        return {"ok": False, "error": "找不到目录页，也没有可用的书签"}

    def _page_brief(self, number: int) -> dict:
        result = self.page(number - 1)
        return {"page": number, "kind": result["kind"], "text": result["markdown"][:6000]}

    # -- 目录页记忆 -------------------------------------------------------

    def _toc_memory_path(self) -> Path:
        return self.work / "toc.json"

    def toc_pages(self) -> list[int]:
        """这次会话里确认过的目录页（内存 + 落盘，重启后同一本书还记得）。"""
        if self._toc_pages:
            return sorted(self._toc_pages)
        try:
            data = json.loads(self._toc_memory_path().read_text(encoding="utf-8"))
            pages = [int(item) for item in (data.get("pages") or [])]
        except (OSError, ValueError):
            pages = []
        self._toc_pages = set(pages)
        return sorted(self._toc_pages)

    def remember_toc(self, page: int) -> None:
        self._toc_pages.add(int(page))
        try:
            path = self._toc_memory_path()
            path.write_text(
                json.dumps({"pages": sorted(self._toc_pages)}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass
        _log("目录页已记住：%d" % int(page))

    def find_toc(self, limit: int = 2) -> dict:
        """主动找目录页：先看书签标题，再扫前若干页的页眉。

        扫描本没有能直接拿的目录，只能“读进去才记得”。所以这里扫一次、
        记住结果，之后 outline 就不用再猜了。
        """
        import re as _re

        candidates: list[int] = []
        for entry in self.toc:
            if _re.search(r"目录|contents|目\s*录", entry["title"], _re.I):
                if entry["page"] not in candidates:
                    candidates.append(entry["page"])

        if not candidates:
            scan_to = min(self.total, 24)
            for number in range(2, scan_to + 1):
                if self._looks_like_toc_page(number):
                    candidates.append(number)
                    break

        if not candidates:
            return {"ok": False, "error": "前 24 页没有找到“目录”字样"}

        first = candidates[0]
        for step in range(1, max(1, limit)):
            if first + step <= self.total:
                candidates.append(first + step)
        for number in candidates:
            self.remember_toc(number)
        pages = [self._page_brief(number) for number in candidates[: max(1, limit)]]
        return {
            "ok": True,
            "toc_pages": sorted(set(candidates)),
            "pages": pages,
            "total": self.total,
        }

    def _looks_like_toc_page(self, number: int) -> bool:
        """这一页顶上是不是写着“目录”。"""
        index = number - 1
        try:
            if self.kind(index) == "text":
                text = self._text_layer(index, max_chars=400)
                head = text[:120]
                return bool(re.search(r"目\s*录|contents", head, re.I))
            # 扫描页：低分辨率识别一遍，只看开头几行，别整页跑
            page = self._doc[index]
            try:
                scale = min(80 / 72.0, 900 / max(1.0, float(page.get_width())))
                image = _render_pil(page, scale).convert("L")
            finally:
                page.close()
            height = image.height
            image = image.crop((0, 0, image.width, max(40, int(height * 0.18))))
            items = OCR.lines(image)
            head = " ".join(item["text"] for item in items[:4])
            return bool(re.search(r"目\s*录|contents", head, re.I))
        except Exception:  # noqa: BLE001
            return False

    def _text_outline(self) -> list[dict]:
        """没有书签的文字版：把全书每页的标题候选串起来。

        一页几毫秒，四百页也就一两秒，比让用户一页页翻过去找章节快得多。
        """
        out: list[dict] = []
        for index in range(self.total):
            page = self._doc[index]
            try:
                textpage = page.get_textpage()
                try:
                    chars = _chars_of(textpage)
                finally:
                    textpage.close()
                height = float(page.get_height())
            finally:
                page.close()
            if not chars:
                continue
            lines = [line for line in _lines_of(chars) if not _is_furniture(line, height)]
            if not lines:
                continue
            # 目录页/索引页本身也是“短行 + 字号偏大”，会把整页条目当标题。
            # 判据：大部分行以 1-3 位数字收尾（书上的页码）。
            numbered = sum(1 for line in lines if re.search(r"\d{1,3}$", line["text"].strip()))
            if len(lines) >= 8 and numbered / len(lines) > 0.35:
                continue
            body = _body_size(lines)
            sizes = sorted(
                {round(line["s"], 1) for line in lines if line["s"] >= body * 1.18}, reverse=True
            )
            factors = [round(size / body, 2) for size in sizes[:3]]
            for line in lines:
                level = _heading_level(line, body, factors)
                title = line["text"].strip()
                # 印在“目录”页上的条目会带着书上页码（“致谢 7”），那不是标题。
                if re.search(r"\s\d{1,3}$", title):
                    continue
                if not _title_like(title):
                    continue
                if level and len(title) <= 40:
                    out.append({"level": min(4, level), "title": title, "page": index + 1})
                    if len(out) >= 400:
                        return out
        return out

    # -- 缓存 -------------------------------------------------------------

    def _cache_path(self, index: int, kind: str) -> Path:
        folder = self._cache_dir / self.digest[:16]
        folder.mkdir(parents=True, exist_ok=True)
        # 缓存文件名里带本文件的摘要：改了取词规则，旧结果自动作废。
        # 靠人工记得加 CACHE_VERSION 迟早会忘，那就会出现“改了代码没生效”。
        return folder / f"{index + 1:05d}-{kind}-{CODE_STAMP}.json"

    def _cache_get(self, index: int, kind: str) -> dict | None:
        path = self._cache_path(index, kind)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("v") != CACHE_VERSION:
            return None
        return data

    def _cache_put(self, index: int, kind: str, payload: dict) -> None:
        path = self._cache_path(index, kind)
        try:
            path.write_text(
                json.dumps({**payload, "v": CACHE_VERSION}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def close(self) -> None:
        try:
            self._doc.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> None:
    """命令行自检：pdfdoc.py <文件> [页码...]"""
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print("用法: pdfdoc.py <pdf> [页码 1 起]")
        return
    book = Pdf(sys.argv[1])
    meta = book.meta()
    print(
        f"{meta['name']}: {meta['total']} 页, 打开 {meta['open_ms']}ms, "
        f"书签 {len(meta['toc'])} 条 ({meta['toc_ms']}ms), digest {meta['digest']}"
    )
    for entry in meta["toc"][:8]:
        print(f"   L{entry['level']} {entry['title']} -> {entry['page']}")
    pages = [int(value) for value in sys.argv[2:]] or [1]
    for number in pages:
        started = _now()
        result = book.page(number - 1)
        elapsed = int((_now() - started) * 1000)
        print(f"\n--- 第 {number} 页 [{result['kind']}] {elapsed}ms 缓存={result['cached']} ---")
        print(result["markdown"][:1200])
    book.close()


if __name__ == "__main__":
    main()

