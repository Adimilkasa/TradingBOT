from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Any, Dict, Iterable, List, Optional, Tuple

import ccxt

_TRADINGBOT_DIR = Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from trade_journal import trade_journal_path


@dataclass(frozen=True)
class Trade:
    trade_id: str
    strategy: str
    symbol: str
    direction: str
    entry_ts: datetime
    exit_ts: datetime
    entry_price: float
    pnl_usdt: float


def _parse_ts_utc(s: str) -> Optional[datetime]:
    s = str(s or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _load_journal_rows(path: Path) -> List[Dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return [dict(row) for row in r]


def _to_float(x: Any) -> float:
    try:
        return float(x)
    except Exception:
        return 0.0


def _bucket_strategy(s: str) -> str:
    s = (s or "").strip().lower()
    if "czajnik2" in s:
        return "czajnik2"
    if "tv_ha" in s or "tvha" in s or "tv-ha" in s or "tv_ha_align" in s:
        return "tv_ha_align"
    if "czajnik" == s:
        return "czajnik"
    return s or "unknown"


def _collect_trades(
    *,
    rows: List[Dict[str, str]],
    strategy_filter: str,
    since_utc: datetime,
) -> List[Trade]:
    # index entries by trade_id
    entries: Dict[str, Dict[str, str]] = {}
    exits: List[Dict[str, str]] = []

    for row in rows:
        mode = (row.get("mode") or "").strip().lower()
        if mode != "live":
            continue
        strategy = _bucket_strategy(row.get("strategy") or "")
        if strategy != strategy_filter:
            continue

        ts = _parse_ts_utc(row.get("ts_utc") or "")
        if not ts or ts < since_utc:
            continue

        event = (row.get("event") or "").strip().lower()
        tid = (row.get("trade_id") or "").strip()
        if not tid:
            continue

        if event == "entry":
            entries[tid] = row
        elif event == "exit":
            exits.append(row)

    trades: List[Trade] = []
    for ex in exits:
        tid = (ex.get("trade_id") or "").strip()
        en = entries.get(tid)
        if not en:
            continue

        entry_ts = _parse_ts_utc(en.get("ts_utc") or "")
        exit_ts = _parse_ts_utc(ex.get("ts_utc") or "")
        if not entry_ts or not exit_ts:
            continue
        if exit_ts <= entry_ts:
            continue

        symbol = str(ex.get("symbol") or en.get("symbol") or "").strip()
        direction = str(ex.get("direction") or en.get("direction") or "").strip().upper()
        entry_price = _to_float(en.get("entry_price")) or _to_float(ex.get("entry_price"))
        if entry_price <= 0:
            continue

        margin = _to_float(ex.get("margin_usdt"))
        pnl_pct = _to_float(ex.get("pnl_pct"))
        pnl_usdt = margin * (pnl_pct / 100.0)

        trades.append(
            Trade(
                trade_id=tid,
                strategy=strategy_filter,
                symbol=symbol,
                direction=direction,
                entry_ts=entry_ts,
                exit_ts=exit_ts,
                entry_price=entry_price,
                pnl_usdt=pnl_usdt,
            )
        )

    return trades


def _bybit() -> ccxt.Exchange:
    return ccxt.bybit({"enableRateLimit": True, "options": {"defaultType": "swap"}})


def _fetch_1m_ohlcv(
    ex: ccxt.Exchange,
    symbol: str,
    since_ms: int,
    until_ms: int,
) -> List[List[float]]:
    # Bybit usually returns up to 1000 candles.
    # Trade durations here are small; 1m for 9h is 540.
    limit = min(1000, max(10, int((until_ms - since_ms) / 60_000) + 5))
    data = ex.fetch_ohlcv(symbol, timeframe="1m", since=since_ms, limit=limit)
    out = [row for row in (data or []) if int(row[0]) <= until_ms]
    return out


def _loser_reached_plus1pct(trade: Trade, ohlcv_1m: List[List[float]], pct: float = 0.01) -> bool:
    entry = trade.entry_price
    if trade.direction == "LONG":
        target = entry * (1.0 + pct)
        for ts, o, h, l, c, v in ohlcv_1m:
            if float(h) >= target:
                return True
        return False

    if trade.direction == "SHORT":
        target = entry * (1.0 - pct)
        for ts, o, h, l, c, v in ohlcv_1m:
            if float(l) <= target:
                return True
        return False

    return False


def _max_favorable_excursion_pct(trade: Trade, ohlcv_1m: List[List[float]]) -> float:
    """Returns max favorable move in percent (e.g. 0.9 means +0.9%)."""
    entry = float(trade.entry_price)
    if entry <= 0:
        return 0.0

    if trade.direction == "LONG":
        max_high = entry
        for _ts, _o, h, _l, _c, _v in ohlcv_1m:
            try:
                max_high = max(max_high, float(h))
            except Exception:
                continue
        return max(0.0, (max_high / entry - 1.0) * 100.0)

    if trade.direction == "SHORT":
        min_low = entry
        for _ts, _o, _h, l, _c, _v in ohlcv_1m:
            try:
                min_low = min(min_low, float(l))
            except Exception:
                continue
        return max(0.0, (1.0 - min_low / entry) * 100.0)

    return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=9.0)
    ap.add_argument("--strategy", type=str, default="czajnik2", choices=["czajnik2", "tv_ha_align", "czajnik"])
    ap.add_argument("--pct", type=float, default=1.0, help="favorable move threshold percent (default 1.0)")
    ap.add_argument(
        "--pcts",
        type=str,
        default="",
        help="comma-separated favorable move thresholds in percent (e.g. 0.5,0.6,0.7). If set, overrides --pct",
    )
    args = ap.parse_args()

    journal = trade_journal_path()
    if not journal.exists():
        raise SystemExit(f"Missing trade journal: {journal}")

    since_utc = datetime.now(timezone.utc) - timedelta(hours=float(args.hours))

    rows = _load_journal_rows(journal)
    trades = _collect_trades(rows=rows, strategy_filter=args.strategy, since_utc=since_utc)

    losers = [t for t in trades if t.pnl_usdt < 0]

    ex = _bybit()
    try:
        ex.load_markets()
    except Exception:
        pass

    # thresholds
    if str(args.pcts or "").strip():
        thresholds = [float(x.strip()) for x in str(args.pcts).split(",") if x.strip()]
    else:
        thresholds = [float(args.pct)]
    thresholds = [x for x in thresholds if x > 0]
    if not thresholds:
        thresholds = [1.0]
    thresholds = sorted(set(round(x, 4) for x in thresholds))

    checked = 0
    excursions: List[Tuple[Trade, float]] = []

    for t in losers:
        checked += 1
        since_ms = int(t.entry_ts.timestamp() * 1000)
        until_ms = int(t.exit_ts.timestamp() * 1000)
        try:
            ohlcv = _fetch_1m_ohlcv(ex, t.symbol, since_ms, until_ms)
        except Exception:
            continue

        ex_pct = _max_favorable_excursion_pct(t, ohlcv)
        excursions.append((t, ex_pct))

    print("journal", str(journal))
    print("strategy", args.strategy)
    print("window_hours", float(args.hours))
    print("losers", len(losers))
    print("checked", checked)

    if checked and excursions:
        print("\nTHRESHOLDS")
        for thr in thresholds:
            reached = sum(1 for _t, ex_pct in excursions if ex_pct >= thr)
            print(f"reached_+{thr:.2f}%: {reached}/{len(excursions)} rate={reached/len(excursions)*100:.2f}%")

        # Show a few worst excursions for context
        worst = sorted(excursions, key=lambda x: x[1])[:10]
        print("\nWORST_EXCURSIONS (trade_id, symbol, dir, pnl_usdt, max_favorable_pct)")
        for t, ex_pct in worst:
            print(" ", (t.trade_id, t.symbol, t.direction, round(t.pnl_usdt, 6), round(ex_pct, 3)))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
