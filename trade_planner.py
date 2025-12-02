# trade_planner.py

"""
NOWA, UPROSZCZONA I BARDZO SPÓJNA WERSJA DO LIVE + BACKTEST.

Zasady:
- plan budowany TYLKO dla decyzji GO
- SL/TP procentowe pochodzą z AI
- entry_price = last_close_1m (bo wejście market)
- qty liczone jako: ryzyko_USDT / (odległość do SL)
- wynik w 100% kompatybilny z:
    - bybit_trade_executor
    - position_monitor
    - backtest
"""

from typing import Dict, Any


# Informacyjna mapka dźwigni (realna dźwignia ustawiona na koncie Bybit)
SYMBOL_DEFAULT_LEVERAGE = {
    "BTC/USDT": 25,
    "XRP/USDT": 10,
    "SOL/USDT": 10,
}


def choose_risk_usdt(total_equity: float) -> float:
    """
    Krzywa ryzyka:
    - <100      → max 10 USDT
    - 100–500   → 8%
    - 500–1000  → 5%
    - 1000–5000 → 3%
    - 5000–10000→ 2%
    - >10000    → 1%
    """

    if total_equity <= 0:
        return 0.0

    if total_equity < 100:
        return min(total_equity * 0.10, 10.0)
    if total_equity < 500:
        return total_equity * 0.08
    if total_equity < 1000:
        return total_equity * 0.05
    if total_equity < 5000:
        return total_equity * 0.03
    if total_equity < 10000:
        return total_equity * 0.02
    return total_equity * 0.01


def build_trade_plan(payload: Dict[str, Any], decision: Dict[str, Any]) -> Dict[str, Any]:
    """
    Zwraca gotowy plan pozycji dla Bybit & Monitor.
    """

    symbol = payload.get("symbol")
    signal = payload.get("signal", {})
    direction = signal.get("direction", "LONG").upper()
    timeframe = signal.get("timeframe", "5m")

    market = payload.get("market", {})
    candles = market.get("timeframes", {}).get("1m", [])

    if not candles:
        return {
            "status": "invalid",
            "reason": "Brak świec 1m w payload.market.timeframes",
        }

    entry_price = float(candles[-1][4])

    sl_percent = float(decision.get("sl_percent", 0))
    tp_percent = float(decision.get("tp_percent", 0))

    if sl_percent <= 0:
        return {
            "status": "invalid",
            "reason": "SL percent <= 0 – AI podał błędny SL.",
        }

    # Obliczamy rzeczywiste poziomy SL/TP
    if direction == "LONG":
        sl_price = entry_price * (1 - sl_percent / 100)
        tp_price = entry_price * (1 + tp_percent / 100)
        risk_per_unit = entry_price - sl_price
        side = "buy"
    else:
        sl_price = entry_price * (1 + sl_percent / 100)
        tp_price = entry_price * (1 - tp_percent / 100)
        risk_per_unit = sl_price - entry_price
        side = "sell"

    # Ryzyko USDT z kapitału
    total_equity = float(payload.get("capital_profile", {}).get("total_equity", 0))
    risk_usdt = choose_risk_usdt(total_equity)

    if risk_usdt <= 0:
        return {
            "status": "invalid",
            "reason": "risk_usdt <= 0 – sprawdź kapitał.",
        }

    if risk_per_unit <= 0:
        return {
            "status": "invalid",
            "reason": "risk_per_unit <= 0 – błędny SL względem entry.",
        }

    qty = risk_usdt / risk_per_unit

    # Mapowanie dźwigni (informacyjnie)
    leverage = SYMBOL_DEFAULT_LEVERAGE.get(symbol, 3)

    # Wartość i margin
    position_value_usdt = qty * entry_price
    margin_usdt = position_value_usdt / leverage if leverage > 0 else position_value_usdt

    return {
        "status": "ok",
        "symbol": symbol,
        "side": side,
        "direction": direction,
        "timeframe": timeframe,

        "entry_price": round(entry_price, 4),
        "sl_price": round(sl_price, 4),
        "tp_price": round(tp_price, 4),

        "qty": round(qty, 4),
        "risk_usdt": round(risk_usdt, 2),
        "position_value_usdt": round(position_value_usdt, 2),
        "margin_usdt": round(margin_usdt, 2),

        "sl_percent": sl_percent,
        "tp_percent": tp_percent,
        "leverage": leverage,
    }
