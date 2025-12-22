"""Entry zone watcher.

Consumes queued trade plans from ai_pending_entries.json and triggers execution
when price enters the requested zone / reaches the requested wait_for_price.

Designed to be run as a separate background process.
"""

import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

# Ensure repo root (TRADINGBOT/) is importable when running from tools/.
sys.path.append(str(Path(__file__).resolve().parents[1]))

from logging_config import setup_logging

setup_logging()
logger = logging.getLogger("entry_watcher")

from account_info import create_bybit_client
from bybit_trade_executor import send_order_from_plan
from bybit_trade_executor import _to_bybit_linear_symbol
from pending_entry_queue import list_pending, prune_expired, remove_item


ENABLE_LIVE_TRADING = str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip() in {"1", "true", "True", "YES", "yes"}
POLL_SECONDS = float(os.getenv("ENTRY_WATCHER_POLL_SECONDS", "5"))
MAX_OPEN_TRADES = int(os.getenv("MAX_OPEN_TRADES", "2"))
MAX_ITERATIONS = int(float(os.getenv("ENTRY_WATCHER_MAX_ITERATIONS", "0")))
LOG_EACH_CHECK = str(os.getenv("ENTRY_WATCHER_LOG_EACH_CHECK", "0")).strip().lower() in {"1", "true", "yes", "on"}


def _fetch_last_price(exchange, symbol: str) -> Optional[float]:
    try:
        ticker = exchange.fetch_ticker(symbol)
        return float(ticker.get("last"))
    except Exception as e:
        logger.warning(f"fetch_ticker failed for {symbol}: {e}")
        return None


def _fetch_ohlcv(exchange, symbol: str, timeframe: str, limit: int = 50):
    try:
        if not hasattr(exchange, "fetch_ohlcv"):
            return None
        return exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    except Exception as e:
        logger.warning(f"fetch_ohlcv failed for {symbol} tf={timeframe}: {e}")
        return None


def _heiken_ashi_colors(ohlcv_rows):
    """Return list of dicts with ts_open/ts_close/color for HA candles."""

    out = []
    if not ohlcv_rows:
        return out

    prev_ha_open = None
    prev_ha_close = None

    for row in ohlcv_rows:
        try:
            ts_open = int(row[0])
            o = float(row[1])
            h = float(row[2])
            l = float(row[3])
            c = float(row[4])
        except Exception:
            continue

        ha_close = (o + h + l + c) / 4.0
        if prev_ha_open is None or prev_ha_close is None:
            ha_open = (o + c) / 2.0
        else:
            ha_open = (prev_ha_open + prev_ha_close) / 2.0

        if ha_close > ha_open:
            color = "GREEN"
        elif ha_close < ha_open:
            color = "RED"
        else:
            color = "DOJI"

        out.append(
            {
                "ts_open": ts_open,
                "color": color,
                "ha_open": ha_open,
                "ha_close": ha_close,
            }
        )

        prev_ha_open = ha_open
        prev_ha_close = ha_close

    return out


def _is_favorable_ha(color: str, direction: str) -> bool:
    d = str(direction or "LONG").upper()
    c = str(color or "").upper()
    if c == "DOJI":
        return True  # spec: doji counts as direction change confirmation
    if d == "LONG":
        return c == "GREEN"
    return c == "RED"


def _ha_confirmed(exchange, symbol: str, direction: str, after_ts: float, timeframe: str = "5m") -> bool:
    """Confirm a post-signal Heiken Ashi color change on 5m.

    after_ts: unix seconds. We accept the first CLOSED HA candle after after_ts
    that is favorable (GREEN for LONG, RED for SHORT, DOJI for both).
    """

    try:
        after_ms = int(float(after_ts) * 1000.0)
    except Exception:
        return False

    bybit_symbol = _to_bybit_linear_symbol(symbol)
    ohlcv = _fetch_ohlcv(exchange, bybit_symbol, timeframe=timeframe, limit=50)
    if not ohlcv:
        return False

    try:
        tf_ms = 5 * 60 * 1000 if str(timeframe) == "5m" else 5 * 60 * 1000
    except Exception:
        tf_ms = 5 * 60 * 1000

    now_ms = int(time.time() * 1000)
    closed_cutoff_ms = now_ms - 1500  # small safety buffer

    ha = _heiken_ashi_colors(ohlcv)
    if not ha:
        return False

    # Find the last CLOSED candle at/before signal time to determine whether it was already favorable.
    pre_color = None
    for item in ha:
        ts_open = int(item["ts_open"])
        ts_close = ts_open + tf_ms
        if ts_close <= closed_cutoff_ms and ts_close <= after_ms:
            pre_color = item["color"]

    pre_favorable = _is_favorable_ha(pre_color, direction) if pre_color else False

    # Find the first CLOSED candle after the signal that is favorable.
    for item in ha:
        ts_open = int(item["ts_open"])
        ts_close = ts_open + tf_ms
        if ts_close > closed_cutoff_ms:
            continue
        if ts_close <= after_ms:
            continue

        post_color = item["color"]
        if not _is_favorable_ha(post_color, direction):
            continue

        # If the pre-signal candle was already favorable, we still require a post-signal CLOSED candle.
        # If it wasn't favorable, this candle implies a change.
        return True

    return False


