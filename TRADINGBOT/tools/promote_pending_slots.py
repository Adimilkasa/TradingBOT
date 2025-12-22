r"""Promote PENDING Gatekeeper slots to ACTIVE.

This is used to hard-couple slot rotation with:
1) TradingView capture/collage success
2) Strategic brief refresh success

Only then should a new slot become ACTIVE (tradable).

Behavior:
- Reads TRADINGBOT/active_slots.json
- For each slot (A/B): if status==PENDING and not vision_invalid => set status=ACTIVE
- Writes back atomically (best-effort)

CLI:
  & ..\.venv\Scripts\python.exe tools\promote_pending_slots.py

Env:
- PROMOTE_SLOTS_DRY_RUN: if "1", do not write file
- PROMOTE_SLOTS_REQUIRE_NOT_IN_POSITION: if "1" (default), do not promote if in_position==true
- PROMOTE_SLOTS_REQUIRE_NO_PENDING_ENTRY: if "1" (default), do not promote if has_pending_entry==true
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict


BOT_DIR = Path(__file__).resolve().parents[1]
SLOTS_PATH = BOT_DIR / "active_slots.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


@dataclass
class PromoteResult:
    changed: bool
    promoted: int
    skipped: int
    reason_counts: Dict[str, int]


def promote_pending_slots(payload: Dict[str, Any]) -> PromoteResult:
    slots = payload.get("slots") if isinstance(payload, dict) else None
    if not isinstance(slots, dict):
        return PromoteResult(False, 0, 0, {"invalid_slots": 1})

    require_not_in_position = str(os.getenv("PROMOTE_SLOTS_REQUIRE_NOT_IN_POSITION", "1")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    require_no_pending_entry = str(os.getenv("PROMOTE_SLOTS_REQUIRE_NO_PENDING_ENTRY", "1")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }

    changed = False
    promoted = 0
    skipped = 0
    reason_counts: Dict[str, int] = {}

    for k in ("A", "B"):
        slot = slots.get(k)
        if not isinstance(slot, dict):
            continue

        status = str(slot.get("status") or "").strip().upper()
        if status != "PENDING":
            continue

        if bool(slot.get("vision_invalid", False)):
            skipped += 1
            reason_counts["vision_invalid"] = reason_counts.get("vision_invalid", 0) + 1
            continue

        if require_not_in_position and bool(slot.get("in_position", False)):
            skipped += 1
            reason_counts["in_position"] = reason_counts.get("in_position", 0) + 1
            continue

        if require_no_pending_entry and bool(slot.get("has_pending_entry", False)):
            skipped += 1
            reason_counts["has_pending_entry"] = reason_counts.get("has_pending_entry", 0) + 1
            continue

        slot["status"] = "ACTIVE"
        # Keep slot timestamps consistent with other writers.
        slot["last_confirmed_ts_utc"] = _utc_now_iso()
        changed = True
        promoted += 1

    if changed:
        payload["timestamp_utc"] = _utc_now_iso()

    return PromoteResult(changed, promoted, skipped, reason_counts)


def main() -> int:
    if not SLOTS_PATH.exists():
        print(f"[promote] active_slots.json not found at: {SLOTS_PATH}")
        return 2

    try:
        payload = json.loads(SLOTS_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[promote] failed to read/parse active_slots.json: {e}")
        return 2

    res = promote_pending_slots(payload)
    print(f"[promote] promoted={res.promoted} skipped={res.skipped} changed={res.changed}")
    if res.reason_counts:
        print(f"[promote] skip_reasons={res.reason_counts}")

    dry = str(os.getenv("PROMOTE_SLOTS_DRY_RUN", "")).strip() in {"1", "true", "TRUE", "yes", "YES"}
    if dry:
        print("[promote] DRY_RUN=1 -> not writing active_slots.json")
        return 0

    if res.changed:
        try:
            _atomic_write_json(SLOTS_PATH, payload)
            print("[promote] wrote active_slots.json")
        except Exception as e:
            print(f"[promote] failed to write active_slots.json: {e}")
            return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
