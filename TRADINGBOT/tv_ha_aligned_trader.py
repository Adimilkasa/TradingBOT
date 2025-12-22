from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from logging_config import setup_logging

setup_logging()
logger = logging.getLogger("tv_ha_trader")

from account_info import create_bybit_client, fetch_usdt_balance_snapshot
from bybit_trade_executor import _to_bybit_linear_symbol
from strategies.kameleon import KameleonStrategy
from utils.normalization import normalize_symbol
from trade_journal import append_event as append_trade_journal

# Polling
ALIGN_POLL_SECONDS = float(os.getenv("TV_HA_ALIGN_POLL_SECONDS", "10"))
MONITOR_POLL_SECONDS = float(os.getenv("TV_HA_MONITOR_POLL_SECONDS", "10"))

# Risk sizing
# Default aligns with portfolio rule: each position uses 25% of free USDT.
MARGIN_PCT = float(os.getenv("TV_HA_MARGIN_PCT", "0.25"))
MIN_MARGIN_USDT = float(os.getenv("TV_HA_MIN_MARGIN_USDT", "2"))

# Leverage handling
# We take leverage exactly as provided by the signal (within a sanity range).
MIN_LEVERAGE = int(float(os.getenv("TV_HA_MIN_LEVERAGE", "1")))
MAX_LEVERAGE = int(float(os.getenv("TV_HA_MAX_LEVERAGE", "100")))

# Signal expiry
SIGNAL_EXPIRE_MINUTES = int(float(os.getenv("TV_HA_SIGNAL_EXPIRE_MINUTES", "60")))

# Concurrency control (global, across the account): how many open positions are allowed
# before tv_ha_align starts ignoring new entries.
# Default aligns with portfolio rule: reserve 2 slots for TV_HA.
TV_HA_MAX_OPEN_POSITIONS = int(float(os.getenv("TV_HA_MAX_OPEN_POSITIONS", "2")))

# Doji handling
DOJI_CONFIRM_DELAY_SECONDS = int(float(os.getenv("TV_HA_DOJI_CONFIRM_DELAY_SECONDS", "300")))  # 5 minutes

# Direction handling
# Some TradingView setups send `direction` as an order action (buy/sell) rather than a
# true position direction. If set to a non-payload mode, the bot will infer direction
# from the last CLOSED Heikin Ashi candle on the signal timeframe.
TV_HA_DIRECTION_SOURCE = str(os.getenv("TV_HA_DIRECTION_SOURCE", "payload")).strip().lower()


_TIMEFRAME_MS = {
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "45m": 45 * 60_000,
    "60m": 60 * 60_000,
    "1h": 60 * 60_000,
}


_MARKETS_LOCK = threading.Lock()


_MONITOR_LOCK = threading.Lock()
_MONITOR_THREADS: Dict[str, threading.Thread] = {}


def _new_trade_id() -> str:
    return uuid.uuid4().hex


@dataclass(frozen=True)
class TvHaSignal:
    symbol: str  # normalized CCXT like BTC/USDT
    direction: str  # LONG/SHORT
    timeframe: str  # 15m/30m/45m/60m
    leverage: int
    signal_id: str
    ts_received: float


def _parse_timeframe(tf_raw: Any) -> Optional[str]:
    s = str(tf_raw or "").strip().lower()
    if not s:
        return None

    # Allow common variants
    aliases = {
        "15": "15m",
        "15m": "15m",
        "30": "30m",
        "30m": "30m",
        "45": "45m",
        "45m": "45m",
        "60": "60m",
        "60m": "60m",
        "1h": "60m",
    }

    return aliases.get(s)


def _ensure_markets(exchange) -> None:
    with _MARKETS_LOCK:
        # Do NOT cache market-loading globally.
        # The bot may create multiple CCXT exchange instances; a global flag can cause
        # subsequent instances to skip `load_markets()` and incorrectly report
        # `unsupported_symbol_on_bybit`.
        markets = getattr(exchange, "markets", None)
        if isinstance(markets, dict) and len(markets) > 0:
            return
        exchange.load_markets()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _drop_incomplete_ohlcv(ohlcv: List[list], tf_ms: int) -> List[list]:
    if not ohlcv:
        return []
    now_ms = _now_ms()
    # If the last candle appears to still be forming, drop it.
    try:
        if now_ms - int(ohlcv[-1][0]) < tf_ms:
            return ohlcv[:-1]
    except Exception:
        return ohlcv
    return ohlcv