def _reprice_plan_for_market_entry(plan: Dict[str, Any], direction: str, last_price: float) -> Dict[str, Any]:
    """Align plan values to a market entry executed at last_price."""

    try:
        direction_u = str(direction or "LONG").upper()
        sl_percent = float(plan.get("sl_percent"))
        tp_percent = float(plan.get("tp_percent"))
        risk_usdt = float(plan.get("risk_usdt"))
        leverage = float(plan.get("leverage") or 0)
    except Exception:
        return plan

    entry_price = float(last_price)

    if direction_u == "LONG":
        sl_price = entry_price * (1 - sl_percent / 100.0)
        tp_price = entry_price * (1 + tp_percent / 100.0)
        risk_per_unit = entry_price - sl_price
    else:
        sl_price = entry_price * (1 + sl_percent / 100.0)
        tp_price = entry_price * (1 - tp_percent / 100.0)
        risk_per_unit = sl_price - entry_price

    if risk_per_unit <= 0:
        return plan

    qty = risk_usdt / risk_per_unit
    position_value_usdt = qty * entry_price
    margin_usdt = position_value_usdt / leverage if leverage and leverage > 0 else position_value_usdt

    updated = dict(plan)
    updated["entry_price"] = round(entry_price, 4)
    updated["sl_price"] = round(sl_price, 4)
    updated["tp_price"] = round(tp_price, 4)
    updated["qty"] = round(qty, 4)
    updated["position_value_usdt"] = round(position_value_usdt, 2)
    updated["margin_usdt"] = round(margin_usdt, 2)
    return updated


def _count_open_positions(exchange) -> int:
    try:
        if not hasattr(exchange, "fetch_positions"):
            return 0
        positions = exchange.fetch_positions()
    except Exception as e:
        logger.warning(f"Unable to fetch positions for max-open-trades check: {e}")
        return 0

    open_count = 0
    for p in positions or []:
        try:
            contracts = abs(float(p.get("contracts") or 0.0))
            if contracts <= 0:
                continue
            open_count += 1
        except Exception:
            continue
    return open_count


def _should_trigger(item: Dict[str, Any], last: float) -> bool:
    direction = str(item.get("direction") or "LONG").upper()
    plan = item.get("trade_plan") or {}

    entry_mode = str(plan.get("entry_mode") or "market_now")
    entry_zone = plan.get("entry_zone") or []
    wait_for_price = plan.get("wait_for_price")

    if entry_mode == "wait_for_ha":
        # Price is irrelevant; HA confirmation is handled separately.
        return True

    if entry_mode == "wait_for_zone":
        if isinstance(entry_zone, (list, tuple)) and len(entry_zone) == 2:
            z0, z1 = float(entry_zone[0]), float(entry_zone[1])
            if z0 > z1:
                z0, z1 = z1, z0
            return z0 <= last <= z1
        return False

    if entry_mode == "wait_for_price":
        if wait_for_price is None:
            return False
        try:
            target = float(wait_for_price)
        except Exception:
            return False

        # Interpretation: "wait for better price".
        # LONG: trigger when price <= target
        # SHORT: trigger when price >= target
        if direction == "LONG":
            return last <= target
        return last >= target

    return False


