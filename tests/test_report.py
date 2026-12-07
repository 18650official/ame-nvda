# -*- coding: utf-8 -*-
"""诊断包（一键导出）的测试。

这个功能是给测试者用的：导出的东西要能定位问题、不能泄露密钥、
文件名要能一眼看出是谁什么时候导的。三件事都写进测试里。
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "addon" / "globalPlugins" / "aleAI"))

import report  # noqa: E402


def _make_config(root: Path) -> Path:
    (root / "shots").mkdir(parents=True)
    (root / "sessions").mkdir()
    (root / "pdf" / "book-abc123" / "vision" / "hash1").mkdir(parents=True)
    (root / "pdf" / "book-abc123" / "edited").mkdir(parents=True)
    (root / "ale-ai.log").write_text(
        json.dumps({"ts": "2026-12-08 01:00:00", "event": "turn_start"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (root / "stt.log").write_text("stt ready\n", encoding="utf-8")
    (root / "scene.json").write_text('{"turn": 3}', encoding="utf-8")
    (root / "shots" / "1-a.jpg").write_bytes(b"fake-jpeg")
    (root / "sessions" / "last.json").write_text('{"messages": []}', encoding="utf-8")
    (root / "pdf" / "book-abc123" / "vision" / "hash1" / "00001.json").write_text(
        '{"markdown": "第一页"}', encoding="utf-8"
    )
    (root / "pdf" / "book-abc123" / "edited" / "1.md").write_text("改过的第一页", encoding="utf-8")
    (root / "config.json").write_text(
        json.dumps(
            {
                "api": {"api_key": "sk-1234567890abcdef", "model": "deepseek-chat"},
                "voice": {"stt_api_key": "short"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return root


def test_report_name_shape(tmp_path: Path) -> None:
    name = report.report_name(when=1765000000.0, user="张三 1")
    assert name.startswith("AME_REPORT_")
    assert name.endswith(".zip")
    assert "张三" not in name  # 中文用户名会被替换成安全字符
    assert " " not in name


def test_report_contains_logs_shots_and_records(tmp_path: Path) -> None:
    config = _make_config(tmp_path / "cfg")
    dest = tmp_path / "out"
    path = report.build_report(config, dest, when=1765000000.0, user="tester")
    assert path.is_file()
    assert path.parent == dest
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
    assert "logs/ale-ai.log" in names
    assert "logs/stt.log" in names
    assert "shots/1-a.jpg" in names
    assert "sessions/last.json" in names
    assert "state/scene.json" in names
    assert "pdf/book-abc123/vision/hash1/00001.json" in names
    assert "pdf/book-abc123/edited/1.md" in names
    assert "manifest.json" in names
    assert "environment.json" in names


def test_manifest_hashes_match_files(tmp_path: Path) -> None:
    config = _make_config(tmp_path / "cfg")
    path = report.build_report(config, tmp_path / "out", when=1765000000.0, user="tester")
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        for item in manifest:
            import hashlib

            payload = archive.read(item["path"])
            assert hashlib.sha256(payload).hexdigest() == item["sha256"], item["path"]
            assert len(payload) == item["size"]


def test_secrets_are_redacted(tmp_path: Path) -> None:
    config = _make_config(tmp_path / "cfg")
    path = report.build_report(config, tmp_path / "out", when=1765000000.0, user="tester")
    with zipfile.ZipFile(path) as archive:
        text = archive.read("meta/config.redacted.json").decode("utf-8")
        assert "sk-1234567890abcdef" not in text
        data = json.loads(text)
    assert data["api"]["api_key"] != "sk-1234567890abcdef"
    assert data["api"]["model"] == "deepseek-chat"
    assert data["voice"]["stt_api_key"] == "***"


def test_redact_keeps_ordinary_values() -> None:
    payload = {"api": {"model": "deepseek-chat", "api_key": "abcdefghijklmnop"}}
    out = report.redact(payload)
    assert out["api"]["model"] == "deepseek-chat"
    assert out["api"]["api_key"].startswith("abcd")
    assert "jklmnop" not in out["api"]["api_key"]
