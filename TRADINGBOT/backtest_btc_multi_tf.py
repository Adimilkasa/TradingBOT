
from __future__ import annotations

"""
Backtest BTC/USDT na wielu interwałach (5m, 15m, 1h),
z wykorzystaniem PRAWDZIWEGO pipeline'u AI:

- budowa market snapshot -> build_ai_payload(..., prebuilt_market=...)
- decyzja AI przez call_ai_module(...)
- symulacja SL/TP i PnL
- liczenie equity, gross profit, gross loss, winrate, max drawdown.

UWAGA:
- symulacja działa na OHLC świeczki TF (5m/15m/1h),
  czyli nie jest jeszcze "tick-owa" w sensie 1m intra-bar.
- AI nie widzi przyszłości: każdy krok używa tylko danych do aktualnej świecy.
"""

import os
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_btc")

from ai_payload import build_ai_payload
from ai_call import call_ai_module


# Typ jednej świeczki OHLCV
OHLCV = List[float]

DATA_CACHE_DIR = os.path.join(os.path.dirname(__file__), "data_cache")


# -----------------------------------------------------------------------------
# Struktury pomocnicze
# -----------------------------------------------------------------------------

@dataclass
class Trade:
    direction: str          # "LONG" / "SHORT"
    entry_price: float
    sl_price: float
    tp_price: float
    sl_percent: float
    tp_percent: float
    risk_usdt: float
    opened_ts: int
    opened_idx: int
    exit_price: Optional[float] = None
    exit_ts: Optional[int] = None
    exit_idx: Optional[int] = None
    outcome: Optional[str] = None  # "win" / "loss" / "timeout" / "breakeven"
    pnl_usdt: float = 0.0


@dataclass
class BacktestStats:
    timeframe: str
    symbol: str
    start_ts: int
    end_ts: int
    starting_equity: float
    final_equity: float
    trades: List[Trade] = field(default_factory=list)
    equity_curve: List[Tuple[int, float]] = field(default_factory=list)

    def add_equity_point(self, ts: int, equity: float) -> None:
        self.equity_curve.append((ts, equity))

    def summary_dict(self) -> Dict[str, Any]:
        n_trades = len(self.trades)
        wins = sum(1 for t in self.trades if t.outcome == "win")
        losses = sum(1 for t in self.trades if t.outcome == "loss")
        timeouts = sum(1 for t in self.trades if t.outcome == "timeout")
        breakevens = sum(1 for t in self.trades if t.outcome == "breakeven")

        gross_profit = sum(t.pnl_usdt for t in self.trades if t.pnl_usdt > 0)
        gross_loss = sum(t.pnl_usdt for t in self.trades if t.pnl_usdt < 0)
        net_pnl = gross_profit + gross_loss
        winrate = (wins / n_trades * 100.0) if n_trades > 0 else 0.0

        # max drawdown
        max_dd = 0.0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = peak - eq
            if dd > max_dd:
                max_dd = dd
        max_dd_pct = (max_dd / peak * 100.0) if peak > 0 else 0.0

        return {
            "timeframe": self.timeframe,
            "symbol": self.symbol,
            "period_start": _fmt_ts(self.start_ts),
            "period_end": _fmt_ts(self.end_ts),
            "starting_equity": self.starting_equity,
            "final_equity": self.final_equity,
            "net_pnl": net_pnl,
            "gross_profit": gross_profit,
            "gross_loss": gross_loss,
            "n_trades": n_trades,
            "wins": wins,
            "losses": losses,
            "timeouts": timeouts,
            "breakevens": breakevens,
            "winrate_pct": winrate,
            "max_drawdown_usdt": max_dd,
            "max_drawdown_pct": max_dd_pct,
        }


# -----------------------------------------------------------------------------
# Funkcje pomocnicze
# -----------------------------------------------------------------------------

def _fmt_ts(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).isoformat()