def main():
    logger.info(
        f"[entry_watcher] starting | live={ENABLE_LIVE_TRADING} | poll={POLL_SECONDS}s | max_open_trades={MAX_OPEN_TRADES} | max_iterations={MAX_ITERATIONS}"
    )

    exchange = create_bybit_client()

    heartbeat_i = 0
    while True:
        time.sleep(max(1.0, POLL_SECONDS))
        heartbeat_i += 1

        pruned = prune_expired()
        if pruned:
            logger.info(f"[entry_watcher] pruned expired: {pruned}")

        items = list_pending()
        if not items:
            if heartbeat_i % 60 == 0:
                logger.info("[entry_watcher] heartbeat: queue empty")
            continue

        for item in items:
            item_id = str(item.get("id"))
            symbol = str(item.get("symbol"))
            direction = str(item.get("direction") or "LONG").upper()
            plan = item.get("trade_plan") or {}

            bybit_symbol = _to_bybit_linear_symbol(symbol)
            last = _fetch_last_price(exchange, bybit_symbol)
            if last is None:
                continue

            if LOG_EACH_CHECK:
                logger.info(
                    f"[entry_watcher] check | id={item_id} | {symbol} {direction} | last={last:.6f} | "
                    f"mode={plan.get('entry_mode')} | zone={plan.get('entry_zone')} | wait_for={plan.get('wait_for_price')}"
                )

            # HA 5m confirmation gating (post-signal)
            if bool(plan.get("ha_confirm_required")):
                after_ts = plan.get("ha_confirm_after_ts")
                if after_ts is None:
                    after_ts = item.get("created_at")
                tf = str(plan.get("ha_timeframe") or "5m")

                after_ts_f = None
                try:
                    if isinstance(after_ts, (int, float)):
                        after_ts_f = float(after_ts)
                    elif isinstance(after_ts, str) and after_ts.strip():
                        after_ts_f = float(after_ts.strip())
                except Exception:
                    after_ts_f = None

                if after_ts_f is None:
                    continue

                if not _ha_confirmed(exchange, symbol=symbol, direction=direction, after_ts=after_ts_f, timeframe=tf):
                    continue

            if not _should_trigger(item, last):
                continue

            # Re-check max open trades at trigger time
            if ENABLE_LIVE_TRADING:
                open_count = _count_open_positions(exchange)
                if open_count >= MAX_OPEN_TRADES:
                    logger.warning(f"[entry_watcher] max open trades reached ({open_count}/{MAX_OPEN_TRADES}), keeping queued: {symbol}")
                    continue

            # Remove from queue BEFORE executing to avoid duplicates.
            removed = remove_item(item_id)
            if not removed:
                continue

            ttl_left_min = None
            try:
                expires_at = float(item.get("expires_at") or 0)
                ttl_left_min = max(0, int(((expires_at - time.time()) / 60.0) + 0.999))
            except Exception:
                ttl_left_min = None

            logger.info(
                f"[entry_watcher] TRIGGERED | id={item_id} | {symbol} {direction} | last={last:.6f} | mode={plan.get('entry_mode')} | "
                f"entry={plan.get('entry_price')} | sl={plan.get('sl_price')} ({float(plan.get('sl_percent') or 0):.2f}%) | "
                f"tp={plan.get('tp_price')} ({float(plan.get('tp_percent') or 0):.2f}%) | "
                f"zone={plan.get('entry_zone')} | wait_for={plan.get('wait_for_price')} | ttl_left_min={ttl_left_min} | "
                f"qty={plan.get('qty')} | risk_usdt={plan.get('risk_usdt')} | executing..."
            )

            # Convert the queued plan into a market-aligned plan (virtual limit/zone).
            try:
                plan = _reprice_plan_for_market_entry(plan, direction=direction, last_price=last)
            except Exception:
                pass

            try:
                result = send_order_from_plan(
                    symbol_ccxt=symbol,
                    direction=direction,
                    trade_plan=plan,
                    dry_run=(not ENABLE_LIVE_TRADING),
                )
                logger.info(f"[entry_watcher] execution result | {symbol} | {result.get('status')} | {result}")
            except Exception as e:
                logger.error(f"[entry_watcher] execution failed for {symbol}: {e}", exc_info=True)

        if MAX_ITERATIONS > 0 and heartbeat_i >= MAX_ITERATIONS:
            logger.info(f"[entry_watcher] exiting after max iterations: {MAX_ITERATIONS}")
            return


if __name__ == "__main__":
    main()
