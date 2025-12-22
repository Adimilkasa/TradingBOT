r"""Refresh Strategic Briefs.

Generates (if missing/stale) the Vision-based strategic cache files:
- <SYMBOL>_daily_brief.json
- <SYMBOL>_tactical_brief.json

Default symbols cover the AI trading set (BTC/ETH/DOGE/SUI).

Usage:
  Set-Location "...\TRADINGBOT"
  & "..\.venv\Scripts\python.exe" tools\refresh_strategic_briefs.py

Env:
- BRIEF_SYMBOLS: comma-separated, e.g. "BTC/USDT,ETH/USDT"
- BRIEF_FORCE_REFRESH: "1" forces refresh even if cache is fresh
- BRIEF_TACTICAL_TIMEFRAME_OVERRIDES: e.g. "SUI/USDT=5m" or "SUI=5m" (default tactical is 15m)

Default behavior:
- If BRIEF_SYMBOLS is not set, symbols are taken from active_slots.json (slot A/B).
- If active_slots.json is missing/unreadable, falls back to BTC/ETH/DOGE/SUI.
"""

from __future__ import annotations

import os
import sys
import json
from pathlib import Path
from typing import List

# Ensure TRADINGBOT root importable when running from tools/
sys.path.append(str(Path(__file__).resolve().parents[1]))

from strategic_analyst import get_daily_strategic_brief, get_tactical_strategic_brief


def _normalize_symbol_key(s: str) -> str:
    raw = (s or "").strip().upper()
    raw = raw.replace(" ", "")
    if not raw:
        return ""
    if ":" in raw:
        raw = raw.split(":", 1)[0]
    return raw.replace("/", "")


def _base_symbol_key(s: str) -> str:
    raw = (s or "").strip().upper().replace(" ", "")
    if not raw:
        return ""
    if ":" in raw:
        raw = raw.split(":", 1)[0]
    if "/" in raw:
        raw = raw.split("/", 1)[0]
    if raw.endswith("USDT") and len(raw) > 4:
        raw = raw[: -len("USDT")]
    return raw


def _parse_timeframe_overrides(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (raw or "").split(","):
        item = part.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        key = _normalize_symbol_key(k)
        tf = (v or "").strip()
        if key and tf:
            out[key] = tf
    return out


def _parse_symbols(raw: str) -> List[str]:
    symbols = [s.strip() for s in (raw or "").split(",") if s.strip()]
    if symbols:
        return symbols

    # Default: follow Gatekeeper active slots (A/B) to keep Vision caches aligned.
    try:
        bot_dir = Path(__file__).resolve().parents[1]
        slots_path = bot_dir / "active_slots.json"
        if slots_path.exists():
            payload = json.loads(slots_path.read_text(encoding="utf-8"))
            slots = (payload or {}).get("slots") or {}
            out: List[str] = []
            for k in ("A", "B"):
                slot = slots.get(k) or {}
                sym = (slot.get("symbol") or "").strip()
                status = (slot.get("status") or "").strip().upper()
                if sym and status in {"ACTIVE", "PENDING"}:
                    out.append(sym)
            if out:
                return out
    except Exception:
        pass

    return ["BTC/USDT", "ETH/USDT", "DOGE/USDT", "SUI/USDT"]


def main() -> int:
    symbols = _parse_symbols(os.getenv("BRIEF_SYMBOLS", ""))
    force = os.getenv("BRIEF_FORCE_REFRESH", "").strip() in {"1", "true", "TRUE", "yes", "YES"}
    tf_default = (os.getenv("BRIEF_TACTICAL_TIMEFRAME_DEFAULT", "15m") or "15m").strip()
    tf_overrides = _parse_timeframe_overrides(os.getenv("BRIEF_TACTICAL_TIMEFRAME_OVERRIDES", ""))

    print("=" * 80)
    print("REFRESH STRATEGIC BRIEFS")
    print("=" * 80)
    print(f"Symbols: {', '.join(symbols)}")
    print(f"Force refresh: {force}")
    print(f"Tactical timeframe default: {tf_default}")
    if tf_overrides:
        print(f"Tactical timeframe overrides: {tf_overrides}")

    any_fail = False

    for sym in symbols:
        print()
        print(f"[{sym}] Daily brief...")
        try:
            daily = get_daily_strategic_brief(sym, force_refresh=force)
            if not daily:
                print(f"FAIL: no daily brief produced (missing/invalid daily screenshot?)")
                any_fail = True
            else:
                print("OK")
        except Exception as e:
            print(f"FAIL: daily error: {e}")
            any_fail = True

        sym_key = _normalize_symbol_key(sym)
        base_key = _base_symbol_key(sym)
        tf = (tf_overrides.get(sym_key) or tf_overrides.get(base_key) or tf_default).strip()
        print(f"[{sym}] Tactical ({tf}) brief...")
        try:
            tactical = get_tactical_strategic_brief(sym, force_refresh=force, timeframe=tf)
            if not tactical:
                print(f"FAIL: no tactical brief produced (missing/invalid {tf} screenshot?)")
                any_fail = True
            else:
                print("OK")
        except Exception as e:
            print(f"FAIL: tactical error: {e}")
            any_fail = True

    print()
    if any_fail:
        print("Result: FAIL — some briefs were not generated.")
        return 2

    print("Result: OK — strategic briefs ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
