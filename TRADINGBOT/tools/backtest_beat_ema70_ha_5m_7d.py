import argparse
import csv
import json
import math
import pathlib
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import ccxt

# Ensure TRADINGBOT/ is on sys.path when running as a standalone tool.
_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from strategies.kameleon import KameleonStrategy


_TIMEFRAME_MS: Dict[str, int] = {
    "1m": 1 * 60_000,
    "3m": 3 * 60_000,
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "45m": 45 * 60_000,
    "60m": 60 * 60_000,
    "1h": 60 * 60_000,
}


@dataclass
class Trade:
    symbol: str
    timeframe: str
    direction: str  # LONG / SHORT
    entry_ts: int
    entry_price: float
    exit_ts: int
    exit_price: float
    exit_reason: str
    fee_rate: float

    @property
    def gross_return(self) -> float:
        if self.direction == "LONG":
            return (self.exit_price - self.entry_price) / self.entry_price
        return (self.entry_price - self.exit_price) / self.entry_price

    @property
    def net_return(self) -> float:
        # Simple fee model: taker fee on entry + taker fee on exit.
        return self.gross_return - (2.0 * float(self.fee_rate))

    @property
    def net_pnl_pct(self) -> float:
        return self.net_return * 100.0


def _utc_now_ms() -> int:
    return int(time.time() * 1000)


def _parse_utc_iso(ts: str) -> Optional[datetime]:
    try:
        # Example: 2025-12-20T20:25:04Z
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        return datetime.fromisoformat(ts).astimezone(timezone.utc)
    except Exception:
        return None


def _fetch_ohlcv_all(exchange, symbol: str, timeframe: str, since_ms: int, until_ms: int) -> List[list]:
    out: List[list] = []
    tf = "1h" if timeframe == "60m" else timeframe

    cursor = since_ms
    while True:
        batch = exchange.fetch_ohlcv(symbol, timeframe=tf, since=cursor, limit=1000)
        if not batch:
            break

        if out and int(batch[0][0]) <= int(out[-1][0]):
            batch = [c for c in batch if int(c[0]) > int(out[-1][0])]
        out.extend(batch)

        last_ts = int(out[-1][0])
        if last_ts >= until_ms:
            break

        cursor = last_ts + 1
        if len(out) > 200_000:
            break

        time.sleep(0.05)

    out = [c for c in out if int(c[0]) <= until_ms]
    return out


def _ohlcv_to_dicts(ohlcv: List[list]) -> List[dict]:
    out: List[dict] = []
    for c in ohlcv:
        try:
            out.append(
                {
                    "timestamp": int(c[0]),
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": float(c[5]),
                }
            )
        except Exception:
            continue
    return out


def _max_drawdown(equity: List[float]) -> float:
    if not equity:
        return 0.0
    peak = equity[0]
    max_dd = 0.0
    for v in equity:
        if v > peak:
            peak = v
        dd = (peak - v) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
    return max_dd


