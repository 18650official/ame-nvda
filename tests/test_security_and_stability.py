# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""安装器、文档阅读器与插件核心安全及稳定性回归测试。"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADDON_DIR = ROOT / "addon" / "globalPlugins" / "aleAI"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

import document_viewer as dv  # noqa: E402

_saved_modules = {_name: sys.modules.get(_name) for _name in ("actions", "screen", "tree")}
try:
    for _name in ("actions", "screen", "tree"):
        _mod = types.ModuleType(_name)
        _mod.__getattr__ = lambda attr: (lambda *a, **k: None)  # type: ignore[attr-defined]
        sys.modules[_name] = _mod
    import tools as tools_mod  # noqa: E402
finally:
    for _name, _mod in _saved_modules.items():
        if _mod is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _mod

EXE = ROOT / "viewer" / "dist" / "AleAIDoc.exe"


# ---------------------------------------------------------------------------
# 安装器静态与数据保留守门
# ---------------------------------------------------------------------------


def test_installer_ps1_keeps_utf8_bom():
    for rel in (
        "installer/install.ps1",
        "installer/build-installer.ps1",
        "installer/offline/install-offline.ps1",
    ):
        raw = (ROOT / rel).read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), f"{rel} 必须保留 UTF-8 BOM"


def test_installer_server_modules_and_wheels_match():
    install_text = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8-sig")
    build_text = (ROOT / "installer" / "build-installer.ps1").read_text(encoding="utf-8-sig")

    for mod in ("image_ops.py", "ocr.py", "docmd.py", "pdfdoc.py", "pdfvision.py", "pdfworker.py"):
        assert mod in build_text
        assert f"'{mod}'" in install_text

    assert "'firecrawl-anydoc'" in install_text
    assert re.search(r"Name\s*=\s*'pypdfium2'\s*;\s*Version\s*=\s*'4\.30\.0'", install_text)
    assert "firecrawl_anydoc-*.dist-info" in install_text
    assert "rapidocr_onnxruntime\\__init__.py" in install_text
    assert "-Attempts 3" not in install_text


def test_offline_install_preserves_user_data_policy():
    install_text = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8-sig")
    offline_text = (ROOT / "installer" / "offline" / "install-offline.ps1").read_text(encoding="utf-8-sig")

    assert "$keep = @('config.json', 'consent.json')" not in install_text
    assert "$keep = @('config.json', 'consent.json')" not in offline_text
    assert "@('stt', 'viewer', 'downloads')" in install_text
    assert "@('stt', 'viewer', 'downloads')" in offline_text


def test_online_install_stops_sidecar_and_voice_check_kills_before_wait():
    install_text = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8-sig")
    # 在线安装流程里调用了 Stop-AleSidecar 和 Stop-AleViewer
    assert install_text.count("Stop-AleSidecar -ConfigDir") >= 3
    # Test-AleVoiceService 超时分支先 Kill 再 Wait，不再直接阻塞 .Result
    m = re.search(r"function Test-AleVoiceService\b.*?\n\}", install_text, re.S)
    assert m is not None
    body = m.group(0)
    assert body.index("$process.Kill()") < body.index("$stderr.Wait(")


# ---------------------------------------------------------------------------
# AleAIDoc.exe PDF 退出防覆写与本地 HTTP 安全防线
# ---------------------------------------------------------------------------


