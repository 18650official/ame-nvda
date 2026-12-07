# -*- coding: utf-8 -*-
"""PDF 后台工人：由渲染窗口（AleAIDoc.exe）拉起，一个进程管一本 PDF。

为什么是常驻进程而不是一次一调：

* OCR 模型加载一次要两三秒，一次一调等于每页都重新加载；
* pdfium 打开文档、取书签、算文件摘要也要时间；
* 用户顺着往下读时，下一页的识别要能提前做好准备。

协议：stdin/stdout 上的行分隔 JSON（UTF-8）。真正的协议通道是进程启动时
抓住的那根 stdout，随后 stdout 被指到 stderr——任何库的 print 都不会污染协议。

命令（每行一个 JSON）：

    {"cmd": "meta"}
    {"cmd": "window", "n": 20}        当前页 + 前后各一页，边算边推事件
    {"cmd": "render", "n": 20, "width": 1400}
    {"cmd": "pit", "n": 20}           只报告这一页是文字页还是扫描页
    {"cmd": "quit"}

事件（每行一个 JSON，全部带 event 字段）：

    {"event": "ready", "total": 428, ...}
    {"event": "image", "page": 20, "src": "pdfpage/p0020-1400.png"}
    {"event": "page",  "page": 19, "kind": "scan", "markdown": "..."}
    {"event": "done",  "batch": 7}
    {"event": "error", "page": 20, "error": "..."}
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

PROTO = sys.stdout.buffer


def watch_parent(parent_pid: int) -> None:
    """父进程（渲染窗口）没了就立刻退出。

    否则窗口被强杀、崩溃、关掉之后，这个进程还会把手上那一页 OCR 跑完——
    对 8G 内存的老机器来说，那就是“窗口已经关了，风扇还在狂转”。
    """
    if parent_pid <= 0:
        return
    SYNCHRONIZE = 0x00100000
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, parent_pid)
    if not handle:
        return
    try:
        while True:
            # 有信号 = 父进程退出；0 = 还在跑。
            if kernel32.WaitForSingleObject(handle, 3000) == 0:
                os._exit(0)
    finally:
        try:
            kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            pass


def send(payload: dict) -> None:
    try:
        PROTO.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
        PROTO.flush()
    except (BrokenPipeError, OSError):
        # 窗口没了，工人也该走了。
        raise SystemExit(0)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--work", default="")
    parser.add_argument("--width", type=int, default=1400)
    parser.add_argument("--neighbors", type=int, default=1)
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args()

    # 协议通道先抓住，再把 stdout 指到 stderr：之后谁 print 都不影响协议。
    global PROTO
    PROTO = sys.stdout.buffer
    sys.stdout = sys.stderr

    threading.Thread(
        target=watch_parent, args=(args.parent_pid,), daemon=True, name="parent-watch"
    ).start()

    try:
        import pdfdoc
    except Exception as exc:  # noqa: BLE001
        send({"event": "error", "error": f"加载 pdfdoc 失败：{exc}"})
        return

    try:
        book = pdfdoc.Pdf(args.source, args.work or None)
    except Exception as exc:  # noqa: BLE001
        send({"event": "error", "error": f"打不开 PDF：{exc}"})
        return

    page_dir = book.work / "pdfpage"
    page_dir.mkdir(parents=True, exist_ok=True)

    meta = book.meta()
    send(
        {
            "event": "ready",
            "file": meta["file"],
            "name": meta["name"],
            "total": meta["total"],
            "digest": meta["digest"],
            "toc": meta["toc"],
            "labels": meta["labels"],
            "open_ms": meta["open_ms"],
        }
    )

    def render(number: int, width: int) -> dict:
        index = max(0, min(book.total - 1, number - 1))
        width = max(420, min(pdfdoc.MAX_RENDER_WIDTH, int(width)))
        name = f"p{index + 1:04d}-{width}.png"
        target = page_dir / name
        started = time.monotonic()
        if not target.is_file() or target.stat().st_size < 1024:
            data = book.render(index, width)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(target)
        return {
            "event": "image",
            "page": index + 1,
            "src": f"pdfpage/{name}",
            "ms": int((time.monotonic() - started) * 1000),
        }

    def window(number: int, width: int) -> None:
        total = book.total
        number = max(1, min(total, int(number)))
        batch = number
        send(render(number, width))
        order = [number]
        for step in range(1, max(0, args.neighbors) + 1):
            if number - step >= 1:
                order.append(number - step)
            if number + step <= total:
                order.append(number + step)
        for page in order:
            started = time.monotonic()
            try:
                result = book.page(page - 1)
            except Exception as exc:  # noqa: BLE001
                send({"event": "error", "page": page, "error": str(exc), "batch": batch})
                continue
            send(
                {
                    "event": "page",
                    "page": page,
                    "kind": result["kind"],
                    "label": result.get("label") or "",
                    "markdown": result["markdown"],
                    "cached": bool(result.get("cached")),
                    "ms": int((time.monotonic() - started) * 1000),
                    "batch": batch,
                }
            )
        send({"event": "done", "batch": batch, "page": number})

    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            send({"event": "error", "error": "命令不是 JSON"})
            continue
        cmd = str(request.get("cmd") or "")
        try:
            if cmd == "meta":
                send({"event": "meta", **book.meta()})
            elif cmd == "window":
                window(int(request.get("n") or 1), int(request.get("width") or args.width))
            elif cmd == "render":
                send(render(int(request.get("n") or 1), int(request.get("width") or args.width)))
            elif cmd == "pit":
                number = int(request.get("n") or 1)
                send({"event": "pit", "page": number, "kind": book.kind(number - 1)})
            elif cmd == "page":
                # 单独取一页的文字：画布往后接页时，一页一页补。
                number = int(request.get("n") or 1)
                result = book.page(number - 1)
                send(
                    {
                        "event": "page",
                        "page": number,
                        "kind": result["kind"],
                        "label": result.get("label") or "",
                        "markdown": result["markdown"],
                        "cached": bool(result.get("cached")),
                        "ms": result.get("ms"),
                    }
                )
            elif cmd == "outline":
                result = book.outline(int(request.get("toc_pages") or 2))
                send({"event": "outline", **result})
            elif cmd == "toc":
                # 已经确认过的目录页（看图时标出来的），连同内容一起给出去
                pages = book.toc_pages()
                briefs = [book._page_brief(number) for number in pages] if pages else []
                send(
                    {
                        "event": "toc",
                        "ok": True,
                        "toc_pages": pages,
                        "pages": briefs,
                        "total": book.total,
                    }
                )
            elif cmd == "findtoc":
                send({"event": "toc", **book.find_toc(int(request.get("limit") or 2))})
            elif cmd in ("raw", "apply", "revert"):
                number = int(request.get("n") or 1)
                if cmd == "raw":
                    result = book.page(number - 1)
                    send({"event": "raw", **result})
                elif cmd == "apply":
                    result = book.apply_page(number - 1, str(request.get("markdown") or ""))
                    send({"event": "applied", **result})
                else:
                    result = book.revert_page(number - 1)
                    send({"event": "reverted", **result})
            elif cmd == "search":
                query = str(request.get("q") or "")
                limit = int(request.get("limit") or 20)
                send(
                    {
                        "event": "search",
                        "ok": True,
                        "query": query,
                        "hits": book.search_cached(query, limit),
                    }
                )
            elif cmd in ("quit", "close"):
                send({"event": "bye"})
                break
            else:
                send({"event": "error", "error": "不认识的命令：" + cmd})
        except Exception as exc:  # noqa: BLE001
            send({"event": "error", "error": f"{cmd} 失败：{exc}"})
    book.close()


if __name__ == "__main__":
    main()
