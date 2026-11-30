# -*- coding: utf-8 -*-
"""麦克风录音（waveIn）与语音转写（OpenAI 兼容接口 / Windows SAPI）。"""

from __future__ import annotations

import base64
import ctypes
import io
import os
import json
import queue
import socket
import subprocess
import tempfile
import time
import wave
from ctypes import wintypes
from pathlib import Path

from providers import ChatClient, ProviderError

winmm = ctypes.WinDLL("winmm", use_last_error=True)

CALLBACK_FUNCTION = 0x00030000
WAVE_MAPPER = ctypes.c_uint(-1).value
WHDR_DONE = 0x00000001
MMSYSERR_NOERROR = 0
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

SAMPLE_RATE = 16000
CHANNELS = 1
BITS = 16
BLOCK_ALIGN = CHANNELS * BITS // 8


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_void_p),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_void_p),
    ]


WAVECALLBACK = ctypes.WINFUNCTYPE(
    None, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)


def record_wav(
    max_seconds: float = 20.0,
    silence_ms: int = 900,
    start_timeout: float = 12.0,
    stop_event=None,
    device_index: int = -1,
    min_record_ms: float = 4000.0,
    log_path: str = "",
) -> bytes:
    """录一段语音，检测到静音后自动停止，返回 16k 单声道 WAV 字节。"""
    fmt = WAVEFORMATEX()
    fmt.wFormatTag = 1
    fmt.nChannels = CHANNELS
    fmt.nSamplesPerSec = SAMPLE_RATE
    fmt.nAvgBytesPerSec = SAMPLE_RATE * BLOCK_ALIGN
    fmt.nBlockAlign = BLOCK_ALIGN
    fmt.wBitsPerSample = BITS
    fmt.cbSize = 0

    chunks: "queue.Queue[bytes]" = queue.Queue()
    buffers: list[ctypes.Array] = []
    headers: list[WAVEHDR] = []
    handle = ctypes.c_void_p()

    def on_buffer(_h, _msg, _instance, _param1, _param2):  # noqa: ANN001
        try:
            header = headers[0]  # 占位，真实数据在下面轮询
        except Exception:
            pass

    callback = WAVECALLBACK(lambda *args: None)

    device_id = WAVE_MAPPER if device_index is None or device_index < 0 else int(device_index)
    result = winmm.waveInOpen(
        ctypes.byref(handle), device_id, ctypes.byref(fmt), callback, 0, CALLBACK_FUNCTION
    )
    if result != MMSYSERR_NOERROR:
        raise RuntimeError(f"无法打开麦克风（错误码 {result}）")

    try:
        buffer_size = int(SAMPLE_RATE * BLOCK_ALIGN * 0.1)  # 100ms
        for _ in range(8):
            buf = ctypes.create_string_buffer(buffer_size)
            header = WAVEHDR()
            header.lpData = ctypes.cast(buf, ctypes.c_char_p)
            header.dwBufferLength = buffer_size
            header.dwFlags = 0
            winmm.waveInPrepareHeader(handle, ctypes.byref(header), ctypes.sizeof(WAVEHDR))
            winmm.waveInAddBuffer(handle, ctypes.byref(header), ctypes.sizeof(WAVEHDR))
            buffers.append(buf)
            headers.append(header)
        if winmm.waveInStart(handle) != MMSYSERR_NOERROR:
            raise RuntimeError("无法开始录音")

        frames: list[bytes] = []
        levels: list[float] = []
        next_log = 0.0
        started = time.monotonic()
        last_voice = started
        seen_voice = False
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            now = time.monotonic()
            if now - started > max_seconds:
                break
            drained = False
            for index, header in enumerate(headers):
                if header.dwFlags & WHDR_DONE:
                    data = ctypes.string_at(header.lpData, header.dwBytesRecorded)
                    if data:
                        frames.append(data)
                        level = _rms(data)
                        levels.append(level)
                        if log_path and (now - started) >= next_log:
                            try:
                                with open(log_path, "a", encoding="utf-8") as handle:
                                    handle.write(f"{time.strftime('%H:%M:%S')} rms={level:.0f}\n")
                            except Exception:
                                pass
                            next_log = (now - started) + 0.5
                        if level > 350:
                            seen_voice = True
                            last_voice = now
                    header.dwFlags = 0
                    header.dwBytesRecorded = 0
                    winmm.waveInAddBuffer(handle, ctypes.byref(header), ctypes.sizeof(WAVEHDR))
                    drained = True
            if (
                seen_voice
                and (now - last_voice) * 1000 >= silence_ms
                and (now - started) * 1000 >= min_record_ms
            ):
                break
            if not drained:
                time.sleep(0.02)
            if not seen_voice and now - started > start_timeout:
                break
    finally:
        winmm.waveInStop(handle)
        winmm.waveInReset(handle)
        for header in headers:
            winmm.waveInUnprepareHeader(handle, ctypes.byref(header), ctypes.sizeof(WAVEHDR))
        winmm.waveInClose(handle)

    if levels:
        peak = max(levels)
        spread = peak - min(levels)
        if peak > 2000 and spread < 20:
            raise RuntimeError("麦克风返回恒定电平，没有真实音频；请检查 RDP 麦克风重定向")
        if peak < 120:
            raise RuntimeError("麦克风几乎没有声音，请检查输入设备和静音")
    payload = b"".join(frames)
    if not payload:
        raise RuntimeError("没有录到声音")
    out = io.BytesIO()
    with wave.open(out, "wb") as handle_wav:
        handle_wav.setnchannels(CHANNELS)
        handle_wav.setsampwidth(BITS // 8)
        handle_wav.setframerate(SAMPLE_RATE)
        handle_wav.writeframes(payload)
    return out.getvalue()


def _rms(data: bytes) -> float:
    if not data:
        return 0.0
    total = 0
    count = len(data) // 2
    for index in range(0, len(data) - 1, 2):
        sample = int.from_bytes(data[index : index + 2], "little", signed=True)
        total += sample * sample
    return (total / max(1, count)) ** 0.5


# ---------- 转写 ----------

_SAPI_SCRIPT = r"""
param([string]$Wav, [string]$Out)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$engine.SetInputToWaveFile($Wav)
$result = $engine.Recognize()
if ($null -ne $result) { $text = $result.Text } else { $text = '' }
[IO.File]::WriteAllText($Out, $text, (New-Object Text.UTF8Encoding($false)))
$engine.Dispose()
"""


def sapi_transcribe(wav_bytes: bytes) -> str:
    script_path = Path(__file__).with_name("sapi_stt.ps1")
    if not script_path.is_file():
        script_path.write_text(_SAPI_SCRIPT, encoding="utf-8")
    fd_wav, wav_path = tempfile.mkstemp(suffix=".wav")
    fd_out, out_path = tempfile.mkstemp(suffix=".txt")
    os.close(fd_wav)
    os.close(fd_out)
    try:
        with open(wav_path, "wb") as handle:
            handle.write(wav_bytes)
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-Wav",
                wav_path,
                "-Out",
                out_path,
            ],
            capture_output=True,
            timeout=45,
            creationflags=NO_WINDOW,
        )
        if completed.returncode != 0:
            detail = completed.stderr.decode("utf-8", "replace")[:200]
            raise RuntimeError("Windows 语音识别失败：" + (detail or str(completed.returncode)))
        return Path(out_path).read_text(encoding="utf-8", errors="replace").strip()
    finally:
        for path in (wav_path, out_path):
            try:
                os.unlink(path)
            except OSError:
                pass