def _resample_ohlcv(candles: List[list], target_ms: int, expected_group: int) -> List[list]:
    """Resample lower timeframe candles into target_ms buckets.

    Only keeps full buckets with expected_group items (e.g. 15m->45m => 3).
    """

    if not candles:
        return []

    buckets: Dict[int, List[list]] = {}
    for c in candles:
        try:
            ts = int(c[0])
        except Exception:
            continue
        b = ts // target_ms
        buckets.setdefault(b, []).append(c)

    out: List[list] = []
    for b in sorted(buckets.keys()):
        grp = sorted(buckets[b], key=lambda x: int(x[0]))
        if len(grp) != expected_group:
            continue
        try:
            ts_open = int(grp[0][0])
            o = float(grp[0][1])
            h = float(max(float(x[2]) for x in grp))
            l = float(min(float(x[3]) for x in grp))
            cl = float(grp[-1][4])
            v = float(sum(float(x[5]) for x in grp))
        except Exception:
            continue
        out.append([ts_open, o, h, l, cl, v])

    return out


def _fetch_ohlcv_for_tf(exchange, symbol: str, timeframe: str, limit: int) -> List[list]:
    """Fetch OHLCV for timeframe. Supports 45m via 15m aggregation."""

    if timeframe == "45m":
        # Need ~5 closed 45m candles -> 5*3=15 15m candles + extra headroom for incomplete candles.
        base = exchange.fetch_ohlcv(symbol, timeframe="15m", limit=max(limit * 3 + 6, 30))
        base = _drop_incomplete_ohlcv(base, _TIMEFRAME_MS["15m"])
        res = _resample_ohlcv(base, target_ms=_TIMEFRAME_MS["45m"], expected_group=3)
        res = _drop_incomplete_ohlcv(res, _TIMEFRAME_MS["45m"])
        return res

    # Native timeframe
    tf = "1h" if timeframe == "60m" else timeframe
    candles = exchange.fetch_ohlcv(symbol, timeframe=tf, limit=max(limit, 30))
    candles = _drop_incomplete_ohlcv(candles, _TIMEFRAME_MS.get(timeframe, 5 * 60_000))
    return candles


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


def _last_closed_ha(exchange, symbol: str, timeframe: str, candles_limit: int) -> Optional[Dict[str, Any]]:
    ohlcv = _fetch_ohlcv_for_tf(exchange, symbol, timeframe=timeframe, limit=candles_limit)
    if len(ohlcv) < 3:
        return None
    candle_dicts = _ohlcv_to_dicts(ohlcv)
    k = KameleonStrategy(timeframe=timeframe if timeframe != "60m" else "1h")
    ha = k._convert_to_heikin_ashi(candle_dicts)
    if not ha:
        return None
    return ha[-1]


def _infer_direction_from_signal_ha(exchange, bybit_symbol: str, signal_tf: str) -> Optional[str]:
    ha = _last_closed_ha(exchange, bybit_symbol, timeframe=signal_tf, candles_limit=120)
    if not ha:
        return None
    if bool(ha.get("is_doji")):
        return None
    if bool(ha.get("is_green")):
        return "LONG"
    if bool(ha.get("is_red")):
        return "SHORT"
    return None


def _is_favorable_for_entry(ha_candle: Dict[str, Any], direction: str) -> bool:
    if not ha_candle:
        return False

    if bool(ha_candle.get("is_doji")):
        return False  # entry requires strict color

    d = str(direction or "LONG").upper()
    if d == "LONG":
        return bool(ha_candle.get("is_green"))
    return bool(ha_candle.get("is_red"))


def _is_opposite_or_doji(ha_candle: Dict[str, Any], direction: str) -> bool:
    if not ha_candle:
        return False

    if bool(ha_candle.get("is_doji")):
        return True

    d = str(direction or "LONG").upper()
    if d == "LONG":
        return bool(ha_candle.get("is_red"))
    return bool(ha_candle.get("is_green"))


def _symbol_exists_on_bybit(exchange, bybit_symbol: str) -> bool:
    try:
        _ensure_markets(exchange)
        markets = getattr(exchange, "markets", None) or {}
        return bool(markets.get(bybit_symbol))
    except Exception as e:
        logger.warning(f"Market lookup failed for {bybit_symbol}: {e}")
        return False


def _fetch_open_position(exchange, bybit_symbol: str) -> Optional[Dict[str, Any]]:
    try:
        if not hasattr(exchange, "fetch_positions"):
            return None
        positions = exchange.fetch_positions([bybit_symbol])
    except Exception:
        try:
            positions = exchange.fetch_positions()
        except Exception:
            return None

    for p in positions or []:
        try:
            sym = str(p.get("symbol") or "")
            if sym != bybit_symbol:
                continue
            contracts = abs(float(p.get("contracts") or 0.0))
            if contracts <= 0:
                continue
            return p
        except Exception:
            continue
    return None


