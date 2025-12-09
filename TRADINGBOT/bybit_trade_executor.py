# bybit_trade_executor.py

import logging
from typing import Dict, Any

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("executor")

from account_info import create_bybit_client

# próbujemy podłączyć monitor
try:
    from position_monitor import start_position_monitor
except ImportError:
    start_position_monitor = None


def _ccxt_symbol_to_api(symbol_ccxt: str) -> str:
    """
    CCXT-format: "XRP/USDT"
    Bybit API-format: "XRPUSDT"
    """
    s = symbol_ccxt.upper()
    if ":USDT" in s:
        s = s.split(":USDT")[0]
    return s.replace("/", "")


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

    # DRY RUN
    if dry_run:
        logger.info(
            f"[dry_run] symbol={symbol_ccxt}, side={side}, qty={qty}, "
            f"entry={entry_price}, sl={sl_price}, tp={tp_price}, "
            f"leverage=x{leverage}, margin={margin_usdt}"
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
                    soft_tp_trigger_ratio=trade_plan.get("soft_tp_trigger_ratio", 0.7),
                    max_pullback_after_soft_tp=trade_plan.get("max_pullback_after_soft_tp_percent", 0.5),
                    trailing_stop_pct=trade_plan.get("trailing_stop_pct", 0.5)  # Kameleon default: 0.5%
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
        }

    # REALNY MARKET ORDER
    exchange = create_bybit_client()
    api_symbol = _ccxt_symbol_to_api(symbol_ccxt)

    logger.info(
        f"Placing LIVE market order | symbol={symbol_ccxt} ({api_symbol}), "
        f"side={side}, qty={qty}, entry={entry_price}"
    )
    # Jawne logowanie SL przy otwarciu pozycji
    logger.info(f"[SL_LOG] symbol={symbol_ccxt} | SL przy otwarciu pozycji: {sl_price}")

    try:
        order = exchange.create_order(
            symbol=api_symbol,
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

    # MONITOR START
    if start_position_monitor:
        try:
            logger.info(
                f"Starting LIVE position_monitor for symbol={symbol_ccxt}, "
                f"direction={direction}, entry={entry_price}, sl={sl_price}, tp={tp_price}"
            )
            start_position_monitor(
                symbol=symbol_ccxt,
                direction=direction,
                entry_price=entry_price,
                sl_price=sl_price,
                tp_price=tp_price,
                timeframe=timeframe,
                soft_tp_trigger_ratio=trade_plan.get("soft_tp_trigger_ratio", 0.7),
                max_pullback_after_soft_tp=trade_plan.get("max_pullback_after_soft_tp_percent", 0.5),
                trailing_stop_pct=trade_plan.get("trailing_stop_pct", 0.5)  # Kameleon default: 0.5%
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
        "raw_order": order,
    }
