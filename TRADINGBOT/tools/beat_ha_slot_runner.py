from __future__ import annotations

import argparse
import logging
import os
import pathlib
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from pathlib import Path

_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from logging_config import setup_logging

setup_logging()
logger = logging.getLogger("czajnik")

_INSTANCE_LOCK_FH = None
_INSTANCE_MUTEX_HANDLE = None


def _acquire_single_instance_lock(lock_name: str) -> bool:
    """Ensure only one runner instance is active.

    On Windows this uses msvcrt byte-range locking; on Unix it uses fcntl.
    """
    global _INSTANCE_LOCK_FH
    global _INSTANCE_MUTEX_HANDLE
    try:
        if os.name == "nt":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            CreateMutexW = kernel32.CreateMutexW
            CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            CreateMutexW.restype = ctypes.c_void_p

            CloseHandle = kernel32.CloseHandle
            CloseHandle.argtypes = [ctypes.c_void_p]
            CloseHandle.restype = ctypes.c_bool

            name = "Local\\TRADINGBOT_CZAJNIK_LOCK"
            handle = CreateMutexW(None, True, name)
            if not handle:
                return False
            already_exists = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
            if already_exists:
                try:
                    CloseHandle(handle)
                except Exception:
                    pass
                return False
            _INSTANCE_MUTEX_HANDLE = handle
            return True

        # Non-Windows fallback: file lock
        bot_dir = Path(__file__).resolve().parent.parent
        logs_dir = bot_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        lock_path = logs_dir / lock_name

        fh = open(lock_path, "a+", encoding="utf-8")
        import fcntl  # type: ignore

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write(f"pid={os.getpid()} start={time.time()}\n")
        fh.flush()
        _INSTANCE_LOCK_FH = fh
        return True
    except Exception:
        try:
            if _INSTANCE_LOCK_FH:
                _INSTANCE_LOCK_FH.close()
        except Exception:
            pass
        _INSTANCE_LOCK_FH = None
        _INSTANCE_MUTEX_HANDLE = None
        return False

from account_info import create_bybit_client, fetch_usdt_balance_snapshot
from bybit_trade_executor import _to_bybit_linear_symbol
from strategies.kameleon import KameleonStrategy
from trade_journal import append_event as append_trade_journal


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


@dataclass(frozen=True)
class SlotConfig:
    symbol: str
    signal_tf: str
    fast_tf: str
    slow_tf: str
    stabilize_tf: str
    poll_seconds: float
    monitor_poll_seconds: float
    leverage: int
    margin_pct: float
    min_margin_usdt: float
    sl_buffer_pct: float
    max_global_open_positions: int


_MONITOR_LOCK = threading.Lock()
_MONITOR_THREADS: Dict[str, threading.Thread] = {}


def _new_trade_id() -> str:
    return uuid.uuid4().hex


def _now_ms() -> int:
    return int(time.time() * 1000)


def _drop_incomplete_ohlcv(ohlcv: List[list], tf_ms: int) -> List[list]:
    if not ohlcv:
        return []
    now_ms = _now_ms()
    last = ohlcv[-1]
    try:
        ts = int(last[0])
    except Exception:
        return ohlcv
    # If last candle is still forming, drop it.
    if ts + tf_ms > now_ms:
        return ohlcv[:-1]
    return ohlcv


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


def _last_closed_ha(exchange, bybit_symbol: str, tf: str, *, candles_limit: int = 200) -> Optional[dict]:
    tf = tf.strip().lower()
    if tf not in _TIMEFRAME_MS:
        raise ValueError(f"Unsupported timeframe: {tf}")

    raw = exchange.fetch_ohlcv(bybit_symbol, timeframe=("1h" if tf == "60m" else tf), limit=candles_limit)
    raw = _drop_incomplete_ohlcv(raw or [], _TIMEFRAME_MS[tf])
    if not raw:
        return None

    k = KameleonStrategy(timeframe=("1h" if tf == "60m" else tf))
    ha = k._convert_to_heikin_ashi(_ohlcv_to_dicts(raw))
    if not ha:
        return None
    return ha[-1]


