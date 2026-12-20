"""
scripts/spidy_cli.py — Headless CLI Runner for S.P.I.D.Y. Opensky-Hands.

Usage:
    python scripts/spidy_cli.py "open downloads"
    python scripts/spidy_cli.py "list workflows"
    python scripts/spidy_cli.py "show numbers"
    python scripts/spidy_cli.py "copy region"
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.opensky_hands import get_local_router, get_uia_bridge


def run_cli(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print("Usage: python scripts/spidy_cli.py \"<command>\"")
        return 0

    cmd = " ".join(args).strip()
    router = get_local_router()
    res = router.try_handle(cmd)
    try:
        if res.handled:
            print(f"[{res.tier}] {res.message}")
            return 0
        print(f"[unhandled] '{cmd}' is not a local command.")
        return 2
    finally:
        get_uia_bridge().dispose()


if __name__ == "__main__":
    raise SystemExit(run_cli())
