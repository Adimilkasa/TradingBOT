r"""Price monitor (Bybit) - poll prices every N seconds.

Goal:
- Keep continuous, low-latency awareness of market price for selected symbols.
- Append a time series log (CSV) for later analysis.
- Update ai_state.json with the latest prices so other modules (AI/Vision/executor) can read it.

Env vars:
- PRICE_MONITOR_SYMBOLS: comma-separated symbols (default: BTC/USDT:USDT,ETH/USDT:USDT,DOGE/USDT:USDT,SUI/USDT:USDT)
- PRICE_MONITOR_ACTIVE_SLOTS_PATH: if set (or if TRADINGBOT/active_slots.json exists), monitor slot A/B symbols
- PRICE_MONITOR_INTERVAL_SECONDS: float seconds (default: 30)
- PRICE_MONITOR_LOG_PATH: CSV path (default: logs/price_monitor_prices.csv)
- PRICE_MONITOR_STATE_PATH: JSON path (default: ai_state.json)
- PRICE_MONITOR_ONCE: if "1", run one cycle and exit

Usage (PowerShell):
    Set-Location "...\\TRADINGBOT"
  & "..\.venv\Scripts\python.exe" tools\price_monitor_30s.py

"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Dict, List, Optional, Tuple

# Ensure repo root (TRADINGBOT/) is importable when running from tools/.
sys.path.append(str(Path(__file__).resolve().parents[1]))

from account_info import create_bybit_client


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_symbols(raw: str) -> List[str]:
    symbols = [s.strip() for s in (raw or "").split(",") if s.strip()]
    if symbols:
        return symbols

    return [
        "BTC/USDT:USDT",
        "ETH/USDT:USDT",
        "DOGE/USDT:USDT",
        "SUI/USDT:USDT",
    ]


def _symbols_from_active_slots(path: Path) -> List[str]:
    try:
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        slots = (data.get("slots") if isinstance(data, dict) else None) or {}
        if not isinstance(slots, dict):
            return []
        out: List[str] = []
        for k in ("A", "B"):
            v = slots.get(k)
            if not isinstance(v, dict):
                continue
            sym = v.get("symbol")
            if isinstance(sym, str) and sym.strip():
                out.append(sym.strip())
        # de-dup while preserving order
        seen: set[str] = set()
        deduped: List[str] = []
        for s in out:
            if s in seen:
                continue
            seen.add(s)
            deduped.append(s)
        return deduped
    except Exception:
        return []


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _atomic_write_json(path: Path, obj: Dict[str, Any]) -> None:
    _ensure_parent(path)
    data = json.dumps(obj, ensure_ascii=False, indent=2)
    with NamedTemporaryFile("w", delete=False, encoding="utf-8", dir=str(path.parent), suffix=".tmp") as tf:
        tf.write(data)
        tmp_path = Path(tf.name)
    tmp_path.replace(path)


def _append_csv_row(path: Path, fieldnames: List[str], row: Dict[str, Any]) -> None:
    _ensure_parent(path)
    file_exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        return float(v)
    except Exception:
        return None


def _fetch_prices(exchange, symbols: List[str]) -> Tuple[Dict[str, Any], List[str]]:
    prices: Dict[str, Any] = {}
    errors: List[str] = []

    for sym in symbols:
        try:
            ticker = exchange.fetch_ticker(sym)
            last = _safe_float(ticker.get("last") or ticker.get("close"))
            bid = _safe_float(ticker.get("bid"))
            ask = _safe_float(ticker.get("ask"))
            ts = ticker.get("datetime") or ticker.get("timestamp")

            prices[sym] = {
                "last": last,
                "bid": bid,
                "ask": ask,
                "ticker_time": ts,
            }
        except Exception as e:
            errors.append(f"{sym}: {e}")
            prices[sym] = {
                "last": None,
                "bid": None,
                "ask": None,
                "ticker_time": None,
                "error": str(e),
            }

    return prices, errors


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    active_slots_path = Path(os.getenv("PRICE_MONITOR_ACTIVE_SLOTS_PATH", "") or (root / "active_slots.json"))

    symbols = _symbols_from_active_slots(active_slots_path)
    if not symbols:
        symbols = _parse_symbols(os.getenv("PRICE_MONITOR_SYMBOLS", ""))
    interval_s = float(os.getenv("PRICE_MONITOR_INTERVAL_SECONDS", "30"))
    log_path = Path(os.getenv("PRICE_MONITOR_LOG_PATH", "logs/price_monitor_prices.csv"))
    state_path = Path(os.getenv("PRICE_MONITOR_STATE_PATH", "ai_state.json"))
    once = os.getenv("PRICE_MONITOR_ONCE", "0") == "1"

    exchange = create_bybit_client()

    # CSV columns: stable across runs
    fieldnames = [
        "timestamp_utc",
        "symbol",
        "last",
        "bid",
        "ask",
        "ticker_time",
        "error",
    ]

    print("=" * 80)
    print("PRICE MONITOR (Bybit) — polling tickers")
    print("=" * 80)
    print(f"Symbols: {', '.join(symbols)}")
    print(f"Interval: {interval_s}s")
    print(f"CSV log: {log_path}")
    print(f"State: {state_path}")
    print(f"Active slots: {active_slots_path}")
    print("Press Ctrl+C to stop.")

    while True:
        symbols = _symbols_from_active_slots(active_slots_path) or symbols
        ts = _utc_now()
        prices, errors = _fetch_prices(exchange, symbols)

        # 1) Append to CSV (one row per symbol)
        for sym in symbols:
            p = prices.get(sym, {})
            _append_csv_row(
                log_path,
                fieldnames=fieldnames,
                row={
                    "timestamp_utc": ts,
                    "symbol": sym,
                    "last": p.get("last"),
                    "bid": p.get("bid"),
                    "ask": p.get("ask"),
                    "ticker_time": p.get("ticker_time"),
                    "error": p.get("error"),
                },
            )

        # 2) Update ai_state.json (latest snapshot)
        state: Dict[str, Any] = {}
        if state_path.exists():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except Exception:
                state = {}

        state["price_monitor"] = {
            "timestamp_utc": ts,
            "symbols": prices,
        }
        _atomic_write_json(state_path, state)

        # 3) Print a compact line to console
        compact = []
        for sym in symbols:
            last = (prices.get(sym, {}) or {}).get("last")
            if last is None:
                compact.append(f"{sym}=NA")
            else:
                compact.append(f"{sym}={last}")
        print(f"[{ts}] " + " | ".join(compact))
        if errors:
            print("Errors:")
            for e in errors:
                print("  -", e)

        if once:
            break

        time.sleep(max(1.0, interval_s))


if __name__ == "__main__":
    main()
