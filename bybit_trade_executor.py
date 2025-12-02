# bybit_trade_executor.py

from typing import Dict, Any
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

    # ----------------------------------------------------------------------
    # DRY RUN
    # ----------------------------------------------------------------------
    if dry_run:
        print("\n===================== BYBIT DRY RUN =====================")
        print(f"Symbol:        {symbol_ccxt}")
        print(f"Side:          {side}")
        print(f"Qty:           {qty}")
        print(f"Entry Price:   {entry_price}")
        print(f"SL Price:      {sl_price}")
        print(f"TP Price:      {tp_price}")
        print(f"Leverage:      x{leverage}")
        print(f"Margin (est.): {margin_usdt}")
        print("==========================================================\n")

        # uruchamiamy monitor nawet w DRY RUN (żeby przetestować logikę)
        if start_position_monitor:
            print("[EXECUTOR] Start position monitor (DRY RUN)...")
            start_position_monitor(
                symbol_ccxt,
                direction,
                entry_price,
                sl_price,
                tp_price,
                timeframe,
                mode="dry"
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

    # ----------------------------------------------------------------------
    # REALNY MARKET ORDER
    # ----------------------------------------------------------------------

    exchange = create_bybit_client()
    api_symbol = _ccxt_symbol_to_api(symbol_ccxt)

    print(f"[EXECUTOR] REAL ORDER: {api_symbol}, side={side}, qty={qty}")

    try:
        order = exchange.create_order(
            symbol=api_symbol,
            type="market",
            side=side,
            amount=qty,
        )
    except Exception as e:
        print(f"[EXECUTOR ERROR] Order rejected: {e}")
        return {"status": "error", "error": str(e)}

    print("[EXECUTOR] Order response:")
    print(order)

    # ----------------------------------------------------------------------
    # MONITOR START
    # ----------------------------------------------------------------------

    if start_position_monitor:
        try:
            print("[EXECUTOR] Starting LIVE position monitor...")
            start_position_monitor(
                symbol_ccxt=symbol_ccxt,
                direction=direction,
                entry_price=entry_price,
                sl_price=sl_price,
                tp_price=tp_price,
                timeframe=timeframe,
                mode="live"
            )
        except Exception as e:
            print(f"[MONITOR ERROR] Could not start monitor: {e}")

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
