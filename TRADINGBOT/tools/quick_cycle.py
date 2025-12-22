r"""Quick end-to-end bootstrap for the AI-only TradingBot.

Runs a small, deterministic pipeline:
1) Capture TradingView screenshots for the CURRENT Gatekeeper slots (A/B)
   - Exchange: BYBIT
   - Intervals: 1D + 5m
2) Refresh Vision strategic briefs
   - Daily + Tactical(5m)
3) Run AI system self-check

Prerequisites (cannot be automated reliably from code):
- Chrome is running with remote debugging port (default 9222)
- A TradingView chart tab is open and logged in (if needed)

Usage (PowerShell):
  Set-Location "...\TRADINGBOT"
  & "..\.venv\Scripts\python.exe" tools\quick_cycle.py

Optional env:
- QUICKCYCLE_FORCE_REFRESH: 1/0 (default 0)
- QUICKCYCLE_INCLUDE_NEEDS_REPLACE: 1/0 (default 0)
- QUICKCYCLE_VISION_STRICT_5M: 1/0 (default 1) -> sets VISION_5M_STRICT_SCREENSHOT for briefs + selfcheck
- QUICKCYCLE_TV_EXCHANGE: default BYBIT
- QUICKCYCLE_TV_INTERVALS: default "1D,5"
- TV_DEBUG_ADDRESS: passed through to tv_capture_batch.py
- TV_5M_ENFORCE_FRAMING: passed through to tv_capture_batch.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _truthy_env(name: str, default: str = "0") -> bool:
    return str(os.getenv(name, default)).strip().lower() in {"1", "true", "yes", "y", "on"}


def _slot_symbols(root: Path, include_needs_replace: bool) -> List[str]:
    meta = _read_json(root / "active_slots.json")
    if not meta or not isinstance(meta.get("slots"), dict):
        return []

    out: List[str] = []
    for key in ("A", "B"):
        s = meta["slots"].get(key)
        if not isinstance(s, dict):
            continue
        sym = s.get("symbol")
        if not isinstance(sym, str) or not sym.strip():
            continue
        status = str(s.get("status") or "").strip().upper()
        if status == "NEEDS_REPLACE" and not include_needs_replace:
            continue
        out.append(sym.strip())

    # De-dup while preserving order
    uniq: List[str] = []
    seen = set()
    for s in out:
        if s in seen:
            continue
        seen.add(s)
        uniq.append(s)
    return uniq


def _ccxt_to_tv_symbol(ccxt_symbol: str) -> str:
    """Convert ccxt-ish symbol (e.g. 'WET/USDT:USDT') to TradingView Bybit perp symbol (e.g. 'WETUSDT.P')."""
    raw = (ccxt_symbol or "").strip().upper().replace(" ", "")
    if not raw:
        return ""

    # Allow passing already-TV-formatted symbols.
    if raw.endswith(".P") and "USDT" in raw and "/" not in raw:
        return raw

    # Drop ccxt settlement suffix (':USDT') if present
    if ":" in raw:
        raw = raw.split(":", 1)[0]

    base = raw
    quote = "USDT"

    if "/" in raw:
        base, quote = raw.split("/", 1)[0], raw.split("/", 1)[1]

    # For this bot we assume USDT perps
    if quote != "USDT":
        # still produce something deterministic
        quote = "USDT"

    return f"{base}{quote}.P"


def _run(cmd: List[str], cwd: Path, env: Dict[str, str]) -> Tuple[int, str]:
    r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    out = (r.stdout or "") + ("\n" + r.stderr if r.stderr else "")
    # Tail to keep logs readable in console runners
    return r.returncode, out[-8000:]


def main() -> int:
    root = Path(__file__).resolve().parents[1]

    include_needs_replace = _truthy_env("QUICKCYCLE_INCLUDE_NEEDS_REPLACE", "0")
    force_refresh = _truthy_env("QUICKCYCLE_FORCE_REFRESH", "0")
    strict_5m = _truthy_env("QUICKCYCLE_VISION_STRICT_5M", "1")

    symbols = _slot_symbols(root, include_needs_replace=include_needs_replace)
    if not symbols:
        print("No slot symbols found in active_slots.json (or all filtered).")
        return 2

    tv_symbols = [s for s in (_ccxt_to_tv_symbol(x) for x in symbols) if s]
    if not tv_symbols:
        print("No TradingView symbols could be derived from active_slots.json")
        return 2

    tv_exchange = (os.getenv("QUICKCYCLE_TV_EXCHANGE", "BYBIT") or "BYBIT").strip()
    tv_intervals = (os.getenv("QUICKCYCLE_TV_INTERVALS", "1D,5") or "1D,5").strip()

    python_exe = sys.executable

    print("=" * 80)
    print("QUICK CYCLE")
    print("=" * 80)
    print(f"Slots symbols: {', '.join(symbols)}")
    print(f"TV symbols: {', '.join(tv_symbols)}")
    print(f"TV exchange: {tv_exchange}")
    print(f"TV intervals: {tv_intervals}")
    print(f"Force refresh: {force_refresh}")
    print(f"Vision 5m strict gate: {strict_5m}")

    env = dict(os.environ)

    # 1) Capture screenshots
    env["TV_EXCHANGE"] = tv_exchange
    env["TV_SYMBOLS"] = ",".join(tv_symbols)
    env["TV_INTERVALS"] = tv_intervals
    env["TV_MAKE_COLLAGE"] = "0"

    cap_script = root / "tools" / "tv_capture_batch.py"
    rc, tail = _run([python_exe, str(cap_script)], cwd=root, env=env)
    if rc != 0:
        print("\n[CAPTURE] FAIL")
        print(tail)
        return rc or 3
    print("\n[CAPTURE] OK")

    # 2) Refresh briefs (daily + tactical default 5m)
    env2 = dict(env)
    env2["BRIEF_SYMBOLS"] = ",".join(symbols)
    env2["BRIEF_TACTICAL_TIMEFRAME_DEFAULT"] = "5m"
    env2["BRIEF_FORCE_REFRESH"] = "1" if force_refresh else "0"
    env2["VISION_5M_STRICT_SCREENSHOT"] = "1" if strict_5m else "0"

    briefs_script = root / "tools" / "refresh_strategic_briefs.py"
    rc, tail = _run([python_exe, str(briefs_script)], cwd=root, env=env2)
    if rc != 0:
        print("\n[BRIEFS] FAIL")
        print(tail)
        return rc or 4
    print("\n[BRIEFS] OK")

    # 3) Self-check (uses active slots by default)
    env3 = dict(env)
    env3.setdefault("SELFTEST_USE_ACTIVE_SLOTS", "1")
    env3["VISION_5M_STRICT_SCREENSHOT"] = "1" if strict_5m else "0"
    self_script = root / "tools" / "ai_system_selfcheck.py"
    rc, tail = _run([python_exe, str(self_script)], cwd=root, env=env3)
    if rc != 0:
        print("\n[SELFCHECK] WARN/FAIL (see output tail)")
        print(tail)
        # selfcheck prints its own OK/FAIL; keep non-zero to surface issues
        return rc

    print("\n[SELFCHECK] OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
