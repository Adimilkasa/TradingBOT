"""backtest_agresywna_full.py

Full AGRESYWNA backtest (1:1 logic from backtest_3_options_comparison.py),
parameterized for any symbol (requested: BEAT).

What it does:
- Uses KameleonStrategy.analyze() to generate entries.
- Uses fixed SL/TP + trailing-stop logic (not HA flip exits):
  - SL: -1.5%
  - TP: +4.5%
  - Trailing: activates after 50% distance to TP, trailing is 0.5%
  - Max hold: 60 candles

AGRESYWNA settings (from the saved comparison JSON/config):
- neutral_zone=0.0
- slope=1e-05
- body=20
- confidence=0.65
- atr_filter=False

Outputs JSON + CSV into TRADINGBOT/tools/output/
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
from typing import Any, Dict, List, Literal, Optional, Tuple, cast

import pandas as pd

# Ensure TRADINGBOT/ is on sys.path when running as a standalone tool.
_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from strategies.kameleon import KameleonStrategy

logger = logging.getLogger(__name__)

Direction = Literal["LONG", "SHORT"]
TrailingMode = Literal["pct", "abs"]


@dataclass
class Trade:
    timestamp: str
    direction: Direction
    entry: float
    sl: float
    tp: float
    outcome: str
    pnl_pct: float
    pnl_pct_net: float
    hold_time: int


def _apply_fees(pnl_pct_gross: float, fee_rate: float) -> float:
    # fee_rate is e.g. 0.0006 for 0.06% taker
    return pnl_pct_gross - (2.0 * fee_rate * 100.0)


def _atr_last_from_window(window: List[Dict[str, Any]], period: int = 14) -> Optional[float]:
    if period <= 0:
        return None
    if len(window) < period + 2:
        return None
    trs: List[float] = []
    prev_close = float(window[0]["close"])
    for c in window[1:]:
        high = float(c["high"])
        low = float(c["low"])
        close = float(c["close"])
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(float(tr))
        prev_close = close
    if len(trs) < period:
        return None
    return float(sum(trs[-period:]) / period)


def _max_drawdown_pct_from_pnls(pnls_pct: List[float], start_equity: float = 100.0) -> float:
    equity = float(start_equity)
    peak = float(start_equity)
    max_dd = 0.0
    for pnl in pnls_pct:
        equity *= 1.0 + (float(pnl) / 100.0)
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak * 100.0
            if dd > max_dd:
                max_dd = dd
    return float(max_dd)


def _make_bybit_client():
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


def fetch_candles(client, symbol: str, timeframe: str, days: int, warmup_days: int = 2) -> pd.DataFrame:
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
    cutoff = datetime.now() - timedelta(days=days + warmup_days)
    df = df[df["timestamp"] >= cutoff].reset_index(drop=True)
    return df


def simulate_trade(
    entry_price: float,
    direction: Direction,
    sl_price: float,
    tp_price: float,
    candles: List[Dict[str, Any]],
    max_hold_candles: int = 60,
    trailing_trigger: float = 0.5,
    trailing_mode: TrailingMode = "pct",
    trailing_value: float = 0.5,
) -> Tuple[str, float, int]:
    """Simulate fixed SL/TP + trailing (based on backtest_3_options_comparison.py)."""

    highest = entry_price
    lowest = entry_price

    for i, candle in enumerate(candles[:max_hold_candles]):
        low = float(candle["low"])
        high = float(candle["high"])
        close = float(candle["close"])

        if direction == "LONG":
            if high > highest:
                highest = high

            if low <= sl_price:
                pnl_pct = (sl_price - entry_price) / entry_price * 100
                return "LOSS", float(pnl_pct), i + 1

            if high >= tp_price:
                pnl_pct = (tp_price - entry_price) / entry_price * 100
                return "WIN", float(pnl_pct), i + 1

            halfway_to_tp = entry_price + (tp_price - entry_price) * trailing_trigger
            if highest >= halfway_to_tp:
                if trailing_mode == "abs":
                    trailing_sl = highest - trailing_value
                else:
                    trailing_sl = highest * (1.0 - (trailing_value / 100.0))
                if low <= trailing_sl:
                    profit_pct = (trailing_sl - entry_price) / entry_price * 100
                    return "TRAIL_WIN", profit_pct, i + 1

        else:  # SHORT
            if low < lowest:
                lowest = low

            if high >= sl_price:
                pnl_pct = (entry_price - sl_price) / entry_price * 100
                return "LOSS", float(pnl_pct), i + 1

            if low <= tp_price:
                pnl_pct = (entry_price - tp_price) / entry_price * 100
                return "WIN", float(pnl_pct), i + 1

            halfway_to_tp = entry_price - (entry_price - tp_price) * trailing_trigger
            if lowest <= halfway_to_tp:
                if trailing_mode == "abs":
                    trailing_sl = lowest + trailing_value
                else:
                    trailing_sl = lowest * (1.0 + (trailing_value / 100.0))
                if high >= trailing_sl:
                    profit_pct = (entry_price - trailing_sl) / entry_price * 100
                    return "TRAIL_WIN", profit_pct, i + 1

    # Timeout -> close at last close
    close_price = float(candles[min(max_hold_candles - 1, len(candles) - 1)]["close"])
    pnl_pct = (close_price - entry_price) / entry_price * 100 if direction == "LONG" else (entry_price - close_price) / entry_price * 100
    return ("WIN" if pnl_pct > 0 else "LOSS"), pnl_pct, min(max_hold_candles, len(candles))


def run_backtest_agresywna_full(
    df: pd.DataFrame,
    symbol: str,
    timeframe: str,
    fee_rate: float,
    use_atr: bool = False,
    atr_period: int = 14,
    sl_atr_mult: float = 1.0,
    tp_atr_mult: float = 3.0,
    trailing_trigger: float = 0.5,
    trailing_pct: float = 0.5,
    strict_correction_entry: bool = False,
    strict_first_body_pct: float = 20.0,
    strict_second_body_pct_after_doji: float = 30.0,
    ema_period: int = 90,
) -> Dict[str, Any]:
    candles = cast(List[Dict[str, Any]], df.to_dict("records"))

    # Strategy initialization matches backtest_3_options_comparison.py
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
        strict_correction_entry=bool(strict_correction_entry),
        strict_first_body_pct=float(strict_first_body_pct),
        strict_second_body_pct_after_doji=float(strict_second_body_pct_after_doji),
    )

    # Apply AGRESYWNA config
    strategy.neutral_zone_threshold = 0.0
    strategy.ema_slope_threshold = 0.00001
    strategy.MIN_BODY_PCT = 20.0

    # Allow EMA period override for experiments
    try:
        strategy.ema50_period = max(10, int(ema_period))
    except Exception:
        pass

    trades: List[Trade] = []

    # Same style windowing as original scripts
    ema_for_window = int(getattr(strategy, "ema50_period", 100) or 100)
    window_size = max(100, ema_for_window + 15)
    max_hold = 60

    for i in range(window_size, len(candles) - max_hold):
        window = candles[i - window_size : i + 1]
        remaining = candles[i + 1 :]
        if not remaining:
            continue

        candles_dict = {timeframe: window}
        current_price = float(window[-1]["close"])

        for direction in cast(Tuple[Direction, Direction], ("LONG", "SHORT")):
            result = strategy.analyze(
                symbol=symbol,
                direction=direction,
                candles=candles_dict,
                strategic_context={},
                consult_ai=False,
            )

            if result.get("should_trade") and result.get("signal") == direction:
                entry_price = float(result.get("entry_price", current_price))

                trailing_mode: TrailingMode = "pct"
                trailing_value: float = float(trailing_pct)

                if use_atr:
                    atr = _atr_last_from_window(window, period=int(atr_period))
                    if atr is None or atr <= 0:
                        continue

                    if direction == "LONG":
                        sl_price = entry_price - (atr * float(sl_atr_mult))
                        tp_price = entry_price + (atr * float(tp_atr_mult))
                    else:
                        sl_price = entry_price + (atr * float(sl_atr_mult))
                        tp_price = entry_price - (atr * float(tp_atr_mult))
                else:
                    if direction == "LONG":
                        sl_price = entry_price * 0.985
                        tp_price = entry_price * 1.045
                    else:
                        sl_price = entry_price * 1.015
                        tp_price = entry_price * (1 - 0.045)

                outcome, pnl, hold_time = simulate_trade(
                    entry_price=entry_price,
                    direction=direction,
                    sl_price=sl_price,
                    tp_price=tp_price,
                    candles=remaining,
                    max_hold_candles=max_hold,
                    trailing_trigger=float(trailing_trigger),
                    trailing_mode=trailing_mode,
                    trailing_value=trailing_value,
                )

                trades.append(
                    Trade(
                        timestamp=str(window[-1]["timestamp"]),
                        direction=direction,
                        entry=entry_price,
                        sl=sl_price,
                        tp=tp_price,
                        outcome=outcome,
                        pnl_pct=float(pnl),
                        pnl_pct_net=_apply_fees(float(pnl), fee_rate),
                        hold_time=int(hold_time),
                    )
                )
                break

    total_trades = len(trades)
    wins = [t for t in trades if t.pnl_pct > 0]
    losses = [t for t in trades if t.pnl_pct <= 0]
    wins_net = [t for t in trades if t.pnl_pct_net > 0]
    losses_net = [t for t in trades if t.pnl_pct_net <= 0]

    win_rate = (len(wins) / total_trades * 100) if total_trades else 0.0
    total_roi_gross = sum(t.pnl_pct for t in trades)
    total_roi_net = sum(t.pnl_pct_net for t in trades)

    avg_win = (sum(t.pnl_pct for t in wins) / len(wins)) if wins else 0.0
    avg_loss = (sum(t.pnl_pct for t in losses) / len(losses)) if losses else 0.0

    win_rate_net = (len(wins_net) / total_trades * 100) if total_trades else 0.0
    avg_win_net = (sum(t.pnl_pct_net for t in wins_net) / len(wins_net)) if wins_net else 0.0
    avg_loss_net = (sum(t.pnl_pct_net for t in losses_net) / len(losses_net)) if losses_net else 0.0

    total_profit = sum(t.pnl_pct for t in wins)
    total_loss = abs(sum(t.pnl_pct for t in losses))
    profit_factor_gross = (total_profit / total_loss) if total_loss > 0 else 0.0

    total_profit_net = sum(t.pnl_pct_net for t in wins_net)
    total_loss_net = abs(sum(t.pnl_pct_net for t in losses_net))
    profit_factor_net = (total_profit_net / total_loss_net) if total_loss_net > 0 else 0.0

    max_dd_gross = _max_drawdown_pct_from_pnls([t.pnl_pct for t in trades])
    max_dd_net = _max_drawdown_pct_from_pnls([t.pnl_pct_net for t in trades])

    return {
        "meta": {
            "test_date": datetime.now().isoformat(timespec="seconds"),
            "symbol": symbol,
            "timeframe": timeframe,
            "config_name": "AGRESYWNA_FULL",
            "fee_rate": float(fee_rate),
            "use_atr": bool(use_atr),
            "atr_period": int(atr_period),
            "sl_atr_mult": float(sl_atr_mult),
            "tp_atr_mult": float(tp_atr_mult),
            "neutral_zone": 0.0,
            "slope": 0.00001,
            "body": 20.0,
            "confidence": 0.65,
            "atr_filter": False,
            "entry_threshold": 0.3,
            "sl_pct": None if use_atr else 1.5,
            "tp_pct": None if use_atr else 4.5,
            "trailing_trigger": float(trailing_trigger),
            "trailing_pct": float(trailing_pct),
            "max_hold_candles": 60,
            "strict_correction_entry": bool(strict_correction_entry),
            "strict_first_body_pct": float(strict_first_body_pct),
            "strict_second_body_pct_after_doji": float(strict_second_body_pct_after_doji),
            "ema_period": int(strategy.ema50_period),
        },
        "stats": {
            "total_trades": total_trades,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": win_rate,
            "win_rate_net": win_rate_net,
            "total_roi": total_roi_gross,
            "total_roi_gross": total_roi_gross,
            "total_roi_net": total_roi_net,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "avg_win_net": avg_win_net,
            "avg_loss_net": avg_loss_net,
            "profit_factor": profit_factor_gross,
            "profit_factor_gross": profit_factor_gross,
            "profit_factor_net": profit_factor_net,
            "max_drawdown_pct": max_dd_net,
            "max_drawdown_pct_gross": max_dd_gross,
            "max_drawdown_pct_net": max_dd_net,
        },
        "trades": [t.__dict__ for t in trades],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="BEAT/USDT:USDT")
    parser.add_argument("--timeframe", default="5m")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--fee-rate", type=float, default=0.0006)
    parser.add_argument("--use-atr", action="store_true", help="Use ATR-scaled SL/TP (instead of fixed percent).")
    parser.add_argument("--atr-period", type=int, default=14)
    parser.add_argument("--sl-atr", type=float, default=1.0, help="Stop distance in ATR multiples.")
    parser.add_argument("--tp-atr", type=float, default=3.0, help="Take-profit distance in ATR multiples.")
    parser.add_argument(
        "--trailing-trigger",
        type=float,
        default=0.5,
        help="Trailing activation point as a fraction of distance to TP (0.0=start immediately, 0.5=halfway).",
    )
    parser.add_argument("--trailing-pct", type=float, default=0.5, help="Trailing stop distance in percent (e.g. 0.5).")
    parser.add_argument("--ema-period", type=int, default=90, help="EMA period for trend filter (default 90).")
    parser.add_argument(
        "--strict-correction-entry",
        action="store_true",
        help="Enter only on the 1st candle after correction (or 2nd if 1st was doji) with body thresholds.",
    )
    parser.add_argument("--strict-first-body-pct", type=float, default=20.0, help="Min HA body%% for 1st candle after correction.")
    parser.add_argument(
        "--strict-second-body-pct-after-doji",
        type=float,
        default=30.0,
        help="Min HA body%% for 2nd candle after correction when the 1st was doji.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.ERROR)

    client = _make_bybit_client()
    df = fetch_candles(client, args.symbol, args.timeframe, args.days, warmup_days=2)
    if df.empty:
        raise SystemExit("No candles fetched.")

    # Use last N days as the evaluation window (same as other scripts)
    period_start = datetime.now() - timedelta(days=args.days)
    df = df[df["timestamp"] >= period_start].reset_index(drop=True)

    result = run_backtest_agresywna_full(
        df,
        symbol=args.symbol,
        timeframe=args.timeframe,
        fee_rate=args.fee_rate,
        use_atr=bool(args.use_atr),
        atr_period=int(args.atr_period),
        sl_atr_mult=float(args.sl_atr),
        tp_atr_mult=float(args.tp_atr),
        trailing_trigger=float(args.trailing_trigger),
        trailing_pct=float(args.trailing_pct),
        strict_correction_entry=bool(args.strict_correction_entry),
        strict_first_body_pct=float(args.strict_first_body_pct),
        strict_second_body_pct_after_doji=float(args.strict_second_body_pct_after_doji),
        ema_period=int(args.ema_period),
    )

    out_dir = Path(__file__).resolve().parent / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_symbol = args.symbol.replace("/", "_").replace(":", "_")
    suffix = "atr" if args.use_atr else "pct"
    base = f"agresywna_full_{suffix}_{safe_symbol}_{args.timeframe}_{args.days}d_{stamp}"

    json_path = out_dir / f"{base}.json"
    csv_path = out_dir / f"{base}.csv"

    with json_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    pd.DataFrame(result["trades"]).to_csv(csv_path, index=False)

    stats = result["stats"]
    print(f"Symbol: {args.symbol} | TF: {args.timeframe} | Days: {args.days}")
    print(
        "AGRESYWNA_FULL | Trades: {n} | WR: {wr:.1f}% | ROI(gross): {roi:+.2f}% | ROI(net): {roin:+.2f}% | PF(net): {pfn:.2f} | MaxDD(net): {dd:.2f}%".format(
            n=stats.get("total_trades", 0),
            wr=stats.get("win_rate", 0.0),
            roi=stats.get("total_roi_gross", stats.get("total_roi", 0.0)),
            roin=stats.get("total_roi_net", 0.0),
            pfn=stats.get("profit_factor_net", 0.0),
            dd=stats.get("max_drawdown_pct_net", stats.get("max_drawdown_pct", 0.0)),
        )
    )
    print(f"Saved: {json_path}")
    print(f"Saved: {csv_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
