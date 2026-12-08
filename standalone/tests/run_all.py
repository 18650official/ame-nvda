# -*- coding: utf-8 -*-
"""跑全部单元测试：python standalone\\tests\\run_all.py"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    failures = 0
    for test in sorted(HERE.glob("test_*.py")):
        print(f"== {test.name}")
        completed = subprocess.run([sys.executable, str(test)])
        if completed.returncode != 0:
            failures += 1
            print(f"   FAILED（退出码 {completed.returncode}）")
        else:
            print("   ok")
    print(f"== 合计：{'全部通过' if failures == 0 else str(failures) + ' 个失败'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
