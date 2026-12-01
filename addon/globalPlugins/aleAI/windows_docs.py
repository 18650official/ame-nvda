# -*- coding: utf-8 -*-
"""Windows 快捷键知识库：从两份 Microsoft Support HTML 抽取并检索。"""

from __future__ import annotations

import json
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "windows-shortcuts.json"


def load() -> list[str]:
    try:
        return list(json.loads(DATA.read_text(encoding="utf-8")))
    except Exception:
        return []


def search(query: str, limit: int = 8) -> list[str]:
    items = load()
    tokens = [t.lower() for t in str(query).split() if t.strip()]
    if not tokens:
        return items[:limit]
    scored = []
    for line in items:
        low = line.lower()
        score = sum(3 if t in low else 0 for t in tokens)
        if score:
            scored.append((score, line))
    scored.sort(key=lambda pair: -pair[0])
    return [line for _score, line in scored[:limit]]
