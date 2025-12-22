from __future__ import annotations

import csv
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


@dataclass
class JournalEntry:
    ts_utc: datetime
    event: str
    strategy: str
    trade_id: str
    symbol: str
    direction: str
    order_id: Optional[str]
    exit_order_id: Optional[str]


@dataclass
class StrategyTrade:
    strategy: str
    trade_id: str
    symbol: str
    direction: str
    entry_ts: datetime
    exit_ts: datetime
    order_id: Optional[str]
    exit_order_id: Optional[str]


def _read_strategy_trades_since(start_utc: datetime, strategies: Tuple[str, ...]) -> List[StrategyTrade]:
    if not JOURNAL_PATH.exists():
        raise SystemExit(f"Missing journal: {JOURNAL_PATH}")

    entries: Dict[Tuple[str, str], JournalEntry] = {}
    exits: Dict[Tuple[str, str], JournalEntry] = {}

    with JOURNAL_PATH.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ts = _parse_iso_utc(row.get("ts_utc", ""))
            if not ts or ts < start_utc:
                continue
            event = str(row.get("event") or "").strip()
            strategy = str(row.get("strategy") or "").strip()
            if strategy not in strategies:
                continue
            trade_id = str(row.get("trade_id") or "").strip()
            if not trade_id:
                continue

            je = JournalEntry(
                ts_utc=ts,
                event=event,
                strategy=strategy,
                trade_id=trade_id,
                symbol=str(row.get("symbol") or "").strip(),
                direction=str(row.get("direction") or "").strip().upper(),
                order_id=str(row.get("order_id") or "").strip() or None,
                exit_order_id=str(row.get("exit_order_id") or "").strip() or None,
            )
            key = (strategy, trade_id)
            if event == "entry":
                # keep earliest entry for safety
                prev = entries.get(key)
                if prev is None or je.ts_utc < prev.ts_utc:
                    entries[key] = je
            elif event == "exit":
                # keep latest exit for safety
                prev = exits.get(key)
                if prev is None or je.ts_utc > prev.ts_utc:
                    exits[key] = je

    trades: List[StrategyTrade] = []
    for key, e in entries.items():
        x = exits.get(key)
        if not x:
            continue
        trades.append(
            StrategyTrade(
                strategy=e.strategy,
                trade_id=e.trade_id,
                symbol=e.symbol,
                direction=e.direction,
                entry_ts=e.ts_utc,
                exit_ts=x.ts_utc,
                order_id=e.order_id,
                exit_order_id=x.exit_order_id,
            )
        )

    trades.sort(key=lambda t: t.exit_ts)
    return trades


def _bybit_symbol_raw(ccxt_symbol: str) -> str:
    # ccxt symbol format in journal: "BEAT/USDT:USDT"; Bybit v5 expects "BEATUSDT"
    return ccxt_symbol.replace("/USDT:USDT", "USDT").replace("/", "")


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _safe_float(d: Dict[str, Any], key: str) -> float:
    v = d.get(key)
    try:
        if v is None:
            return 0.0
        return float(str(v))
    except Exception:
        return 0.0


def _fetch_closed_pnl_since(start_utc: datetime, end_utc: datetime) -> List[Dict[str, Any]]:
    ex = create_bybit_client()
    if not hasattr(ex, "private_get_v5_position_closed_pnl"):
        raise SystemExit("Your ccxt Bybit client does not expose private_get_v5_position_closed_pnl")

    cursor: Optional[str] = None
    out: List[Dict[str, Any]] = []

    # Pull all symbols in one stream (Bybit returns recent closed trades). Keep pagination.
    for _ in range(30):
        params: Dict[str, Any] = {
            "category": "linear",
            "startTime": _ms(start_utc),
            "endTime": _ms(end_utc),
            "limit": 200,
        }
        if cursor:
            params["cursor"] = cursor

        resp = ex.private_get_v5_position_closed_pnl(params)
        if not isinstance(resp, dict):
            break

        result = resp.get("result") or {}
        lst = result.get("list") if isinstance(result, dict) else None
        if isinstance(lst, list):
            out.extend([x for x in lst if isinstance(x, dict)])

        nxt = result.get("nextPageCursor") if isinstance(result, dict) else None
        cursor = str(nxt).strip() if nxt else None
        if not cursor:
            break

    return out


