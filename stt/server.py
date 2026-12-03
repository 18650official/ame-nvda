# -*- coding: utf-8 -*-
"""常驻本地语音服务：录音（PyAudio）+ 识别（sherpa-onnx SenseVoice）。"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import socket
import sys
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# 嵌入式 Python（python312._pth）不会把脚本目录放进 sys.path，
# 必须自己加，否则 import image_ops / ocr 直接失败，侧车启动即退出。
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

DEFAULT_MODEL = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"

import image_ops
RECORD_STOP = threading.Event()
AUDIO_LOCK = threading.Lock()


def load_recognizer(model_dir: Path, threads: int):
    import sherpa_onnx

    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model_dir / "model.int8.onnx"),
        tokens=str(model_dir / "tokens.txt"),
        num_threads=threads,
        use_itn=True,
        language="auto",
        debug=False,
    )


def wav_to_samples(wav_bytes: bytes) -> tuple[list[float], int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        rate = wav.getframerate()
        raw = wav.readframes(wav.getnframes())
    samples = [
        int.from_bytes(raw[i : i + 2], "little", signed=True) / 32768.0
        for i in range(0, len(raw) - 1, 2)
    ]
    return samples, rate


def resample(samples: list[float], src: int, dst: int = 16000) -> list[float]:
    if src == dst or not samples:
        return samples
    ratio = dst / src
    out = []
    last = len(samples) - 1
    for i in range(int(len(samples) * ratio)):
        pos = i / ratio
        left = int(pos)
        right = min(last, left + 1)
        frac = pos - left
        out.append(samples[left] * (1 - frac) + samples[right] * frac)
    return out


def list_devices() -> list[dict]:
    import pyaudio

    p = pyaudio.PyAudio()
    try:
        result = []
        for i in range(p.get_device_count()):
            info = p.get_device_info_by_index(i)
            if int(info["maxInputChannels"]) <= 0:
                continue
            result.append(
                {
                    "index": i,
                    "name": info["name"],
                    "host": p.get_host_api_info_by_index(int(info["hostApi"]))["name"],
                    "channels": int(info["maxInputChannels"]),
                    "rate": int(info["defaultSampleRate"]),
                }
            )
        return result
    finally:
        p.terminate()


# 远程桌面、虚拟声卡和“声音映射器”常常能打开但录不到人声，只作为最后兜底。
VIRTUAL_HINTS = (
    "远程",
    "remote",
    "virtual",
    "虚拟",
    "todesk",
    "steam",
    "obs",
    "vb-audio",
    "voicemeeter",
)
MAPPER_HINTS = ("声音映射器", "sound mapper")


def pick_device(devices: list[dict], requested: int) -> dict:
    if not devices:
        raise RuntimeError("没有找到任何录音设备")
    if requested is not None and requested >= 0:
        for item in devices:
            if item["index"] == requested:
                return item
    for item in devices:
        name = item["name"].lower()
        if not any(hint in name for hint in VIRTUAL_HINTS + MAPPER_HINTS):
            return item
    for item in devices:
        name = item["name"].lower()
        if not any(hint in name for hint in VIRTUAL_HINTS):
            return item
    return devices[0]


def record_pcm(
    device_index: int,
    max_seconds: float,
    silence_ms: int,
    min_record_ms: int,
    start_timeout: float,
) -> tuple[bytes, int, float, str]:
    import pyaudio

    p = pyaudio.PyAudio()
    try:
        devices = list_devices()
        device = pick_device(devices, device_index)
        rate = int(device["rate"])
        chunk = max(1600, int(rate * 0.1))
        stream = p.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=rate,
            input=True,
            frames_per_buffer=chunk,
            input_device_index=device["index"],
        )
        frames: list[bytes] = []
        levels: list[float] = []
        started = time.monotonic()
        last_voice = started
        seen = False
        try:
            while True:
                if RECORD_STOP.is_set():
                    break
                now = time.monotonic()
                if now - started > max_seconds:
                    break
                data = stream.read(chunk, exception_on_overflow=False)
                if len(frames) * chunk > rate * 2 * max_seconds:
                    break
                frames.append(data)
                rms = math.sqrt(
                    sum(
                        int.from_bytes(data[i : i + 2], "little", signed=True) ** 2
                        for i in range(0, len(data) - 1, 2)
                    )
                    / max(1, len(data) // 2)
                )
                levels.append(rms)
                if rms > 300:
                    seen = True
                    last_voice = now
                if (
                    seen
                    and (now - last_voice) * 1000 >= silence_ms
                    and (now - started) * 1000 >= min_record_ms
                ):
                    break
                if not seen and now - started > start_timeout:
                    break
        finally:
            stream.stop_stream()
            stream.close()
        payload = b"".join(frames)
        return payload, rate, max(levels) if levels else 0.0, device["name"]
    finally:
        p.terminate()


class Server:
    def __init__(self, recognizer, port: int) -> None:
        self.recognizer = recognizer
        self.port = port

    def transcribe(self, wav_bytes: bytes) -> str:
        samples, rate = wav_to_samples(wav_bytes)
        samples = resample(samples, rate)
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, samples)
        self.recognizer.decode_stream(stream)
        return str(stream.result.text or "").strip()

    def serve(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", self.port))
        server.listen(8)
        print(f"READY {self.port}", flush=True)
        while True:
            conn, _addr = server.accept()
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(120)
            buffer = b""
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buffer += chunk
                if b"\n" not in buffer:
                    continue
                line, buffer = buffer.split(b"\n", 1)
                reply = self.dispatch(line)
                conn.sendall(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
        except Exception as exc:  # noqa: BLE001
            try:
                conn.sendall(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode() + b"\n")
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def dispatch(self, line: bytes) -> dict:
        try:
            request = json.loads(line.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "bad json: " + str(exc)}
        cmd = request.get("cmd")
        if cmd == "ping":
            return {"ok": True, "ready": True}
        if cmd == "devices":
            return {"ok": True, "devices": list_devices()}
        if cmd == "stop_record":
            RECORD_STOP.set()
            return {"ok": True}
        if cmd == "ocr":
            raw = base64.b64decode(request.get("image_b64", ""))
            import ocr
            return {"ok": True, **ocr.recognize(raw)}
        if cmd == "ocr_chars":
            raw = base64.b64decode(request.get("image_b64", ""))
            import ocr
            cells = request.get("cells") or None
            count = request.get("count")
            return {
                "ok": True,
                **ocr.recognize_cells(raw, int(count) if count else None, cells),
            }
        if cmd == "image":
            raw = base64.b64decode(request.get("image_b64", ""))
            out, meta = image_ops.apply(raw, list(request.get("ops") or []))
            return {"ok": True, "image_b64": base64.b64encode(out).decode("ascii"), "meta": meta}
        if cmd == "transcribe":
            wav = base64.b64decode(request.get("wav_b64", ""))
            return {"ok": True, "text": self.transcribe(wav)}
        if cmd == "record":
            RECORD_STOP.clear()
            started = time.monotonic()
            with AUDIO_LOCK:
                pcm, rate, peak, name = record_pcm(
                    int(request.get("device", -1)),
                    float(request.get("seconds", 20)),
                    int(request.get("silence_ms", 4000)),
                    int(request.get("min_record_ms", 4000)),
                    float(request.get("start_timeout", 12)),
                )
            wav = pcm_to_wav(pcm, rate)
            if peak < 120:
                return {"ok": False, "error": "麦克风几乎没有声音", "peak": peak, "device": name}
            text = self.transcribe(wav)
            return {
                "ok": True,
                "text": text,
                "peak": peak,
                "device": name,
                "ms": int((time.monotonic() - started) * 1000),
            }
        return {"ok": False, "error": "unknown cmd"}


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return out.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=37660)
    parser.add_argument("--model-dir", default=str(ROOT / "models" / DEFAULT_MODEL))
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    started = time.time()
    recognizer = load_recognizer(Path(args.model_dir), args.threads)
    print(f"model loaded in {time.time() - started:.1f}s", flush=True)
    Server(recognizer, args.port).serve()


if __name__ == "__main__":
    main()
