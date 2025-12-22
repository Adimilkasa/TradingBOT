from __future__ import annotations

import csv
import os
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from trade_journal import trade_journal_path


def _parse_float(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        s = str(v).strip()
        if s == "":
            return None
        return float(s)
    except Exception:
        return None


def _parse_int(v: Any) -> Optional[int]:
    try:
        if v is None:
            return None
        s = str(v).strip()
        if s == "":
            return None
        return int(float(s))
    except Exception:
        return None


def _parse_ts_utc(ts_utc: Any) -> Optional[float]:
    try:
        s = str(ts_utc or "").strip()
        if not s:
            return None
        # Expected: 2025-12-11T21:20:18Z
        dt = datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _utc_now_str() -> str:
    return time.strftime("%Y%m%d_%H%M%S", time.gmtime())


@dataclass
class FlatTrade:
    trade_id: str
    signal_id: str
    strategy: str
    mode: str
    symbol: str
    timeframe: str
    direction: str
    leverage: Optional[float]
    margin_usdt: Optional[float]
    qty: Optional[float]
    entry_ts: Optional[float]
    exit_ts: Optional[float]
    entry_price: Optional[float]
    exit_price: Optional[float]
    duration_sec: Optional[int]
    pnl_pct: Optional[float]
    exit_status: str
    exit_reason: str


def _compute_pnl_pct(direction: str, entry_price: Optional[float], exit_price: Optional[float]) -> Optional[float]:
    if not entry_price or not exit_price:
        return None
    try:
        d = str(direction or "").upper()
        if d == "SHORT":
            return ((entry_price - exit_price) / entry_price) * 100.0
        return ((exit_price - entry_price) / entry_price) * 100.0
    except Exception:
        return None


def _journal_path() -> Path:
    return trade_journal_path()


def _read_rows(path: Path) -> List[Dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open("r", newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return [dict(row) for row in r]


def _coalesce_trade_id(row: Dict[str, str]) -> str:
    tid = (row.get("trade_id") or "").strip()
    if tid:
        return tid
    oid = (row.get("order_id") or "").strip()
    if oid:
        return f"order:{oid}"
    # last resort: timestamp + symbol + event
    ts = (row.get("ts_utc") or "").strip() or "unknown"
    sym = (row.get("symbol") or "").strip() or "?"
    ev = (row.get("event") or "").strip() or "?"
    return f"synthetic:{ts}:{sym}:{ev}"


def flatten_trades(rows: List[Dict[str, str]]) -> List[FlatTrade]:
    grouped: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[_coalesce_trade_id(row)].append(row)

    flat: List[FlatTrade] = []

    for tid, events in grouped.items():
        entry = None
        exit_ev = None

        # pick best entry/exit
        for ev in events:
            if (ev.get("event") or "").strip().lower() == "entry":
                if entry is None:
                    entry = ev
            elif (ev.get("event") or "").strip().lower() == "exit":
                exit_ev = ev  # last exit wins

        if entry is None:
            continue

        entry_ts = _parse_ts_utc(entry.get("ts_utc"))
        exit_ts = _parse_ts_utc(exit_ev.get("ts_utc")) if exit_ev else None

        dir_raw = entry.get("direction")
        if not dir_raw and exit_ev is not None:
            dir_raw = exit_ev.get("direction")
        direction = str(dir_raw or "").strip().upper()
        entry_price = _parse_float(entry.get("entry_price"))
        exit_price = _parse_float(exit_ev.get("exit_price")) if exit_ev else None

        pnl_pct = _parse_float(exit_ev.get("pnl_pct")) if exit_ev else None
        if pnl_pct is None:
            pnl_pct = _compute_pnl_pct(direction, entry_price, exit_price)

        duration_sec = _parse_int(exit_ev.get("duration_sec")) if exit_ev else None
        if duration_sec is None and entry_ts and exit_ts:
            duration_sec = int(max(0.0, exit_ts - entry_ts))

        flat.append(
            FlatTrade(
                trade_id=tid,
                signal_id=(entry.get("signal_id") or "").strip(),
                strategy=(entry.get("strategy") or "").strip(),
                mode=(entry.get("mode") or "").strip() or "",
                symbol=(entry.get("symbol") or "").strip(),
                timeframe=(entry.get("timeframe") or "").strip(),
                direction=direction,
                leverage=_parse_float(entry.get("leverage")),
                margin_usdt=_parse_float(entry.get("margin_usdt")),
                qty=_parse_float(entry.get("qty")),
                entry_ts=entry_ts,
                exit_ts=exit_ts,
                entry_price=entry_price,
                exit_price=exit_price,
                duration_sec=duration_sec,
                pnl_pct=pnl_pct,
                exit_status=(exit_ev.get("exit_status") or "").strip() if exit_ev else "",
                exit_reason=(exit_ev.get("exit_reason") or "").strip() if exit_ev else "",
            )
        )

    # only completed trades for report
    return [t for t in flat if t.exit_ts is not None or t.exit_status or t.exit_reason]


def _write_trades_csv(out_path: Path, trades: Iterable[FlatTrade]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "trade_id",
        "signal_id",
        "strategy",
        "mode",
        "symbol",
        "timeframe",
        "direction",
        "leverage",
        "margin_usdt",
        "qty",
        "entry_ts_utc",
        "exit_ts_utc",
        "duration_min",
        "entry_price",
        "exit_price",
        "pnl_pct",
        "exit_status",
        "exit_reason",
    ]

    with out_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for t in trades:
            entry_ts = datetime.fromtimestamp(t.entry_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t.entry_ts else ""
            exit_ts = datetime.fromtimestamp(t.exit_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t.exit_ts else ""
            duration_min = (float(t.duration_sec) / 60.0) if t.duration_sec is not None else None
            w.writerow(
                {
                    "trade_id": t.trade_id,
                    "signal_id": t.signal_id,
                    "strategy": t.strategy,
                    "mode": t.mode,
                    "symbol": t.symbol,
                    "timeframe": t.timeframe,
                    "direction": t.direction,
                    "leverage": t.leverage if t.leverage is not None else "",
                    "margin_usdt": t.margin_usdt if t.margin_usdt is not None else "",
                    "qty": t.qty if t.qty is not None else "",
                    "entry_ts_utc": entry_ts,
                    "exit_ts_utc": exit_ts,
                    "duration_min": round(duration_min, 2) if duration_min is not None else "",
                    "entry_price": t.entry_price if t.entry_price is not None else "",
                    "exit_price": t.exit_price if t.exit_price is not None else "",
                    "pnl_pct": round(t.pnl_pct, 4) if t.pnl_pct is not None else "",
                    "exit_status": t.exit_status,
                    "exit_reason": t.exit_reason,
                }
            )


def _write_summary_csv(out_path: Path, trades: List[FlatTrade]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)

    def key(t: FlatTrade) -> Tuple[str, str, str]:
        return (t.symbol, t.timeframe, t.direction)

    groups: Dict[Tuple[str, str, str], List[FlatTrade]] = defaultdict(list)
    for t in trades:
        groups[key(t)].append(t)

    fieldnames = [
        "symbol",
        "timeframe",
        "direction",
        "trades",
        "wins",
        "losses",
        "win_rate_pct",
        "avg_pnl_pct",
        "avg_duration_min",
    ]

    with out_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()

        for (sym, tf, direction), items in sorted(groups.items(), key=lambda x: (x[0][0], x[0][1], x[0][2])):
            pnls = [t.pnl_pct for t in items if t.pnl_pct is not None]
            durs = [t.duration_sec for t in items if t.duration_sec is not None]

            wins = sum(1 for t in items if (t.pnl_pct is not None and t.pnl_pct > 0))
            losses = sum(1 for t in items if (t.pnl_pct is not None and t.pnl_pct <= 0))
            total = len(items)
            win_rate = (wins / total * 100.0) if total else 0.0
            avg_pnl = (sum(pnls) / len(pnls)) if pnls else None
            avg_dur_min = (sum(durs) / len(durs) / 60.0) if durs else None

            w.writerow(
                {
                    "symbol": sym,
                    "timeframe": tf,
                    "direction": direction,
                    "trades": total,
                    "wins": wins,
                    "losses": losses,
                    "win_rate_pct": round(win_rate, 2),
                    "avg_pnl_pct": round(avg_pnl, 4) if avg_pnl is not None else "",
                    "avg_duration_min": round(avg_dur_min, 2) if avg_dur_min is not None else "",
                }
            )


def main() -> int:
    journal = _journal_path()
    rows = _read_rows(journal)
    if not rows:
        print(f"No journal rows found at {journal}")
        return 2

    trades = flatten_trades(rows)
    if not trades:
        print("No completed trades found (need both entry+exit in journal)")
        return 3

    outdir = Path("reports")
    ts = _utc_now_str()
    trades_path = outdir / f"trade_report_{ts}_trades.csv"
    summary_path = outdir / f"trade_report_{ts}_summary.csv"

    _write_trades_csv(trades_path, trades)
    _write_summary_csv(summary_path, trades)

    print(f"OK: wrote {trades_path}")
    print(f"OK: wrote {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
