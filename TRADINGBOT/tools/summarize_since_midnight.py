from __future__ import annotations

import csv
import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


BOT_DIR = Path(__file__).resolve().parents[1]
LOGS_DIR = BOT_DIR / "logs"
JOURNAL_PATH = LOGS_DIR / "trade_journal_v2.csv"
BOT_LOG_PATH = LOGS_DIR / "tradingbot.log"


def _parse_iso_utc(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    ts = ts.strip()
    try:
        # Accept Z suffix
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _parse_log_ts_local(line: str, *, local_tz: timezone) -> Optional[datetime]:
    # Example: 2025-12-21 11:24:16 [INFO] ...
    if len(line) < 19:
        return None
    head = line[:19]
    try:
        dt_naive = datetime.strptime(head, "%Y-%m-%d %H:%M:%S")
        return dt_naive.replace(tzinfo=local_tz)
    except Exception:
        return None


def _local_tz() -> timezone:
    # Use system local offset at runtime
    return datetime.now().astimezone().tzinfo  # type: ignore[return-value]


def _midnight_local(now_local: datetime) -> datetime:
    return now_local.replace(hour=0, minute=0, second=0, microsecond=0)


@dataclass
class Trade:
    ts_utc: datetime
    event: str
    strategy: str
    trade_id: str
    symbol: str
    timeframe: str
    direction: str
    leverage: Optional[float]
    margin_usdt: Optional[float]
    qty: Optional[float]
    entry_price: Optional[float]
    exit_price: Optional[float]
    duration_sec: Optional[int]
    pnl_pct: Optional[float]
    exit_reason: Optional[str]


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


def read_trades_since(start_utc: datetime) -> List[Trade]:
    if not JOURNAL_PATH.exists():
        raise SystemExit(f"Missing journal: {JOURNAL_PATH}")

    trades: List[Trade] = []
    with JOURNAL_PATH.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ts = _parse_iso_utc(row.get("ts_utc", ""))
            if not ts:
                continue
            if ts < start_utc:
                continue

            trades.append(
                Trade(
                    ts_utc=ts,
                    event=str(row.get("event") or "").strip(),
                    strategy=str(row.get("strategy") or "").strip(),
                    trade_id=str(row.get("trade_id") or "").strip(),
                    symbol=str(row.get("symbol") or "").strip(),
                    timeframe=str(row.get("timeframe") or "").strip(),
                    direction=str(row.get("direction") or "").strip().upper(),
                    leverage=_to_float(row.get("leverage")),
                    margin_usdt=_to_float(row.get("margin_usdt")),
                    qty=_to_float(row.get("qty")),
                    entry_price=_to_float(row.get("entry_price")),
                    exit_price=_to_float(row.get("exit_price")),
                    duration_sec=_to_int(row.get("duration_sec")),
                    pnl_pct=_to_float(row.get("pnl_pct")),
                    exit_reason=str(row.get("exit_reason") or "").strip() or None,
                )
            )

    return trades


def _approx_pnl_usdt(direction: str, *, entry: Optional[float], exit: Optional[float], leverage: Optional[float], margin_usdt: Optional[float]) -> Optional[float]:
    if not entry or not exit or not leverage or not margin_usdt:
        return None
    if entry <= 0:
        return None

    raw = (exit - entry) / entry
    if str(direction).upper() == "SHORT":
        raw = -raw
    return margin_usdt * leverage * raw


def summarize_strategy(trades: List[Trade], strategy_name: str) -> Dict[str, Any]:
    entries = [t for t in trades if t.strategy == strategy_name and t.event == "entry"]
    exits = [t for t in trades if t.strategy == strategy_name and t.event == "exit"]

    exit_by_id: Dict[str, Trade] = {t.trade_id: t for t in exits if t.trade_id}

    realized: List[Dict[str, Any]] = []
    open_positions = 0
    for e in entries:
        x = exit_by_id.get(e.trade_id)
        if not x:
            open_positions += 1
            continue
        pnl_pct = x.pnl_pct
        lev = e.leverage or x.leverage
        pnl_usdt = _approx_pnl_usdt(
            e.direction,
            entry=e.entry_price,
            exit=x.exit_price,
            leverage=lev,
            margin_usdt=e.margin_usdt or x.margin_usdt,
        )
        realized.append(
            {
                "trade_id": e.trade_id,
                "symbol": e.symbol,
                "direction": e.direction,
                "timeframe": e.timeframe,
                "entry_ts": e.ts_utc,
                "exit_ts": x.ts_utc,
                "duration_sec": x.duration_sec,
                "pnl_pct": pnl_pct,
                "pnl_usdt_est": pnl_usdt,
                "exit_reason": x.exit_reason,
            }
        )

    win = sum(1 for r in realized if (r["pnl_pct"] is not None and r["pnl_pct"] > 0))
    loss = sum(1 for r in realized if (r["pnl_pct"] is not None and r["pnl_pct"] < 0))
    flat = sum(1 for r in realized if (r["pnl_pct"] is not None and r["pnl_pct"] == 0))

    durations = [r["duration_sec"] for r in realized if isinstance(r.get("duration_sec"), int)]
    avg_dur = (sum(durations) / len(durations)) if durations else None

    pnl_pct_vals = [r["pnl_pct"] for r in realized if isinstance(r.get("pnl_pct"), (int, float))]
    pnl_usdt_vals = [r["pnl_usdt_est"] for r in realized if isinstance(r.get("pnl_usdt_est"), (int, float))]

    exit_reasons = Counter([r.get("exit_reason") or "(none)" for r in realized])

    return {
        "strategy": strategy_name,
        "entries": len(entries),
        "exits": len(exits),
        "realized_trades": len(realized),
        "open_positions_without_exit": open_positions,
        "win": win,
        "loss": loss,
        "flat": flat,
        "win_rate": (win / len(realized)) if realized else None,
        "avg_duration_sec": avg_dur,
        "sum_pnl_pct": sum(pnl_pct_vals) if pnl_pct_vals else None,
        "avg_pnl_pct": (sum(pnl_pct_vals) / len(pnl_pct_vals)) if pnl_pct_vals else None,
        "sum_pnl_usdt_est": sum(pnl_usdt_vals) if pnl_usdt_vals else None,
        "avg_pnl_usdt_est": (sum(pnl_usdt_vals) / len(pnl_usdt_vals)) if pnl_usdt_vals else None,
        "exit_reasons": dict(exit_reasons),
    }


_TV_HA_LINE = re.compile(r"\[TV_HA\]\s+status=(?P<status>\w+)\s+reason=(?P<reason>[^\s]+)")


def summarize_tv_ha_signals_since(start_local: datetime, *, local_tz: timezone) -> Dict[str, Any]:
    if not BOT_LOG_PATH.exists():
        raise SystemExit(f"Missing log: {BOT_LOG_PATH}")

    status_counts = Counter()
    reason_counts = Counter()

    with BOT_LOG_PATH.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            ts = _parse_log_ts_local(line, local_tz=local_tz)
            if not ts:
                continue
            if ts < start_local:
                continue
            if "[TV_HA]" not in line:
                continue

            m = _TV_HA_LINE.search(line)
            if not m:
                continue
            status = (m.group("status") or "").strip()
            reason = (m.group("reason") or "").strip()
            if status:
                status_counts[status] += 1
            if reason and reason != "None":
                reason_counts[reason] += 1

    total = sum(status_counts.values())
    return {
        "total_signals": total,
        "status_counts": dict(status_counts),
        "top_reasons": dict(reason_counts.most_common(10)),
    }


def _fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "n/a"
    try:
        s = int(seconds)
    except Exception:
        return "n/a"
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s}s"
    h, m = divmod(m, 60)
    return f"{h}h {m}m"


