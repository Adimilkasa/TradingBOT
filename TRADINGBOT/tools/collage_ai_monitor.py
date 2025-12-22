"""Collage AI monitor (terminal-friendly).

Wants:
- After each new TradingView collage is produced (ai_tv_screen.json updated), print AI decisions
- Do NOT place orders / do NOT require the trading loop
- Keep anti-mixing safe: only process TV_COLLAGE_* files and map decisions to the 2 ACTIVE slots

Usage:
  python tools/collage_ai_monitor.py

Env:
- COLLAGE_MONITOR_POLL_SECONDS (default: 5)
- COLLAGE_MONITOR_PRINT_RAW (default: 0)
- COLLAGE_MONITOR_ONCE (default: 0)  # if 1, process next new collage then exit

Notes:
- Reads TRADINGBOT/active_slots.json for slot A/B symbols.
- Reads TRADINGBOT/ai_tv_screen.json for the current collage path.
- Calls collage_vision_decider.call_collage_vision_decisions() once per new collage.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure repo root (TRADINGBOT/) is importable when running from tools/.
sys.path.append(str(Path(__file__).resolve().parents[1]))

from collage_vision_decider import call_collage_vision_decisions


ROOT = Path(__file__).resolve().parents[1]
SLOTS_PATH = ROOT / "active_slots.json"
TV_STATE_PATH = ROOT / "ai_tv_screen.json"
RUNTIME_DIR = ROOT / ".runtime"


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_json_atomic(path: Path, data: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        return


def _normalize_symbol_for_expected(symbol: str) -> str:
    raw = (symbol or "").strip().upper()
    raw = raw.split(":", 1)[0]
    raw = raw.replace("/", "")
    raw = "".join(ch for ch in raw if ch.isalnum())
    return raw


def _norm_key_like_model(key: Any) -> str:
    try:
        s = str(key or "").strip().upper()
    except Exception:
        return ""
    return "".join(ch for ch in s if ch.isalnum())


def _load_active_two_symbols() -> List[str]:
    payload = _read_json(SLOTS_PATH) or {}
    slots = (payload.get("slots") or {}) if isinstance(payload, dict) else {}

    out: List[str] = []
    for slot_name in ("A", "B"):
        slot = slots.get(slot_name) or {}
        if str(slot.get("status") or "").upper() != "ACTIVE":
            continue
        sym = str(slot.get("symbol") or "").strip()
        if sym:
            out.append(sym)

    return out


def _load_collage_path() -> Optional[Path]:
    payload = _read_json(TV_STATE_PATH) or {}
    if not isinstance(payload, dict):
        return None
    raw = payload.get("path")
    if not raw:
        return None
    try:
        p = Path(str(raw))
        if not p.is_absolute():
            p = ROOT / p
        if p.exists():
            return p
    except Exception:
        return None
    return None


def _is_collage(path: Path) -> bool:
    try:
        return path.name.upper().startswith("TV_COLLAGE")
    except Exception:
        return False


def _map_symbol_result(sym_map: Any, expected_key: str) -> Dict[str, Any]:
    """Pick the per-symbol result from model output, tolerant to minor key variants."""

    if not isinstance(sym_map, dict):
        return {}

    # Direct key
    direct = sym_map.get(expected_key)
    if isinstance(direct, dict):
        return direct

    # Common variant: ".P"
    direct_p = sym_map.get(expected_key + ".P")
    if isinstance(direct_p, dict):
        return direct_p

    # Fuzzy match by alnum normalization
    want = _norm_key_like_model(expected_key)
    want_p = _norm_key_like_model(expected_key + "P")
    for mk, mv in sym_map.items():
        if not isinstance(mv, dict):
            continue
        nk = _norm_key_like_model(mk)
        if nk == want or nk == want_p:
            return mv

    return {}


def _print_decisions(collage_path: Path, active_symbols: List[str], vision_raw: Dict[str, Any]) -> None:
    expected_keys = [_normalize_symbol_for_expected(s) for s in active_symbols]

    print("\n================ COLLAGE AI ================")
    print(f"Collage: {collage_path}")
    try:
        age_s = time.time() - collage_path.stat().st_mtime
        print(f"Collage age: {age_s:.1f}s")
    except Exception:
        pass
    print(f"Slots: {active_symbols}")

    if bool(os.getenv("COLLAGE_MONITOR_PRINT_RAW", "0").strip() in {"1", "true", "yes", "on"}):
        print("\n[RAW]\n" + json.dumps(vision_raw, ensure_ascii=False, indent=2))

    sym_map = (vision_raw or {}).get("symbols") or {}

    for idx, sym in enumerate(active_symbols):
        sym_base = sym.split(":", 1)[0]
        key = expected_keys[idx] if idx < len(expected_keys) else _normalize_symbol_for_expected(sym)
        res = _map_symbol_result(sym_map, key)

        action = str(res.get("action") or "NO").upper()
        direction = str(res.get("direction") or "").upper()
        entry_type = str(res.get("entry_type") or "market_now").lower()
        note = str(res.get("note") or "").strip()
        conf = res.get("confidence_0_1")
        try:
            conf_f = float(conf) if conf is not None else 0.0
        except Exception:
            conf_f = 0.0

        slp = res.get("sl_percent")
        tpp = res.get("tp_percent")

        print(f"\n[{sym_base}]")
        print(f"- decision: {action}")
        print(f"- direction: {direction or 'n/a'}")
        print(f"- entry_type: {entry_type}")
        print(f"- sl%: {slp} | tp%: {tpp}")
        print(f"- confidence: {conf_f:.2f}")
        if note:
            print(f"- note: {note}")


def main() -> None:
    poll_s = float(os.getenv("COLLAGE_MONITOR_POLL_SECONDS", "5") or 5)
    once = str(os.getenv("COLLAGE_MONITOR_ONCE", "0")).strip().lower() in {"1", "true", "yes", "on"}

    print(f"[collage_ai_monitor] start | poll={poll_s}s | once={once}")

    last_seen: str = ""
    while True:
        time.sleep(max(1.0, poll_s))

        active_symbols = _load_active_two_symbols()
        if len(active_symbols) != 2:
            continue

        collage_path = _load_collage_path()
        if collage_path is None:
            continue

        if not _is_collage(collage_path):
            continue

        # Detect new collage by path or mtime
        stamp = str(collage_path)
        try:
            stamp += f"|{collage_path.stat().st_mtime:.3f}"
        except Exception:
            pass

        if stamp == last_seen:
            continue

        last_seen = stamp

        try:
            # One vision call per new collage
            vision_raw = call_collage_vision_decisions(collage_path, active_symbols, timeframes=["15m", "5m"])
        except Exception as e:
            print(f"[collage_ai_monitor] ERROR: vision call failed: {e}")
            continue

        # Persist for audit/debug (same rotating file name as the main loop)
        _write_json_atomic(
            RUNTIME_DIR / "vision_collage_last.json",
            {
                "collage_path": str(collage_path),
                "active_symbols": active_symbols,
                "vision_raw": vision_raw,
            },
        )

        _print_decisions(collage_path, active_symbols, vision_raw or {})

        if once:
            return


if __name__ == "__main__":
    main()
