from __future__ import annotations

import csv
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


BOT_DIR = Path(__file__).resolve().parents[1]
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

from account_info import create_bybit_client

LOGS_DIR = BOT_DIR / "logs"
JOURNAL_PATH = LOGS_DIR / "trade_journal_v2.csv"


def _local_tz():
    return datetime.now().astimezone().tzinfo


def _midnight_local(now_local: datetime) -> datetime:
    return now_local.replace(hour=0, minute=0, second=0, microsecond=0)


def _parse_iso_utc(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    ts = ts.strip()
    try:
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _to_float(x: Any) -> Optional[float]:
    try:
        if x is None:
            return None
        s = str(x).strip()
        if s == "":
            return None
        return float(s)
    except Exception:
        return None


def _to_int(x: Any) -> Optional[int]:
    try:
        if x is None:
            return None
        s = str(x).strip()
        if s == "":
            return None
        return int(float(s))
    except Exception:
        return None


def _bybit_symbol_raw(ccxt_symbol: str) -> str:
    # BEAT/USDT:USDT -> BEATUSDT
    return ccxt_symbol.replace("/USDT:USDT", "USDT").replace("/", "")


@dataclass
class JournalExit:
    trade_id: str
    strategy: str
    symbol: str
    direction: str
    timeframe: str
    entry_ts: datetime
    exit_ts: datetime
    qty: Optional[float]
    order_id: Optional[str]
    exit_order_id: Optional[str]


def _read_realized_exits_since(start_utc: datetime) -> List[JournalExit]:
    if not JOURNAL_PATH.exists():
        raise SystemExit(f"Missing journal: {JOURNAL_PATH}")

    entries: Dict[str, Dict[str, Any]] = {}
    exits: List[Dict[str, Any]] = []

    with JOURNAL_PATH.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ts = _parse_iso_utc(row.get("ts_utc", ""))
            if not ts:
                continue
            if ts < start_utc:
                continue

            event = str(row.get("event") or "").strip()
            trade_id = str(row.get("trade_id") or "").strip()
            if not trade_id:
                continue

            if event == "entry":
                entries[trade_id] = {
                    "ts": ts,
                    "strategy": str(row.get("strategy") or "").strip(),
                    "symbol": str(row.get("symbol") or "").strip(),
                    "direction": str(row.get("direction") or "").strip().upper(),
                    "timeframe": str(row.get("timeframe") or "").strip(),
                    "qty": _to_float(row.get("qty")),
                    "order_id": str(row.get("order_id") or "").strip() or None,
                }
            elif event == "exit":
                exits.append(
                    {
                        "ts": ts,
                        "trade_id": trade_id,
                        "strategy": str(row.get("strategy") or "").strip(),
                        "symbol": str(row.get("symbol") or "").strip(),
                        "exit_order_id": str(row.get("exit_order_id") or "").strip() or None,
                    }
                )

    realized: List[JournalExit] = []
    for x in exits:
        tid = x["trade_id"]
        e = entries.get(tid)
        if not e:
            continue
        # basic sanity: strategy should match
        realized.append(
            JournalExit(
                trade_id=tid,
                strategy=e["strategy"],
                symbol=e["symbol"],
                direction=e["direction"],
                timeframe=e["timeframe"],
                entry_ts=e["ts"],
                exit_ts=x["ts"],
                qty=e.get("qty"),
                order_id=e.get("order_id"),
                exit_order_id=x.get("exit_order_id"),
            )
        )

    return realized


def _safe_int(x: Any) -> int:
    try:
        return int(str(x))
    except Exception:
        return 0


def _safe_float(x: Any) -> Optional[float]:
    try:
        if x is None:
            return None
        return float(str(x))
    except Exception:
        return None


def _fetch_closed_pnl_for_symbol(exchange, symbol_raw: str, start_ms: int, end_ms: int) -> List[Dict[str, Any]]:
    """Fetch Bybit v5 position closed pnl list for a symbol over a time window."""

    all_rows: List[Dict[str, Any]] = []
    cursor = None
    for _ in range(10):  # hard cap pagination
        params: Dict[str, Any] = {
            "category": "linear",
            "symbol": symbol_raw,
            "startTime": start_ms,
            "endTime": end_ms,
            "limit": 200,
        }
        if cursor:
            params["cursor"] = cursor

        resp = exchange.private_get_v5_position_closed_pnl(params)
        if not isinstance(resp, dict):
            break

        result = resp.get("result")
        if not isinstance(result, dict):
            break

        rows = result.get("list")
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict):
                    all_rows.append(r)

        cursor = result.get("nextPageCursor")
        if not cursor:
            break

    return all_rows