def sapi_available() -> tuple[bool, str]:
    try:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Add-Type -AssemblyName System.Speech; "
                "$e = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
                "$e.Dispose(); 'ok'",
            ],
            capture_output=True,
            timeout=30,
            creationflags=NO_WINDOW,
        )
        if completed.returncode == 0 and b"ok" in completed.stdout.lower():
            return True, "Windows 语音识别可用"
        detail = completed.stderr.decode("utf-8", "replace")[:160]
        return False, detail or "Windows 语音识别不可用"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)



LOCAL_PORT = 37660


def local_available(port: int = LOCAL_PORT, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b'{"cmd":"ping"}\n')
            data = sock.recv(4096)
        return bool(json.loads(data.decode("utf-8")).get("ready"))
    except Exception:
        return False


def local_transcribe(wav_bytes: bytes, port: int = LOCAL_PORT, timeout: float = 60.0) -> str:
    payload = json.dumps(
        {"cmd": "transcribe", "wav_b64": base64.b64encode(wav_bytes).decode("ascii")}
    ).encode("utf-8") + b"\n"
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)
        buffer = b""
        while b"\n" not in buffer:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buffer += chunk
    reply = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
    if not reply.get("ok"):
        raise RuntimeError(reply.get("error", "本地语音识别失败"))
    return str(reply.get("text", "")).strip()

