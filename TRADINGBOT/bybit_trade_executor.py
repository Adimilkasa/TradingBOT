# bybit_trade_executor.py

import logging
import os
import time
import uuid
from typing import Dict, Any

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("executor")

from account_info import create_bybit_client
try:
    from account_info import fetch_usdt_balance_snapshot
except Exception:
    fetch_usdt_balance_snapshot = None

# próbujemy podłączyć monitor
try:
    from position_monitor import start_position_monitor
except ImportError:
    start_position_monitor = None

from trade_journal import append_event as _append_trade_journal


def _new_trade_id() -> str:
    return uuid.uuid4().hex


def _to_bybit_linear_symbol(symbol_ccxt: str) -> str:
    """Normalize to Bybit linear USDT perp CCXT symbol, e.g. "BTC/USDT" -> "BTC/USDT:USDT"."""
    s = (symbol_ccxt or "").strip().upper()
    if not s:
        return symbol_ccxt
    if ":USDT" in s:
        base = s.split(":USDT")[0]
        if "/" not in base:
            # e.g. BTCUSDT -> BTC/USDT
            base = base.replace("USDT", "/USDT")
        return base + ":USDT"
    if "/" not in s:
        s = s.replace("USDT", "/USDT")
    return s + ":USDT"


def _try_set_leverage(exchange, symbol_ccxt: str, leverage: int) -> None:
    if not leverage:
        return
    try:
        exchange.set_leverage(int(leverage), symbol_ccxt)
        logger.info(f"✅ Leverage set to {int(leverage)}x for {symbol_ccxt}")
    except Exception as e:
        msg = str(e).lower()
        if "not modified" in msg or "leverage not modified" in msg:
            logger.info(f"✅ Leverage already at {int(leverage)}x for {symbol_ccxt}")
            return
        logger.warning(f"⚠️ Failed to set leverage for {symbol_ccxt}: {e}")