def load_ohlcv_1m(symbol_code: str) -> List[OHLCV]:
    """Wczytuje świeczki 1m z data_cache/<symbol_code>_1m.json."""
    path = os.path.join(DATA_CACHE_DIR, f"{symbol_code}_1m.json")
    if not os.path.exists(path):
        raise FileNotFoundError(f"Brak pliku {path} z danymi 1m")

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    candles: List[OHLCV] = []
    for row in data:
        if not row or len(row) < 6:
            continue
        ts, o, h, l, c, v = row[:6]
        candles.append([int(ts), float(o), float(h), float(l), float(c), float(v)])

    candles.sort(key=lambda x: x[0])
    return candles


def resample_from_1m(candles_1m: List[OHLCV], tf_minutes: int) -> List[OHLCV]:
    """Resampling 1m -> tf_minutes (5, 15, 60)."""
    if not candles_1m:
        return []

    result: List[OHLCV] = []
    bucket_ms = tf_minutes * 60_000

    current_bucket_id: Optional[int] = None
    o = h = l = c = v = None
    bucket_ts: Optional[int] = None

    for ts, co, ch, cl, cc, cv in candles_1m:
        bid = ts // bucket_ms
        if current_bucket_id is None:
            current_bucket_id = bid
            bucket_ts = ts
            o = co
            h = ch
            l = cl
            c = cc
            v = cv
            continue

        if bid != current_bucket_id:
            result.append([bucket_ts, o, h, l, c, v])
            current_bucket_id = bid
            bucket_ts = ts
            o = co
            h = ch
            l = cl
            c = cc
            v = cv
        else:
            if ch > h:
                h = ch
            if cl < l:
                l = cl
            c = cc
            v += cv

    if bucket_ts is not None and o is not None:
        result.append([bucket_ts, o, h, l, c, v])

    return result


def choose_direction_from_market(market: Dict[str, Any]) -> str:
    """Bardzo prosta heurystyka kierunku (placeholder)."""
    tf1h = market.get("timeframes", {}).get("1h") or []
    if len(tf1h) >= 2:
        last_close = tf1h[-1][4]
        prev_close = tf1h[-2][4]
        if last_close >= prev_close:
            return "LONG"
        return "SHORT"
    return "LONG"


def build_market_snapshot(
    symbol_ccxt: str,
    current_ts: int,
    candles_1m: List[OHLCV],
    candles_5m: List[OHLCV],
    candles_15m: List[OHLCV],
    candles_1h: List[OHLCV],
) -> Dict[str, Any]:
    """Buduje słownik `market` do przekazania w prebuilt_market."""
    def _filter_up_to(candles: List[OHLCV]) -> List[OHLCV]:
        return [c for c in candles if c[0] <= current_ts]

    tf_dict: Dict[str, List[OHLCV]] = {
        "1m": _filter_up_to(candles_1m),
        "5m": _filter_up_to(candles_5m),
        "15m": _filter_up_to(candles_15m),
        "1h": _filter_up_to(candles_1h),
    }

    last_close_1m: Optional[float] = None
    if tf_dict["1m"]:
        last_close_1m = tf_dict["1m"][-1][4]

    h1 = tf_dict["1h"]
    trend_context: Dict[str, Any] = {}
    if len(h1) >= 10:
        closes = [c[4] for c in h1]
        base = closes[-10]
        last = closes[-1]
        if base != 0:
            slope = (last - base) / abs(base)
        else:
            slope = 0.0

        if slope > 0.01:
            trend = "strong_up"
        elif slope > 0.003:
            trend = "up"
        elif slope < -0.01:
            trend = "strong_down"
        elif slope < -0.003:
            trend = "down"
        else:
            trend = "sideways"

        trend_context = {
            "h1_trend": trend,
            "h1_slope": slope,
            "h1_close": last,
        }
    else:
        trend_context = {"h1_trend": "unknown"}

    market: Dict[str, Any] = {
        "symbol": symbol_ccxt,
        "timeframes": tf_dict,
        "indicators": {
            "last_close_1m": last_close_1m,
        },
        "trend_context": trend_context,
    }
    return market


