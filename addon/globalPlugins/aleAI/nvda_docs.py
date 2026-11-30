# -*- coding: utf-8 -*-
"""NVDA 用户指南检索：把官方文档切成片段，按关键词打分返回。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_CHUNKS: list[dict[str, str]] | None = None
_CJK = re.compile(r"[\u3400-\u9fff]")
_WORD = re.compile(r"[a-zA-Z0-9_]{2,}")


def _load() -> list[dict[str, str]]:
    global _CHUNKS
    if _CHUNKS is None:
        path = Path(__file__).with_name("data") / "nvda-guide.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            _CHUNKS = data.get("chunks") or []
        except Exception:
            _CHUNKS = []
    return _CHUNKS


def _terms(query: str) -> list[str]:
    query = query.lower()
    terms = set(_WORD.findall(query))
    chars = [c for c in query if _CJK.match(c)]
    for i in range(len(chars) - 1):
        terms.add(chars[i] + chars[i + 1])
    if not terms:
        terms = {query.strip()}
    return [t for t in terms if t]


def search(query: str, limit: int = 3, snippet: int = 700) -> list[dict[str, Any]]:
    chunks = _load()
    terms = _terms(query)
    scored: list[tuple[int, dict[str, str]]] = []
    for chunk in chunks:
        title = chunk.get("title", "")
        text = chunk.get("text", "")
        haystack = (title + "\n" + text).lower()
        score = 0
        for term in terms:
            count = haystack.count(term)
            if count:
                score += min(count, 6)
                if term in title.lower():
                    score += 4
        if score:
            scored.append((score, chunk))
    scored.sort(key=lambda item: -item[0])
    results = []
    for score, chunk in scored[:limit]:
        results.append(
            {
                "title": chunk.get("title", ""),
                "score": score,
                "text": chunk.get("text", "")[:snippet],
            }
        )
    return results


def stats() -> dict[str, int]:
    return {"chunks": len(_load())}
