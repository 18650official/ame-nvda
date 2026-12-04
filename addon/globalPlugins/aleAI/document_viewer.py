# -*- coding: utf-8 -*-
"""文档渲染窗口的本地客户端。

渲染窗口是一个独立进程（viewer/AleAIDoc.exe）：它自己开一个 WebView2 窗口、
自己盯着当前文件，文件一改页面就重画。插件这边只做四件事：

  1. 找到这个程序（安装目录，或开发时的仓库目录）；
  2. 没启动就启动它，启动了就复用；
  3. 通过 127.0.0.1 上的接口换文件、取状态、拿截图；
  4. 把模型写的 Markdown 落到文件里。

所有接口都是纯标准库，不依赖 NVDA，测试里可以直接跑。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

STATE_NAME = "viewer.json"
HISTORY_EXTENSIONS = (".md", ".markdown", ".mdown", ".mkd", ".txt")
SEARCH_ROOTS = ("Desktop", "Documents", "Downloads")
SEARCH_DEPTH = 4
MAX_SEARCH = 400


class ViewerError(RuntimeError):
    """渲染窗口没准备好、或者拒绝了请求。"""


def data_dir() -> Path:
    base = os.environ.get("ALEAI_DATA_DIR")
    if base:
        return Path(base)
    appdata = os.environ.get("APPDATA") or str(Path.home())
    return Path(appdata) / "nvda" / "ale-ai"


def state_path() -> Path:
    return data_dir() / STATE_NAME


def history_path() -> Path:
    return data_dir() / "doc-history.json"


def _plugin_dir() -> Path:
    return Path(__file__).resolve().parent


def find_viewer_exe(explicit: str = "") -> Path | None:
    """按优先级找 AleAIDoc.exe：显式配置 → 安装目录 → 仓库目录。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("ALEAI_VIEWER_EXE")
    if env:
        candidates.append(Path(env))
    candidates.append(data_dir() / "viewer" / "AleAIDoc.exe")
    plugin = _plugin_dir()
    candidates.append(plugin / "viewer" / "AleAIDoc.exe")
    # 开发时的仓库布局：<repo>/addon/globalPlugins/aleAI → <repo>/viewer/dist
    candidates.append(plugin.parent.parent.parent / "viewer" / "dist" / "AleAIDoc.exe")
    for item in candidates:
        try:
            if item.is_file():
                return item
        except OSError:
            continue
    return None


# ---------------------------------------------------------------- 本地接口


def _opener():
    # 绝不让本地请求走系统代理：127.0.0.1 一旦被代理接管就会连不上。
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(port: int, path: str, payload: dict | None = None, timeout: float = 6.0) -> bytes:
    url = f"http://127.0.0.1:{int(port)}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers)
    with _opener().open(req, timeout=timeout) as response:
        return response.read()


def read_state() -> dict | None:
    path = state_path()
    try:
        if not path.is_file():
            return None
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _alive(port: int, timeout: float = 0.8) -> bool:
    try:
        raw = request(port, "/api/ping", timeout=timeout)
        return b"AleAIDoc" in raw
    except (OSError, urllib.error.URLError, socket.timeout, ValueError):
        return False


