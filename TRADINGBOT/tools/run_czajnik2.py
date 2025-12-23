from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pathlib

_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from logging_config import setup_logging

setup_logging()
logger = logging.getLogger("czajnik2")

from account_info import create_bybit_client, fetch_usdt_balance_snapshot
from bybit_trade_executor import send_order_from_plan
from strategies.kameleon import KameleonStrategy
from trade_journal import trade_journal_path


_CB_LOOKBACK_SECONDS = 12 * 60 * 60
_CB_MAX_LOSS_USDT = 3.0
_CB_PAUSE_SECONDS = 3 * 60 * 60


# czajnik2: strict entry timing tuning (percent-of-candle, 0-100)
# These defaults were lowered to allow earlier entries on the first HA color flip.
CZAJNIK2_ENTRY_THRESHOLD_DEFAULT = 0.30
CZAJNIK2_MIN_CONFIDENCE_DEFAULT = 0.65
CZAJNIK2_STRICT_FIRST_BODY_PCT_DEFAULT = 12.0
CZAJNIK2_STRICT_SECOND_BODY_PCT_AFTER_DOJI_DEFAULT = 18.0
CZAJNIK2_STRICT_CONFIRM_REAL_CANDLES_DEFAULT = False


def _env_float(name: str, default: float) -> float:
    try:
        raw = os.getenv(name)
        if raw is None:
            return float(default)
        raw = str(raw).strip()
        if not raw:
            return float(default)
        return float(raw)
    except Exception:
        return float(default)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return bool(default)
    raw = str(raw).strip().lower()
    if raw in {"1", "true", "yes", "y", "on"}:
        return True
    if raw in {"0", "false", "no", "n", "off"}:
        return False
    return bool(default)


def _iso_utc(ts: Optional[int] = None) -> str:
    if ts is None:
        return datetime.now(timezone.utc).isoformat()
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _parse_ts_utc(s: str) -> Optional[datetime]:
    try:
        s = str(s or "").strip()
        if not s:
            return None
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _circuit_breaker_state_path() -> Path:
    # Keep state inside the repo so restarts keep the cooldown.
    logs_dir = _TRADINGBOT_DIR / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir / "czajnik2_circuit_breaker.json"


def _load_pause_until_ms() -> int:
    p = _circuit_breaker_state_path()
    try:
        if not p.exists():
            return 0
        data = json.loads(p.read_text(encoding="utf-8"))
        pause_until_ms = int(data.get("pause_until_ms") or 0)
        return max(0, pause_until_ms)
    except Exception:
        return 0


def _save_pause_until_ms(pause_until_ms: int, *, reason: str, pnl_12h_usdt: float) -> None:
    p = _circuit_breaker_state_path()
    payload = {
        "pause_until_ms": int(pause_until_ms),
        "pause_until_utc": _iso_utc(int(pause_until_ms / 1000)),
        "reason": str(reason),
        "pnl_12h_usdt": float(pnl_12h_usdt),
        "written_utc": _iso_utc(),
    }
    try:
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        return


def _clear_pause_state_if_expired(now_ms: int) -> None:
    p = _circuit_breaker_state_path()
    pause_until_ms = _load_pause_until_ms()
    if pause_until_ms and now_ms >= pause_until_ms:
        try:
            p.unlink(missing_ok=True)
        except Exception:
            return


