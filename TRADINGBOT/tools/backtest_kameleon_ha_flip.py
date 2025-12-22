"""backtest_kameleon_ha_flip.py

Backtest: KAMELEON indicators/filters + position management on Heikin-Ashi (HA)

Rules (as requested):
- Use Kameleon trend logic (EMA + slope + neutral zone) and HA signal candle logic.
- SL placed at wick of the signal candle (original candle wick).
- Entry when the first HA candle in the trade direction appears after a correction
    (delegated to KameleonStrategy logic; optionally gated via KameleonStrategy.analyze()).
- Position is managed on the same timeframe.
- Exit when an opposite HA candle is detected (decision on close, execution on next open).

Notes:
- To avoid lookahead bias: entries/exits triggered on candle close are executed
  at next candle open.
- Stop-loss is simulated intrabar using candle high/low.

Outputs:
- Writes JSON + CSV into TRADINGBOT/tools/output/
"""

from __future__ import annotations

import argparse
import json
import logging
import pathlib
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, cast

import pandas as pd

# Ensure TRADINGBOT/ is on sys.path when running as a standalone tool.
_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from strategies.kameleon import KameleonStrategy

logger = logging.getLogger(__name__)


Direction = Literal["LONG", "SHORT"]
ExitReason = Literal["HA_FLIP", "STOP_LOSS", "END_OF_DATA"]


Preset = Literal["none", "agresywna"]
SlSource = Literal["raw", "ha"]


@dataclass
class Trade:
    direction: Direction
    entry_time: str
    entry_idx: int
    entry_price: float
    sl_price: float
    exit_time: str
    exit_idx: int
    exit_price: float
    exit_reason: ExitReason
    pnl_pct_gross: float
    pnl_pct_net: float
    bars_held: int


def _safe_float(x: Any) -> float:
    try:
        return float(x)
    except Exception:
        return float("nan")


def _make_bybit_client():
    # Prefer project helper (uses keys). If keys are missing, fall back to public client.
    try:
        from account_info import create_bybit_client  # noqa

        return create_bybit_client()
    except Exception:
        import ccxt

        return ccxt.bybit(
            {
                "enableRateLimit": True,
                "timeout": 5000,
                "options": {
                    "defaultType": "swap",
                    "fetchMarkets": {"types": ["linear"]},
                },
            }
        )


def fetch_candles(client, symbol: str, timeframe: str, days: int, warmup_days: int) -> pd.DataFrame:
    """Fetch candles from Bybit via ccxt."""
    since = int((datetime.now() - timedelta(days=days + warmup_days)).timestamp() * 1000)
    all_candles: List[list] = []

    while True:
        candles = client.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        if not candles:
            break
        all_candles.extend(candles)
        since = candles[-1][0] + 1
        if len(candles) < 1000:
            break

    df = pd.DataFrame(all_candles, columns=["timestamp", "open", "high", "low", "close", "volume"])
    if df.empty:
        return df

    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)

    # Keep only the last (days + warmup_days)
    cutoff = datetime.now() - timedelta(days=days + warmup_days)
    df = df[df["timestamp"] >= cutoff].reset_index(drop=True)

    return df


def _pnl_pct(direction: Direction, entry: float, exit: float) -> float:
    if entry <= 0:
        return 0.0
    if direction == "LONG":
        return (exit - entry) / entry * 100.0
    return (entry - exit) / entry * 100.0


def _apply_fees(pnl_pct_gross: float, fee_rate: float) -> float:
    # fee_rate is e.g. 0.0006 for 0.06% taker
    return pnl_pct_gross - (2.0 * fee_rate * 100.0)


