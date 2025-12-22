from __future__ import annotations

import csv
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


_FIELDNAMES: List[str] = [
    "ts_utc",
    "event",  # entry|exit
    "mode",  # live|dry_run
    "strategy",  # e.g. tv_ha_align, ai_tactical
    "trade_id",  # stable id for joining entry/exit
    "signal_id",  # optional (e.g. TradingView signal)
    "symbol",
    "timeframe",
    "direction",  # LONG|SHORT
    "side",  # buy|sell
    "leverage",
    "margin_usdt",
    "qty",
    "entry_price",
    "sl_price",
    "tp_price",
    "order_id",
    "exit_price",
    "exit_order_id",
    "duration_sec",
    "pnl_pct",
    "exit_status",
    "exit_reason",
]


def trade_journal_path() -> Path:
    env = os.getenv("TRADE_JOURNAL_PATH")
    if env:
        return Path(env)

    default_path = Path("logs/trade_journal.csv")
    if not default_path.exists() or default_path.stat().st_size == 0:
        return default_path

    # If an older version wrote a different header, keep it untouched
    # and start writing to a v2 journal with the unified schema.
    try:
        with default_path.open("r", encoding="utf-8") as f:
            header_line = f.readline().strip("\r\n")
        expected = ",".join(_FIELDNAMES)
        if header_line != expected:
            return Path("logs/trade_journal_v2.csv")
    except Exception:
        return Path("logs/trade_journal_v2.csv")

    return default_path


def append_event(row: Dict[str, Any]) -> None:
    """Append one event row to the trade journal CSV (best-effort).

    The schema is stable across strategies so it can be imported into Excel.
    Missing fields are written as empty.
    """

    try:
        log_path = trade_journal_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)

        row_out = {k: row.get(k) for k in _FIELDNAMES}
        if not row_out.get("ts_utc"):
            row_out["ts_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        write_header = not log_path.exists() or log_path.stat().st_size == 0
        with log_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=_FIELDNAMES)
            if write_header:
                w.writeheader()
            w.writerow(row_out)
    except Exception:
        # best-effort logging; swallow exceptions to avoid breaking trading loop
        return


def fieldnames() -> List[str]:
    return list(_FIELDNAMES)


def normalize_mode(mode: Optional[str]) -> str:
    m = str(mode or "").strip().lower()
    return "live" if m in {"live", "1", "true", "yes"} else (m or "dry_run")