def _as_float(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return float(default)
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            return float(v.strip())
        return float(default)
    except Exception:
        return float(default)


def _simulate_ema70_ha(
    *,
    symbol: str,
    timeframe: str,
    days: int,
    ema_period: int,
    fee_rate: float,
    since_iso: Optional[str],
    until_iso: Optional[str],
) -> Tuple[List[Trade], Dict[str, object]]:
    if timeframe not in _TIMEFRAME_MS:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    now_ms = _utc_now_ms()
    until_dt = _parse_utc_iso(until_iso) if until_iso else None
    since_dt = _parse_utc_iso(since_iso) if since_iso else None

    until_ms = int(until_dt.timestamp() * 1000) if until_dt else now_ms

    if since_dt:
        since_ms = int(since_dt.timestamp() * 1000)
    else:
        # +warmup: ensure enough candles for EMA.
        warmup = max(1, int(math.ceil((ema_period * _TIMEFRAME_MS[timeframe]) / (60_000 * 60 * 24))))
        since_ms = until_ms - int((days + warmup) * 24 * 60 * 60 * 1000)

    ex = ccxt.bybit({"options": {"defaultType": "linear"}})

    ohlcv = _fetch_ohlcv_all(ex, symbol, timeframe, since_ms, until_ms)
    ohlcv = sorted(ohlcv, key=lambda x: int(x[0]))

    candles = _ohlcv_to_dicts(ohlcv)
    if len(candles) < (ema_period + 10):
        raise RuntimeError(f"Insufficient candles for EMA({ema_period}): got {len(candles)}")

    strat = KameleonStrategy(timeframe=timeframe if timeframe != "60m" else "1h")
    ha = strat._convert_to_heikin_ashi(candles)
    ema = strat.calculate_indicator(candles, "ema", period=int(ema_period))

    # Mapping: ema index 0 corresponds to candle index ema_period-1.
    def ema_at_candle_idx(i: int) -> Optional[float]:
        j = i - (ema_period - 1)
        if j < 0 or j >= len(ema):
            return None
        try:
            return float(ema[j])
        except Exception:
            return None

    # Simulate with next-candle open execution.
    pos: Optional[str] = None  # LONG / SHORT
    entry_ts: Optional[int] = None
    entry_price: Optional[float] = None

    trades: List[Trade] = []
    equity: List[float] = [1.0]

    # last executable candle is len-2 (because we use next open)
    for i in range(0, len(candles) - 1):
        c = candles[i]
        h = ha[i] if i < len(ha) else None
        ema_now = ema_at_candle_idx(i)
        if not h or ema_now is None:
            continue

        # Signals are based on CLOSED candle i, execution at OPEN of i+1.
        next_open = float(candles[i + 1]["open"])
        next_ts = int(candles[i + 1]["timestamp"])

        is_green = bool(h.get("is_green"))
        is_red = bool(h.get("is_red"))
        is_doji = bool(h.get("is_doji"))

        close_price = float(c["close"])
        price_above = close_price > float(ema_now)
        price_below = close_price < float(ema_now)

        # Exit first (on opposite candle close)
        if pos == "LONG" and is_red:
            tr = Trade(
                symbol=symbol,
                timeframe=timeframe,
                direction="LONG",
                entry_ts=int(entry_ts or 0),
                entry_price=float(entry_price or 0.0),
                exit_ts=next_ts,
                exit_price=next_open,
                exit_reason="opposite_ha_close",
                fee_rate=float(fee_rate),
            )
            trades.append(tr)
            equity.append(equity[-1] * (1.0 + tr.net_return))
            pos = None
            entry_ts = None
            entry_price = None

        elif pos == "SHORT" and is_green:
            tr = Trade(
                symbol=symbol,
                timeframe=timeframe,
                direction="SHORT",
                entry_ts=int(entry_ts or 0),
                entry_price=float(entry_price or 0.0),
                exit_ts=next_ts,
                exit_price=next_open,
                exit_reason="opposite_ha_close",
                fee_rate=float(fee_rate),
            )
            trades.append(tr)
            equity.append(equity[-1] * (1.0 + tr.net_return))
            pos = None
            entry_ts = None
            entry_price = None

        # Entry (only if flat)
        if pos is None:
            if is_doji:
                continue
            if is_green and price_above:
                pos = "LONG"
                entry_ts = next_ts
                entry_price = next_open
            elif is_red and price_below:
                pos = "SHORT"
                entry_ts = next_ts
                entry_price = next_open

    # Force-close at the last available close (optional; here we keep it simple and close)
    if pos and entry_price is not None and entry_ts is not None:
        last_c = candles[-1]
        tr = Trade(
            symbol=symbol,
            timeframe=timeframe,
            direction=pos,
            entry_ts=int(entry_ts),
            entry_price=float(entry_price),
            exit_ts=int(last_c["timestamp"]),
            exit_price=float(last_c["close"]),
            exit_reason="eod_force_close",
            fee_rate=float(fee_rate),
        )
        trades.append(tr)
        equity.append(equity[-1] * (1.0 + tr.net_return))

    # Summary
    net_ret = equity[-1] - 1.0
    wins = sum(1 for t in trades if t.net_return > 0)
    losses = sum(1 for t in trades if t.net_return <= 0)

    # Estimate window actually covered
    cov_from = datetime.fromtimestamp(candles[0]["timestamp"] / 1000, tz=timezone.utc)
    cov_to = datetime.fromtimestamp(candles[-1]["timestamp"] / 1000, tz=timezone.utc)

    summary: Dict[str, object] = {
        "symbol": symbol,
        "timeframe": timeframe,
        "days_requested": int(days),
        "ema_period": int(ema_period),
        "fee_rate": float(fee_rate),
        "candles": int(len(candles)),
        "covered_from_utc": cov_from.isoformat().replace("+00:00", "Z"),
        "covered_to_utc": cov_to.isoformat().replace("+00:00", "Z"),
        "trades": int(len(trades)),
        "wins": int(wins),
        "losses": int(losses),
        "win_rate": (wins / len(trades)) if trades else 0.0,
        "net_return": float(net_ret),
        "net_pnl_pct": float(net_ret * 100.0),
        "max_drawdown": float(_max_drawdown(equity)),
        "equity_end": float(equity[-1]),
    }
    return trades, summary


def _write_outputs(trades: List[Trade], summary: Dict[str, object], out_dir: pathlib.Path) -> Tuple[pathlib.Path, pathlib.Path]:
    out_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"backtest_beat_ema70_ha_5m_7d_{stamp}.csv"
    json_path = out_dir / f"backtest_beat_ema70_ha_5m_7d_{stamp}.json"

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "symbol",
                "timeframe",
                "direction",
                "entry_ts",
                "entry_utc",
                "entry_price",
                "exit_ts",
                "exit_utc",
                "exit_price",
                "exit_reason",
                "fee_rate",
                "net_pnl_pct",
            ]
        )
        for t in trades:
            entry_utc = datetime.fromtimestamp(t.entry_ts / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            exit_utc = datetime.fromtimestamp(t.exit_ts / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            w.writerow(
                [
                    t.symbol,
                    t.timeframe,
                    t.direction,
                    t.entry_ts,
                    entry_utc,
                    f"{t.entry_price:.8f}",
                    t.exit_ts,
                    exit_utc,
                    f"{t.exit_price:.8f}",
                    t.exit_reason,
                    f"{t.fee_rate:.6f}",
                    f"{t.net_pnl_pct:.4f}",
                ]
            )

    with json_path.open("w", encoding="utf-8") as f:
        json.dump({"summary": summary, "trades": [t.__dict__ for t in trades]}, f, indent=2, ensure_ascii=False)

    return csv_path, json_path


def main() -> int:
    p = argparse.ArgumentParser(
        description="Backtest: Heikin-Ashi + EMA(70) filter on 5m; enter only in EMA direction; exit on opposite HA candle close (BEAT, 7d default)."
    )
    p.add_argument("--symbol", default="BEAT/USDT:USDT")
    p.add_argument("--timeframe", default="5m", choices=sorted(_TIMEFRAME_MS.keys()))
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--ema", type=int, default=70)
    p.add_argument("--fee-rate", type=float, default=0.0006)
    p.add_argument("--since", type=str, default=None, help="UTC ISO start, e.g. 2025-12-14T00:00:00Z")
    p.add_argument("--until", type=str, default=None, help="UTC ISO end, e.g. 2025-12-21T00:00:00Z")
    p.add_argument("--out-dir", type=str, default=str(pathlib.Path(__file__).resolve().parent / "output"))

    args = p.parse_args()

    trades, summary = _simulate_ema70_ha(
        symbol=args.symbol,
        timeframe=args.timeframe,
        days=args.days,
        ema_period=args.ema,
        fee_rate=args.fee_rate,
        since_iso=args.since,
        until_iso=args.until,
    )

    out_dir = pathlib.Path(args.out_dir)
    csv_path, json_path = _write_outputs(trades, summary, out_dir)

    print("\nEMA70 + HEIKIN-ASHI BACKTEST (5m)")
    print("=" * 64)
    print(f"Symbol: {summary['symbol']}")
    print(f"Timeframe: {summary['timeframe']}")
    print(f"Covered (UTC): {summary['covered_from_utc']}  ->  {summary['covered_to_utc']}")
    print(f"EMA period: {summary['ema_period']}")
    print(f"Fee rate: {summary['fee_rate']}")
    print("-")
    win_rate = _as_float(summary.get("win_rate"), 0.0)
    max_dd = _as_float(summary.get("max_drawdown"), 0.0)
    net_pnl_pct = _as_float(summary.get("net_pnl_pct"), 0.0)
    equity_end = _as_float(summary.get("equity_end"), 0.0)
    print(
        f"Trades: {summary['trades']} | Wins: {summary['wins']} | Losses: {summary['losses']} | WinRate: {win_rate*100:.1f}%"
    )
    print(f"NET PnL: {net_pnl_pct:+.2f}% | MaxDD: {max_dd*100:.2f}% | EquityEnd: {equity_end:.4f}")
    print("-")
    print(f"Outputs: {csv_path}")
    print(f"         {json_path}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
