#!/usr/bin/env python3
"""Write every API endpoint as a JSON file for the static build.

Each entry of backend.main.ROUTES is called in-process, the same function the live API
serves, and written to <out>/<name>.json (default out: frontend/static/data). The
frontend in static mode reads /data/<name>.json, so the static site and the live API
expose the same names and the same bodies.

Output is deterministic for a fixed dataset: keys keep the engine's order (ladder tiers
and milestones are ordered), and numbers are written as Python prints them.

Usage:
    uv run python scripts/export_static.py [--out frontend/static/data]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from scripts import config

DEFAULT_OUT = config.REPO_ROOT / "frontend" / "static" / "data"


def export(out: Path) -> list[Path]:
    from backend.main import ROUTES

    shutil.rmtree(out, ignore_errors=True)
    written = []
    for name, build in ROUTES.items():
        path = out / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(build(), indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export every API endpoint as static JSON.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    written = export(args.out)
    print(f"[OK] {len(written)} file(s) written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