def send_order_from_plan(
    symbol_ccxt: str,
    direction: str,
    trade_plan: Dict[str, Any],
    dry_run: bool = True
):
    """
    Wysyła zlecenie MARKET (dry-run lub real),
    następnie URUCHAMIA position_monitor z poprawnymi argumentami.
    """

    # jeśli trade_plan nie jest poprawny
    if trade_plan.get("status") != "ok":
        logger.warning(
            f"Trade plan not OK for symbol={symbol_ccxt} | "
            f"status={trade_plan.get('status')} | "
            f"reason={trade_plan.get('reason', 'N/A')}"
        )
        return {
            "status": "skipped",
            "reason": f"trade_plan.status={trade_plan.get('status')}"
        }

    side = trade_plan["side"]                # buy / sell
    qty = float(trade_plan["qty"])
    entry_price = float(trade_plan["entry_price"])
    sl_price = float(trade_plan["sl_price"])
    tp_price = float(trade_plan["tp_price"])
    timeframe = trade_plan["timeframe"]

    leverage = trade_plan.get("leverage", 0)
    margin_usdt = trade_plan.get("margin_usdt", 0)
    strategy = trade_plan.get("chosen_strategy") or trade_plan.get("strategy") or ""

    # One id to join entry + exit in reports.
    trade_id = str(trade_plan.get("trade_id") or "").strip() or _new_trade_id()

    # DRY RUN
    if dry_run:
        logger.info(
            f"[dry_run] symbol={symbol_ccxt}, side={side}, qty={qty}, "
            f"entry={entry_price}, sl={sl_price}, tp={tp_price}, "
            f"leverage=x{leverage}, margin={margin_usdt}"
        )

        _append_trade_journal(
            {
                "event": "entry",
                "mode": "dry_run",
                "strategy": strategy,
                "trade_id": trade_id,
                "symbol": symbol_ccxt,
                "direction": direction,
                "side": side,
                "qty": qty,
                "entry_price": entry_price,
                "sl_price": sl_price,
                "tp_price": tp_price,
                "timeframe": timeframe,
                "leverage": leverage,
                "margin_usdt": margin_usdt,
                "order_id": "",
            }
        )
        # Jawne logowanie SL przy otwarciu pozycji
        logger.info(f"[SL_LOG] symbol={symbol_ccxt} | SL przy otwarciu pozycji: {sl_price}")

        # uruchamiamy monitor nawet w DRY RUN (żeby przetestować logikę)
        if start_position_monitor:
            logger.info(f"Starting position_monitor (DRY RUN) for symbol={symbol_ccxt}")
            try:
                start_position_monitor(
                    symbol_ccxt,
                    direction,
                    entry_price,
                    sl_price,
                    tp_price,
                    timeframe,
                    qty=qty,
                    soft_tp_trigger_ratio=trade_plan.get("soft_tp_trigger_ratio", 0.7),
                    max_pullback_after_soft_tp=trade_plan.get("max_pullback_after_soft_tp_percent", 0.5),
                    trailing_stop_pct=trade_plan.get("trailing_stop_pct", 0.5),  # Kameleon default: 0.5%
                    trailing_start_ratio=trade_plan.get("trailing_start_ratio", 0.7),
                    enable_progress_sl_moves=trade_plan.get("enable_progress_sl_moves", True),
                    partial_tp_enabled=trade_plan.get("partial_tp_enabled", False),
                    partial_tp_level=trade_plan.get("partial_tp_level", 3.0),
                    partial_tp_percent=trade_plan.get("partial_tp_percent", 50.0),
                    ladder_mode=trade_plan.get("ladder_mode", True),
                    dynamic_tp_enabled=trade_plan.get("dynamic_tp_enabled", True),
                    sl_after_partial_tp_price=trade_plan.get("sl_after_partial_tp_price"),
                    tp2_price=trade_plan.get("tp2_price"),
                    tp2_close_percent=trade_plan.get("tp2_close_percent"),
                    sl_after_tp2_price=trade_plan.get("sl_after_tp2_price"),
                    sl_move_confirmations=int(trade_plan.get("sl_move_confirmations") or os.getenv("SL_MOVE_CONFIRMATIONS", "2")),
                    sl_noise_buffer_r=float(trade_plan.get("sl_noise_buffer_r") or os.getenv("SL_NOISE_BUFFER_R", "0.25")),
                    trade_id=trade_id,
                    order_id="",
                    leverage=leverage,
                    margin_usdt=margin_usdt,
                    strategy=strategy,
                )
            except Exception as e:
                logger.error(
                    f"Monitor error in DRY RUN for symbol={symbol_ccxt}: {e}",
                    exc_info=True
                )

        return {
            "status": "dry_run",
            "symbol": symbol_ccxt,
            "side": side,
            "direction": direction,
            "qty": qty,
            "entry_price": entry_price,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "leverage": leverage,
            "margin_usdt": margin_usdt,
            "trade_id": trade_id,
        }

    # REALNY MARKET ORDER
    exchange = create_bybit_client()
    bybit_symbol = _to_bybit_linear_symbol(symbol_ccxt)

    # Observability: log what Bybit reports as total/free/used USDT right before order placement.
    if callable(fetch_usdt_balance_snapshot):
        try:
            snap = fetch_usdt_balance_snapshot() or {}
            logger.info(
                f"[balance_snapshot] USDT total={snap.get('total')} free={snap.get('free')} used={snap.get('used')}"
            )

            # Optional strict guard: if free margin is clearly below required margin, skip calling Bybit.
            # This avoids repeated 110007 spam when funds are insufficient.
            if str(os.getenv("STRICT_FREE_MARGIN_CHECK", "0")).strip() in {"1", "true", "True", "YES", "yes"}:
                try:
                    free = float(snap.get("free") or 0.0)
                    required_margin = float(margin_usdt or 0.0)
                    if required_margin > 0 and free > 0 and required_margin > free * 0.995:
                        logger.warning(
                            f"[precheck_insufficient_free] free_usdt={free:.6f} < required_margin_usdt={required_margin:.6f}"
                        )
                        return {
                            "status": "error",
                            "error": "insufficient free USDT margin (precheck)",
                            "free_usdt": free,
                            "required_margin_usdt": required_margin,
                        }
                except Exception:
                    pass
        except Exception as e:
            logger.warning(f"[balance_snapshot] failed: {e}")

    logger.info(
        f"Placing LIVE market order | symbol={symbol_ccxt} -> {bybit_symbol}, "
        f"side={side}, qty={qty}, entry={entry_price}"
    )

    _try_set_leverage(exchange, bybit_symbol, int(leverage) if leverage else 0)
    # Jawne logowanie SL przy otwarciu pozycji
    logger.info(f"[SL_LOG] symbol={symbol_ccxt} | SL przy otwarciu pozycji: {sl_price}")

    try:
        order = exchange.create_order(
            symbol=bybit_symbol,
            type="market",
            side=side,
            amount=qty,
        )
        logger.info(f"Order placed successfully for symbol={symbol_ccxt} | order_id={order.get('id')}")
    except Exception as e:
        logger.error(
            f"Order placement failed for symbol={symbol_ccxt}: {e}",
            exc_info=True
        )
        return {"status": "error", "error": str(e)}

    order_id = (order.get("id") if isinstance(order, dict) else "")
    _append_trade_journal(
        {
            "event": "entry",
            "mode": "live",
            "strategy": strategy,
            "trade_id": trade_id,
            "symbol": symbol_ccxt,
            "direction": direction,
            "side": side,
            "qty": qty,
            "entry_price": entry_price,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "timeframe": timeframe,
            "leverage": leverage,
            "margin_usdt": margin_usdt,
            "order_id": order_id,
        }
    )

    # Set initial Bybit SL/TP (backup protection). TP is treated as the final target (TP3).
    try:
        bybit_symbol_raw = bybit_symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        params = {
            "category": "linear",
            "symbol": bybit_symbol_raw,
            "stopLoss": str(sl_price),
            "positionIdx": 0,
        }
        # Allow disabling native TP via env if you prefer monitor-only exits.
        if str(os.getenv("SET_BYBIT_TP", "1")).strip() in {"1", "true", "True", "YES", "yes"}:
            params["takeProfit"] = str(tp_price)

        resp = exchange.private_post_v5_position_trading_stop(params)
        ret = resp.get("retCode") if isinstance(resp, dict) else None
        try:
            ret_i = int(ret)
        except Exception:
            ret_i = None
        if ret_i in {0, 34040} or (isinstance(resp, dict) and str(resp.get("retMsg") or "").upper() == "OK"):
            logger.info(f"[OK] Bybit SL/TP set | SL={sl_price} | TP3={tp_price}")
        else:
            logger.warning(f"[WARN] Failed to set Bybit SL/TP: {resp}")
    except Exception as e:
        logger.warning(f"[WARN] Exception setting Bybit SL/TP: {e}")

    # MONITOR START
    if start_position_monitor:
        try:
            logger.info(
                f"Starting LIVE position_monitor for symbol={symbol_ccxt}, "
                f"direction={direction}, entry={entry_price}, sl={sl_price}, tp={tp_price}"
            )
            start_position_monitor(
                symbol=bybit_symbol,
                direction=direction,
                entry_price=entry_price,
                sl_price=sl_price,
                tp_price=tp_price,
                timeframe=timeframe,
                qty=qty,
                soft_tp_trigger_ratio=trade_plan.get("soft_tp_trigger_ratio", 0.7),
                max_pullback_after_soft_tp=trade_plan.get("max_pullback_after_soft_tp_percent", 0.5),
                trailing_stop_pct=trade_plan.get("trailing_stop_pct", 0.5),  # Kameleon default: 0.5%
                trailing_start_ratio=trade_plan.get("trailing_start_ratio", 0.7),
                enable_progress_sl_moves=trade_plan.get("enable_progress_sl_moves", True),
                partial_tp_enabled=trade_plan.get("partial_tp_enabled", False),
                partial_tp_level=trade_plan.get("partial_tp_level", 3.0),
                partial_tp_percent=trade_plan.get("partial_tp_percent", 50.0),
                dynamic_tp_enabled=trade_plan.get("dynamic_tp_enabled", True),
                ladder_mode=trade_plan.get("ladder_mode", True),
                sl_after_partial_tp_price=trade_plan.get("sl_after_partial_tp_price"),
                tp2_price=trade_plan.get("tp2_price"),
                tp2_close_percent=trade_plan.get("tp2_close_percent"),
                sl_after_tp2_price=trade_plan.get("sl_after_tp2_price"),
                sl_move_confirmations=int(trade_plan.get("sl_move_confirmations") or os.getenv("SL_MOVE_CONFIRMATIONS", "2")),
                sl_noise_buffer_r=float(trade_plan.get("sl_noise_buffer_r") or os.getenv("SL_NOISE_BUFFER_R", "0.25")),
                trade_id=trade_id,
                order_id=order_id,
                leverage=leverage,
                margin_usdt=margin_usdt,
                strategy=strategy,
            )
        except Exception as e:
            logger.error(
                f"Position monitor error for symbol={symbol_ccxt}: {e}",
                exc_info=True
            )

    logger.info(
        f"Order execution complete for symbol={symbol_ccxt} | "
        f"status=sent | entry={entry_price} | sl={sl_price} | tp={tp_price}"
    )

    return {
        "status": "sent",
        "symbol": symbol_ccxt,
        "side": side,
        "direction": direction,
        "qty": qty,
        "entry_price": entry_price,
        "sl_price": sl_price,
        "tp_price": tp_price,
        "leverage": leverage,
        "margin_usdt": margin_usdt,
        "trade_id": trade_id,
        "raw_order": order,
    }