def _fetch_funding_execs_since(start_utc: datetime, end_utc: datetime) -> List[Dict[str, Any]]:
    ex = create_bybit_client()
    if not hasattr(ex, "private_get_v5_execution_list"):
        return []

    cursor: Optional[str] = None
    out: List[Dict[str, Any]] = []

    for _ in range(30):
        params: Dict[str, Any] = {
            "category": "linear",
            "execType": "Funding",
            "startTime": _ms(start_utc),
            "endTime": _ms(end_utc),
            "limit": 200,
        }
        if cursor:
            params["cursor"] = cursor

        resp = ex.private_get_v5_execution_list(params)
        if not isinstance(resp, dict):
            break

        result = resp.get("result") or {}
        lst = result.get("list") if isinstance(result, dict) else None
        if isinstance(lst, list):
            out.extend([x for x in lst if isinstance(x, dict)])

        nxt = result.get("nextPageCursor") if isinstance(result, dict) else None
        cursor = str(nxt).strip() if nxt else None
        if not cursor:
            break

    return out


def _match_closed_pnl(trade: StrategyTrade, pnl_rows: List[Dict[str, Any]], used_order_ids: set[str]) -> Optional[Dict[str, Any]]:
    # Prefer exact match by close order id (if present)
    for oid in (trade.exit_order_id, trade.order_id):
        if oid:
            for r in pnl_rows:
                roid = str(r.get("orderId") or "").strip()
                if roid and roid == oid and roid not in used_order_ids:
                    return r

    # Else: match by symbol + closest updatedTime to exit_ts
    sym_raw = _bybit_symbol_raw(trade.symbol)
    exit_ms = _ms(trade.exit_ts)
    candidates: List[Tuple[int, Dict[str, Any]]] = []

    for r in pnl_rows:
        if str(r.get("symbol") or "").strip() != sym_raw:
            continue
        roid = str(r.get("orderId") or "").strip()
        if roid and roid in used_order_ids:
            continue

        # Bybit provides updatedTime / createdTime in ms
        t_ms = None
        for k in ("updatedTime", "createdTime"):
            try:
                v = r.get(k)
                if v is not None and str(v).strip() != "":
                    t_ms = int(float(str(v)))
                    break
            except Exception:
                continue
        if not t_ms:
            continue

        # Accept within a time window around exit (default 45m)
        if abs(t_ms - exit_ms) > 45 * 60 * 1000:
            continue

        candidates.append((abs(t_ms - exit_ms), r))

    if not candidates:
        # Fallback for cases where journal exit time/order id is unreliable
        # (e.g., position_missing): pick the earliest close after entry.
        if trade.exit_order_id:
            return None

        expected_close_side = "Sell" if trade.direction == "LONG" else "Buy" if trade.direction == "SHORT" else None
        entry_ms = _ms(trade.entry_ts)
        fallback: List[Tuple[int, Dict[str, Any]]] = []
        for r in pnl_rows:
            if str(r.get("symbol") or "").strip() != sym_raw:
                continue
            if expected_close_side and str(r.get("side") or "").strip() != expected_close_side:
                continue
            roid = str(r.get("orderId") or "").strip()
            if roid and roid in used_order_ids:
                continue

            t_ms = None
            for k in ("updatedTime", "createdTime"):
                try:
                    v = r.get(k)
                    if v is not None and str(v).strip() != "":
                        t_ms = int(float(str(v)))
                        break
                except Exception:
                    continue
            if not t_ms:
                continue

            # Require the close to be after entry, within a reasonable horizon.
            if t_ms < entry_ms:
                continue
            if t_ms - entry_ms > 12 * 60 * 60 * 1000:
                continue

            fallback.append((t_ms, r))

        if not fallback:
            return None
        fallback.sort(key=lambda x: x[0])
        return fallback[0][1]

    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def main() -> int:
    tz = _local_tz()
    now_local = datetime.now().astimezone(tz)
    start_local = _midnight_local(now_local)
    start_utc = start_local.astimezone(timezone.utc)
    end_utc = datetime.now(timezone.utc)

    strategies = ("tv_ha_align", "czajnik")
    trades = _read_strategy_trades_since(start_utc, strategies)

    pnl_rows = _fetch_closed_pnl_since(start_utc, end_utc)
    funding_rows = _fetch_funding_execs_since(start_utc, end_utc)

    symbols_raw = {_bybit_symbol_raw(t.symbol) for t in trades}
    funding_by_symbol: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in funding_rows:
        sym = str(r.get("symbol") or "").strip()
        if sym and sym in symbols_raw:
            funding_by_symbol[sym].append(r)

    # keep deterministic allocation
    for sym, lst in funding_by_symbol.items():
        lst.sort(key=lambda x: int(float(str(x.get("execTime") or 0))) if str(x.get("execTime") or "").strip() else 0)

    used_order_ids: set[str] = set()
    totals = {s: {"closedPnl": 0.0, "fee": 0.0, "funding": 0.0, "count": 0, "matched": 0, "unmatched": 0} for s in strategies}
    unmatched: Dict[str, List[str]] = {s: [] for s in strategies}

    used_funding_exec_ids: set[str] = set()

    for t in trades:
        totals[t.strategy]["count"] += 1
        match = _match_closed_pnl(t, pnl_rows, used_order_ids)
        if not match:
            totals[t.strategy]["unmatched"] += 1
            unmatched[t.strategy].append(t.trade_id)
            continue

        oid = str(match.get("orderId") or "").strip()
        if oid:
            used_order_ids.add(oid)

        closed_pnl = _safe_float(match, "closedPnl")
        # Bybit v5 closed-pnl uses openFee/closeFee fields.
        entry_fee = _safe_float(match, "openFee")
        exit_fee = _safe_float(match, "closeFee")
        funding_fee = _safe_float(match, "cumFundingFee") or _safe_float(match, "fundingFee")

        totals[t.strategy]["closedPnl"] += closed_pnl
        totals[t.strategy]["fee"] += (entry_fee + exit_fee)
        totals[t.strategy]["matched"] += 1

        # Allocate funding executions to this trade by symbol + [entry, exit] window.
        sym_raw = _bybit_symbol_raw(t.symbol)
        entry_ms = _ms(t.entry_ts)
        exit_ms = _ms(t.exit_ts)
        for fr in funding_by_symbol.get(sym_raw, []):
            exec_id = str(fr.get("execId") or "").strip()
            if exec_id and exec_id in used_funding_exec_ids:
                continue
            try:
                exec_time = int(float(str(fr.get("execTime") or 0)))
            except Exception:
                continue
            if exec_time < entry_ms or exec_time > exit_ms:
                continue
            # Bybit uses execFee as signed funding amount (negative = paid, positive = received)
            funding_amt = _safe_float(fr, "execFee")
            totals[t.strategy]["funding"] += funding_amt
            if exec_id:
                used_funding_exec_ids.add(exec_id)

    print("=== EXACT Bybit PnL since midnight (local) ===")
    print(f"Local since: {start_local.isoformat()}")
    print(f"UTC since  : {start_utc.isoformat()}")
    print(f"UTC until  : {end_utc.isoformat()}")
    print(f"Bybit rows fetched: {len(pnl_rows)}")
    print(f"Funding rows fetched: {len(funding_rows)}")
    print()

    for s in strategies:
        c = totals[s]
        net = c["closedPnl"] - c["fee"] + c["funding"]
        print(f"=== {s} ===")
        print(f"Trades realized (journal): {c['count']} | matched to Bybit: {c['matched']} | unmatched: {c['unmatched']}")
        print(f"closedPnl: {c['closedPnl']:.6f} USDT")
        print(f"fees:      {c['fee']:.6f} USDT")
        print(f"funding:   {c['funding']:.6f} USDT")
        print(f"NET:       {net:.6f} USDT")
        if unmatched[s]:
            print(f"Unmatched trade_ids (first 10): {', '.join(unmatched[s][:10])}")
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