def local_record(
    port: int = LOCAL_PORT,
    *,
    seconds: float = 20.0,
    silence_ms: int = 4000,
    min_record_ms: int = 4000,
    start_timeout: float = 12.0,
    device_index: int = -1,
    timeout: float = 90.0,
) -> dict:
    payload = json.dumps(
        {
            "cmd": "record",
            "seconds": seconds,
            "silence_ms": silence_ms,
            "min_record_ms": min_record_ms,
            "start_timeout": start_timeout,
            "device": device_index,
        }
    ).encode("utf-8") + b"\n"
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)
        buffer = b""
        while b"\n" not in buffer:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buffer += chunk
    return json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))


def local_devices(port: int = LOCAL_PORT, timeout: float = 3.0) -> list[dict]:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b'{"cmd":"devices"}\n')
            buffer = b""
            while b"\n" not in buffer:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buffer += chunk
        data = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
        return list(data.get("devices") or [])
    except Exception:
        return []

def local_stop(port: int = LOCAL_PORT) -> None:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
            sock.sendall(b'{"cmd":"stop_record"}\n')
            sock.recv(1024)
    except Exception:
        pass

def transcribe(
    wav_bytes: bytes,
    *,
    provider: str,
    client: ChatClient,
    stt_base_url: str,
    stt_api_key: str,
    stt_model: str,
    local_port: int = LOCAL_PORT,
) -> str:
    provider = (provider or "auto").lower()
    if provider == "off":
        raise RuntimeError("语音输入已关闭")
    if provider == "local" or (provider in ("auto", "local") and local_available(local_port)):
        return local_transcribe(wav_bytes, local_port)
    if provider == "local":
        raise RuntimeError("本地语音识别服务没有启动（端口 " + str(local_port) + "）")
    openai_ready = bool(stt_base_url and stt_api_key)
    if provider == "openai" or (provider == "auto" and openai_ready):
        if not openai_ready:
            raise RuntimeError("还没有配置语音识别接口和 Key")
        return client.transcribe(
            wav_bytes, base_url=stt_base_url, api_key=stt_api_key, model=stt_model or "whisper-1"
        )
    if provider == "sapi" or provider == "auto":
        ok, detail = sapi_available()
        if ok:
            return sapi_transcribe(wav_bytes)
        if provider == "sapi":
            raise RuntimeError("Windows 语音识别不可用：" + detail)
        raise RuntimeError(
            "没有可用的语音识别。可以在设置里填 OpenAI 兼容的转写接口，"
            "或在 Windows 设置里安装“语音识别”组件。"
        )
    raise RuntimeError("未知的语音识别方式：" + provider)


def list_input_devices() -> list[str]:
    """waveIn 设备列表（只返回名字，够设置页展示）。"""
    count = winmm.waveInGetNumDevs()
    names: list[str] = []
    for index in range(count):
        caps = ctypes.create_string_buffer(256)
        # WAVEINCAPSW: wMid, wPid, vDriverVersion, szPname[32], dwFormats, wChannels, wReserved1
        class WAVEINCAPS(ctypes.Structure):
            _fields_ = [
                ("wMid", wintypes.WORD),
                ("wPid", wintypes.WORD),
                ("vDriverVersion", wintypes.UINT),
                ("szPname", wintypes.WCHAR * 32),
                ("dwFormats", wintypes.DWORD),
                ("wChannels", wintypes.WORD),
                ("wReserved1", wintypes.WORD),
            ]

        info = WAVEINCAPS()
        if winmm.waveInGetDevCapsW(index, ctypes.byref(info), ctypes.sizeof(info)) == 0:
            names.append(str(info.szPname))
    return names
