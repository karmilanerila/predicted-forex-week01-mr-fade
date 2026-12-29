#!/usr/bin/env python3
"""Entry point: copy PREDICTED.json from the repo root to the output dir.

The grader runs this file and reads /output/PREDICTED.json as the entry
link proof for the predicted.gg agent. Copying must be byte-identical;
a missing source is a hard failure (exit 1), never a silent pass.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    if not (bot_dir / "PREDICTED.json").exists():
        bot_dir = Path(__file__).resolve().parent
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    if src.read_bytes() != dst.read_bytes():
        print("PREDICTED.json copy is not byte-identical", file=sys.stderr)
        return 1
    print(f"copied {src} -> {dst} ({dst.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
