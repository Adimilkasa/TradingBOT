"""sweep_agresywna_full.py

Small parameter sweep for AGRESYWNA_FULL backtest.

Goal (per user): maximize reaching TP (and see impact of trailing being active earlier).

What it sweeps (defaults):
- ATR SL multiple: 0.8, 1.0, 1.2
- ATR TP multiple: 2.5, 3.0, 3.5
- Trailing trigger: 0.0, 0.25, 0.5  (0.0 = trailing active immediately)
- Trailing pct: 0.5

Outputs:
- JSON + CSV summary into tools/output/

Examples:
  python tools/sweep_agresywna_full.py --symbol BEAT/USDT:USDT --days 30 --timeframe 5m
  python tools/sweep_agresywna_full.py --symbol SOL/USDT:USDT --tp-atr-grid 2.0,2.5,3.0 --trailing-trigger-grid 0,0.25,0.5
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import pathlib
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, cast

import pandas as pd

# Ensure TRADINGBOT/ is on sys.path when running as a standalone tool.
_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from tools.backtest_agresywna_full import _atr_last_from_window, _make_bybit_client, fetch_candles  # type: ignore
from strategies.kameleon import KameleonStrategy


def _disable_project_logging() -> None:
    logging.raiseExceptions = False

    root = logging.getLogger()
    for h in list(root.handlers):
        try:
            root.removeHandler(h)
            h.close()
        except Exception:
            pass

    for lg in list(logging.root.manager.loggerDict.values()):
        if isinstance(lg, logging.Logger):
            for h in list(lg.handlers):
                try:
                    lg.removeHandler(h)
                    h.close()
                except Exception:
                    pass
            lg.propagate = False
            lg.disabled = True


def _parse_grid(s: str) -> List[float]:
    items = [x.strip() for x in s.split(",") if x.strip()]
    out: List[float] = []
    for it in items:
        out.append(float(it))
    return out


def _safe_symbol(sym: str) -> str:
    return sym.replace("/", "_").replace(":", "_")


def _simulate_trade_window(
    candles: List[Dict[str, Any]],
    start_index: int,
    entry_price: float,
    direction: str,
    sl_price: float,
    tp_price: float,
    max_hold_candles: int,
    trailing_trigger: float,
    trailing_pct: float,
) -> Dict[str, Any]:
    highest = float(entry_price)
    lowest = float(entry_price)

    end = min(len(candles), start_index + int(max_hold_candles))
    for j in range(start_index, end):
        low = float(candles[j]["low"])
        high = float(candles[j]["high"])
        close = float(candles[j]["close"])

        if direction == "LONG":
            if high > highest:
                highest = high

            if low <= sl_price:
                pnl_pct = (sl_price - entry_price) / entry_price * 100
                return {"outcome": "LOSS", "pnl_pct": float(pnl_pct), "hold": (j - start_index + 1)}

            if high >= tp_price:
                pnl_pct = (tp_price - entry_price) / entry_price * 100
                return {"outcome": "WIN", "pnl_pct": float(pnl_pct), "hold": (j - start_index + 1)}

            halfway_to_tp = entry_price + (tp_price - entry_price) * float(trailing_trigger)
            if highest >= halfway_to_tp:
                trailing_sl = highest * (1.0 - (float(trailing_pct) / 100.0))
                if low <= trailing_sl:
                    profit_pct = (trailing_sl - entry_price) / entry_price * 100
                    return {"outcome": "TRAIL_WIN", "pnl_pct": float(profit_pct), "hold": (j - start_index + 1)}

        else:  # SHORT
            if low < lowest:
                lowest = low

            if high >= sl_price:
                pnl_pct = (entry_price - sl_price) / entry_price * 100
                return {"outcome": "LOSS", "pnl_pct": float(pnl_pct), "hold": (j - start_index + 1)}

            if low <= tp_price:
                pnl_pct = (entry_price - tp_price) / entry_price * 100
                return {"outcome": "WIN", "pnl_pct": float(pnl_pct), "hold": (j - start_index + 1)}

            halfway_to_tp = entry_price - (entry_price - tp_price) * float(trailing_trigger)
            if lowest <= halfway_to_tp:
                trailing_sl = lowest * (1.0 + (float(trailing_pct) / 100.0))
                if high >= trailing_sl:
                    profit_pct = (entry_price - trailing_sl) / entry_price * 100
                    return {"outcome": "TRAIL_WIN", "pnl_pct": float(profit_pct), "hold": (j - start_index + 1)}

    # Timeout -> close at last close
    close_price = float(candles[end - 1]["close"]) if end > start_index else float(candles[start_index]["close"])
    pnl_pct = (close_price - entry_price) / entry_price * 100 if direction == "LONG" else (entry_price - close_price) / entry_price * 100
    return {"outcome": ("WIN" if pnl_pct > 0 else "LOSS"), "pnl_pct": float(pnl_pct), "hold": (end - start_index)}


def _apply_fees(pnl_pct_gross: float, fee_rate: float) -> float:
    return float(pnl_pct_gross) - (2.0 * float(fee_rate) * 100.0)


def _profit_factor(pnls: List[float]) -> float:
    gains = sum(x for x in pnls if x > 0)
    losses = abs(sum(x for x in pnls if x <= 0))
    return float(gains / losses) if losses > 0 else 0.0


def _max_drawdown_pct(pnls: List[float], start_equity: float = 100.0) -> float:
    equity = float(start_equity)
    peak = float(start_equity)
    max_dd = 0.0
    for pnl in pnls:
        equity *= 1.0 + (float(pnl) / 100.0)
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak * 100.0
            if dd > max_dd:
                max_dd = dd
    return float(max_dd)


def _precompute_signals(
    candles: List[Dict[str, Any]],
    symbol: str,
    timeframe: str,
    atr_period: int,
    window_size: int = 100,
    max_hold: int = 60,
) -> List[Dict[str, Any]]:
    strategy = KameleonStrategy(
        timeframe=timeframe,
        trailing_stop_pct=0.5,
        risk_pct=1.0,
        min_confidence=0.65,
        atr_filter=False,
        entry_threshold=0.3,
        max_sl_pct=3.0,
        min_sl_pct=1.0,
        take_profit_pct=None,
        atr_multiplier=1.5,
    )
    strategy.neutral_zone_threshold = 0.0
    strategy.ema_slope_threshold = 0.00001
    strategy.MIN_BODY_PCT = 20.0

    signals: List[Dict[str, Any]] = []
    for i in range(window_size, len(candles) - max_hold):
        window = candles[i - window_size : i + 1]
        candles_dict = {timeframe: window}
        current_price = float(window[-1]["close"])

        atr = _atr_last_from_window(window, period=int(atr_period))
        if atr is None or atr <= 0:
            continue

        chosen: Dict[str, Any] | None = None
        for direction in ("LONG", "SHORT"):
            result = strategy.analyze(
                symbol=symbol,
                direction=direction,
                candles=candles_dict,
                strategic_context={},
                consult_ai=False,
            )
            if result.get("should_trade") and result.get("signal") == direction:
                entry_price = float(result.get("entry_price", current_price))
                chosen = {
                    "i": int(i),
                    "timestamp": str(window[-1]["timestamp"]),
                    "direction": direction,
                    "entry": float(entry_price),
                    "atr": float(atr),
                    "start_index": int(i + 1),
                }
                break

        if chosen is not None:
            signals.append(chosen)

    return signals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="BEAT/USDT:USDT")
    ap.add_argument("--timeframe", default="5m")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--fee-rate", type=float, default=0.0006)
    ap.add_argument("--warmup-days", type=int, default=2)
    ap.add_argument("--atr-period", type=int, default=14)

    ap.add_argument("--sl-atr-grid", default="0.8,1.0,1.2")
    ap.add_argument("--tp-atr-grid", default="2.5,3.0,3.5")
    ap.add_argument("--trailing-trigger-grid", default="0.0,0.25,0.5")
    ap.add_argument("--trailing-pct", type=float, default=0.5)

    ap.add_argument(
        "--sort-by",
        default="tp_hits",
        choices=["tp_hits", "tp_rate", "roi_net", "pf_net", "maxdd_net", "trail_wins"],
        help="How to sort the printed top rows.",
    )
    ap.add_argument("--top", type=int, default=12, help="How many rows to print.")
    args = ap.parse_args()

    # Prevent RotatingFileHandler rollover issues on Windows during sweeps.
    os.environ["TRADINGBOT_DISABLE_FILE_LOGGING"] = "1"
    _disable_project_logging()

    logging.basicConfig(level=logging.ERROR)

    sl_grid = _parse_grid(args.sl_atr_grid)
    tp_grid = _parse_grid(args.tp_atr_grid)
    trig_grid = _parse_grid(args.trailing_trigger_grid)

    client = _make_bybit_client()
    df = fetch_candles(client, args.symbol, args.timeframe, args.days, warmup_days=args.warmup_days)
    if df.empty:
        raise SystemExit("No candles fetched.")

    period_start = datetime.now() - timedelta(days=int(args.days))
    df = df[df["timestamp"] >= period_start].reset_index(drop=True)
    if df.empty:
        raise SystemExit("No candles in evaluation window.")

    candles = cast(List[Dict[str, Any]], df.to_dict("records"))
    signals = _precompute_signals(
        candles,
        symbol=args.symbol,
        timeframe=args.timeframe,
        atr_period=int(args.atr_period),
        window_size=100,
        max_hold=60,
    )

    rows: List[Dict[str, Any]] = []
    for sl_atr in sl_grid:
        for tp_atr in tp_grid:
            for trig in trig_grid:
                pnls_net: List[float] = []
                outcomes: List[str] = []

                for s in signals:
                    entry = float(s["entry"])
                    atr = float(s["atr"])
                    direction = str(s["direction"])
                    start_index = int(s["start_index"])

                    if direction == "LONG":
                        sl_price = entry - (atr * float(sl_atr))
                        tp_price = entry + (atr * float(tp_atr))
                    else:
                        sl_price = entry + (atr * float(sl_atr))
                        tp_price = entry - (atr * float(tp_atr))

                    sim = _simulate_trade_window(
                        candles=candles,
                        start_index=start_index,
                        entry_price=entry,
                        direction=direction,
                        sl_price=float(sl_price),
                        tp_price=float(tp_price),
                        max_hold_candles=60,
                        trailing_trigger=float(trig),
                        trailing_pct=float(args.trailing_pct),
                    )

                    pnl_net = _apply_fees(float(sim["pnl_pct"]), float(args.fee_rate))
                    pnls_net.append(float(pnl_net))
                    outcomes.append(str(sim["outcome"]))

                total = len(signals)
                tp_hits = sum(1 for o in outcomes if o == "WIN")
                trail_wins = sum(1 for o in outcomes if o == "TRAIL_WIN")
                losses = sum(1 for pnl in pnls_net if pnl <= 0.0)

                tp_rate = (tp_hits / total) if total else 0.0
                trail_rate = (trail_wins / total) if total else 0.0

                roi_net = float(sum(pnls_net))
                pf_net = _profit_factor(pnls_net)
                maxdd_net = _max_drawdown_pct(pnls_net)

                rows.append(
                    {
                        "sl_atr": float(sl_atr),
                        "tp_atr": float(tp_atr),
                        "trailing_trigger": float(trig),
                        "trailing_pct": float(args.trailing_pct),
                        "trades": int(total),
                        "tp_hits": int(tp_hits),
                        "trail_wins": int(trail_wins),
                        "losses": int(losses),
                        "tp_rate": float(tp_rate),
                        "trail_rate": float(trail_rate),
                        "roi_net": float(roi_net),
                        "pf_net": float(pf_net),
                        "maxdd_net": float(maxdd_net),
                    }
                )

    out_df = pd.DataFrame(rows)

    sort_key = args.sort_by
    ascending = sort_key in {"maxdd_net"}
    out_df_sorted = out_df.sort_values(by=sort_key, ascending=ascending).reset_index(drop=True)

    print(f"Symbol: {args.symbol} | TF: {args.timeframe} | Days: {args.days} | ATR: {args.atr_period}")
    print(f"Grid: SL_ATR={sl_grid} | TP_ATR={tp_grid} | TRIG={trig_grid} | trail_pct={args.trailing_pct}")
    print("\nTOP")
    cols = [
        "sl_atr",
        "tp_atr",
        "trailing_trigger",
        "trailing_pct",
        "trades",
        "tp_hits",
        "trail_wins",
        "tp_rate",
        "trail_rate",
        "roi_net",
        "pf_net",
        "maxdd_net",
    ]
    top_n = max(1, int(args.top))
    print(out_df_sorted[cols].head(top_n).to_string(index=False))

    out_dir = Path(__file__).resolve().parent / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"sweep_agresywna_full_atr_{_safe_symbol(args.symbol)}_{args.timeframe}_{args.days}d_{stamp}"

    json_path = out_dir / f"{base}.json"
    csv_path = out_dir / f"{base}.csv"

    payload = {
        "meta": {
            "test_date": datetime.now().isoformat(timespec="seconds"),
            "symbol": args.symbol,
            "timeframe": args.timeframe,
            "days": int(args.days),
            "fee_rate": float(args.fee_rate),
            "use_atr": True,
            "atr_period": int(args.atr_period),
            "sl_atr_grid": sl_grid,
            "tp_atr_grid": tp_grid,
            "trailing_trigger_grid": trig_grid,
            "trailing_pct": float(args.trailing_pct),
            "trades": int(len(signals)),
        },
        "results": rows,
    }

    with json_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    out_df.to_csv(csv_path, index=False)

    print(f"\nSaved: {json_path}")
    print(f"Saved: {csv_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