def run_backtest(
    df: pd.DataFrame,
    symbol: str,
    timeframe: str,
    days: int,
    ema_period: int,
    ema_slope_threshold: float,
    neutral_zone_threshold: float,
    min_body_pct: float,
    min_confidence: float,
    atr_filter: bool,
    entry_threshold: float,
    fee_rate: float,
    window_size: int,
    gate_entries_with_analyze: bool,
    sl_source: SlSource,
) -> Dict[str, Any]:
    candles = cast(List[Dict[str, Any]], df.to_dict("records"))

    strategy = KameleonStrategy(timeframe=timeframe)

    # Configure to match requested “use Kameleon indicators/logic” but manage exits on HA.
    strategy.ema50_period = ema_period
    strategy.ema_slope_threshold = ema_slope_threshold
    strategy.neutral_zone_threshold = neutral_zone_threshold
    strategy.MIN_BODY_PCT = float(min_body_pct)
    strategy.min_confidence = float(min_confidence)
    strategy.atr_filter = bool(atr_filter)
    strategy.entry_threshold = float(entry_threshold)

    position: Optional[Dict[str, Any]] = None
    pending_entry: Optional[Dict[str, Any]] = None

    trades: List[Trade] = []

    start_idx = max(window_size, ema_period + 10)

    for i in range(start_idx, len(candles)):
        candle = candles[i]

        # 1) Execute pending entry at this candle open
        if pending_entry is not None and pending_entry["entry_idx"] == i and position is None:
            position = {
                "direction": pending_entry["direction"],
                "entry_idx": i,
                "entry_time": str(candle["timestamp"]),
                "entry_price": _safe_float(candle["open"]),
                "sl_price": _safe_float(pending_entry["sl_price"]),
            }
            pending_entry = None

        # 2) Stop-loss check intrabar
        if position is not None:
            direction: Direction = position["direction"]
            entry_price = float(position["entry_price"])
            sl_price = float(position["sl_price"])

            if direction == "LONG" and _safe_float(candle["low"]) <= sl_price:
                exit_price = sl_price
                pnl_gross = _pnl_pct(direction, entry_price, exit_price)
                pnl_net = _apply_fees(pnl_gross, fee_rate)
                trades.append(
                    Trade(
                        direction=direction,
                        entry_time=position["entry_time"],
                        entry_idx=position["entry_idx"],
                        entry_price=entry_price,
                        sl_price=sl_price,
                        exit_time=str(candle["timestamp"]),
                        exit_idx=i,
                        exit_price=exit_price,
                        exit_reason="STOP_LOSS",
                        pnl_pct_gross=pnl_gross,
                        pnl_pct_net=pnl_net,
                        bars_held=i - int(position["entry_idx"]),
                    )
                )
                position = None
                continue

            if direction == "SHORT" and _safe_float(candle["high"]) >= sl_price:
                exit_price = sl_price
                pnl_gross = _pnl_pct(direction, entry_price, exit_price)
                pnl_net = _apply_fees(pnl_gross, fee_rate)
                trades.append(
                    Trade(
                        direction=direction,
                        entry_time=position["entry_time"],
                        entry_idx=position["entry_idx"],
                        entry_price=entry_price,
                        sl_price=sl_price,
                        exit_time=str(candle["timestamp"]),
                        exit_idx=i,
                        exit_price=exit_price,
                        exit_reason="STOP_LOSS",
                        pnl_pct_gross=pnl_gross,
                        pnl_pct_net=pnl_net,
                        bars_held=i - int(position["entry_idx"]),
                    )
                )
                position = None
                continue

        # Need at least 1 future candle for next-open executions (entry/exit)
        if i >= len(candles) - 1:
            break

        # 3) Compute indicators on closed candle i
        window = candles[i - window_size : i + 1]
        if len(window) < 3:
            continue

        ha = strategy._convert_to_heikin_ashi(window)
        ema = strategy.calculate_indicator(window, "ema", period=strategy.ema50_period)
        if len(ema) < 5:
            continue

        current_price = _safe_float(window[-1]["close"])
        current_ema = float(ema[-1])

        trend_state = strategy._detect_trend(ha, ema, current_price, current_ema)
        trend = trend_state.get("trend")

        last_ha = ha[-1]

        # 4) Exit rule: opposite HA candle detected (close -> execute at next open)
        if position is not None:
            direction = position["direction"]
            if direction == "LONG" and last_ha.get("is_red", False):
                # Exit at next candle open
                next_candle = candles[i + 1]
                exit_price = _safe_float(next_candle["open"])
                entry_price = float(position["entry_price"])
                pnl_gross = _pnl_pct(direction, entry_price, exit_price)
                pnl_net = _apply_fees(pnl_gross, fee_rate)
                trades.append(
                    Trade(
                        direction=direction,
                        entry_time=position["entry_time"],
                        entry_idx=position["entry_idx"],
                        entry_price=entry_price,
                        sl_price=float(position["sl_price"]),
                        exit_time=str(next_candle["timestamp"]),
                        exit_idx=i + 1,
                        exit_price=exit_price,
                        exit_reason="HA_FLIP",
                        pnl_pct_gross=pnl_gross,
                        pnl_pct_net=pnl_net,
                        bars_held=(i + 1) - int(position["entry_idx"]),
                    )
                )
                position = None
                continue

            if direction == "SHORT" and last_ha.get("is_green", False):
                next_candle = candles[i + 1]
                exit_price = _safe_float(next_candle["open"])
                entry_price = float(position["entry_price"])
                pnl_gross = _pnl_pct(direction, entry_price, exit_price)
                pnl_net = _apply_fees(pnl_gross, fee_rate)
                trades.append(
                    Trade(
                        direction=direction,
                        entry_time=position["entry_time"],
                        entry_idx=position["entry_idx"],
                        entry_price=entry_price,
                        sl_price=float(position["sl_price"]),
                        exit_time=str(next_candle["timestamp"]),
                        exit_idx=i + 1,
                        exit_price=exit_price,
                        exit_reason="HA_FLIP",
                        pnl_pct_gross=pnl_gross,
                        pnl_pct_net=pnl_net,
                        bars_held=(i + 1) - int(position["entry_idx"]),
                    )
                )
                position = None
                continue

        # 5) Entry rule: first green/red after correction (use Kameleon signal logic)
        if position is None and pending_entry is None:
            # Only consider direction aligned with Kameleon trend detection
            if trend == "UPTREND":
                allow = True
                sig_type = None

                sig = strategy._detect_signal_candle(ha, ema, "LONG")
                if not sig.get("found"):
                    allow = False
                else:
                    sig_type = sig.get("type")

                if allow and gate_entries_with_analyze:
                    candles_dict = {timeframe: window}
                    analysis = strategy.analyze(
                        symbol=symbol,
                        direction="LONG",
                        candles=candles_dict,
                        strategic_context={},
                        consult_ai=False,
                    )
                    allow = bool(analysis.get("should_trade")) and analysis.get("signal") == "LONG"

                if allow:
                    signal_candle = window[-1]
                    if sl_source == "ha":
                        sl_price = _safe_float(last_ha.get("wick_low"))
                    else:
                        sl_price = _safe_float(signal_candle["low"])  # raw wick low
                    pending_entry = {
                        "direction": "LONG",
                        "entry_idx": i + 1,
                        "sl_price": sl_price,
                        "signal_time": str(signal_candle["timestamp"]),
                        "signal_type": sig_type,
                    }

            elif trend == "DOWNTREND":
                allow = True
                sig_type = None

                sig = strategy._detect_signal_candle(ha, ema, "SHORT")
                if not sig.get("found"):
                    allow = False
                else:
                    sig_type = sig.get("type")

                if allow and gate_entries_with_analyze:
                    candles_dict = {timeframe: window}
                    analysis = strategy.analyze(
                        symbol=symbol,
                        direction="SHORT",
                        candles=candles_dict,
                        strategic_context={},
                        consult_ai=False,
                    )
                    allow = bool(analysis.get("should_trade")) and analysis.get("signal") == "SHORT"

                if allow:
                    signal_candle = window[-1]
                    if sl_source == "ha":
                        sl_price = _safe_float(last_ha.get("wick_high"))
                    else:
                        sl_price = _safe_float(signal_candle["high"])  # raw wick high
                    pending_entry = {
                        "direction": "SHORT",
                        "entry_idx": i + 1,
                        "sl_price": sl_price,
                        "signal_time": str(signal_candle["timestamp"]),
                        "signal_type": sig_type,
                    }

    # Force-close open position at end of data
    if position is not None:
        last = candles[-1]
        exit_price = _safe_float(last["close"])
        direction = position["direction"]
        entry_price = float(position["entry_price"])
        pnl_gross = _pnl_pct(direction, entry_price, exit_price)
        pnl_net = _apply_fees(pnl_gross, fee_rate)
        trades.append(
            Trade(
                direction=direction,
                entry_time=position["entry_time"],
                entry_idx=position["entry_idx"],
                entry_price=entry_price,
                sl_price=float(position["sl_price"]),
                exit_time=str(last["timestamp"]),
                exit_idx=len(candles) - 1,
                exit_price=exit_price,
                exit_reason="END_OF_DATA",
                pnl_pct_gross=pnl_gross,
                pnl_pct_net=pnl_net,
                bars_held=(len(candles) - 1) - int(position["entry_idx"]),
            )
        )

    # Stats
    total_trades = len(trades)
    wins = [t for t in trades if t.pnl_pct_net > 0]
    losses = [t for t in trades if t.pnl_pct_net <= 0]

    win_rate = (len(wins) / total_trades * 100.0) if total_trades else 0.0
    total_roi = sum(t.pnl_pct_net for t in trades)

    avg_win = (sum(t.pnl_pct_net for t in wins) / len(wins)) if wins else 0.0
    avg_loss = (sum(t.pnl_pct_net for t in losses) / len(losses)) if losses else 0.0

    gross_profit = sum(t.pnl_pct_net for t in wins)
    gross_loss = abs(sum(t.pnl_pct_net for t in losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else 0.0

    # Equity + MaxDD (compounded)
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for t in trades:
        equity *= 1.0 + (t.pnl_pct_net / 100.0)
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

    return {
        "meta": {
            "test_date": datetime.now().isoformat(timespec="seconds"),
            "symbol": symbol,
            "timeframe": timeframe,
            "days": days,
            "ema_period": ema_period,
            "ema_slope_threshold": ema_slope_threshold,
            "neutral_zone_threshold": neutral_zone_threshold,
            "min_body_pct": min_body_pct,
            "min_confidence": min_confidence,
            "atr_filter": atr_filter,
            "entry_threshold": entry_threshold,
            "fee_rate": fee_rate,
            "window_size": window_size,
            "gate_entries_with_analyze": gate_entries_with_analyze,
            "sl_source": sl_source,
        },
        "stats": {
            "total_trades": total_trades,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": win_rate,
            "total_roi_pct": total_roi,
            "avg_win_pct": avg_win,
            "avg_loss_pct": avg_loss,
            "profit_factor": profit_factor,
            "equity_multiple": equity,
            "max_drawdown_pct": max_dd * 100.0,
        },
        "trades": [t.__dict__ for t in trades],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="BEAT/USDT:USDT")
    parser.add_argument("--timeframe", default="5m")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--warmup-days", type=int, default=3)

    parser.add_argument(
        "--preset",
        choices=["none", "agresywna"],
        default="none",
        help="Shortcut for known configs (e.g. agresywna from backtest_3options_comparison).",
    )

    parser.add_argument("--ema-period", type=int, default=90)
    parser.add_argument("--ema-slope-threshold", type=float, default=0.0002)
    parser.add_argument("--neutral-zone-threshold", type=float, default=0.0)
    parser.add_argument("--min-body-pct", type=float, default=12.0)

    parser.add_argument("--min-confidence", type=float, default=0.70)
    parser.add_argument("--atr-filter", action="store_true", default=False)
    parser.add_argument("--entry-threshold", type=float, default=0.1)

    parser.add_argument(
        "--gate-entries-with-analyze",
        action="store_true",
        default=False,
        help="If set, uses KameleonStrategy.analyze() as an additional gate for entries (matches AGRESYWNA harness logic more closely).",
    )

    parser.add_argument(
        "--sl-source",
        choices=["raw", "ha"],
        default="raw",
        help="Stop-loss placement: raw candle wick (high/low) or Heikin-Ashi wick (ha wick_high/wick_low).",
    )

    parser.add_argument("--fee-rate", type=float, default=0.0006)
    parser.add_argument("--window-size", type=int, default=140)

    args = parser.parse_args()

    # Apply presets (only affects indicator/entry settings, not HA flip exit logic).
    if args.preset == "agresywna":
        # Based on TRADINGBOT/archive_results/backtest_3options_comparison_*.json config "AGRESYWNA"
        args.neutral_zone_threshold = 0.0
        args.ema_slope_threshold = 0.00001
        args.min_body_pct = 20.0
        args.min_confidence = 0.65
        args.atr_filter = False
        args.entry_threshold = 0.3
        args.gate_entries_with_analyze = True

    logging.basicConfig(level=logging.ERROR)

    client = _make_bybit_client()
    df = fetch_candles(client, args.symbol, args.timeframe, args.days, args.warmup_days)
    if df.empty:
        raise SystemExit("No candles fetched.")

    # Keep only last N days for trading period (but retain warmup for indicators)
    period_start = datetime.now() - timedelta(days=args.days)
    df_period = df[df["timestamp"] >= period_start].reset_index(drop=True)

    # Stitch warmup + period for indicator windowing
    df_warmup = df[df["timestamp"] < period_start].reset_index(drop=True)
    df_all = pd.concat([df_warmup, df_period], ignore_index=True)

    result = run_backtest(
        df=df_all,
        symbol=args.symbol,
        timeframe=args.timeframe,
        days=args.days,
        ema_period=args.ema_period,
        ema_slope_threshold=args.ema_slope_threshold,
        neutral_zone_threshold=args.neutral_zone_threshold,
        min_body_pct=args.min_body_pct,
        min_confidence=args.min_confidence,
        atr_filter=args.atr_filter,
        entry_threshold=args.entry_threshold,
        fee_rate=args.fee_rate,
        window_size=args.window_size,
        gate_entries_with_analyze=args.gate_entries_with_analyze,
        sl_source=args.sl_source,
    )

    out_dir = Path(__file__).resolve().parent / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_symbol = args.symbol.replace("/", "_").replace(":", "_")
    base = f"kameleon_ha_flip_{safe_symbol}_{args.timeframe}_{args.days}d_{stamp}"

    json_path = out_dir / f"{base}.json"
    csv_path = out_dir / f"{base}.csv"

    with json_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    trades_df = pd.DataFrame(result["trades"])
    trades_df.to_csv(csv_path, index=False)

    stats = result["stats"]
    print(f"Symbol: {args.symbol} | TF: {args.timeframe} | Days: {args.days}")
    print(
        "Trades: {n} | WR: {wr:.1f}% | ROI(net): {roi:+.2f}% | PF: {pf:.2f} | MaxDD: {dd:.2f}%".format(
            n=stats.get("total_trades", 0),
            wr=stats.get("win_rate", 0.0),
            roi=stats.get("total_roi_pct", 0.0),
            pf=stats.get("profit_factor", 0.0),
            dd=stats.get("max_drawdown_pct", 0.0),
        )
    )
    print(f"Saved: {json_path}")
    print(f"Saved: {csv_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
