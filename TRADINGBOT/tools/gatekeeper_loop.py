"""Gatekeeper loop runner (Windows-friendly).

Why:
- tools/gatekeeper_update_slots.py is a one-shot script.
- This loop keeps Gatekeeper "working" continuously by running it on a cadence.

What it does:
- Every N seconds:
  1) runs gatekeeper_update_slots.main() to refresh TRADINGBOT/active_slots.json
  2) runs promote_pending_slots.main() to promote PENDING->ACTIVE when allowed

This does NOT place orders. It only manages slots.

Env:
- GATEKEEPER_LOOP_SECONDS (default: 300)
- GATEKEEPER_LOOP_MAX_ITERATIONS (default: 0 = infinite)

Logs:
- Appends to TRADINGBOT/logs/gatekeeper_loop.log
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Ensure repo root (TRADINGBOT/) is importable when running from tools/.
sys.path.append(str(Path(__file__).resolve().parents[1]))

from tools.gatekeeper_update_slots import main as gatekeeper_once  # type: ignore
from tools.promote_pending_slots import main as promote_once  # type: ignore


ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "logs" / "gatekeeper_loop.log"


def _ts() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _log(line: str) -> None:
    msg = f"{_ts()} {line}".rstrip()
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8", newline="\n") as f:
            f.write(msg + "\n")
    except Exception:
        pass
    print(msg, flush=True)


def main() -> int:
    try:
        loop_s = int(float(os.getenv("GATEKEEPER_LOOP_SECONDS", "300") or 300))
    except Exception:
        loop_s = 300
    loop_s = max(30, loop_s)

    try:
        max_iter = int(float(os.getenv("GATEKEEPER_LOOP_MAX_ITERATIONS", "0") or 0))
    except Exception:
        max_iter = 0

    _log(f"[gatekeeper_loop] start | loop_s={loop_s} | max_iter={max_iter}")

    i = 0
    while True:
        i += 1
        try:
            rc = int(gatekeeper_once())
        except Exception as e:
            rc = 2
            _log(f"[gatekeeper_loop] gatekeeper_update_slots ERROR: {e}")

        _log(f"[gatekeeper_loop] gatekeeper_update_slots rc={rc}")

        try:
            prc = int(promote_once())
        except Exception as e:
            prc = 2
            _log(f"[gatekeeper_loop] promote_pending_slots ERROR: {e}")

        _log(f"[gatekeeper_loop] promote_pending_slots rc={prc}")

        if max_iter > 0 and i >= max_iter:
            _log("[gatekeeper_loop] exit (max iterations)")
            return 0

        time.sleep(loop_s)


if __name__ == "__main__":
    raise SystemExit(main())