def simulate_trade_on_bar(trade: Trade, bar: OHLCV, idx: int) -> None:
    """Symuluje dotknięcie SL/TP w obrębie jednej świecy TF."""
    ts, o, h, l, c, v = bar

    if trade.outcome is not None:
        return

    hit_sl = False
    hit_tp = False

    if trade.direction == "LONG":
        if l <= trade.sl_price <= h:
            hit_sl = True
        if l <= trade.tp_price <= h:
            hit_tp = True
    else:
        if l <= trade.tp_price <= h:
            hit_tp = True
        if l <= trade.sl_price <= h:
            hit_sl = True

    if hit_sl or hit_tp:
        if hit_sl and hit_tp:
            hit_tp = False

        trade.exit_idx = idx
        trade.exit_ts = ts

        if hit_sl:
            trade.outcome = "loss"
            trade.exit_price = trade.sl_price
            trade.pnl_usdt = -trade.risk_usdt
        elif hit_tp:
            trade.outcome = "win"
            trade.exit_price = trade.tp_price
            rr = trade.tp_percent / trade.sl_percent if trade.sl_percent > 0 else 1.0
            trade.pnl_usdt = trade.risk_usdt * rr


def run_backtest_for_timeframe(
    symbol_code: str,
    symbol_ccxt: str,
    candles_1m: List[OHLCV],
    tf: str,
    starting_equity: float = 1000.0,
) -> BacktestStats:
    """Jedna pętla backtestu dla TF (5m, 15m, 1h)."""
    if tf == "5m":
        tf_minutes = 5
    elif tf == "15m":
        tf_minutes = 15
    elif tf in ("1h", "60m", "60"):
        tf_minutes = 60
        tf = "1h"
    else:
        raise ValueError(f"Nieobsługiwany timeframe: {tf}")

    candles_tf = resample_from_1m(candles_1m, tf_minutes)
    if len(candles_tf) < 50:
        raise RuntimeError(f"Za mało danych dla TF={tf}")

    start_ts = candles_tf[0][0]
    end_ts = candles_tf[-1][0]

    stats = BacktestStats(
        timeframe=tf,
        symbol=symbol_ccxt,
        start_ts=start_ts,
        end_ts=end_ts,
        starting_equity=starting_equity,
        final_equity=starting_equity,
    )

    equity = starting_equity
    open_trade: Optional[Trade] = None

    candles_5m = resample_from_1m(candles_1m, 5)
    candles_15m = resample_from_1m(candles_1m, 15)
    candles_1h = resample_from_1m(candles_1m, 60)

    for idx, bar in enumerate(candles_tf):
        ts, o, h, l, c, v = bar

        if open_trade is not None:
            simulate_trade_on_bar(open_trade, bar, idx)
            if open_trade.outcome is not None:
                equity += open_trade.pnl_usdt
                stats.trades.append(open_trade)
                stats.add_equity_point(open_trade.exit_ts or ts, equity)
                open_trade = None

        if open_trade is not None:
            continue

        market = build_market_snapshot(
            symbol_ccxt=symbol_ccxt,
            current_ts=ts,
            candles_1m=candles_1m,
            candles_5m=candles_5m,
            candles_15m=candles_15m,
            candles_1h=candles_1h,
        )

        direction = choose_direction_from_market(market)

        capital_profile = {
            "total_equity": float(equity),
            "max_concurrent_positions": 5,
            "max_risk_per_trade_pct_equity": 3.0,
            "typical_position_fraction_of_equity": 0.10,
        }

        position_context = {
            "has_open_position": False,
            "open_direction": None,
        }

        payload = build_ai_payload(
            symbol_raw=symbol_code,
            direction=direction,
            timeframe_raw=tf,
            position_context=position_context,
            capital_profile=capital_profile,
            prebuilt_market=market,
        )

        try:
            decision = call_ai_module(payload)
        except Exception as e:
            logger.error(f"[AI ERROR] {e!r} – pomijam świecę TF={tf} ts={ts}")
            continue

        action = str(decision.get("action", "")).upper().strip()
        if action != "GO":
            continue

        try:
            sl_percent = float(decision.get("sl_percent") or 0.0)
            tp_percent = float(decision.get("tp_percent") or 0.0)
        except (TypeError, ValueError):
            logger.warning(f"[AI WARNING] zła wartość SL/TP: {decision}")
            continue

        if sl_percent <= 0 or tp_percent <= 0:
            logger.warning(f"[AI WARNING] SL/TP <= 0, pomijam trade: {decision}")
            continue

        risk_usdt = equity * 0.03
        if risk_usdt <= 0:
            logger.error("[BACKTEST] Brak equity do ryzyka, kończę.")
            break

        entry_price = c

        if direction == "LONG":
            sl_price = entry_price * (1.0 - sl_percent / 100.0)
            tp_price = entry_price * (1.0 + tp_percent / 100.0)
        else:
            sl_price = entry_price * (1.0 + sl_percent / 100.0)
            tp_price = entry_price * (1.0 - tp_percent / 100.0)

        open_trade = Trade(
            direction=direction,
            entry_price=entry_price,
            sl_price=sl_price,
            tp_price=tp_price,
            sl_percent=sl_percent,
            tp_percent=tp_percent,
            risk_usdt=risk_usdt,
            opened_ts=ts,
            opened_idx=idx,
        )

    if open_trade is not None and open_trade.outcome is None:
        open_trade.outcome = "timeout"
        open_trade.exit_price = candles_tf[-1][4]
        open_trade.exit_ts = candles_tf[-1][0]
        open_trade.exit_idx = len(candles_tf) - 1
        open_trade.pnl_usdt = 0.0
        stats.trades.append(open_trade)
        stats.add_equity_point(open_trade.exit_ts, equity)

    stats.final_equity = equity
    return stats