def _realized_pnl_usdt_last_12h(*, strategy_name: str = "czajnik2") -> float:
    path = trade_journal_path()
    if not path.exists():
        return 0.0

    cutoff = datetime.now(timezone.utc).timestamp() - _CB_LOOKBACK_SECONDS
    total = 0.0

    try:
        with path.open("r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if str(row.get("event") or "").strip().lower() != "exit":
                    continue
                if str(row.get("mode") or "").strip().lower() != "live":
                    continue
                if str(row.get("strategy") or "").strip().lower() != str(strategy_name).lower():
                    continue
                ts = _parse_ts_utc(str(row.get("ts_utc") or ""))
                if not ts:
                    continue
                if ts.timestamp() < cutoff:
                    continue
                try:
                    margin_usdt = float(row.get("margin_usdt") or 0.0)
                    pnl_pct = float(row.get("pnl_pct") or 0.0)
                except Exception:
                    continue
                total += margin_usdt * (pnl_pct / 100.0)
    except Exception:
        return 0.0

    return float(total)


def _count_closed_trades(*, strategy_name: str = "czajnik2", mode: str = "live") -> int:
    """Counts closed (exit) trades in the unified trade journal.

    Used to stop a live experiment after N closed trades.
    """

    path = trade_journal_path()
    if not path.exists():
        return 0

    target_strategy = str(strategy_name or "").strip().lower()
    target_mode = str(mode or "").strip().lower()

    count = 0
    try:
        with path.open("r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if str(row.get("event") or "").strip().lower() != "exit":
                    continue
                if str(row.get("mode") or "").strip().lower() != target_mode:
                    continue
                if str(row.get("strategy") or "").strip().lower() != target_strategy:
                    continue
                count += 1
    except Exception:
        return 0

    return int(count)


DEFAULT_SYMBOLS: List[str] = [
    "FOLKS/USDT:USDT",
    "NIGHT/USDT:USDT",
    "RAVE/USDT:USDT",
    "ZEC/USDT:USDT",
    "FARTCOIN/USDT:USDT",
    "LIGHT/USDT:USDT",
    "H/USDT:USDT",
    "PIPPIN/USDT:USDT",
    "MON/USDT:USDT",
    "LUMIA/USDT:USDT",
    "DOLO/USDT:USDT",
]


# Per-symbol fixed TP% overrides for LIVE tests.
# If a symbol is not listed here, we fall back to the global tp_fixed_pct.
TP_FIXED_PCT_BY_SYMBOL: Dict[str, float] = {
    "FOLKS/USDT:USDT": 1.1,
    "NIGHT/USDT:USDT": 1.3,
    "RAVE/USDT:USDT": 1.8,
    "ZEC/USDT:USDT": 0.4,
    "FARTCOIN/USDT:USDT": 0.4,
    "LIGHT/USDT:USDT": 0.5,
    "H/USDT:USDT": 1.5,
    "PIPPIN/USDT:USDT": 0.6,
    "MON/USDT:USDT": 0.5,
    "LUMIA/USDT:USDT": 1.0,
    "DOLO/USDT:USDT": 1.0,
}


def _tp_fixed_pct_for_symbol(symbol: str, default_tp_fixed_pct: float) -> float:
    try:
        v = TP_FIXED_PCT_BY_SYMBOL.get(str(symbol).strip())
        if v is None:
            return float(default_tp_fixed_pct)
        v = float(v)
        if v <= 0:
            return float(default_tp_fixed_pct)
        return v
    except Exception:
        return float(default_tp_fixed_pct)


_TIMEFRAME_MS: Dict[str, int] = {
    "1m": 1 * 60_000,
    "3m": 3 * 60_000,
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "60m": 60 * 60_000,
    "1h": 60 * 60_000,
}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _drop_incomplete_ohlcv(ohlcv: List[list], tf_ms: int) -> List[list]:
    if not ohlcv:
        return []
    now_ms = _now_ms()
    try:
        ts = int(ohlcv[-1][0])
    except Exception:
        return ohlcv
    if ts + tf_ms > now_ms:
        return ohlcv[:-1]
    return ohlcv


def _ohlcv_to_dicts(ohlcv: List[list]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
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


def _amount_to_precision(exchange, symbol: str, amount: float) -> float:
    try:
        return float(exchange.amount_to_precision(symbol, amount))
    except Exception:
        return float(amount)


def _price_to_precision(exchange, symbol: str, price: float) -> float:
    try:
        return float(exchange.price_to_precision(symbol, price))
    except Exception:
        return float(price)


def _count_open_positions(exchange) -> Tuple[int, Dict[str, float]]:
    """Returns (count, qty_by_symbol) for open linear positions."""
    qty_by_symbol: Dict[str, float] = {}
    try:
        positions = exchange.fetch_positions()
    except Exception:
        return 0, qty_by_symbol

    open_count = 0
    for p in positions or []:
        try:
            sym = str(p.get("symbol") or "")
            qty = abs(float(p.get("contracts") or 0.0))
        except Exception:
            continue
        if qty <= 0:
            continue
        open_count += 1
        qty_by_symbol[sym] = qty
    return open_count, qty_by_symbol


def _build_agresywna_entries_strategy(timeframe: str) -> KameleonStrategy:
    """Matches the entry logic used by backtest_agresywna_full.py."""

    entry_threshold = _env_float("CZAJNIK2_ENTRY_THRESHOLD", CZAJNIK2_ENTRY_THRESHOLD_DEFAULT)
    min_confidence = _env_float("CZAJNIK2_MIN_CONFIDENCE", CZAJNIK2_MIN_CONFIDENCE_DEFAULT)
    strict_first_body_pct = _env_float("CZAJNIK2_STRICT_FIRST_BODY_PCT", CZAJNIK2_STRICT_FIRST_BODY_PCT_DEFAULT)
    strict_second_body_pct = _env_float(
        "CZAJNIK2_STRICT_SECOND_BODY_PCT_AFTER_DOJI",
        CZAJNIK2_STRICT_SECOND_BODY_PCT_AFTER_DOJI_DEFAULT,
    )
    strict_confirm_real_candles = _env_bool(
        "CZAJNIK2_STRICT_CONFIRM_REAL_CANDLES",
        CZAJNIK2_STRICT_CONFIRM_REAL_CANDLES_DEFAULT,
    )

    strategy = KameleonStrategy(
        timeframe=timeframe,
        trailing_stop_pct=0.5,
        risk_pct=1.0,
        min_confidence=float(min_confidence),
        atr_filter=False,
        entry_threshold=float(entry_threshold),
        max_sl_pct=3.0,
        min_sl_pct=1.0,
        take_profit_pct=None,
        atr_multiplier=1.5,
    )

    # AGRESYWNA entry settings (same intent as tools/backtest_agresywna_full.py)
    strategy.neutral_zone_threshold = 0.0
    strategy.ema_slope_threshold = 0.00001
    strategy.MIN_BODY_PCT = 20.0

    # Live setting: EMA period 90.
    strategy.ema50_period = 90

    # Strict entry timing: only 1st candle after correction (or 2nd if 1st was doji).
    strategy.strict_correction_entry = True
    strategy.strict_first_body_pct = float(strict_first_body_pct)
    strategy.strict_second_body_pct_after_doji = float(strict_second_body_pct)
    strategy.strict_confirm_real_candles = bool(strict_confirm_real_candles)
    return strategy


def _atr_last(strategy: KameleonStrategy, candles: List[Dict[str, Any]], period: int) -> Optional[float]:
    try:
        atr_values = strategy._calculate_atr(candles, period=int(period))
        if not atr_values:
            return None
        atr = float(atr_values[-1])
        if atr <= 0:
            return None
        return atr
    except Exception:
        return None


def run_loop(
    *,
    symbols: List[str],
    timeframe: str,
    poll_seconds: float,
    czajnik2_max_positions: int,
    global_max_positions: int,
    margin_pct: float,
    min_margin_usdt: float,
    leverage: int,
    atr_period: int,
    sl_atr_mult: float,
    tp_atr_mult: float,
    tp_fixed_pct: float,
    trailing_stop_pct: float,
    max_closed_trades: int,
) -> None:
    # Fixed take-profit for czajnik2; ATR-based SL stays as-is.
    enable_live = str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip() in {"1", "true", "True", "YES", "yes"}

    exchange = create_bybit_client()
    try:
        exchange.load_markets()
    except Exception:
        pass

    strategy = _build_agresywna_entries_strategy(timeframe=timeframe)

    tf_ms = _TIMEFRAME_MS.get(timeframe, 5 * 60_000)

    logger.info(
        f"[czajnik2] starting | tf={timeframe} | symbols={len(symbols)} | "
        f"lev={leverage} | margin_pct={margin_pct} | max_czajnik2={czajnik2_max_positions} | max_global={global_max_positions} | "
        f"ATR({atr_period}) SL={sl_atr_mult} | TP={tp_fixed_pct}% (fixed) | trailing={trailing_stop_pct}% (from start) | "
        f"mode={'LIVE' if enable_live else 'DRY_RUN'}"
    )

    baseline_closed = 0
    target_closed = 0
    if enable_live and int(max_closed_trades) > 0:
        baseline_closed = _count_closed_trades(strategy_name="czajnik2", mode="live")
        target_closed = baseline_closed + int(max_closed_trades)
        logger.warning(
            f"[czajnik2] EXPERIMENT: will stop after {max_closed_trades} closed LIVE trades "
            f"(baseline={baseline_closed} -> target={target_closed})"
        )

    while True:
        try:
            now_ms = _now_ms()
            _clear_pause_state_if_expired(now_ms)

            pause_until_ms = _load_pause_until_ms() if enable_live else 0
            if enable_live and pause_until_ms and now_ms < pause_until_ms:
                remaining_min = max(0, int((pause_until_ms - now_ms) / 1000 / 60))
                logger.warning(f"[czajnik2] CIRCUIT_BREAKER: PAUSED ({remaining_min} min remaining) - no new entries")
                time.sleep(poll_seconds)
                continue

            # Trigger circuit breaker only in LIVE mode.
            if enable_live:
                pnl_12h = _realized_pnl_usdt_last_12h(strategy_name="czajnik2")
                if pnl_12h <= -float(_CB_MAX_LOSS_USDT):
                    pause_until_ms = now_ms + int(_CB_PAUSE_SECONDS * 1000)
                    _save_pause_until_ms(
                        pause_until_ms,
                        reason=f"loss_12h_usdt<=-{_CB_MAX_LOSS_USDT}",
                        pnl_12h_usdt=pnl_12h,
                    )
                    logger.error(
                        f"[czajnik2] CIRCUIT_BREAKER TRIGGERED: pnl_12h={pnl_12h:.4f} USDT <= -{_CB_MAX_LOSS_USDT:.2f} -> pause 3h"
                    )
                    time.sleep(poll_seconds)
                    continue

            global_open, qty_by_symbol = _count_open_positions(exchange)

            czajnik2_open = 0
            for s in symbols:
                if (qty_by_symbol.get(s) or 0.0) > 0:
                    czajnik2_open += 1

            if enable_live and target_closed:
                closed_now = _count_closed_trades(strategy_name="czajnik2", mode="live")
                if closed_now >= target_closed:
                    if czajnik2_open > 0:
                        logger.warning(
                            f"[czajnik2] EXPERIMENT: reached target closed trades ({closed_now}/{target_closed}) "
                            f"but still have open positions ({czajnik2_open}). Waiting to finish..."
                        )
                        time.sleep(poll_seconds)
                        continue
                    logger.warning(
                        f"[czajnik2] EXPERIMENT COMPLETE: closed trades {closed_now}/{target_closed}. Stopping loop."
                    )
                    return

            if global_open >= global_max_positions:
                logger.warning(f"[czajnik2] global max open positions reached: {global_open}/{global_max_positions}")
                time.sleep(poll_seconds)
                continue

            if czajnik2_open >= czajnik2_max_positions:
                logger.info(f"[czajnik2] max czajnik2 positions reached: {czajnik2_open}/{czajnik2_max_positions}")
                time.sleep(poll_seconds)
                continue

            # Compute margin once per loop iteration (original behavior).
            # This means multiple entries inside the same tick use the same margin_usdt.
            snap = fetch_usdt_balance_snapshot() or {}
            free_usdt = float(snap.get("free") or 0.0)
            margin_usdt = max(0.0, free_usdt * float(margin_pct))
            if margin_usdt < float(min_margin_usdt):
                logger.warning(
                    f"[czajnik2] insufficient free USDT | free={free_usdt:.4f} margin={margin_usdt:.4f} min={min_margin_usdt:.4f}"
                )
                time.sleep(poll_seconds)
                continue

            for symbol in symbols:
                if (qty_by_symbol.get(symbol) or 0.0) > 0:
                    continue

                # Refresh caps mid-loop
                global_open, qty_by_symbol = _count_open_positions(exchange)
                czajnik2_open = sum(1 for s in symbols if (qty_by_symbol.get(s) or 0.0) > 0)

                if global_open >= global_max_positions or czajnik2_open >= czajnik2_max_positions:
                    break

                # Fetch candles
                raw = exchange.fetch_ohlcv(symbol, timeframe=("1h" if timeframe == "60m" else timeframe), limit=220)
                raw = _drop_incomplete_ohlcv(raw or [], tf_ms)
                candle_dicts = _ohlcv_to_dicts(raw)
                if len(candle_dicts) < 160:
                    continue

                ticker = exchange.fetch_ticker(symbol)
                entry_price = float(ticker.get("last") or 0.0)
                if entry_price <= 0:
                    continue

                atr = _atr_last(strategy, candle_dicts, period=atr_period)
                if atr is None:
                    continue

                candles_by_tf = {timeframe: candle_dicts}

                for direction in ("LONG", "SHORT"):
                    analysis = strategy.analyze(
                        symbol=symbol.replace("/USDT:USDT", "USDT").replace("/", ""),
                        direction=direction,
                        candles=candles_by_tf,
                        strategic_context={},
                        consult_ai=False,
                    )

                    if not analysis.get("should_trade"):
                        continue
                    if str(analysis.get("signal") or "").upper() != direction:
                        continue

                    side = "buy" if direction == "LONG" else "sell"

                    tp_fixed_pct_eff = _tp_fixed_pct_for_symbol(symbol, tp_fixed_pct)

                    if direction == "LONG":
                        sl_price = entry_price - (atr * float(sl_atr_mult))
                        tp_price = entry_price * (1.0 + (tp_fixed_pct_eff / 100.0))
                    else:
                        sl_price = entry_price + (atr * float(sl_atr_mult))
                        tp_price = entry_price * (1.0 - (tp_fixed_pct_eff / 100.0))

                    sl_price = _price_to_precision(exchange, symbol, sl_price)
                    tp_price = _price_to_precision(exchange, symbol, tp_price)

                    notional = float(margin_usdt) * float(leverage)
                    qty = notional / entry_price
                    qty = _amount_to_precision(exchange, symbol, qty)
                    if qty <= 0:
                        continue

                    trade_plan: Dict[str, Any] = {
                        "status": "ok",
                        "chosen_strategy": "czajnik2",
                        "strategy": "czajnik2",
                        "timeframe": timeframe,
                        "side": side,
                        "qty": qty,
                        "entry_price": entry_price,
                        "sl_price": sl_price,
                        "tp_price": tp_price,
                        "leverage": int(leverage),
                        "margin_usdt": float(margin_usdt),
                        # Monitor configuration to match backtest: trailing from start, no ladder/partials/dynamic
                        "trailing_stop_pct": float(trailing_stop_pct),
                        "trailing_start_ratio": 0.0,
                        "enable_progress_sl_moves": False,
                        "ladder_mode": False,
                        "dynamic_tp_enabled": False,
                        "partial_tp_enabled": False,
                        # Disable soft TP entirely
                        "soft_tp_trigger_ratio": 999.0,
                    }

                    logger.info(
                        f"[czajnik2] signal {direction} | {symbol} | entry={entry_price:.6f} "
                        f"ATR={atr:.6f} | SL={sl_price:.6f} TP={tp_price:.6f} ({tp_fixed_pct_eff}%) | qty={qty} | margin={margin_usdt:.2f}"
                    )

                    if tp_fixed_pct_eff != tp_fixed_pct:
                        logger.info(f"[czajnik2] TP override: symbol={symbol} tp_fixed_pct={tp_fixed_pct_eff}% (default {tp_fixed_pct}%)")

                    send_order_from_plan(symbol, direction, trade_plan, dry_run=(not enable_live))

                    # Recount after opening
                    global_open, qty_by_symbol = _count_open_positions(exchange)
                    break

                time.sleep(0.25)

            time.sleep(poll_seconds)

        except Exception as e:
            logger.error(f"[czajnik2] loop error: {e}", exc_info=True)
            time.sleep(max(5.0, poll_seconds))


def main() -> None:
    ap = argparse.ArgumentParser(description="Run czajnik2 live loop (AGRESYWNA entries + ATR exits + trailing from start).")
    ap.add_argument("--timeframe", default=os.getenv("CZAJNIK2_TIMEFRAME", "5m"))
    ap.add_argument("--poll-seconds", type=float, default=float(os.getenv("CZAJNIK2_POLL_SECONDS", "30")))
    ap.add_argument(
        "--symbols",
        default=os.getenv("CZAJNIK2_SYMBOLS", ",".join(DEFAULT_SYMBOLS)),
        help="Comma-separated CCXT symbols, e.g. BEAT/USDT:USDT,LIGHT/USDT:USDT",
    )

    ap.add_argument("--max-positions", type=int, default=int(float(os.getenv("CZAJNIK2_MAX_OPEN_POSITIONS", "3"))))
    ap.add_argument("--global-max-positions", type=int, default=int(float(os.getenv("GLOBAL_MAX_OPEN_POSITIONS", "4"))))

    ap.add_argument("--margin-pct", type=float, default=float(os.getenv("CZAJNIK2_MARGIN_PCT", "0.30")))
    ap.add_argument("--min-margin-usdt", type=float, default=float(os.getenv("CZAJNIK2_MIN_MARGIN_USDT", "2")))
    ap.add_argument("--leverage", type=int, default=int(float(os.getenv("CZAJNIK2_LEVERAGE", "5"))))

    ap.add_argument("--atr-period", type=int, default=int(float(os.getenv("CZAJNIK2_ATR_PERIOD", "14"))))
    ap.add_argument("--sl-atr-mult", type=float, default=float(os.getenv("CZAJNIK2_SL_ATR_MULT", "1.0")))
    ap.add_argument("--tp-atr-mult", type=float, default=float(os.getenv("CZAJNIK2_TP_ATR_MULT", "1.6")))
    ap.add_argument(
        "--tp-fixed-pct",
        type=float,
        default=float(os.getenv("CZAJNIK2_TP_FIXED_PCT", "2.0")),
        help="Fixed TP percent (e.g. 2.0). Trailing is still active from start.",
    )

    ap.add_argument("--trailing-stop-pct", type=float, default=float(os.getenv("CZAJNIK2_TRAILING_PCT", "0.2")))

    ap.add_argument(
        "--max-closed-trades",
        type=int,
        default=int(float(os.getenv("CZAJNIK2_MAX_CLOSED_TRADES", "0"))),
        help="Stop after N closed LIVE trades (0 = unlimited).",
    )

    args = ap.parse_args()

    symbols = [s.strip() for s in str(args.symbols).split(",") if s.strip()]
    if not symbols:
        symbols = list(DEFAULT_SYMBOLS)

    run_loop(
        symbols=symbols,
        timeframe=str(args.timeframe).strip().lower(),
        poll_seconds=float(args.poll_seconds),
        czajnik2_max_positions=int(args.max_positions),
        global_max_positions=int(args.global_max_positions),
        margin_pct=float(args.margin_pct),
        min_margin_usdt=float(args.min_margin_usdt),
        leverage=int(args.leverage),
        atr_period=int(args.atr_period),
        sl_atr_mult=float(args.sl_atr_mult),
        tp_atr_mult=float(args.tp_atr_mult),
        tp_fixed_pct=float(args.tp_fixed_pct),
        trailing_stop_pct=float(args.trailing_stop_pct),
        max_closed_trades=int(args.max_closed_trades),
    )


if __name__ == "__main__":
    main()
