# -*- coding: utf-8 -*-
"""上下文窗口管理：80% 触发压缩，压到 20%，旧内容归档、可检索、按月过期。

设计目标：
- 不一次性忘掉刚做的事：压缩只动最老的一段，最近几轮永远保留。
- 归档是"沉睡"的：不主动进上下文，只有模型调用 search_archive 才被翻出来。
- 纯标准库，可独立测试。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

CJK_RANGES = (
    (0x3000, 0x303F),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFF00, 0xFFEF),
)


def estimate_tokens(text: str) -> int:
    """保守估计：中文约 1 字 1 token，其它约 4 字符 1 token。"""
    if not text:
        return 0
    cjk = 0
    for ch in text:
        code = ord(ch)
        for low, high in CJK_RANGES:
            if low <= code <= high:
                cjk += 1
                break
    other = len(text) - cjk
    return int(cjk + other / 4) + 4


def _message_tokens(message: dict[str, Any]) -> int:
    content = message.get("content", "")
    if isinstance(content, list):
        total = 0
        for part in content:
            if isinstance(part, dict):
                if part.get("type") == "text":
                    total += estimate_tokens(str(part.get("text", "")))
                else:
                    total += 800  # 一张图按 800 token 粗算
        return total + 8
    total = estimate_tokens(str(content))
    for call in message.get("tool_calls") or []:
        total += estimate_tokens(json.dumps(call, ensure_ascii=False))
    return total + 8


@dataclass
class ContextManager:
    budget_tokens: int = 60000
    compress_at: float = 0.8
    target: float = 0.2
    archive_dir: Path | None = None
    retention_days: int = 30
    keep_recent: int = 4
    messages: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    last_compressed_at: float = 0.0
    archive_writes: int = 0

    # ---------- 基本操作 ----------

    def reset(self) -> None:
        self.messages = []
        self.summary = ""

    def add_user(self, text: str) -> None:
        self._append({"role": "user", "content": text})

    def add_assistant(self, text: str) -> None:
        if text:
            self._append({"role": "assistant", "content": text})

    def add_tool(self, name: str, content: str, tool_call_id: str = "") -> None:
        message: dict[str, Any] = {"role": "tool", "name": name, "content": content}
        if tool_call_id:
            message["tool_call_id"] = tool_call_id
        self._append(message)

    def add_message(self, message: dict[str, Any]) -> None:
        """原样加入一条消息（用于 assistant 的 tool_calls 等）。"""
        self._append(dict(message))

    def drop_images(self) -> int:
        """清掉所有带图的消息，返回清掉的条数。

        图片只对产生它的那一轮有用：跨回合留着，模型会把上一轮的画面当成
        现在的屏幕，或者拿旧图里的字符去套新验证码。新回合一律从零开始看图。
        """
        kept: list[dict[str, Any]] = []
        dropped = 0
        for message in self.messages:
            content = message.get("content")
            if isinstance(content, list) and any(
                isinstance(part, dict) and part.get("type") == "image_url" for part in content
            ):
                dropped += 1
                continue
            kept.append(message)
        if dropped:
            self.messages = kept
        return dropped

    def _append(self, message: dict[str, Any]) -> None:
        message["_tokens"] = _message_tokens(message)
        message["_ts"] = time.time()
        self.messages.append(message)

    def total_tokens(self) -> int:
        return sum(int(m.get("_tokens", 0)) for m in self.messages) + estimate_tokens(self.summary)

    def api_messages(self, system_prompt: str) -> list[dict[str, Any]]:
        system = system_prompt
        if self.summary:
            system += "\n\n【更早对话的摘要】\n" + self.summary
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for message in self.messages:
            clean = {k: v for k, v in message.items() if not k.startswith("_")}
            out.append(clean)
        return out

    # ---------- 压缩 ----------

    def needs_compress(self) -> bool:
        return self.total_tokens() > self.budget_tokens * self.compress_at

    def compress(self, summarize: Callable[[str], str] | None) -> dict[str, Any]:
        """压缩最老的一段，直到回落到目标水位。返回统计信息。"""
        before = self.total_tokens()
        target_tokens = int(self.budget_tokens * self.target)
        # 保留最近 keep_recent 条，其余按从老到新移出
        movable = max(0, len(self.messages) - self.keep_recent)
        if movable <= 0:
            return {"compressed": 0, "before": before, "after": before}
        removed: list[dict[str, Any]] = []
        while self.messages and len(self.messages) > self.keep_recent:
            if self.total_tokens() <= target_tokens:
                break
            removed.append(self.messages.pop(0))
        if not removed:
            return {"compressed": 0, "before": before, "after": before}
        text = _render(removed)
        new_summary = ""
        if summarize is not None:
            try:
                new_summary = summarize(text) or ""
            except Exception:  # noqa: BLE001
                new_summary = ""
        if new_summary:
            self.summary = (self.summary + "\n" + new_summary).strip()[-4000:]
        else:
            self.summary = (self.summary + "\n[早期对话已归档，可用 search_archive 检索]").strip()
        self._archive(removed)
        self.last_compressed_at = time.time()
        return {
            "compressed": len(removed),
            "before": before,
            "after": self.total_tokens(),
        }

    def maybe_compress(self, summarize: Callable[[str], str] | None) -> dict[str, Any] | None:
        if not self.needs_compress():
            return None
        return self.compress(summarize)

    # ---------- 归档 ----------

    def _archive_path(self) -> Path:
        base = self.archive_dir or Path("archive")
        base.mkdir(parents=True, exist_ok=True)
        return base / (time.strftime("%Y-%m") + ".jsonl")

    def _archive(self, messages: list[dict[str, Any]]) -> None:
        path = self._archive_path()
        with path.open("a", encoding="utf-8") as handle:
            for message in messages:
                record = {
                    "ts": message.get("_ts", time.time()),
                    "role": message.get("role", ""),
                    "name": message.get("name", ""),
                    "content": _content_text(message),
                }
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.archive_writes += 1

    def purge_old(self, now: float | None = None) -> int:
        """删除超过保留期的归档文件，返回删除数量。"""
        base = self.archive_dir or Path("archive")
        if not base.is_dir():
            return 0
        now = now if now is not None else time.time()
        cutoff = now - self.retention_days * 86400
        removed = 0
        for path in base.glob("*.jsonl"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed

    def search_archive(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        base = self.archive_dir or Path("archive")
        if not base.is_dir() or not query.strip():
            return []
        needle = query.casefold()
        hits: list[dict[str, Any]] = []
        files = sorted(base.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files[:12]:
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                try:
                    record = json.loads(line)
                except Exception:
                    continue
                content = str(record.get("content", ""))
                if needle in content.casefold():
                    hits.append(
                        {
                            "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(record.get("ts", 0))),
                            "role": record.get("role", ""),
                            "snippet": _snippet(content, needle),
                        }
                    )
                    if len(hits) >= limit:
                        return hits
        return hits

    # ---------- 持久化 ----------

    def to_state(self) -> dict[str, Any]:
        return {"summary": self.summary, "messages": self.messages}

    def save_state(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_state(), ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def load_state(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        self.summary = str(data.get("summary", ""))
        messages = data.get("messages") or []
        clean: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            # 旧会话只保留纯文本问答，避免 tool_calls 与 tool 结果不配对导致接口报错。
            if message.get("role") == "tool" or message.get("tool_calls"):
                continue
            if not isinstance(message.get("content"), str):
                continue
            clean.append(message)
        self.messages = clean
        for message in self.messages:
            message.setdefault("_tokens", _message_tokens(message))
            message.setdefault("_ts", time.time())


CLEAR_VERBS = ("清空", "清除", "删除", "重置", "忘掉", "重新开始")
CLEAR_NOUNS = ("上下文", "缓存", "历史记录", "历史", "对话记录", "对话", "聊天", "会话", "记忆", "记录")
CLEAR_BLOCKERS = ("浏览器", "网页历史", "下载记录", "文件记录", "播放记录")


def is_clear_request(text: str) -> bool:
    """判断一句话是不是明确的“清空上下文/缓存”指令，避免把提问误当指令。"""
    compact = "".join(
        ch for ch in str(text or "") if not ch.isspace() and ch not in "，。！？、,.!?；;：:"
    )
    if not compact or len(compact) > 60:
        return False
    if compact.endswith("吗") or any(
        word in compact for word in ("怎么", "如何", "为什么", "能不能", "要不要")
    ):
        return False
    if any(word in compact for word in CLEAR_BLOCKERS):
        return False
    if not any(verb in compact for verb in CLEAR_VERBS):
        return False
    return any(noun in compact for noun in CLEAR_NOUNS)


def prune_images(messages: list[dict[str, Any]], keep: int = 2) -> int:
    """只保留最近 keep 张截图消息，返回移走的数量。

    一轮验证码常会截十几张近似图；留着会让模型在碎片之间反复比较，
    把早先的错误读法当成依据。详情在文字里，图可以随时重新截。
    """
    if keep < 0:
        keep = 0
    indices = []
    for index, message in enumerate(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, list) and any(
            isinstance(part, dict) and part.get("type") == "image_url" for part in content
        ):
            indices.append(index)
    if len(indices) <= keep:
        return 0
    for index in reversed(indices[:-keep]):
        del messages[index]
    return len(indices) - keep


def _content_text(message: dict[str, Any]) -> str:
    content = message.get("content", "")
    if isinstance(content, list):
        return " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return str(content)


def _render(messages: list[dict[str, Any]]) -> str:
    lines = []
    for message in messages:
        role = {"user": "用户", "assistant": "助手", "tool": "工具"}.get(message.get("role"), "其他")
        lines.append(f"{role}：{_content_text(message)}")
    return "\n".join(lines)


def _snippet(text: str, needle: str, width: int = 120) -> str:
    index = text.casefold().find(needle)
    if index < 0:
        return text[:width]
    start = max(0, index - width // 2)
    return ("…" if start else "") + text[start : start + width] + "…"