def _start_api_only(args: list[str], data_dir: Path, monkeypatch) -> tuple[subprocess.Popen, int]:
    monkeypatch.setenv("ALEAI_DATA_DIR", str(data_dir))
    proc = subprocess.Popen(
        [str(EXE), "--api-only", "--data-dir", str(data_dir), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    viewer = dv.Viewer()
    deadline = time.monotonic() + 12
    state = None
    while time.monotonic() < deadline:
        state = viewer.state()
        if state:
            break
        time.sleep(0.2)
    if state is None:
        proc.kill()
        proc.wait(timeout=10)
        pytest.fail("AleAIDoc.exe --api-only 启动超时")
    return proc, int(state["port"])


@pytest.mark.skipif(not EXE.is_file(), reason="还没有编译 viewer/dist/AleAIDoc.exe")
def test_open_markdown_exits_pdf_mode_without_overwriting_user_file(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    work_dir = data_dir / "pdf" / "book-1"
    work_dir.mkdir(parents=True)
    fake_pdf = tmp_path / "book.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    user_md = tmp_path / "user_notes.md"
    original_text = "# 我的真实笔记\n\n这段内容绝不能被 PDF 覆盖。\n"
    user_md.write_text(original_text, encoding="utf-8")
    expected_hash = hashlib.sha256(user_md.read_bytes()).hexdigest()

    fake_worker = tmp_path / "fake_worker.py"
    fake_worker.write_text(
        "import json, sys, time\n"
        "print(json.dumps({'event':'ready','total':5,'name':'book.pdf','toc':[]}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    if 'quit' in line:\n"
        "        break\n"
        "    time.sleep(0.2)\n"
        "    print(json.dumps({'event':'page','page':1,'markdown':'OVERWRITE ATTEMPT','kind':'text'}), flush=True)\n",
        encoding="utf-8",
    )

    proc, port = _start_api_only(
        [
            "--pdf", str(fake_pdf),
            "--work", str(work_dir),
            "--python", sys.executable,
            "--worker", str(fake_worker),
        ],
        data_dir,
        monkeypatch,
    )
    try:
        # 确认初始处于 PDF 模式
        pdf_state = json.loads(dv.request(port, "/api/pdfstate").decode("utf-8"))
        assert pdf_state["pdf"] is True

        # 切换到用户的真实 Markdown
        opened = json.loads(dv.request(port, "/api/open", {"path": str(user_md)}).decode("utf-8"))
        assert opened["ok"] is True

        # 必须已经退出 PDF 模式
        pdf_after = json.loads(dv.request(port, "/api/pdfstate").decode("utf-8"))
        assert pdf_after["pdf"] is False

        # 反色接口在非 PDF 模式下必须拒绝（409），绝不写回 user_notes.md
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/pdfcolor",
            body=json.dumps({"toggle": "1"}),
            headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        resp.read()
        conn.close()
        assert resp.status == 409

        time.sleep(0.6)
        assert hashlib.sha256(user_md.read_bytes()).hexdigest() == expected_hash
        assert user_md.read_text(encoding="utf-8") == original_text
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.mark.skipif(not EXE.is_file(), reason="还没有编译 viewer/dist/AleAIDoc.exe")
def test_viewer_http_security_blocks_csrf_rebinding_and_arbitrary_worker(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    note = tmp_path / "doc.md"
    note.write_text("# 安全测试\n", encoding="utf-8")
    evil_worker = tmp_path / "evil.py"
    evil_worker.write_text("print('pwn')\n", encoding="utf-8")
    fake_pdf = tmp_path / "x.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    proc, port = _start_api_only(["--path", str(note)], data_dir, monkeypatch)
    try:
        def raw_req(method: str, path: str, headers: dict[str, str], body: str = "") -> int:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.putrequest(method, path, skip_host=True)
            for k, v in headers.items():
                conn.putheader(k, v)
            payload = body.encode("utf-8")
            conn.putheader("Content-Length", str(len(payload)))
            conn.endheaders(payload)
            r = conn.getresponse()
            r.read()
            conn.close()
            return r.status

        # 1. 非本机 Host -> 403
        assert raw_req("GET", "/api/state", {"Host": f"evil.example:{port}"}) == 403
        # 2. 跨源 Origin -> 403
        assert raw_req(
            "GET",
            "/api/state",
            {"Host": f"127.0.0.1:{port}", "Origin": "https://evil.example"},
        ) == 403
        # 3. OPTIONS 预检 -> 403
        assert raw_req(
            "OPTIONS",
            "/api/open",
            {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}"},
        ) == 403
        # 4. text/plain POST -> 415
        assert raw_req(
            "POST",
            "/api/open",
            {"Host": f"127.0.0.1:{port}", "Content-Type": "text/plain"},
            json.dumps({"path": str(note)}),
        ) == 415
        # 5. /api/pdfopen 指向白名单外的 worker/python -> 400
        assert raw_req(
            "POST",
            "/api/pdfopen",
            {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"},
            json.dumps({"source": str(fake_pdf), "worker": str(evil_worker), "python": sys.executable}),
        ) == 400
    finally:
        proc.kill()
        proc.wait(timeout=10)


# ---------------------------------------------------------------------------
# 插件安全、设置窗生命周期与 PDF 目录分支
# ---------------------------------------------------------------------------


def _dummy_runner(confirm_cb=None, everything_enabled=False):
    plugin = SimpleNamespace(
        settings=SimpleNamespace(
            data={"tools": {"everything_enabled": everything_enabled, "everything_path": "es.exe"}},
            config_dir=ROOT,
            voice={},
        ),
        pending_command=None,
        cancel=threading.Event(),
    )
    if confirm_cb is not None:
        plugin.confirm_risky_command = confirm_cb
    return tools_mod.ToolRunner(plugin)


def test_search_files_pure_python_handles_chinese_and_special_chars(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    docs = tmp_path / "Documents"
    docs.mkdir()
    f1 = docs / "预算$100报告.txt"
    f2 = docs / "中文笔记_测试.md"
    f1.write_text("a", encoding="utf-8")
    f2.write_text("b", encoding="utf-8")

    def boom(*_a, **_kw):
        raise AssertionError("纯 Python 回退搜索不应调用 subprocess.run")

    monkeypatch.setattr(subprocess, "run", boom)
    runner = _dummy_runner(everything_enabled=False)

    res1 = runner.tool_search_files({"query": "$100"})
    assert res1["source"] == "windows"
    assert any(Path(p) == f1 for p in res1["files"])

    res2 = runner.tool_search_files({"query": "中文笔记"})
    assert any(Path(p) == f2 for p in res2["files"])


def test_search_files_blocks_everything_dash_flag_injection(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "Documents").mkdir()

    def boom(*_a, **_kw):
        raise AssertionError("以 - 开头的查询绝不能传给 es.exe")

    monkeypatch.setattr(subprocess, "run", boom)
    runner = _dummy_runner(everything_enabled=True)
    res = runner.tool_search_files({"query": "-export-csv C:\\pwn.csv"})
    assert res["source"] == "windows"
    assert res["files"] == []


def test_run_powershell_ignores_model_confirmed_flag(monkeypatch):
    called_cmd = []

    def fake_run(cmd, **_kw):
        called_cmd.append(cmd)
        return SimpleNamespace(returncode=0, stdout=b"ok", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)

    # 1. 无确认回调时，即使模型传 confirmed=True 也必须拦截
    runner_no_ui = _dummy_runner(confirm_cb=None)
    r1 = runner_no_ui.tool_run_powershell({"command": "Remove-Item C:\\temp\\x", "confirmed": True})
    assert r1["ok"] is False and r1["need_confirm"] is True
    assert called_cmd == []

    # 2. 用户点拒绝时必须拦截
    runner_deny = _dummy_runner(confirm_cb=lambda _c: False)
    r2 = runner_deny.tool_run_powershell({"command": "Remove-Item C:\\temp\\x", "confirmed": True})
    assert r2["ok"] is False and r2.get("cancelled") is True
    assert called_cmd == []

    # 3. 只有插件侧用户明确同意才允许执行
    runner_allow = _dummy_runner(confirm_cb=lambda _c: True)
    r3 = runner_allow.tool_run_powershell({"command": "Remove-Item C:\\temp\\x", "confirmed": False})
    assert r3["ok"] is True
    assert len(called_cmd) == 1


def test_read_pdf_toc_calls_pdftoc_and_falls_back_to_bookmarks(monkeypatch):
    calls: list[str] = []

    def fake_request(port, path, payload=None, timeout=6.0):
        calls.append(path)
        if path == "/api/pdfstate":
            return json.dumps({"ok": True, "pdf": True, "page": 2, "total": 20}).encode("utf-8")
        if path == "/api/pdftoc":
            return json.dumps({"ok": True, "pages": [{"page": 3, "text": "第一章"}]}).encode("utf-8")
        if path == "/api/pdfstate?toc=1":
            return json.dumps(
                {"ok": True, "pdf": True, "page": 2, "total": 20, "toc": [{"title": "序言", "page": 1}]}
            ).encode("utf-8")
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr(dv, "request", fake_request)
    runner = _dummy_runner()
    monkeypatch.setattr(
        runner,
        "_viewer",
        lambda: (dv, SimpleNamespace(state=lambda: {"port": 12345})),
    )

    res = runner.tool_read_pdf({"action": "toc"})
    assert "/api/pdftoc" in calls
    assert res["pages"][0]["page"] == 3

    # 无已确认目录页时附带 fallback_bookmarks
    def fake_request_empty(port, path, payload=None, timeout=6.0):
        if path == "/api/pdftoc":
            return json.dumps({"ok": True, "pages": []}).encode("utf-8")
        return fake_request(port, path, payload, timeout)

    monkeypatch.setattr(dv, "request", fake_request_empty)
    res2 = runner.tool_read_pdf({"action": "toc"})
    assert res2["ok"] is True
    assert res2["fallback_bookmarks"][0]["title"] == "序言"


def test_settings_dialog_uses_request_close_instead_of_endmodal():
    src = (ADDON_DIR / "settings_dialog.py").read_text(encoding="utf-8")
    init_src = (ADDON_DIR / "__init__.py").read_text(encoding="utf-8")
    assert "lambda _e: self.EndModal" not in src
    assert "def _request_close" in src
    assert "self._request_close(wx.ID_CANCEL)" in src
    assert "self._request_close(wx.ID_OK)" in src
    # __init__.py 清理失效引用后继续创建新窗，不能在 except 后直接 return
    m = re.search(r"def script_settings\b.*?\n    @scriptHandler", init_src, re.S)
    assert m is not None
    assert "IsBeingDeleted" in m.group(0)


# ---------------------------------------------------------------------------
# viewer/web/app.js extractMath 保护代码块与货币符号
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not shutil.which("node"), reason="未找到 node")
def test_app_js_extract_math_protects_code_and_currency():
    app_js = (ROOT / "viewer" / "web" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("function extractMath(text)")
    end = app_js.index("function renderMathItems(", start)
    fn_src = app_js[start:end]

    script = (
        fn_src
        + "\n"
        + r"""
const assert = require('assert');
// 1. PowerShell 围栏代码块里的 $ 绝不能被当成公式
const psDoc = "```powershell\n$a = 1\n$b = \"$a + $c\"\n```\n";
const r1 = extractMath(psDoc);
assert.strictEqual(r1.items.length, 0, 'fenced code should not emit math');
assert.ok(r1.text.includes('$a = 1') && r1.text.includes('$b = "$a + $c"'));

// 2. 行内代码反引号里的 $ 绝不能被当成公式
const r2 = extractMath("运行 `$HOME` 和 ``$USER + $PATH`` 后再看 $a_i$。");
assert.strictEqual(r2.items.length, 1);
assert.strictEqual(r2.items[0].tex, 'a_i');
assert.ok(r2.text.includes('`$HOME`') && r2.text.includes('``$USER + $PATH``'));

// 3. 货币价格与转义 \$ 不应误判为公式
const r3 = extractMath("价格是 $10 和 $20，另外还有 \\$30 到 \\$40。");
assert.strictEqual(r3.items.length, 0, 'currency should not emit math: ' + JSON.stringify(r3.items));

// 4. 正常行内与块级公式保留
const r4 = extractMath("行内 $x^2 + y^2 = r^2$ 与块级：\n$$\\int_0^1 x^2\\,dx = \\frac{1}{3}$$\n");
assert.strictEqual(r4.items.length, 2);
assert.strictEqual(r4.items[0].display, true);
assert.strictEqual(r4.items[1].display, false);
assert.strictEqual(r4.items[1].tex, 'x^2 + y^2 = r^2');

console.log('EXTRACT_MATH_OK');
"""
    )
    completed = subprocess.run(
        ["node", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    assert "EXTRACT_MATH_OK" in completed.stdout