def print_report(start_local: datetime, start_utc: datetime) -> None:
    trades = read_trades_since(start_utc)

    print("=== RANGE ===")
    print(f"Local since : {start_local.isoformat()}")
    print(f"UTC since   : {start_utc.isoformat()}")
    print(f"Journal rows: {len(trades)}")
    print()

    local_tz = start_local.tzinfo or _local_tz()
    tv_signals = summarize_tv_ha_signals_since(start_local, local_tz=local_tz)  # type: ignore[arg-type]

    print("=== TV_HA signals (from tradingbot.log) ===")
    print(f"Total signals: {tv_signals['total_signals']}")
    print(f"Status counts: {json.dumps(tv_signals['status_counts'], ensure_ascii=False)}")
    if tv_signals.get("top_reasons"):
        print(f"Top reasons  : {json.dumps(tv_signals['top_reasons'], ensure_ascii=False)}")
    print()

    for strat in ("tv_ha_align", "czajnik"):
        s = summarize_strategy(trades, strat)
        print(f"=== {strat} (from trade_journal_v2.csv) ===")
        print(f"Entries: {s['entries']} | Exits: {s['exits']} | Realized: {s['realized_trades']} | Open(no exit): {s['open_positions_without_exit']}")
        if s["win_rate"] is not None:
            print(f"Win/Loss/Flat: {s['win']}/{s['loss']}/{s['flat']} | WR: {s['win_rate']*100:.2f}%")
        else:
            print("Win/Loss/Flat: n/a")

        print(f"Avg hold time: {_fmt_duration(s['avg_duration_sec'])}")

        if s["sum_pnl_pct"] is not None:
            print(f"PnL (unlev, pct): sum={s['sum_pnl_pct']:.4f}% | avg={s['avg_pnl_pct']:.4f}%")
        else:
            print("PnL (unlev, pct): n/a")

        if s["sum_pnl_usdt_est"] is not None:
            print(f"PnL (est USDT):   sum={s['sum_pnl_usdt_est']:.4f} | avg={s['avg_pnl_usdt_est']:.4f}")
        else:
            print("PnL (est USDT):   n/a")

        if s.get("exit_reasons"):
            # compact: top 8
            c = Counter(s["exit_reasons"])  # type: ignore[arg-type]
            top = dict(c.most_common(8))
            print(f"Exit reasons(top): {json.dumps(top, ensure_ascii=False)}")
        print()


def main() -> int:
    tz = _local_tz()
    now_local = datetime.now().astimezone(tz)
    start_local = _midnight_local(now_local)
    start_utc = start_local.astimezone(timezone.utc)
    print_report(start_local, start_utc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