def _close_position_market(exchange, bybit_symbol: str, position: Dict[str, Any]) -> Dict[str, Any]:
    try:
        qty = abs(float(position.get("contracts") or 0.0))
        side = str(position.get("side") or "").lower()  # long / short
        if qty <= 0 or side not in {"long", "short"}:
            return {"status": "error", "error": "invalid_position"}

        close_side = "sell" if side == "long" else "buy"
        order = exchange.create_market_order(
            symbol=bybit_symbol,
            side=close_side,
            amount=qty,
            params={"reduceOnly": True},
        )
        return {"status": "closed", "order": order}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _set_isolated_margin(exchange, bybit_symbol: str) -> None:
    if not hasattr(exchange, "set_margin_mode"):
        return
    try:
        exchange.set_margin_mode("isolated", bybit_symbol)
    except Exception as e:
        # Best effort: do not fail the whole trade if margin mode call is unsupported.
        logger.warning(f"Failed to set isolated margin for {bybit_symbol}: {e}")


def _set_leverage(exchange, bybit_symbol: str, leverage: int) -> None:
    try:
        exchange.set_leverage(int(leverage), bybit_symbol)
    except Exception as e:
        msg = str(e).lower()
        if "not modified" in msg:
            return
        logger.warning(f"Failed to set leverage for {bybit_symbol}: {e}")


def _set_stop_loss(exchange, bybit_symbol: str, sl_price: float) -> None:
    try:
        bybit_symbol_raw = bybit_symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        params = {
            "category": "linear",
            "symbol": bybit_symbol_raw,
            "stopLoss": str(sl_price),
            "positionIdx": 0,
        }
        resp = exchange.private_post_v5_position_trading_stop(params)
        ret = resp.get("retCode") if isinstance(resp, dict) else None
        try:
            ret_i = int(str(ret)) if ret is not None else None
        except Exception:
            ret_i = None
        if ret_i in {0, 34040} or (isinstance(resp, dict) and str(resp.get("retMsg") or "").upper() == "OK"):
            logger.info(f"[OK] Bybit SL set | {bybit_symbol} SL={sl_price}")
            return
        logger.warning(f"[WARN] Failed to set Bybit SL: {resp}")
    except Exception as e:
        logger.warning(f"[WARN] Exception setting Bybit SL: {e}")


def _amount_to_precision(exchange, symbol: str, amount: float) -> float:
    try:
        s = exchange.amount_to_precision(symbol, amount)
        return float(s)
    except Exception:
        return float(amount)


def _price_to_precision(exchange, symbol: str, price: float) -> float:
    try:
        s = exchange.price_to_precision(symbol, price)
        return float(s)
    except Exception:
        return float(price)


def _direction_matches_position(direction: str, position: Dict[str, Any]) -> bool:
    side = str(position.get("side") or "").lower()  # long/short
    d = str(direction or "LONG").upper()
    if d == "LONG":
        return side == "long"
    return side == "short"


def _infer_position_missing_exit(exchange, bybit_symbol: str, *, entry_ts: float, direction: str) -> Dict[str, Any]:
    """Best-effort inference of why a position disappeared.

    We call Bybit v5 execution list and try to detect SL/TP-triggered closures.
    This should never raise; it is only used for journal/log enrichment.
    """

    default: Dict[str, Any] = {"reason": "position_missing", "exit_price": None, "detail": None}
    try:
        if not hasattr(exchange, "private_get_v5_execution_list"):
            return default

        bybit_symbol_raw = bybit_symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        start_ms = int(max(0, (float(entry_ts) - 180.0) * 1000.0))

        resp = exchange.private_get_v5_execution_list(
            {
                "category": "linear",
                "symbol": bybit_symbol_raw,
                "startTime": start_ms,
                "limit": 50,
            }
        )

        lst = None
        if isinstance(resp, dict):
            res = resp.get("result") or {}
            if isinstance(res, dict):
                lst = res.get("list")
        if not isinstance(lst, list) or not lst:
            return default

        want_close_side = "Sell" if str(direction).upper() == "LONG" else "Buy"
        entry_ms = int(float(entry_ts) * 1000.0)

        def _as_int(x: Any) -> int:
            try:
                return int(str(x))
            except Exception:
                return 0

        # newest first
        lst_sorted = sorted(lst, key=lambda x: _as_int((x or {}).get("execTime")), reverse=True)
        for ex in lst_sorted:
            if not isinstance(ex, dict):
                continue
            ex_time = _as_int(ex.get("execTime"))
            if ex_time and ex_time < entry_ms:
                # since we're iterating newest->oldest, once we're older than entry we can stop
                break

            side = str(ex.get("side") or "")
            if side != want_close_side:
                continue

            stop_ot = str(ex.get("stopOrderType") or "")
            reason = "position_closed_external"
            if "stoploss" in stop_ot.lower() or stop_ot == "StopLoss":
                reason = "sl_hit"
            elif "takeprofit" in stop_ot.lower() or stop_ot == "TakeProfit":
                reason = "tp_hit"

            exit_price = None
            try:
                exit_price = float(ex.get("execPrice") or 0.0) or None
            except Exception:
                exit_price = None

            detail = {
                "stopOrderType": stop_ot or None,
                "orderType": ex.get("orderType"),
                "execType": ex.get("execType"),
                "orderId": ex.get("orderId"),
                "execId": ex.get("execId"),
                "execTime": ex.get("execTime"),
            }
            return {"reason": reason, "exit_price": exit_price, "detail": detail}

        return default
    except Exception:
        return default


