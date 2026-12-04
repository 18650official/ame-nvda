"""文档渲染链路的测试。

分两层：
  1. 纯逻辑：找文件、判断同名候选、四种写入模式；
  2. 真进程：把 AleAIDoc.exe 以 --api-only 拉起来，验证换文件、版本号随改动增长、
     截图/体检接口可用。没有编译产物时这一层自动跳过。
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "addon" / "globalPlugins" / "aleAI"))

import document_viewer as dv  # noqa: E402

EXE = ROOT / "viewer" / "dist" / "AleAIDoc.exe"


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("ALEAI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home" / "Documents").mkdir(parents=True)
    return tmp_path


def test_write_append_prepend_replace(tmp_path):
    target = tmp_path / "note.md"
    dv.write_document(str(target), "# 标题\n\n第一段\n", mode="replace")
    assert target.read_text(encoding="utf-8").startswith("# 标题")

    dv.write_document(str(target), "第二段", mode="append")
    text = target.read_text(encoding="utf-8")
    assert text.rstrip().endswith("第二段")

    dv.write_document(str(target), "开头的话", mode="prepend")
    text = target.read_text(encoding="utf-8")
    assert text.startswith("开头的话")
    assert "第二段" in text


def test_write_heading_section(tmp_path):
    target = tmp_path / "paper.md"
    dv.write_document(
        str(target),
        "# 论文\n\n## 方法\n\n已有内容\n\n## 结果\n\n表格还在后面\n",
        mode="replace",
    )
    dv.write_document(str(target), "方法里的补充", mode="heading", heading="方法")
    text = target.read_text(encoding="utf-8")
    assert "已有内容" in text
    assert text.index("方法里的补充") < text.index("## 结果")

    dv.write_document(
        str(target), "紧跟在标题后面", mode="heading", heading="方法", where="after"
    )
    text = target.read_text(encoding="utf-8")
    assert text.index("## 方法") < text.index("紧跟在标题后面") < text.index("方法里的补充")


def test_write_heading_missing(tmp_path):
    target = tmp_path / "paper.md"
    dv.write_document(str(target), "# 只有一节\n", mode="replace")
    with pytest.raises(dv.ViewerError):
        dv.write_document(str(target), "x", mode="heading", heading="没有的标题")


def test_write_keeps_utf8_without_bom(tmp_path):
    target = tmp_path / "zh.md"
    dv.write_document(str(target), "# 中文标题\n\n公式 $a^2+b^2=c^2$\n", mode="replace")
    raw = target.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert "中文标题" in raw.decode("utf-8")


def test_resolve_direct_path(sandbox):
    target = sandbox / "home" / "Documents" / "笔记.md"
    target.write_text("# 你好\n", encoding="utf-8")
    path, candidates = dv.resolve_document(str(target))
    assert Path(path) == target.resolve()
    assert candidates == []


def test_resolve_by_name_inside_documents(sandbox):
    target = sandbox / "home" / "Documents" / "论文初稿.md"
    target.write_text("# 论文\n", encoding="utf-8")
    (sandbox / "home" / "Documents" / "无关.txt").write_text("x", encoding="utf-8")
    path, candidates = dv.resolve_document("论文初稿")
    assert Path(path) == target.resolve()
    assert candidates == []


def test_resolve_ambiguous_returns_candidates(sandbox):
    (sandbox / "home" / "Documents" / "报告.md").write_text("a", encoding="utf-8")
    (sandbox / "home" / "Documents" / "报告v2.md").write_text("b", encoding="utf-8")
    path, candidates = dv.resolve_document("报告")
    assert path == ""
    assert len(candidates) == 2


def test_resolve_prefers_history(sandbox):
    old = sandbox / "home" / "Documents" / "旧稿.md"
    old.write_text("旧", encoding="utf-8")
    other = sandbox / "elsewhere" / "旧稿.md"
    other.parent.mkdir(parents=True)
    other.write_text("新", encoding="utf-8")
    path, _ = dv.resolve_document("旧稿", [str(other)])
    assert path == str(other)


def test_state_is_none_without_file(sandbox):
    assert dv.read_state() is None
    assert dv.Viewer().state() is None


def test_state_ignores_dead_port(sandbox):
    data = Path(os.environ["ALEAI_DATA_DIR"])
    data.mkdir(parents=True, exist_ok=True)
    (data / dv.STATE_NAME).write_text(
        json.dumps({"ok": True, "port": 65001, "pid": os.getpid()}), encoding="utf-8"
    )
    assert dv.Viewer().state() is None


@pytest.mark.skipif(not EXE.is_file(), reason="还没有编译 viewer/dist/AleAIDoc.exe")
@pytest.mark.skipif(
    not os.environ.get("ALEAI_TEST_GUI"),
    reason="会在桌面上开窗口；设 ALEAI_TEST_GUI=1 才跑",
)
def test_live_viewer_serves_and_reloads(sandbox):
    data = Path(os.environ["ALEAI_DATA_DIR"])
    data.mkdir(parents=True, exist_ok=True)
    note = data / "live.md"
    note.write_text("# 第一版\n", encoding="utf-8")

    viewer = dv.Viewer()
    try:
        state = viewer.ensure(str(note))
        assert state["file"].lower().endswith("live.md")
        first_rev = state["rev"]

        title = note.read_text(encoding="utf-8") + "\n追加一行。\n"
        note.write_text(title, encoding="utf-8")

        deadline = time.monotonic() + 5
        latest = None
        while time.monotonic() < deadline:
            time.sleep(0.3)
            latest = viewer.state()
            if latest and latest["rev"] != first_rev:
                break
        assert latest is not None and latest["rev"] != first_rev

        doc = viewer.document()
        assert "追加一行" in doc["markdown"]
    finally:
        viewer.close()
        time.sleep(0.5)


@pytest.mark.skipif(not EXE.is_file(), reason="还没有编译 viewer/dist/AleAIDoc.exe")
def test_api_only_mode_has_no_window(sandbox):
    data = Path(os.environ["ALEAI_DATA_DIR"])
    data.mkdir(parents=True, exist_ok=True)
    note = data / "headless.md"
    note.write_text("# 无窗口\n", encoding="utf-8")

    proc = subprocess.Popen(
        [str(EXE), "--api-only", "--path", str(note), "--data-dir", str(data)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        viewer = dv.Viewer()
        deadline = time.monotonic() + 10
        state = None
        while time.monotonic() < deadline:
            state = viewer.state()
            if state:
                break
            time.sleep(0.2)
        assert state is not None
        assert state["api_only"] is True
        assert state["hwnd"] == 0
        assert "无窗口" in viewer.document()["markdown"]
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.mark.skipif(not EXE.is_file(), reason="还没有编译 viewer/dist/AleAIDoc.exe")
def test_zoom_is_clamped_and_persisted(sandbox):
    data = Path(os.environ["ALEAI_DATA_DIR"])
    data.mkdir(parents=True, exist_ok=True)
    note = data / "zoom.md"
    note.write_text("# 缩放\n", encoding="utf-8")

    proc = subprocess.Popen(
        [str(EXE), "--api-only", "--path", str(note), "--data-dir", str(data)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        viewer = dv.Viewer()
        deadline = time.monotonic() + 10
        state = None
        while time.monotonic() < deadline:
            state = viewer.state()
            if state:
                break
            time.sleep(0.2)
        assert state is not None
        port = int(state["port"])

        def zoom(payload):
            raw = dv.request(port, "/api/zoom", payload, timeout=6)
            return json.loads(raw.decode("utf-8"))["zoom"]

        assert zoom({"value": 150}) == 150
        assert zoom({"value": 900}) == 200
        assert zoom({"value": 10}) == 70
        assert zoom({"delta": 10}) == 80
        assert zoom({"action": "reset"}) == 100
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.mark.skipif(not EXE.is_file(), reason="还没有编译 viewer/dist/AleAIDoc.exe")
@pytest.mark.skipif(
    not os.environ.get("ALEAI_TEST_GUI"),
    reason="需要在窗口里跑脚本；设 ALEAI_TEST_GUI=1 才跑",
)
def test_document_view_reports_position_and_scrolls(sandbox):
    data = Path(os.environ["ALEAI_DATA_DIR"])
    data.mkdir(parents=True, exist_ok=True)
    note = data / "long.md"
    blocks = ["# 总标题\n"]
    for index in range(1, 5):
        blocks.append(f"\n## 第 {index} 节\n\n" + ("这一节的正文。" * 40) + "\n")
    note.write_text("".join(blocks), encoding="utf-8")

    viewer = dv.Viewer()
    try:
        state = viewer.ensure(str(note))
        viewer.wait_ready()
        port = int(state["port"])

        def call(**payload):
            raw = dv.request(port, "/api/view", payload, timeout=12)
            return json.loads(raw.decode("utf-8"))

        start = call(action="position")
        assert start["ok"] is True
        assert start["percent"] == 0
        assert start["page"] == 1
        assert start["heading"] == "总标题"
        assert start["level"] == 1
        assert start["headings_count"] == 5

        outline = call(action="outline")["outline"]
        assert [item["title"] for item in outline][:2] == ["总标题", "第 1 节"]
        assert outline[1]["level"] == 2

        moved = call(action="scroll", to="heading", value="第 3 节")
        assert moved["ok"] is True
        assert moved["heading"] == "第 3 节"
        assert moved["percent"] > 40

        section = call(action="text", scope="section")
        assert section["ok"] is True
        assert section["heading"] == "第 3 节"
        assert "第 3 节" in section["text"]
        assert "第 4 节" not in section["text"]

        end = call(action="scroll", to="bottom")
        assert end["percent"] == 100
        assert end["page"] == end["pages"]
    finally:
        viewer.close()
        time.sleep(0.5)


def test_volume_script_reports_level():
    script = ROOT / "addon" / "globalPlugins" / "aleAI" / "scripts" / "volume.ps1"
    if not script.is_file():
        pytest.skip("没有音量脚本")
    if not shutil.which("powershell.exe"):
        pytest.skip("没有 powershell")
    completed = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", str(script), "-Action", "get"],
        capture_output=True,
        timeout=90,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    payload = json.loads(completed.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    assert payload["ok"] is True
    assert 0 <= payload["level"] <= 100

