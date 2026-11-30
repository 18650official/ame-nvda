# -*- coding: utf-8 -*-
"""下载 sounddevice/cffi/pycparser 的 wheel 并解包到 vendor。"""
import io
import json
import ssl
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor"
TMP = ROOT / "tmp"
CTX = ssl.create_default_context()


def json_of(name):
    req = urllib.request.Request(f"https://pypi.org/pypi/{name}/json", headers={"User-Agent": "ale"})
    with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
        return json.load(r)


def pick(name):
    data = json_of(name)
    version = data["info"]["version"]
    for f in data["releases"][version]:
        fn = f["filename"]
        if fn.endswith(".whl") and ("cp312" in fn and "win_amd64" in fn or "py3-none-any" in fn):
            return f["url"], fn
    return None, None


def install(name):
    url, fn = pick(name)
    if not url:
        print("SKIP", name)
        return
    print("GET", name, fn)
    req = urllib.request.Request(url, headers={"User-Agent": "ale"})
    with urllib.request.urlopen(req, timeout=300, context=CTX) as r:
        blob = r.read()
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        z.extractall(VENDOR)
        meta = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
        if meta:
            for line in z.read(meta[0]).decode("utf-8", "replace").splitlines():
                if line.startswith("Requires-Dist:"):
                    dep = line.split(":", 1)[1].strip()
                    if "extra ==" in dep:
                        continue
                    dep = dep.split(";")[0].strip()
                    name_only = dep.split("==")[0].split("[")[0].strip()
                    if name_only and name_only != name:
                        install(name_only)


if __name__ == "__main__":
    TMP.mkdir(exist_ok=True)
    VENDOR.mkdir(exist_ok=True)
    install("sounddevice")
    install("cffi")
    print("DONE")
