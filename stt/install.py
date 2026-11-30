# -*- coding: utf-8 -*-
"""把 sherpa-onnx 及其依赖 wheel 解包到 vendor/，再下载 SenseVoice 模型。

不用 pip（沙箱里 pip 的临时目录写不进去），直接下载 wheel（zip）解压。
"""
import io
import json
import os
import ssl
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor"
MODELS = ROOT / "models"
TMP = ROOT / "tmp"
CTX = ssl.create_default_context()
PY_TAG = "cp312"
PLAT = "win_amd64"


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ale-stt"})
    with urllib.request.urlopen(req, timeout=90, context=CTX) as r:
        return json.load(r)


def pick_wheel(name, version=None):
    data = get_json(f"https://pypi.org/pypi/{name}/json")
    version = version or data["info"]["version"]
    files = data["releases"].get(version, [])
    for f in files:
        fn = f["filename"]
        if not fn.endswith(".whl"):
            continue
        if (PY_TAG in fn and "win_amd64" in fn) or "py3-none-any" in fn or "py3-none-win_amd64" in fn:
            return f["url"], fn, version
    return None, None, version


def install(name, version=None, seen=None):
    seen = seen if seen is not None else set()
    key = f"{name}=={version}"
    if key in seen:
        return
    seen.add(key)
    url, fn, ver = pick_wheel(name, version)
    if not url:
        print(f"SKIP {name} (no wheel)")
        return
    print(f"DOWNLOAD {name} {ver} {fn}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "ale-stt"})
    with urllib.request.urlopen(req, timeout=300, context=CTX) as r:
        blob = r.read()
    whl = TMP / fn
    whl.write_bytes(blob)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        z.extractall(VENDOR)
        meta = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
        deps = []
        if meta:
            text = z.read(meta[0]).decode("utf-8", "replace")
            for line in text.splitlines():
                if line.startswith("Requires-Dist:"):
                    dep = line.split(":", 1)[1].strip()
                    if "extra ==" in dep:
                        continue
                    spec = dep.split(";")[0].strip()
                    if "==" in spec:
                        dep_name, dep_ver = spec.split("==", 1)
                    else:
                        dep_name, dep_ver = spec, None
                    dep_name = dep_name.split("[")[0].strip()
                    deps.append((dep_name, dep_ver))
    for dep_name, dep_ver in deps:
        install(dep_name, dep_ver, seen)


def download_model():
    url = (
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
        "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2"
    )
    target = TMP / "sensevoice.tar.bz2"
    if target.exists() and target.stat().st_size > 100 * 1024 * 1024:
        print("model archive cached")
    else:
        print("DOWNLOAD model (~250MB)", flush=True)
        req = urllib.request.Request(url, headers={"User-Agent": "ale-stt"})
        with urllib.request.urlopen(req, timeout=600, context=CTX) as r, target.open("wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            t0 = time.time()
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if total and got % (50 << 20) < (1 << 20):
                    print(f"{got/1e6:.0f}/{total/1e6:.0f} MB {got/1e6/(time.time()-t0):.1f} MB/s", flush=True)
    print("EXTRACT model", flush=True)
    with tarfile.open(target, "r:bz2") as tar:
        tar.extractall(MODELS, filter="data")
    print("DONE model")


if __name__ == "__main__":
    VENDOR.mkdir(parents=True, exist_ok=True)
    TMP.mkdir(parents=True, exist_ok=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    install("sherpa-onnx")
    if "--model" in sys.argv:
        download_model()
    print("ALL DONE")