def _is_favorable_for_entry(ha: dict, direction: str) -> bool:
    if not ha or bool(ha.get("is_doji")):
        return False
    if direction == "LONG":
        return bool(ha.get("is_green"))
    return bool(ha.get("is_red"))


def _is_opposite_or_doji(ha: dict, direction: str) -> bool:
    if not ha:
        return False
    if bool(ha.get("is_doji")):
        return True
    if direction == "LONG":
        return bool(ha.get("is_red"))
    return bool(ha.get("is_green"))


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


def _set_isolated_margin(exchange, bybit_symbol: str) -> None:
    try:
        # Bybit v5 set margin mode
        exchange.private_post_v5_position_switch_margin_mode(
            {
                "category": "linear",
                "symbol": bybit_symbol.replace("/USDT:USDT", "USDT"),
                "tradeMode": 1,  # 0=cross, 1=isolated
            }
        )
    except Exception:
        # Best-effort
        return


def _set_leverage(exchange, bybit_symbol: str, leverage: int) -> None:
    try:
        lev = int(leverage)
        if lev <= 0:
            return
        exchange.set_leverage(lev, bybit_symbol)
    except Exception as e:
        msg = str(e).lower()
        if "not modified" in msg:
            return
        logger.warning(f"[beat_slot] leverage set failed: {e}")


def _set_stop_loss(exchange, bybit_symbol: str, sl_price: float) -> None:
    try:
        params = {
            "category": "linear",
            "symbol": bybit_symbol.replace("/USDT:USDT", "USDT"),
            "stopLoss": str(sl_price),
            "slTriggerBy": "LastPrice",
        }
        resp = exchange.private_post_v5_position_trading_stop(params)
        ret = resp.get("retCode") if isinstance(resp, dict) else None
        try:
            ret_i = int(ret)
        except Exception:
            ret_i = None
        if ret_i in {0, 34040} or (isinstance(resp, dict) and str(resp.get("retMsg") or "").upper() == "OK"):
            logger.info(f"[beat_slot] [OK] Bybit SL set | {bybit_symbol} SL={sl_price}")
            return
        logger.warning(f"[beat_slot] [WARN] Failed to set Bybit SL: {resp}")
    except Exception as e:
        logger.warning(f"[beat_slot] [WARN] Exception setting Bybit SL: {e}")


def _fetch_open_position(exchange, bybit_symbol: str) -> Optional[dict]:
    try:
        if not hasattr(exchange, "fetch_positions"):
            return None
        positions = exchange.fetch_positions() or []
        for p in positions:
            try:
                sym = str(p.get("symbol") or "")
                contracts = abs(float(p.get("contracts") or 0.0))
                if contracts <= 0:
                    continue
                if sym == bybit_symbol:
                    return p
            except Exception:
                continue
    except Exception:
        return None
    return None


