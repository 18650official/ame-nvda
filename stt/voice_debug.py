# -*- coding: utf-8 -*-
"""独立麦克风诊断：列出 PyAudio 设备、逐个录音、看电平和识别结果。"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402

LOG = ROOT / "voice-debug.log"


def log(line: str) -> None:
    text = f"[{time.strftime('%H:%M:%S')}] {line}"
    print(text, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(text + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--device", type=int, default=-1)
    parser.add_argument("-s", "--seconds", type=float, default=8.0)
    parser.add_argument("--no-stt", action="store_true")
    args = parser.parse_args()

    log("=== 开始 ===")
    devices = server.list_devices()
    log(f"找到 {len(devices)} 个录音设备")
    for item in devices:
        log(f"  {item['index']:2d}  {item['name']}  [{item['host']}]  {item['channels']}ch  {item['rate']}Hz")

    targets = [item["index"] for item in devices] if args.scan else [args.device]
    for index in targets:
        log(f"测试设备 {index}")
        try:
            pcm, rate, peak, name = server.record_pcm(index, args.seconds, 4000, 4000, 12)
            limit = int(rate * 2 * args.seconds)
            if len(pcm) > limit:
                pcm = pcm[:limit]
            wav = server.pcm_to_wav(pcm, rate)
            path = ROOT / f"voice-debug-{index}.wav"
            path.write_bytes(wav)
            log(f"  {name}：{len(pcm)/2/rate:.1f} 秒，峰值 {peak:.0f}")
            if args.no_stt:
                continue
            recognizer = server.load_recognizer(
                ROOT / "models" / server.DEFAULT_MODEL, 4
            )
            text = server.Server(recognizer, 0).transcribe(wav)
            log(f"  识别：{text!r}")
        except Exception as exc:  # noqa: BLE001
            log(f"  失败：{exc}")
    log("=== 结束 ===")


if __name__ == "__main__":
    main()