class Viewer:
    def __init__(self, exe: str = "") -> None:
        self.explicit_exe = exe or ""

    # -- 生命周期 ---------------------------------------------------------

    def exe(self) -> Path:
        found = find_viewer_exe(self.explicit_exe)
        if not found:
            raise ViewerError(
                "没有找到渲染窗口程序 AleAIDoc.exe。请重新运行 AleAI 安装程序，"
                "或者把文档渲染组件装到 %APPDATA%\\nvda\\ale-ai\\viewer。"
            )
        return found

    def state(self) -> dict | None:
        """活着的窗口状态；没启动或已经退出就返回 None。"""
        state = read_state()
        if not state:
            return None
        port = state.get("port")
        if not port:
            return None
        if not _alive(int(port)):
            return None
        return state

    def running(self) -> bool:
        return self.state() is not None

    def ensure(self, path: str = "", wait: float = 12.0) -> dict:
        """确保窗口在跑；给了 path 就顺带切换到那个文件。"""
        state = self.state()
        if state is not None:
            if path:
                return self._post_open(int(state["port"]), path)
            return state

        exe = self.exe()
        data = data_dir()
        data.mkdir(parents=True, exist_ok=True)
        args = [str(exe), "--data-dir", str(data)]
        if path:
            args += ["--path", str(path)]

        creation = 0
        if os.name == "nt":
            # 让窗口独立于 NVDA：NVDA 退出、插件重载都不该带走它。
            creation = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP

        subprocess.Popen(
            args,
            cwd=str(exe.parent),
            creationflags=creation,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            time.sleep(0.25)
            state = self.state()
            if state is not None:
                if path and Path(str(state.get("file") or "")) != Path(path):
                    return self._post_open(int(state["port"]), path)
                return state
        raise ViewerError(
            "渲染窗口启动超时。可以看 %APPDATA%\\nvda\\ale-ai\\viewer.log 里的记录。"
        )

    # -- 操作 -------------------------------------------------------------

    def _post_open(self, port: int, path: str) -> dict:
        raw = request(port, "/api/open", {"path": str(path)})
        return json.loads(raw.decode("utf-8"))

    def open(self, path: str) -> dict:
        state = self.state()
        if state is None:
            return self.ensure(path)
        return self._post_open(int(state["port"]), path)

    def document(self) -> dict:
        state = self.state()
        if state is None:
            raise ViewerError("渲染窗口没有在运行")
        raw = request(int(state["port"]), "/api/doc")
        return json.loads(raw.decode("utf-8"))

    def history(self) -> list[dict]:
        state = self.state()
        if state is None:
            return []
        raw = request(int(state["port"]), "/api/history")
        return list(json.loads(raw.decode("utf-8")).get("history") or [])

    def wait_ready(self, timeout: float = 8.0) -> dict:
        """等窗口把 WebView2 初始化完；截图和体检在它准备好之前会返回 409。"""
        deadline = time.monotonic() + timeout
        state = self.state()
        while time.monotonic() < deadline:
            if state is not None and state.get("webview_ready"):
                return state
            time.sleep(0.2)
            state = self.state()
        if state is None:
            raise ViewerError("渲染窗口没有在运行")
        raise ViewerError("渲染引擎还没有准备好，稍等一下再试")

    def diag(self) -> dict:
        state = self.wait_ready()
        raw = request(int(state["port"]), "/api/diag", timeout=10)
        return json.loads(raw.decode("utf-8"))

    def screenshot(self) -> bytes:
        state = self.wait_ready()
        return request(int(state["port"]), "/api/screenshot", timeout=20)

    def close(self) -> dict:
        state = self.state()
        if state is None:
            return {"ok": True, "closing": False, "note": "窗口本来就没开"}
        try:
            request(int(state["port"]), "/api/close", {}, timeout=3)
        except (OSError, urllib.error.URLError, socket.timeout):
            pass
        return {"ok": True, "closing": True}


# ---------------------------------------------------------------- 路径查找


def _score(path: Path, needle: str) -> int:
    name = path.name.lower()
    stem = path.stem.lower()
    if name == needle:
        return 100
    if stem == needle:
        return 90
    if stem.startswith(needle):
        return 70
    if needle in stem:
        return 50
    if needle in str(path).lower():
        return 20
    return 0


def search_documents(needle: str, limit: int = 8) -> list[str]:
    """在桌面、文档、下载里按文件名找文件。"""
    needle = needle.strip().lower()
    if not needle:
        return []
    home = Path.home()
    hits: list[tuple[int, float, str]] = []
    seen = 0
    for root_name in SEARCH_ROOTS:
        root = home / root_name
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            seen += 1
            if seen > MAX_SEARCH * 20:
                break
            try:
                if not path.is_file():
                    continue
            except OSError:
                continue
            if path.suffix.lower() not in HISTORY_EXTENSIONS:
                continue
            score = _score(path, needle)
            if not score:
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            hits.append((score, mtime, str(path)))
    hits.sort(key=lambda item: (-item[0], -item[1]))
    return [item[2] for item in hits[:limit]]


def resolve_document(reference: str, known: list[str] | None = None) -> tuple[str, list[str]]:
    """把用户/模型说的“某个 md 文件”变成一个真实路径。

    返回 (命中的路径, 候选列表)。命中为空时调用方不该猜。
    """
    reference = (reference or "").strip().strip('"').strip("'")
    if not reference:
        raise ViewerError("没有给出要渲染的文件")

    expanded = os.path.expandvars(os.path.expanduser(reference))
    direct = Path(expanded)
    if direct.is_file():
        return str(direct.resolve()), []

    known = [item for item in (known or []) if item]
    needle = Path(reference).name.lower()
    stem = Path(reference).stem.lower()
    for item in known:
        path = Path(item)
        name = path.name.lower()
        if name == needle or path.stem.lower() == stem:
            if path.is_file():
                return str(path), []
        if reference.lower() in str(path).lower() and path.is_file():
            return str(path), []

    candidates = search_documents(Path(reference).stem or reference)
    if len(candidates) == 1:
        return candidates[0], []
    if not candidates and direct.suffix.lower() in HISTORY_EXTENSIONS:
        # 文件确实不存在，但用户明确给了一个路径：返回它，让窗口显示“文件不在这里”。
        return str(direct.resolve() if direct.is_absolute() else direct), []
    return "", candidates


# ---------------------------------------------------------------- 写文件


def _read_text(target: Path) -> str:
    raw = target.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode("utf-8" if encoding == "utf-8" else encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".aleai-tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, target)


def _heading_level(line: str) -> int:
    stripped = line.lstrip()
    if not stripped.startswith("#"):
        return 0
    level = len(stripped) - len(stripped.lstrip("#"))
    if level > 6:
        return 0
    if len(stripped) > level and stripped[level] not in " \t":
        return 0
    return level


def _find_section(lines: list[str], heading: str) -> tuple[int, int]:
    """找到标题所在行号和该节结束行号。"""
    wanted = heading.strip().lstrip("#").strip().lower()
    start = -1
    level = 0
    for index, line in enumerate(lines):
        if _heading_level(line) and wanted and wanted in line.strip().lstrip("#").strip().lower():
            start = index
            level = _heading_level(line)
            break
    if start < 0:
        raise ViewerError(f"文件里没有找到标题「{heading}」")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        current = _heading_level(lines[index])
        if current and current <= level:
            end = index
            break
    return start, end


def write_document(
    path: str,
    text: str,
    mode: str = "append",
    heading: str = "",
    where: str = "section_end",
) -> dict:
    """把一段 Markdown 写进文件。mode：append / prepend / replace / heading。"""
    target = Path(path)
    existing = _read_text(target) if target.is_file() else ""

    mode = (mode or "append").strip().lower()
    if mode in ("overwrite", "write"):
        mode = "replace"

    if mode == "replace":
        result = text
    elif mode == "append":
        base = existing.rstrip("\n")
        result = (base + "\n\n" if base else "") + text.strip("\n") + "\n"
    elif mode == "prepend":
        base = existing.lstrip("\n")
        result = text.strip("\n") + "\n\n" + base
    elif mode in ("heading", "section", "insert"):
        if not heading:
            raise ViewerError("mode=heading 时必须给 heading")
        lines = existing.splitlines()
        start, end = _find_section(lines, heading)
        if where in ("after", "start", "below"):
            insert_at = start + 1
            chunk = ["", text.strip("\n"), ""]
            lines[insert_at:insert_at] = chunk
        else:
            insert_at = end
            while insert_at > start + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            chunk = ["", text.strip("\n"), ""]
            lines[insert_at:insert_at] = chunk
        result = "\n".join(lines).rstrip("\n") + "\n"
    else:
        raise ViewerError(f"不认识的 mode：{mode}")

    _write_text(target, result)
    return {
        "path": str(target),
        "mode": mode,
        "bytes": len(result.encode("utf-8")),
        "lines": result.count("\n"),
    }
