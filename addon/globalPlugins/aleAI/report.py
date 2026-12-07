# -*- coding: utf-8 -*-
"""一键导出诊断包（AME_REPORT_时间_用户名.zip）。

给测试者反馈 bug 用：不写遥测，让用户手动点一下，把“平时排查要看的东西”
打包到下载文件夹。内容分三类：

1. 日志：ale-ai.log（带时间戳的事件流）、stt.log、viewer.log、install.log；
2. 现场：shots/ 最近的截图、sessions/ 会话记录、scene.json、history.json；
3. 记录：config.json（密钥打码）、consent.json、PDF 转写的源 JSON/校对稿，
   以及每个文件的 SHA256（manifest.json），方便对上具体是哪一次识别。

本模块只用标准库，不 import 任何 NVDA 模块，方便以后搬到独立程序里。
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import platform
import re
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

PREFIX = "AME_REPORT_"
MAX_TOTAL_BYTES = 160 * 1024 * 1024  # 压缩前总量上限，避免把下载目录塞爆
MAX_SHOTS = 30
MAX_PDF_RECORDS = 120
MAX_LOG_BYTES = 12 * 1024 * 1024

_SECRET_KEYS = re.compile(r"(api[_-]?key|token|secret|password|passwd|授权|密钥)", re.I)


@dataclass
class Entry:
    source: Path
    arcname: str
    size: int
    mtime: float


def _safe_name(text: str, fallback: str = "user") -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_.-]+", "_", (text or "").strip())
    return cleaned.strip("._") or fallback


def report_name(when: float | None = None, user: str | None = None) -> str:
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(when))
    return f"{PREFIX}{stamp}_{_safe_name(user if user is not None else getpass.getuser())}.zip"


def downloads_dir() -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    for name in ("Downloads", "Desktop", "Documents"):
        candidate = home / name
        if candidate.is_dir():
            return candidate
    return home


def redact(value: Any) -> Any:
    """把配置里的密钥类字段打码；其余原样返回。"""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if _SECRET_KEYS.search(str(key)) and isinstance(item, str) and item:
                out[key] = item[:4] + "…" + item[-2:] if len(item) > 8 else "***"
            else:
                out[key] = redact(item)
        return out
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _collect(config_dir: Path) -> list[Entry]:
    entries: list[Entry] = []

    def add(path: Path, arcname: str, limit: int | None = None) -> None:
        try:
            if not path.is_file():
                return
            size = path.stat().st_size
        except OSError:
            return
        if limit is not None and size > limit:
            return
        entries.append(Entry(path, arcname, size, path.stat().st_mtime))

    # 1. 日志
    for name in ("ale-ai.log", "stt.log", "viewer.log", "install.log"):
        add(config_dir / name, f"logs/{name}", limit=MAX_LOG_BYTES)

    # 2. 现场
    for name in ("scene.json", "history.json", "doc-history.json", "viewer.json", "thinking.jsonl"):
        add(config_dir / name, f"state/{name}")
    shots = config_dir / "shots"
    if shots.is_dir():
        files = sorted(
            (item for item in shots.iterdir() if item.suffix.lower() in {".jpg", ".jpeg", ".png"}),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )[:MAX_SHOTS]
        for item in reversed(files):
            add(item, f"shots/{item.name}")
    sessions = config_dir / "sessions"
    if sessions.is_dir():
        for item in sorted(sessions.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:5]:
            add(item, f"sessions/{item.name}")

    # 3. 记录：配置（打码后单独写）与 PDF 源文件
    add(config_dir / "consent.json", "meta/consent.json")
    archives = config_dir / "context"
    if archives.is_dir():
        for item in sorted(archives.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]:
            add(item, f"context/{item.name}", limit=MAX_LOG_BYTES)
    pdf_root = config_dir / "pdf"
    if pdf_root.is_dir():
        picked = 0
        for folder in sorted(pdf_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)[:2]:
            if not folder.is_dir():
                continue
            # vision 下面还有一层哈希目录：vision/<哈希>/00001.json
            for sub, pattern, limit in (("vision", "*.json", 4000), ("edited", "*.md", None)):
                directory = folder / sub
                if not directory.is_dir():
                    continue
                files = sorted(directory.rglob(pattern), key=lambda p: p.name)
                for item in files[:limit]:
                    if picked >= MAX_PDF_RECORDS:
                        break
                    relative = item.relative_to(folder).as_posix()
                    add(item, f"pdf/{folder.name}/{relative}")
                    picked += 1
    return entries


def _trim(entries: list[Entry], max_bytes: int = MAX_TOTAL_BYTES) -> list[Entry]:
    """按“日志→现场→记录”的顺序装，超了就从最旧的记录开始丢。"""
    total = 0
    kept: list[Entry] = []
    for entry in entries:
        if total + entry.size > max_bytes:
            continue
        kept.append(entry)
        total += entry.size
    return kept


def _environment(config_dir: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "user": getpass.getuser(),
        "host": platform.node(),
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "config_dir": str(config_dir),
    }
    try:
        import addonHandler  # type: ignore

        info["addon_version"] = addonHandler.getCodeAddon().manifest.get("version", "")
    except Exception:  # noqa: BLE001
        info["addon_version"] = ""
    try:
        import buildVersion  # type: ignore

        info["nvda_version"] = getattr(buildVersion, "version", "")
        info["nvda_api"] = getattr(buildVersion, "apiVersion", "")
    except Exception:  # noqa: BLE001
        info["nvda_version"] = ""
    return info


def build_report(
    config_dir: Path | str,
    dest_dir: Path | str | None = None,
    when: float | None = None,
    user: str | None = None,
) -> Path:
    """生成诊断包，返回 zip 的完整路径。"""
    config = Path(config_dir)
    target_dir = Path(dest_dir) if dest_dir else downloads_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / report_name(when, user)

    entries = _trim(_collect(config))
    manifest: list[dict[str, Any]] = []
    for entry in entries:
        try:
            digest = _sha256(entry.source)
        except OSError:
            continue
        manifest.append(
            {
                "path": entry.arcname,
                "size": entry.size,
                "sha256": digest,
                "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(entry.mtime)),
            }
        )

    summary = _environment(config)
    summary["file_count"] = len(manifest)
    summary["total_bytes"] = sum(item["size"] for item in manifest)

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for item in manifest:
            entry = next(candidate for candidate in entries if candidate.arcname == item["path"])
            archive.write(entry.source, item["path"])
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr("environment.json", json.dumps(summary, ensure_ascii=False, indent=2))
        settings_file = config / "config.json"
        if settings_file.is_file():
            try:
                data = json.loads(settings_file.read_text(encoding="utf-8"))
                archive.writestr(
                    "meta/config.redacted.json",
                    json.dumps(redact(data), ensure_ascii=False, indent=2),
                )
            except (OSError, ValueError):
                pass
        archive.writestr("README.txt", _readme(len(manifest), folder=target_dir))
    return path


def _readme(count: int, folder: Path) -> str:
    return (
        "AME 诊断包\n"
        "==========\n\n"
        f"文件数：{count}\n"
        "内容：logs/ 事件日志；shots/ 最近截图；sessions/ 会话；"
        "pdf/ 转写源文件；meta/ 配置（密钥已打码）；manifest.json 每个文件的 SHA256。\n\n"
        "用法：把整个 zip 发给开发者。manifest.json 里的哈希可以核对某一次识别"
        "用的是哪份源文件。\n"
        f"导出位置：{folder}\n"
    )


def _cli() -> int:
    args = sys.argv[1:]
    config = args[0] if args else str(Path(os.environ.get("APPDATA", "")) / "nvda" / "ale-ai")
    dest = args[1] if len(args) > 1 else None
    out = build_report(config, dest)
    print(str(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