def _monitor_loop(
    bybit_symbol: str,
    direction: str,
    signal_tf: str,
    *,
    trade_id: str,
    signal_id: str,
    strategy: str,
    entry_ts: float,
    entry_price: float,
    qty: float,
    leverage: int,
    margin_usdt: float,
    sl_price: float,
) -> None:
    """Monitor an open position and close on HA reversal per user spec."""

    exchange = create_bybit_client()
    logger.info(f"[monitor] start symbol={bybit_symbol} dir={direction} signal_tf={signal_tf} trade_id={trade_id}")

    # Initial monitoring timeframe:
    # - If signal TF is 15m, monitor 5m from start to end.
    # - Else monitor 15m first.
    monitor_tf = "5m" if signal_tf == "15m" else "15m"

    doji_seen_at: Optional[float] = None

    while True:
        try:
            pos = _fetch_open_position(exchange, bybit_symbol)
            if not pos:
                # Position closed externally (SL/Manual/Other monitor). Log best-effort exit.
                inferred = _infer_position_missing_exit(exchange, bybit_symbol, entry_ts=entry_ts, direction=direction)
                try:
                    last = exchange.fetch_ticker(bybit_symbol)
                    exit_price = float(last.get("last") or 0.0) or None
                except Exception:
                    exit_price = None

                if inferred.get("exit_price"):
                    exit_price = inferred.get("exit_price")

                exit_reason = str(inferred.get("reason") or "position_missing")
                exit_reason_detail = inferred.get("detail")

                pnl_pct = None
                if exit_price and entry_price:
                    if str(direction).upper() == "LONG":
                        pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
                    else:
                        pnl_pct = ((entry_price - exit_price) / entry_price) * 100.0

                append_trade_journal(
                    {
                        "event": "exit",
                        "mode": "live",
                        "strategy": strategy,
                        "trade_id": trade_id,
                        "signal_id": signal_id,
                        "symbol": bybit_symbol,
                        "timeframe": signal_tf,
                        "direction": str(direction).upper(),
                        "leverage": leverage,
                        "margin_usdt": margin_usdt,
                        "qty": qty,
                        "entry_price": entry_price,
                        "sl_price": sl_price,
                        "exit_price": exit_price,
                        "duration_sec": int(max(0.0, time.time() - entry_ts)),
                        "pnl_pct": pnl_pct,
                        "exit_status": "closed",
                        "exit_reason": exit_reason,
                        "exit_reason_detail": exit_reason_detail,
                    }
                )

                logger.info(f"[monitor] no open position -> stop ({bybit_symbol})")
                return

            ha = _last_closed_ha(exchange, bybit_symbol, timeframe=monitor_tf, candles_limit=30)
            if not ha:
                time.sleep(MONITOR_POLL_SECONDS)
                continue

            # If monitoring 5m and we see doji -> close immediately
            if monitor_tf == "5m" and bool(ha.get("is_doji")):
                logger.info(f"[monitor] 5m doji -> close ({bybit_symbol})")
                close_order = _close_position_market(exchange, bybit_symbol, pos)
                try:
                    ticker = exchange.fetch_ticker(bybit_symbol)
                    exit_price = float(ticker.get("last") or 0.0) or None
                except Exception:
                    exit_price = None

                pnl_pct = None
                if exit_price and entry_price:
                    if str(direction).upper() == "LONG":
                        pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
                    else:
                        pnl_pct = ((entry_price - exit_price) / entry_price) * 100.0

                append_trade_journal(
                    {
                        "event": "exit",
                        "mode": "live",
                        "strategy": strategy,
                        "trade_id": trade_id,
                        "signal_id": signal_id,
                        "symbol": bybit_symbol,
                        "timeframe": signal_tf,
                        "direction": str(direction).upper(),
                        "leverage": leverage,
                        "margin_usdt": margin_usdt,
                        "qty": qty,
                        "entry_price": entry_price,
                        "sl_price": sl_price,
                        "exit_price": exit_price,
                        "exit_order_id": (close_order.get("id") if isinstance(close_order, dict) else ""),
                        "duration_sec": int(max(0.0, time.time() - entry_ts)),
                        "pnl_pct": pnl_pct,
                        "exit_status": "closed",
                        "exit_reason": "ha_5m_doji",
                    }
                )
                return

            # If opposite candle -> close
            if _is_opposite_or_doji(ha_candle=ha, direction=direction):
                if monitor_tf == "15m" and bool(ha.get("is_doji")):
                    # Special rule: 15m doji => after 5 minutes check 5m
                    if doji_seen_at is None:
                        doji_seen_at = time.time()
                        logger.info(f"[monitor] 15m doji detected -> will confirm on 5m in {DOJI_CONFIRM_DELAY_SECONDS}s")
                    else:
                        if time.time() - doji_seen_at >= DOJI_CONFIRM_DELAY_SECONDS:
                            ha5 = _last_closed_ha(exchange, bybit_symbol, timeframe="5m", candles_limit=60)
                            if not ha5:
                                time.sleep(MONITOR_POLL_SECONDS)
                                continue

                            if _is_opposite_or_doji(ha_candle=ha5, direction=direction):
                                logger.info(f"[monitor] 15m doji confirm: 5m opposite/doji -> close ({bybit_symbol})")
                                close_order = _close_position_market(exchange, bybit_symbol, pos)
                                try:
                                    ticker = exchange.fetch_ticker(bybit_symbol)
                                    exit_price = float(ticker.get("last") or 0.0) or None
                                except Exception:
                                    exit_price = None

                                pnl_pct = None
                                if exit_price and entry_price:
                                    if str(direction).upper() == "LONG":
                                        pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
                                    else:
                                        pnl_pct = ((entry_price - exit_price) / entry_price) * 100.0

                                append_trade_journal(
                                    {
                                        "event": "exit",
                                        "mode": "live",
                                        "strategy": strategy,
                                        "trade_id": trade_id,
                                        "signal_id": signal_id,
                                        "symbol": bybit_symbol,
                                        "timeframe": signal_tf,
                                        "direction": str(direction).upper(),
                                        "leverage": leverage,
                                        "margin_usdt": margin_usdt,
                                        "qty": qty,
                                        "entry_price": entry_price,
                                        "sl_price": sl_price,
                                        "exit_price": exit_price,
                                        "exit_order_id": (close_order.get("id") if isinstance(close_order, dict) else ""),
                                        "duration_sec": int(max(0.0, time.time() - entry_ts)),
                                        "pnl_pct": pnl_pct,
                                        "exit_status": "closed",
                                        "exit_reason": "ha_15m_doji_confirm_5m",
                                    }
                                )
                                return

                            # price returned to trend -> switch monitoring to 5m permanently
                            logger.info(f"[monitor] 15m doji confirm: 5m back to trend -> switch monitor to 5m ({bybit_symbol})")
                            monitor_tf = "5m"
                            doji_seen_at = None
                else:
                    logger.info(f"[monitor] opposite candle on {monitor_tf} -> close ({bybit_symbol})")
                    close_order = _close_position_market(exchange, bybit_symbol, pos)
                    try:
                        ticker = exchange.fetch_ticker(bybit_symbol)
                        exit_price = float(ticker.get("last") or 0.0) or None
                    except Exception:
                        exit_price = None

                    pnl_pct = None
                    if exit_price and entry_price:
                        if str(direction).upper() == "LONG":
                            pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
                        else:
                            pnl_pct = ((entry_price - exit_price) / entry_price) * 100.0

                    append_trade_journal(
                        {
                            "event": "exit",
                            "mode": "live",
                            "strategy": strategy,
                            "trade_id": trade_id,
                            "signal_id": signal_id,
                            "symbol": bybit_symbol,
                            "timeframe": signal_tf,
                            "direction": str(direction).upper(),
                            "leverage": leverage,
                            "margin_usdt": margin_usdt,
                            "qty": qty,
                            "entry_price": entry_price,
                            "sl_price": sl_price,
                            "exit_price": exit_price,
                            "exit_order_id": (close_order.get("id") if isinstance(close_order, dict) else ""),
                            "duration_sec": int(max(0.0, time.time() - entry_ts)),
                            "pnl_pct": pnl_pct,
                            "exit_status": "closed",
                            "exit_reason": f"ha_opposite_{monitor_tf}",
                        }
                    )
                    return
            else:
                # Reset doji state if 15m goes back to normal direction before confirm time.
                if doji_seen_at is not None and monitor_tf == "15m":
                    doji_seen_at = None

            time.sleep(MONITOR_POLL_SECONDS)
        except Exception as e:
            logger.warning(f"[monitor] error {bybit_symbol}: {e}")
            time.sleep(MONITOR_POLL_SECONDS)