def _infer_position_missing_exit(exchange, bybit_symbol: str, *, entry_ts: float, direction: str) -> Dict[str, Any]:
    """Best-effort inference of why a position disappeared (SL/TP/manual).

    Uses Bybit v5 execution list if available. Never raises.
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

        lst_sorted = sorted(lst, key=lambda x: _as_int((x or {}).get("execTime")), reverse=True)
        for ex in lst_sorted:
            if not isinstance(ex, dict):
                continue
            ex_time = _as_int(ex.get("execTime"))
            if ex_time and ex_time < entry_ms:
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


def _count_open_positions(exchange) -> int:
    try:
        if not hasattr(exchange, "fetch_positions"):
            return 0
        positions = exchange.fetch_positions() or []
        count = 0
        for p in positions:
            try:
                if abs(float(p.get("contracts") or 0.0)) > 0:
                    count += 1
            except Exception:
                continue
        return count
    except Exception:
        return 0


def _close_position_market(exchange, bybit_symbol: str, position: dict) -> Dict[str, Any]:
    side = str(position.get("side") or "").lower()
    size = float(position.get("contracts") or 0.0)
    if size <= 0:
        return {"status": "skipped", "reason": "no_contracts"}

    close_side = "sell" if side == "long" else "buy"
    try:
        return exchange.create_order(
            symbol=bybit_symbol,
            type="market",
            side=close_side,
            amount=size,
            params={"reduceOnly": True},
        )
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _start_monitor(
    *,
    cfg: SlotConfig,
    bybit_symbol: str,
    direction: str,
    trade_id: str,
    entry_ts: float,
    entry_price: float,
    qty: float,
    sl_price: float,
) -> None:
    with _MONITOR_LOCK:
        if bybit_symbol in _MONITOR_THREADS and _MONITOR_THREADS[bybit_symbol].is_alive():
            return

        t = threading.Thread(
            target=_monitor_loop,
            kwargs={
                "cfg": cfg,
                "bybit_symbol": bybit_symbol,
                "direction": direction,
                "trade_id": trade_id,
                "entry_ts": entry_ts,
                "entry_price": entry_price,
                "qty": qty,
                "sl_price": sl_price,
            },
            daemon=True,
        )
        _MONITOR_THREADS[bybit_symbol] = t
        t.start()


def _monitor_loop(
    *,
    cfg: SlotConfig,
    bybit_symbol: str,
    direction: str,
    trade_id: str,
    entry_ts: float,
    entry_price: float,
    qty: float,
    sl_price: float,
) -> None:
    exchange = create_bybit_client()
    strategy = "czajnik"

    # Spec: exit is evaluated on the 1m candle.
    monitor_tf = cfg.signal_tf
    logger.info(f"[beat_slot][monitor] start symbol={bybit_symbol} dir={direction} monitor_tf={monitor_tf} trade_id={trade_id}")

    while True:
        try:
            pos = _fetch_open_position(exchange, bybit_symbol)
            if not pos:
                # closed externally (e.g., SL)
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
                    if direction == "LONG":
                        pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
                    else:
                        pnl_pct = ((entry_price - exit_price) / entry_price) * 100.0

                append_trade_journal(
                    {
                        "event": "exit",
                        "mode": "live",
                        "strategy": strategy,
                        "trade_id": trade_id,
                        "symbol": bybit_symbol,
                        "timeframe": cfg.signal_tf,
                        "direction": direction,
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

                logger.info(f"[beat_slot][monitor] no open position -> stop ({bybit_symbol})")
                return

            ha = _last_closed_ha(exchange, bybit_symbol, monitor_tf, candles_limit=60)
            if not ha:
                time.sleep(cfg.monitor_poll_seconds)
                continue

            if _is_opposite_or_doji(ha, direction):
                logger.info(f"[beat_slot][monitor] opposite/doji on {monitor_tf} -> close ({bybit_symbol})")
                close_order = _close_position_market(exchange, bybit_symbol, pos)
                try:
                    ticker = exchange.fetch_ticker(bybit_symbol)
                    exit_price = float(ticker.get("last") or 0.0) or None
                except Exception:
                    exit_price = None

                pnl_pct = None
                if exit_price and entry_price:
                    if direction == "LONG":
                        pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
                    else:
                        pnl_pct = ((entry_price - exit_price) / entry_price) * 100.0

                append_trade_journal(
                    {
                        "event": "exit",
                        "mode": "live",
                        "strategy": strategy,
                        "trade_id": trade_id,
                        "symbol": bybit_symbol,
                        "timeframe": cfg.signal_tf,
                        "direction": direction,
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

            time.sleep(cfg.monitor_poll_seconds)
        except Exception as e:
            logger.warning(f"[beat_slot][monitor] error {bybit_symbol}: {e}")
            time.sleep(cfg.monitor_poll_seconds)


def _infer_direction_from_signal(exchange, bybit_symbol: str, signal_tf: str) -> Optional[str]:
    ha = _last_closed_ha(exchange, bybit_symbol, signal_tf, candles_limit=120)
    if not ha:
        return None
    if bool(ha.get("is_doji")):
        return None
    if bool(ha.get("is_green")):
        return "LONG"
    if bool(ha.get("is_red")):
        return "SHORT"
    return None


def _fmt_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def run_loop(cfg: SlotConfig, *, enable_live_trading: bool) -> int:
    exchange = create_bybit_client()
    bybit_symbol = _to_bybit_linear_symbol(cfg.symbol)

    last_seen_signal_ts: Optional[int] = None

    logger.info(
        "[beat_slot] start | symbol=%s | signal_tf=%s fast_tf=%s slow_tf=%s stabilize_tf=%s | poll=%.1fs | live=%s | max_global_open_positions=%s",
        bybit_symbol,
        cfg.signal_tf,
        cfg.fast_tf,
        cfg.slow_tf,
        cfg.stabilize_tf,
        cfg.poll_seconds,
        int(bool(enable_live_trading)),
        cfg.max_global_open_positions,
    )

    while True:
        try:
            # Enforce global position cap to keep the reserved slot idea intact.
            open_count = _count_open_positions(exchange)
            if open_count >= cfg.max_global_open_positions:
                time.sleep(cfg.poll_seconds)
                continue

            # If already in BEAT position: ensure monitor is running and idle.
            pos = _fetch_open_position(exchange, bybit_symbol)
            if pos:
                time.sleep(cfg.poll_seconds)
                continue

            # Infer direction from last closed HA on signal TF.
            direction = _infer_direction_from_signal(exchange, bybit_symbol, cfg.signal_tf)
            if not direction:
                time.sleep(cfg.poll_seconds)
                continue

            # Deduplicate per signal candle timestamp (avoid multiple entries on same closed candle).
            ha_sig = _last_closed_ha(exchange, bybit_symbol, cfg.signal_tf, candles_limit=120)
            sig_ts = int(ha_sig.get("timestamp") or 0) if ha_sig else 0
            if sig_ts and last_seen_signal_ts == sig_ts:
                time.sleep(cfg.poll_seconds)
                continue

            # Spec: alignment is only required versus stabilize_tf (default 15m).
            ha_stab = _last_closed_ha(exchange, bybit_symbol, cfg.stabilize_tf, candles_limit=120)

            if not (ha_stab and ha_sig):
                time.sleep(cfg.poll_seconds)
                continue

            if not (
                _is_favorable_for_entry(ha_sig, direction)
                and _is_favorable_for_entry(ha_stab, direction)
            ):
                time.sleep(cfg.poll_seconds)
                continue

            # We have an entry signal.
            last_seen_signal_ts = sig_ts or last_seen_signal_ts

            snap = fetch_usdt_balance_snapshot() or {}
            free = float(snap.get("free") or 0.0)
            margin_usdt = max(0.0, free * float(cfg.margin_pct))
            if margin_usdt < cfg.min_margin_usdt:
                logger.warning(
                    "[beat_slot] insufficient free margin | free=%.4f margin_usdt=%.4f min=%.4f",
                    free,
                    margin_usdt,
                    cfg.min_margin_usdt,
                )
                time.sleep(cfg.poll_seconds)
                continue

            ticker = exchange.fetch_ticker(bybit_symbol)
            entry_price = float(ticker.get("last") or 0.0)
            if entry_price <= 0:
                time.sleep(cfg.poll_seconds)
                continue

            buf = float(cfg.sl_buffer_pct)
            if direction == "LONG":
                wick_raw = ha_sig.get("low")
                if wick_raw is None:
                    time.sleep(cfg.poll_seconds)
                    continue
                wick = float(wick_raw)
                sl_price = wick * (1.0 - buf)
                side = "buy"
            else:
                wick_raw = ha_sig.get("high")
                if wick_raw is None:
                    time.sleep(cfg.poll_seconds)
                    continue
                wick = float(wick_raw)
                sl_price = wick * (1.0 + buf)
                side = "sell"

            sl_price = _price_to_precision(exchange, bybit_symbol, sl_price)

            notional = margin_usdt * float(cfg.leverage)
            qty = notional / entry_price
            qty = _amount_to_precision(exchange, bybit_symbol, qty)
            if qty <= 0:
                time.sleep(cfg.poll_seconds)
                continue

            trade_id = _new_trade_id()
            strategy = "czajnik"

            if not enable_live_trading:
                append_trade_journal(
                    {
                        "event": "entry",
                        "mode": "dry_run",
                        "strategy": strategy,
                        "trade_id": trade_id,
                        "symbol": bybit_symbol,
                        "timeframe": cfg.signal_tf,
                        "direction": direction,
                        "side": side,
                        "leverage": cfg.leverage,
                        "margin_usdt": margin_usdt,
                        "qty": qty,
                        "entry_price": entry_price,
                        "sl_price": sl_price,
                        "order_id": "",
                    }
                )
                logger.info(
                    "[beat_slot] DRY_RUN entry | %s %s qty=%s entry=%s sl=%s | sig_ts=%s",
                    bybit_symbol,
                    direction,
                    qty,
                    entry_price,
                    sl_price,
                    sig_ts,
                )
                time.sleep(cfg.poll_seconds)
                continue

            _set_isolated_margin(exchange, bybit_symbol)
            _set_leverage(exchange, bybit_symbol, cfg.leverage)

            logger.info(
                "[beat_slot] LIVE entry | %s %s qty=%s entry=%s sl=%s | sig_ts=%s",
                bybit_symbol,
                direction,
                qty,
                entry_price,
                sl_price,
                sig_ts,
            )

            try:
                order = exchange.create_order(symbol=bybit_symbol, type="market", side=side, amount=qty)
            except Exception as e:
                logger.error(f"[beat_slot] order failed: {e}")
                time.sleep(cfg.poll_seconds)
                continue

            order_id = order.get("id") if isinstance(order, dict) else ""
            append_trade_journal(
                {
                    "event": "entry",
                    "mode": "live",
                    "strategy": strategy,
                    "trade_id": trade_id,
                    "symbol": bybit_symbol,
                    "timeframe": cfg.signal_tf,
                    "direction": direction,
                    "side": side,
                    "leverage": cfg.leverage,
                    "margin_usdt": margin_usdt,
                    "qty": qty,
                    "entry_price": entry_price,
                    "sl_price": sl_price,
                    "order_id": order_id,
                }
            )

            _set_stop_loss(exchange, bybit_symbol, sl_price)

            _start_monitor(
                cfg=cfg,
                bybit_symbol=bybit_symbol,
                direction=direction,
                trade_id=trade_id,
                entry_ts=time.time(),
                entry_price=entry_price,
                qty=qty,
                sl_price=sl_price,
            )

            # After placing an order, pause briefly to avoid immediate re-entry loops.
            time.sleep(max(cfg.poll_seconds, 5.0))
        except KeyboardInterrupt:
            logger.info("[beat_slot] stopped by user")
            return 0
        except Exception as e:
            logger.warning(f"[beat_slot] loop error: {e}")
            time.sleep(cfg.poll_seconds)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="BEAT reserved slot runner (HA 1m entry aligned with 15m; exits on 1m)"
    )
    p.add_argument("--symbol", default=os.getenv("BEAT_SLOT_SYMBOL", "BEAT/USDT:USDT"))
    p.add_argument("--live", action="store_true", help="Place real orders (requires ENABLE_LIVE_TRADING=1)")
    p.add_argument("--signal-tf", default=os.getenv("BEAT_SLOT_SIGNAL_TF", "1m"))
    p.add_argument("--fast-tf", default=os.getenv("BEAT_SLOT_FAST_TF", "1m"))
    p.add_argument("--slow-tf", default=os.getenv("BEAT_SLOT_SLOW_TF", "3m"))
    p.add_argument("--stabilize-tf", default=os.getenv("BEAT_SLOT_STABILIZE_TF", "15m"))
    p.add_argument("--poll-seconds", type=float, default=float(os.getenv("BEAT_SLOT_POLL_SECONDS", "10")))
    p.add_argument("--monitor-poll-seconds", type=float, default=float(os.getenv("BEAT_SLOT_MONITOR_POLL_SECONDS", "10")))
    p.add_argument("--leverage", type=int, default=int(float(os.getenv("BEAT_SLOT_LEVERAGE", "3"))))
    p.add_argument("--margin-pct", type=float, default=float(os.getenv("BEAT_SLOT_MARGIN_PCT", "0.30")))
    p.add_argument("--min-margin-usdt", type=float, default=float(os.getenv("BEAT_SLOT_MIN_MARGIN_USDT", "2")))
    p.add_argument("--sl-buffer-pct", type=float, default=float(os.getenv("BEAT_SLOT_SL_BUFFER_PCT", "0.001")))
    p.add_argument(
        "--max-global-open-positions",
        type=int,
        default=int(float(os.getenv("BEAT_SLOT_MAX_GLOBAL_OPEN_POSITIONS", "3"))),
        help="Do not open a new position if total open positions >= this number",
    )
    return p.parse_args()


def main() -> int:
    args = _parse_args()

    enable_live = bool(args.live)
    if enable_live:
        if str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip().lower() not in {"1", "true", "yes"}:
            logger.error("Refusing LIVE: set ENABLE_LIVE_TRADING=1 in env to confirm intent")
            return 2

    # Force: czajnik always trades with 3x leverage.
    if int(args.leverage) != 3:
        logger.warning("[czajnik] leverage override requested (%s) -> forcing 3x", args.leverage)

    cfg = SlotConfig(
        symbol=str(args.symbol),
        signal_tf=str(args.signal_tf).strip().lower(),
        fast_tf=str(args.fast_tf).strip().lower(),
        slow_tf=str(args.slow_tf).strip().lower(),
        stabilize_tf=str(args.stabilize_tf).strip().lower(),
        poll_seconds=float(args.poll_seconds),
        monitor_poll_seconds=float(args.monitor_poll_seconds),
        leverage=3,
        margin_pct=float(args.margin_pct),
        min_margin_usdt=float(args.min_margin_usdt),
        sl_buffer_pct=float(args.sl_buffer_pct),
        max_global_open_positions=int(args.max_global_open_positions),
    )

    for tf in (cfg.signal_tf, cfg.fast_tf, cfg.slow_tf, cfg.stabilize_tf):
        if tf not in _TIMEFRAME_MS:
            raise SystemExit(f"Unsupported TF: {tf}")

    if cfg.leverage <= 0:
        raise SystemExit("--leverage must be > 0")

    if not (0.0 < cfg.margin_pct <= 0.95):
        raise SystemExit("--margin-pct must be in (0, 0.95]")

    logger.info(
        "[beat_slot] config | symbol=%s signal_tf=%s fast_tf=%s slow_tf=%s stabilize_tf=%s leverage=%s margin_pct=%.3f sl_buf=%.4f",
        cfg.symbol,
        cfg.signal_tf,
        cfg.fast_tf,
        cfg.slow_tf,
        cfg.stabilize_tf,
        cfg.leverage,
        cfg.margin_pct,
        cfg.sl_buffer_pct,
    )

    return run_loop(cfg, enable_live_trading=enable_live)


if __name__ == "__main__":
    raise SystemExit(main())
