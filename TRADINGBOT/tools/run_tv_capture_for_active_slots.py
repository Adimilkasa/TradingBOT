"""Auto-run TradingView capture for the current Gatekeeper ACTIVE slots.

Purpose:
- Keep TradingView screenshots/collage aligned with Gatekeeper slots (active_slots.json)
- Avoid manual restarts: this wrapper runs in a loop
- Minimal coupling: does NOT modify Selenium logic; it launches tv_capture_batch.py

How it works:
- Polls TRADINGBOT/active_slots.json
- Default: uses slot A and B symbols regardless of status (ACTIVE/PENDING/NEEDS_REPLACE)
    so capture keeps running when only one slot is tradable.
    You can force the old behavior (only ACTIVE) via TV_SLOTS_ONLY_ACTIVE=1.
- Normalizes symbols (e.g. "XRP/USDT:USDT" -> "XRPUSDT")
- Runs tv_capture_batch.py with env TV_SYMBOLS="XRPUSDT,BEATUSDT" and TV_INTERVALS="15,5"

Env knobs:
- TV_CAPTURE_LOOP_POLL_SECONDS (default: 5)
- TV_CAPTURE_FORCE_EVERY_SECONDS (default: 60)  # run even if slots unchanged
 - TV_CAPTURE_FORCE_EVERY_SECONDS (default: 600)  # run even if slots unchanged; set 0 to disable
- TV_CAPTURE_MIN_INTERVAL_SECONDS (default: 15) # safety: don't spam restarts
- TV_SLOTS_REQUIRE_TWO_ACTIVE (default: 1)  # compatibility: requires 2 symbols (or 2 ACTIVE if TV_SLOTS_ONLY_ACTIVE=1)
- TV_SLOTS_ONLY_ACTIVE (default: 0)         # if 1, use only slots with status==ACTIVE
- TV_SLOTS_PATH (default: active_slots.json)
- TV_SYMBOL_SUFFIX (default: "")  # e.g. ".P" for perpetuals on TradingView
- TV_CAPTURE_RUN_ONCE (default: 0)  # if 1, run a single capture and exit

All other TV_* env vars are forwarded to tv_capture_batch.py.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _load_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _normalize_slot_symbol_to_tv(symbol: str) -> str:
    """Convert ccxt/Bybit-like symbol forms into TV_SYMBOLS token.

    Examples:
    - "XRP/USDT:USDT" -> "XRPUSDT"
    - "BEAT/USDT" -> "BEATUSDT"
    - "BINANCE:XRPUSDT" -> "XRPUSDT" (wrapper relies on TV_EXCHANGE separately)
    """

    raw = (symbol or "").strip()
    if not raw:
        return ""

    # Drop exchange prefix if present.
    if ":" in raw:
        # "BINANCE:XRPUSDT" or "XRP/USDT:USDT" => keep left part if it looks like EXCHANGE:SYMBOL,
        # but for "XRP/USDT:USDT" we want the base before the colon.
        left, right = raw.split(":", 1)
        if "/" in left:
            raw = left
        elif "/" in right:
            raw = right
        else:
            raw = right

    raw = raw.replace("/", "")
    raw = "".join(ch for ch in raw if ch.isalnum())
    suffix = str(os.getenv("TV_SYMBOL_SUFFIX", "") or "")
    suffix = suffix.strip()
    return (raw.upper() + suffix) if suffix else raw.upper()


def _get_active_two_symbols(slots_payload: Dict[str, Any]) -> List[str]:
    slots = (slots_payload or {}).get("slots") or {}
    a = slots.get("A") or {}
    b = slots.get("B") or {}

    out: List[str] = []
    only_active = str(os.getenv("TV_SLOTS_ONLY_ACTIVE", "0")).strip().lower() in {"1", "true", "yes", "on"}

    for slot in (a, b):
        try:
            if only_active and str(slot.get("status") or "").upper() != "ACTIVE":
                continue
            sym = _normalize_slot_symbol_to_tv(str(slot.get("symbol") or ""))
            if sym:
                out.append(sym)
        except Exception:
            continue
    return out


def _run_capture(symbols: List[str]) -> int:
    root = _repo_root()
    script = root / "tools" / "tv_capture_batch.py"

    env = dict(os.environ)
    env["TV_SYMBOLS"] = ",".join(symbols)
    env.setdefault("TV_INTERVALS", "15,5")
    env.setdefault("TV_MAKE_COLLAGE", "1")
    env.setdefault("TV_COLLAGE_STRICT", "1")
    env.setdefault("TV_COLLAGE_REQUIRE_FRESH", "1")
    # Align capture freshness with the 5-minute collage policy unless user overrides.
    env.setdefault("TV_MAX_SCREENSHOT_AGE_SECONDS", "300")

    cmd = [sys.executable, str(script)]
    print(f"[tv_capture_wrapper] running: {' '.join(cmd)}")
    print(f"[tv_capture_wrapper] TV_SYMBOLS={env['TV_SYMBOLS']} | TV_INTERVALS={env.get('TV_INTERVALS')}")

    try:
        r = subprocess.run(cmd, cwd=str(root), env=env)
        return int(r.returncode)
    except KeyboardInterrupt:
        raise
    except Exception as e:
        print(f"[tv_capture_wrapper] ERROR: failed to run capture: {e}")
        return 2


def main() -> None:
    root = _repo_root()
    slots_path = Path(os.getenv("TV_SLOTS_PATH", "active_slots.json"))
    if not slots_path.is_absolute():
        slots_path = root / slots_path

    poll_s = float(os.getenv("TV_CAPTURE_LOOP_POLL_SECONDS", "5"))
    force_every_s = float(os.getenv("TV_CAPTURE_FORCE_EVERY_SECONDS", "600"))
    min_interval_s = float(os.getenv("TV_CAPTURE_MIN_INTERVAL_SECONDS", "15"))
    require_two = str(os.getenv("TV_SLOTS_REQUIRE_TWO_ACTIVE", "1")).strip().lower() in {"1", "true", "yes", "on"}
    run_once = str(os.getenv("TV_CAPTURE_RUN_ONCE", "0")).strip().lower() in {"1", "true", "yes", "on"}

    try:
        run_once_timeout_s = float(os.getenv("TV_CAPTURE_RUN_ONCE_TIMEOUT_SECONDS", "30"))
    except Exception:
        run_once_timeout_s = 30.0
    run_once_timeout_s = max(5.0, run_once_timeout_s)

    last_symbols: List[str] = []
    last_run_ts = 0.0
    start_ts = time.time()

    print(
        f"[tv_capture_wrapper] start | slots={slots_path} | poll={poll_s}s | force_every={force_every_s}s | min_interval={min_interval_s}s"
    )

    while True:
        # In run-once mode (Task Scheduler), don't hang forever.
        if run_once and require_two and (time.time() - start_ts) > run_once_timeout_s:
            print(
                f"[tv_capture_wrapper] RUN_ONCE timeout after {run_once_timeout_s:.0f}s: "
                f"need 2 ACTIVE slots in {slots_path} (currently not satisfied) -> exiting"
            )
            raise SystemExit(3)

        time.sleep(max(1.0, poll_s))

        payload = _load_json(slots_path)
        if not payload:
            continue

        symbols = _get_active_two_symbols(payload)
        if require_two and len(symbols) != 2:
            continue

        now = time.time()
        changed = symbols != last_symbols
        due = False
        if force_every_s and force_every_s > 0:
            due = (now - last_run_ts) >= max(1.0, force_every_s)

        if not changed and not due:
            continue

        if (now - last_run_ts) < max(0.0, min_interval_s):
            continue

        rc = _run_capture(symbols)
        last_symbols = symbols
        last_run_ts = now
        print(f"[tv_capture_wrapper] done | rc={rc} | next in ~{poll_s}s")

        if run_once:
            return


if __name__ == "__main__":
    main()