def _start_monitor(
    bybit_symbol: str,
    direction: str,
    signal_tf: str,
    *,
    trade_id: str,
    signal_id: str,
    strategy: str,
    entry_ts: float,
    entry_price: float,
    qty: float,
    leverage: int,
    margin_usdt: float,
    sl_price: float,
) -> None:
    with _MONITOR_LOCK:
        if bybit_symbol in _MONITOR_THREADS and _MONITOR_THREADS[bybit_symbol].is_alive():
            return
        t = threading.Thread(
            target=_monitor_loop,
            args=(bybit_symbol, direction, signal_tf),
            kwargs={
                "trade_id": trade_id,
                "signal_id": signal_id,
                "strategy": strategy,
                "entry_ts": entry_ts,
                "entry_price": entry_price,
                "qty": qty,
                "leverage": leverage,
                "margin_usdt": margin_usdt,
                "sl_price": sl_price,
            },
            daemon=True,
        )
        _MONITOR_THREADS[bybit_symbol] = t
        t.start()


def handle_tv_ha_webhook(data: Dict[str, Any], enable_live_trading: bool) -> Dict[str, Any]:
    """Main entrypoint for /tv-ha-webhook."""

    ts_received = time.time()

    # Optional gating: if TradingView sends an explicit event type,
    # only accept entry signals.
    event_raw = data.get("event")
    if event_raw is not None:
        event = str(event_raw).strip().lower()
        if event and event != "entry":
            return {"status": "ignored", "reason": "non_entry_event", "event": event_raw}

    symbol_raw = data.get("symbol")
    direction_raw = data.get("direction") or "LONG"
    timeframe_raw = data.get("timeframe")
    leverage_raw = data.get("leverage", 3)

    signal_id = str(data.get("signal_id") or data.get("id") or "").strip() or str(int(ts_received * 1000))

    symbol = normalize_symbol(str(symbol_raw or ""))
    if not symbol:
        return {"status": "ignored", "reason": "invalid_symbol", "symbol_raw": symbol_raw}

    d0 = str(direction_raw).strip().lower()
    if d0 in {"buy", "long"}:
        direction = "LONG"
    elif d0 in {"sell", "short"}:
        direction = "SHORT"
    else:
        direction = str(direction_raw).upper().strip()

    if direction not in {"LONG", "SHORT"}:
        return {
            "status": "ignored",
            "reason": "invalid_direction",
            "direction": direction_raw,
            "hint": "use LONG/SHORT or buy/sell",
        }

    tf = _parse_timeframe(timeframe_raw)
    if not tf:
        return {"status": "ignored", "reason": "invalid_timeframe", "timeframe": timeframe_raw}

    if leverage_raw is None:
        leverage_raw = 3
    try:
        leverage = int(str(leverage_raw).strip())
    except Exception:
        return {"status": "ignored", "reason": "invalid_leverage", "leverage": leverage_raw}

    if leverage < MIN_LEVERAGE or leverage > MAX_LEVERAGE:
        return {
            "status": "ignored",
            "reason": "leverage_out_of_range",
            "leverage": leverage,
            "min": MIN_LEVERAGE,
            "max": MAX_LEVERAGE,
        }

    exchange = create_bybit_client()
    bybit_symbol = _to_bybit_linear_symbol(symbol)

    # Validate symbol exists on Bybit markets.
    if not _symbol_exists_on_bybit(exchange, bybit_symbol):
        return {"status": "ignored", "reason": "unsupported_symbol_on_bybit", "symbol": symbol, "bybit_symbol": bybit_symbol}

    direction_payload = direction
    direction_inferred: Optional[str] = None
    direction_source_used = "payload"
    if TV_HA_DIRECTION_SOURCE in {"candle", "ha", "ha_candle", "signal_ha", "auto"}:
        direction_inferred = _infer_direction_from_signal_ha(exchange, bybit_symbol, tf)
        if not direction_inferred:
            return {
                "status": "ignored",
                "reason": "cannot_infer_direction_from_signal_candle",
                "symbol": symbol,
                "timeframe": tf,
                "direction_payload": direction_payload,
                "direction_source": TV_HA_DIRECTION_SOURCE,
            }
        direction = direction_inferred
        direction_source_used = "signal_ha"
        if direction_payload != direction_inferred:
            logger.warning(
                f"Direction override for {symbol} tf={tf}: payload={direction_payload} -> inferred={direction_inferred}"
            )

    sig = TvHaSignal(
        symbol=symbol,
        direction=direction,
        timeframe=tf,
        leverage=leverage,
        signal_id=signal_id,
        ts_received=ts_received,
    )

    # Enforce max open positions globally.
    try:
        open_count = 0
        if hasattr(exchange, "fetch_positions"):
            positions = exchange.fetch_positions()
            for p in positions or []:
                try:
                    if abs(float(p.get("contracts") or 0.0)) > 0:
                        open_count += 1
                except Exception:
                    continue
        if open_count >= TV_HA_MAX_OPEN_POSITIONS:
            return {
                "status": "ignored",
                "reason": "max_positions_reached",
                "open_positions": open_count,
                "max_open_positions": TV_HA_MAX_OPEN_POSITIONS,
            }
    except Exception as e:
        logger.warning(f"max open positions check failed: {e}")

    # If position already open for this symbol: same direction => ignore; opposite => close.
    pos = _fetch_open_position(exchange, bybit_symbol)
    if pos:
        if _direction_matches_position(sig.direction, pos):
            return {"status": "ignored", "reason": "position_already_open_same_direction", "symbol": sig.symbol}

        close_res = _close_position_market(exchange, bybit_symbol, pos)
        logger.info(f"Closed opposite position for {bybit_symbol}: {close_res}")

    # Wait for HA alignment up to 60 minutes.
    deadline = ts_received + SIGNAL_EXPIRE_MINUTES * 60

    required_tfs = {"5m", "15m"}
    if sig.timeframe != "15m":
        required_tfs.add(sig.timeframe)

    while time.time() < deadline:
        # If 3 positions are open now, drop immediately (no queue).
        try:
            open_count = 0
            if hasattr(exchange, "fetch_positions"):
                positions = exchange.fetch_positions()
                for p in positions or []:
                    try:
                        if abs(float(p.get("contracts") or 0.0)) > 0:
                            open_count += 1
                    except Exception:
                        continue
            if open_count >= TV_HA_MAX_OPEN_POSITIONS:
                return {
                    "status": "ignored",
                    "reason": "max_positions_reached",
                    "open_positions": open_count,
                    "max_open_positions": TV_HA_MAX_OPEN_POSITIONS,
                }
        except Exception:
            pass

        ok_all = True
        debug: Dict[str, Any] = {}

        for tf_req in sorted(required_tfs):
            # Spec: 5m needs last 10 candles; others last 5.
            need = 10 if tf_req == "5m" else 5
            ha = _last_closed_ha(exchange, bybit_symbol, timeframe=tf_req, candles_limit=max(need * 3, 60) if tf_req == "45m" else 60)
            if not ha:
                ok_all = False
                debug[tf_req] = {"ok": False, "reason": "no_ha"}
                continue

            favorable = _is_favorable_for_entry(ha, sig.direction)
            debug[tf_req] = {
                "ok": bool(favorable),
                "is_green": bool(ha.get("is_green")),
                "is_red": bool(ha.get("is_red")),
                "is_doji": bool(ha.get("is_doji")),
            }
            if not favorable:
                ok_all = False

        if not ok_all:
            time.sleep(ALIGN_POLL_SECONDS)
            continue

        # Alignment satisfied -> enter trade
        snap = fetch_usdt_balance_snapshot()
        free = float(snap.get("free") or 0.0)
        margin_usdt = max(0.0, free * MARGIN_PCT)
        if margin_usdt < MIN_MARGIN_USDT:
            return {"status": "ignored", "reason": "insufficient_free_usdt", "free_usdt": free, "margin_usdt": margin_usdt}

        ticker = exchange.fetch_ticker(bybit_symbol)
        entry_price = float(ticker.get("last") or 0.0)
        if entry_price <= 0:
            return {"status": "error", "error": "no_last_price"}

        # Compute SL based on last CLOSED HA candle from signal timeframe (or 15m when signal_tf=15m).
        sl_tf = sig.timeframe
        ha_sig = _last_closed_ha(exchange, bybit_symbol, timeframe=sl_tf, candles_limit=80)
        if not ha_sig:
            return {"status": "error", "error": "cannot_compute_sl"}

        buf = 0.001  # 0.1%
        if sig.direction == "LONG":
            wick_raw = ha_sig.get("low")
            if wick_raw is None:
                return {"status": "error", "error": "cannot_compute_sl_missing_low"}
            wick = float(wick_raw)
            sl_price = wick * (1.0 - buf)
            side = "buy"
        else:
            wick_raw = ha_sig.get("high")
            if wick_raw is None:
                return {"status": "error", "error": "cannot_compute_sl_missing_high"}
            wick = float(wick_raw)
            sl_price = wick * (1.0 + buf)
            side = "sell"

        sl_price = _price_to_precision(exchange, bybit_symbol, sl_price)

        notional = margin_usdt * float(sig.leverage)
        qty = notional / entry_price
        qty = _amount_to_precision(exchange, bybit_symbol, qty)
        if qty <= 0:
            return {"status": "error", "error": "qty_rounding_to_zero", "qty": qty}

        trade_id = _new_trade_id()
        strategy = "tv_ha_align"

        if not enable_live_trading:
            append_trade_journal(
                {
                    "event": "entry",
                    "mode": "dry_run",
                    "strategy": strategy,
                    "trade_id": trade_id,
                    "signal_id": sig.signal_id,
                    "symbol": bybit_symbol,
                    "timeframe": sig.timeframe,
                    "direction": sig.direction,
                    "side": side,
                    "leverage": sig.leverage,
                    "margin_usdt": margin_usdt,
                    "qty": qty,
                    "entry_price": entry_price,
                    "sl_price": sl_price,
                    "order_id": "",
                }
            )
            return {
                "status": "dry_run",
                "reason": "live_trading_disabled",
                "signal": sig.__dict__,
                "bybit_symbol": bybit_symbol,
                "direction_payload": direction_payload,
                "direction_inferred": direction_inferred,
                "direction_source_used": direction_source_used,
                "entry_price": entry_price,
                "margin_usdt": margin_usdt,
                "leverage": sig.leverage,
                "qty": qty,
                "sl_price": sl_price,
                "trade_id": trade_id,
                "alignment": debug,
            }

        _set_isolated_margin(exchange, bybit_symbol)
        _set_leverage(exchange, bybit_symbol, sig.leverage)

        try:
            order = exchange.create_order(symbol=bybit_symbol, type="market", side=side, amount=qty)
        except Exception as e:
            return {"status": "error", "error": f"order_failed: {e}"}

        order_id = order.get("id") if isinstance(order, dict) else ""
        append_trade_journal(
            {
                "event": "entry",
                "mode": "live",
                "strategy": strategy,
                "trade_id": trade_id,
                "signal_id": sig.signal_id,
                "symbol": bybit_symbol,
                "timeframe": sig.timeframe,
                "direction": sig.direction,
                "side": side,
                "leverage": sig.leverage,
                "margin_usdt": margin_usdt,
                "qty": qty,
                "entry_price": entry_price,
                "sl_price": sl_price,
                "order_id": order_id,
            }
        )

        _set_stop_loss(exchange, bybit_symbol, sl_price)

        _start_monitor(
            bybit_symbol,
            sig.direction,
            sig.timeframe,
            trade_id=trade_id,
            signal_id=sig.signal_id,
            strategy=strategy,
            entry_ts=time.time(),
            entry_price=entry_price,
            qty=qty,
            leverage=sig.leverage,
            margin_usdt=margin_usdt,
            sl_price=sl_price,
        )

        return {
            "status": "sent",
            "signal": sig.__dict__,
            "bybit_symbol": bybit_symbol,
            "direction_payload": direction_payload,
            "direction_inferred": direction_inferred,
            "direction_source_used": direction_source_used,
            "entry_price": entry_price,
            "margin_usdt": margin_usdt,
            "leverage": sig.leverage,
            "qty": qty,
            "sl_price": sl_price,
            "trade_id": trade_id,
            "order": order,
            "alignment": debug,
        }

    return {
        "status": "ignored",
        "reason": "signal_expired",
        "signal_id": sig.signal_id,
        "expires_minutes": SIGNAL_EXPIRE_MINUTES,
        "direction_payload": direction_payload,
        "direction_inferred": direction_inferred,
        "direction_source_used": direction_source_used,
    }