def _match_closed_pnl_item(
    items: List[Dict[str, Any]],
    *,
    direction: str,
    exit_ts: datetime,
    qty: Optional[float],
    exit_order_id: Optional[str],
    entry_order_id: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Best-effort match journal trade to a Bybit closed-pnl item."""

    # 1) Direct ID match
    for oid in (exit_order_id, entry_order_id):
        if not oid:
            continue
        for it in items:
            if str(it.get("orderId") or "") == oid:
                return it

    # 2) Time + side match
    want_close_side = "Sell" if direction.upper() == "LONG" else "Buy"
    exit_ms = int(exit_ts.timestamp() * 1000)

    candidates: List[Tuple[int, Dict[str, Any]]] = []
    for it in items:
        it_side = str(it.get("side") or "")
        if it_side and it_side != want_close_side:
            continue

        # Bybit returns updatedTime as string ms
        t = _safe_int(it.get("updatedTime") or it.get("createdTime") or it.get("execTime"))
        if not t:
            continue
        dt = abs(t - exit_ms)
        # within 60 minutes window
        if dt > 60 * 60 * 1000:
            continue

        if qty is not None:
            it_qty = _safe_float(it.get("qty"))
            if it_qty is not None and it_qty > 0:
                # allow 5% tolerance
                if abs(it_qty - qty) / max(1e-9, qty) > 0.05:
                    continue

        candidates.append((dt, it))

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def _compute_net_pnl(item: Dict[str, Any]) -> Dict[str, Any]:
    closed = _safe_float(item.get("closedPnl"))
    # Fees fields differ across versions; try common keys
    entry_fee = _safe_float(item.get("cumEntryFee") or item.get("entryFee") or item.get("execFee"))
    exit_fee = _safe_float(item.get("cumExitFee") or item.get("exitFee"))

    total_fee = None
    if entry_fee is not None or exit_fee is not None:
        total_fee = float((entry_fee or 0.0) + (exit_fee or 0.0))

    net = None
    if closed is not None:
        net = closed
        if total_fee is not None:
            net = closed - total_fee

    return {
        "closedPnl": closed,
        "fee": total_fee,
        "netPnl": net,
    }


def main() -> int:
    tz = _local_tz()
    now_local = datetime.now().astimezone(tz)
    start_local = _midnight_local(now_local)
    start_utc = start_local.astimezone(timezone.utc)

    realized = _read_realized_exits_since(start_utc)
    strategies = {"tv_ha_align", "czajnik"}
    realized = [r for r in realized if r.strategy in strategies]

    # group by symbol
    symbols = sorted({r.symbol for r in realized if r.symbol})
    start_ms = int(start_utc.timestamp() * 1000)
    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    exchange = create_bybit_client()

    closed_by_symbol: Dict[str, List[Dict[str, Any]]] = {}
    for sym in symbols:
        sym_raw = _bybit_symbol_raw(sym)
        try:
            rows = _fetch_closed_pnl_for_symbol(exchange, sym_raw, start_ms, end_ms)
        except Exception as e:
            rows = []
        closed_by_symbol[sym] = rows

    # Summaries
    per_strategy: Dict[str, Dict[str, Any]] = {}
    for s in strategies:
        per_strategy[s] = {
            "matched": 0,
            "unmatched": 0,
            "sum_closedPnl": 0.0,
            "sum_fee": 0.0,
            "sum_netPnl": 0.0,
            "items": [],
        }

    unmatched_examples: List[Dict[str, Any]] = []

    for r in realized:
        items = closed_by_symbol.get(r.symbol, [])
        matched = _match_closed_pnl_item(
            items,
            direction=r.direction,
            exit_ts=r.exit_ts,
            qty=r.qty,
            exit_order_id=r.exit_order_id,
            entry_order_id=r.order_id,
        )

        if not matched:
            per_strategy[r.strategy]["unmatched"] += 1
            if len(unmatched_examples) < 10:
                unmatched_examples.append(
                    {
                        "strategy": r.strategy,
                        "trade_id": r.trade_id,
                        "symbol": r.symbol,
                        "exit_ts": r.exit_ts.isoformat(),
                        "exit_order_id": r.exit_order_id,
                        "order_id": r.order_id,
                    }
                )
            continue

        pnl = _compute_net_pnl(matched)
        closed = pnl.get("closedPnl")
        fee = pnl.get("fee")
        net = pnl.get("netPnl")

        per_strategy[r.strategy]["matched"] += 1
        if isinstance(closed, (int, float)):
            per_strategy[r.strategy]["sum_closedPnl"] += float(closed)
        if isinstance(fee, (int, float)):
            per_strategy[r.strategy]["sum_fee"] += float(fee)
        if isinstance(net, (int, float)):
            per_strategy[r.strategy]["sum_netPnl"] += float(net)

        per_strategy[r.strategy]["items"].append(
            {
                "trade_id": r.trade_id,
                "symbol": r.symbol,
                "closedPnl": closed,
                "fee": fee,
                "netPnl": net,
                "orderId": matched.get("orderId"),
                "updatedTime": matched.get("updatedTime"),
                "side": matched.get("side"),
            }
        )

    print("=== EXACT (Bybit) closed-pnl since local midnight ===")
    print(f"Local since: {start_local.isoformat()}")
    print(f"UTC since  : {start_utc.isoformat()}")
    print(f"Realized journal trades in window: {len(realized)}")
    print()

    for s in ("tv_ha_align", "czajnik"):
        d = per_strategy[s]
        print(f"--- {s} ---")
        print(f"matched={d['matched']} | unmatched={d['unmatched']}")
        print(f"sum closedPnl: {d['sum_closedPnl']:.6f} USDT")
        print(f"sum fees     : {d['sum_fee']:.6f} USDT")
        print(f"sum netPnl    : {d['sum_netPnl']:.6f} USDT")
        print()

    if unmatched_examples:
        print("Unmatched examples (first 10):")
        print(json.dumps(unmatched_examples, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