def main() -> None:
    symbol_code = "BTCUSDT"
    symbol_ccxt = "BTC/USDT"
    starting_equity = 1000.0

    candles_1m = load_ohlcv_1m(symbol_code)
    logger.info(
        f"[BACKTEST] Wczytano {len(candles_1m)} świeczek 1m dla {symbol_code} "
        f"({_fmt_ts(candles_1m[0][0])} -> {_fmt_ts(candles_1m[-1][0])})"
    )

    timeframes = ["5m", "15m", "1h"]
    results: List[BacktestStats] = []

    for tf in timeframes:
        logger.info(f"\n[BACKTEST] Start TF={tf}")
        stats = run_backtest_for_timeframe(
            symbol_code=symbol_code,
            symbol_ccxt=symbol_ccxt,
            candles_1m=candles_1m,
            tf=tf,
            starting_equity=starting_equity,
        )
        results.append(stats)

        summary = stats.summary_dict()
        logger.info(f"=== Podsumowanie TF={tf} ===")
        for k, v in summary.items():
            logger.info(f"{k}: {v}")

    logger.info("\n=== GLOBAL SUMMARY (TF 5m + 15m + 1h) ===")
    total_trades = sum(len(s.trades) for s in results)
    total_net = sum(s.summary_dict()["net_pnl"] for s in results)
    total_gross_profit = sum(s.summary_dict()["gross_profit"] for s in results)
    total_gross_loss = sum(s.summary_dict()["gross_loss"] for s in results)

    logger.info(f"Total trades: {total_trades}")
    logger.info(f"Total gross profit: {total_gross_profit:.2f} USDT")
    logger.info(f"Total gross loss: {total_gross_loss:.2f} USDT")
    logger.info(f"Total net PnL: {total_net:.2f} USDT")


if __name__ == "__main__":
    main()
