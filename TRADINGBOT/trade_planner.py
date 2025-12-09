# trade_planner.py

"""
NOWA, UPROSZCZONA I BARDZO SPÓJNA WERSJA DO LIVE + BACKTEST.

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

import logging
from typing import Dict, Any

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("trade_planner")


# =====================================================================
# ZAKRESY SL/TP PER TIMEFRAME (CLAMPING)
# =====================================================================
SL_TP_RANGES = {
    "5m": {
        "sl_range": (0.3, 1.5),
        "tp_range": (0.6, 4.0),
    },
    "15m": {
        "sl_range": (0.5, 2.0),
        "tp_range": (1.0, 6.0),
    },
}

DEFAULT_SL_TP_RANGE = {
    "sl_range": (0.5, 2.0),
    "tp_range": (1.0, 6.0),
}

# =====================================================================
# MINIMALNE R:R (RISK:REWARD) PER STRATEGIA
# =====================================================================
MIN_RR_BY_STRATEGY = {
    "trend_follow": 1.5,
    "mean_reversion": 1.0,
    "range": 1.0,
    "breakout_scalp": 1.0,
}

BREAKOUT_SCALP_RULES = {
    "min_sl_percent": 0.2,
}

# =====================================================================
# SOFT TP PARAMETRY (MECHANIKA SYSTEMU)
# =====================================================================
SOFT_TP_TRIGGER_RATIO = 0.7  # 70% drogi do TP
MAX_PULLBACK_AFTER_SOFT_TP_PERCENT = 0.5  # 0.5% pullback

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


def validate_and_clamp_sl_tp(
    sl_percent: float,
    tp_percent: float,
    timeframe: str,
    strategy_type: str = "trend_follow"
) -> Dict[str, Any]:
    """
    Waliduje i przycina SL/TP do bezpiecznych zakreów.

    Returns:
        {
            "status": "ok" | "invalid",
            "sl_percent": float,
            "tp_percent": float,
            "reason": str (jeśli invalid),
        }
    """

    # 1. Odrzuć wartości kompletnie błędne
    if sl_percent <= 0:
        logger.warning(f"[planner_invalid_sl_tp] sl_percent={sl_percent} <= 0")
        return {
            "status": "invalid",
            "reason": "SL percent <= 0"
        }

    if tp_percent <= 0:
        logger.warning(f"[planner_invalid_sl_tp] tp_percent={tp_percent} <= 0")
        return {
            "status": "invalid",
            "reason": "TP percent <= 0"
        }

    if sl_percent < 0.1:
        logger.warning(f"[planner_invalid_sl_tp] sl_percent={sl_percent} < 0.1")
        return {
            "status": "invalid",
            "reason": "SL percent < 0.1 (likely noise)"
        }

    if sl_percent > 5.0:
        logger.warning(f"[planner_invalid_sl_tp] sl_percent={sl_percent} > 5%")
        return {
            "status": "invalid",
            "reason": "SL percent > 5% (not allowed on intraday)"
        }

    # 2. Pobierz zakresy dla timeframe'a
    tf_ranges = SL_TP_RANGES.get(timeframe, DEFAULT_SL_TP_RANGE)
    sl_min, sl_max = tf_ranges["sl_range"]
    tp_min, tp_max = tf_ranges["tp_range"]

    # 3. Clamping (przycięcie do zakresy)
    sl_clamped = max(min(sl_percent, sl_max), sl_min)
    tp_clamped = max(min(tp_percent, tp_max), tp_min)

    if sl_clamped != sl_percent or tp_clamped != tp_percent:
        logger.warning(
            f"[planner_clamped_sl_tp] tf={timeframe} | "
            f"sl_raw={sl_percent:.2f} → sl_clamped={sl_clamped:.2f} | "
            f"tp_raw={tp_percent:.2f} → tp_clamped={tp_clamped:.2f}"
        )

    # 4. Waliduj minimalne R:R dla strategii
    strategy = strategy_type or "trend_follow"
    if strategy not in MIN_RR_BY_STRATEGY:
        strategy = "trend_follow"

    min_rr = MIN_RR_BY_STRATEGY[strategy]
    current_rr = tp_clamped / sl_clamped if sl_clamped > 0 else 0.0

    if current_rr < min_rr:
        logger.warning(
            f"[planner_invalid_rr] strategy={strategy} | "
            f"rr={current_rr:.2f} < min_rr={min_rr}"
        )
        return {
            "status": "invalid",
            "reason": f"Invalid R:R={current_rr:.2f} for strategy {strategy} (min={min_rr})"
        }

    # 5. Reguły specjalne dla breakout_scalp
    if strategy == "breakout_scalp":
        min_sl = BREAKOUT_SCALP_RULES["min_sl_percent"]
        if sl_clamped < min_sl:
            logger.warning(
                f"[planner_breakout_scalp_sl] sl={sl_clamped:.2f}% < min={min_sl}%"
            )
            return {
                "status": "invalid",
                "reason": f"Breakout scalp: SL {sl_clamped:.2f}% < minimum {min_sl}%"
            }

    logger.debug(
        f"[planner_validation_ok] tf={timeframe}, strategy={strategy}, "
        f"sl={sl_clamped:.2f}%, tp={tp_clamped:.2f}%, rr={current_rr:.2f}"
    )

    return {
        "status": "ok",
        "sl_percent": sl_clamped,
        "tp_percent": tp_clamped,
    }



def build_trade_plan(payload: Dict[str, Any], decision: Dict[str, Any]) -> Dict[str, Any]:
    """
    Zwraca gotowy plan pozycji dla Bybit & Monitor.

    NOWA LOGIKA:
    - PRIORYTET: użyj konkretnych cen z AI (entry_price, sl_price, tp_price)
    - FALLBACK: jeśli AI zwrócił procenty (stare API) → przelicz na ceny
    
    Kroki:
    1. Sprawdz czy AI podał konkretne ceny czy procenty
    2. Jeśli ceny → użyj ich bezpośrednio (validate only)
    3. Jeśli procenty → przelicz na ceny (stara logika)
    4. Oblicz qty z risk management
    5. Zwróć trade_plan ze wszystkimi parametrami
    """

    symbol = payload.get("symbol")
    signal = payload.get("signal", {})
    direction = signal.get("direction", "LONG").upper()
    timeframe = signal.get("timeframe", "5m")

    # Support both old (market.timeframes) and new (candles) payload structure
    market = payload.get("market", {})
    candles = market.get("timeframes", {}).get("1m", [])
    
    # If old structure empty, try new tactical payload structure
    if not candles:
        candles = payload.get("candles", {}).get("1m", [])

    if not candles:
        return {
            "status": "invalid",
            "reason": "No 1m candles in payload (checked both market.timeframes and candles)",
        }

    current_price = float(candles[-1][4])  # Last close as reference
    strategy_type = decision.get("chosen_strategy", "trend_follow")

    # ========================================================================
    # NOWA LOGIKA: Sprawdz czy AI podał konkretne ceny czy procenty
    # ========================================================================
    
    ai_entry_price = decision.get("entry_price")
    ai_sl_price = decision.get("sl_price")
    ai_tp_price = decision.get("tp_price")
    
    # Jeśli AI podał konkretne ceny (nowe API)
    if ai_entry_price is not None and ai_sl_price is not None and ai_tp_price is not None:
        logger.info(f"[trade_planner] Using AI-specified prices: entry={ai_entry_price}, sl={ai_sl_price}, tp={ai_tp_price}")
        
        entry_price = float(ai_entry_price)
        sl_price = float(ai_sl_price)
        tp_price = float(ai_tp_price)
        
        # Validate: SL and TP on correct sides
        if direction == "LONG":
            if sl_price >= entry_price:
                return {
                    "status": "invalid",
                    "reason": f"LONG: SL ({sl_price}) must be < entry ({entry_price})"
                }
            if tp_price <= entry_price:
                return {
                    "status": "invalid",
                    "reason": f"LONG: TP ({tp_price}) must be > entry ({entry_price})"
                }
            risk_per_unit = entry_price - sl_price
            reward_per_unit = tp_price - entry_price
            side = "buy"
        else:  # SHORT
            if sl_price <= entry_price:
                return {
                    "status": "invalid",
                    "reason": f"SHORT: SL ({sl_price}) must be > entry ({entry_price})"
                }
            if tp_price >= entry_price:
                return {
                    "status": "invalid",
                    "reason": f"SHORT: TP ({tp_price}) must be < entry ({entry_price})"
                }
            risk_per_unit = sl_price - entry_price
            reward_per_unit = entry_price - tp_price
            side = "sell"
        
        # Calculate actual percentages for logging/monitoring
        sl_percent = abs((sl_price - entry_price) / entry_price) * 100
        tp_percent = abs((tp_price - entry_price) / entry_price) * 100
        rr_ratio = reward_per_unit / risk_per_unit if risk_per_unit > 0 else 0
        
        logger.info(f"[trade_planner] Calculated from prices: SL={sl_percent:.2f}%, TP={tp_percent:.2f}%, R:R={rr_ratio:.2f}")
        
        # Validate R:R minimum
        min_rr = MIN_RR_BY_STRATEGY.get(strategy_type, 1.5)
        if rr_ratio < min_rr:
            logger.warning(f"[trade_planner] R:R {rr_ratio:.2f} < minimum {min_rr} for {strategy_type}")
            return {
                "status": "invalid",
                "reason": f"R:R {rr_ratio:.2f} below minimum {min_rr} for {strategy_type}"
            }
    
    # FALLBACK: Jeśli AI podał procenty (stare API lub backtest)
    else:
        logger.info("[trade_planner] AI didn't provide prices, using percentage-based calculation (fallback)")
        
        entry_price = current_price
        sl_percent = float(decision.get("sl_percent", 0))
        tp_percent = float(decision.get("tp_percent", 0))

        # WALIDACJA I CLAMPING (stara logika)
        validation_result = validate_and_clamp_sl_tp(
            sl_percent=sl_percent,
            tp_percent=tp_percent,
            timeframe=timeframe,
            strategy_type=strategy_type
        )

        if validation_result["status"] != "ok":
            return {
                "status": "invalid",
                "reason": validation_result["reason"]
            }

        sl_percent = validation_result["sl_percent"]
        tp_percent = validation_result["tp_percent"]

        # Obliczamy rzeczywiste poziomy SL/TP z procentów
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

    # 4. Ryzyko USDT z kapitału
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
    
    # Trailing stop z strategy analysis (jeśli dostępne, np. Kameleon)
    trailing_stop_pct = 0.5  # Default
    strategy_analysis = payload.get("strategy_analysis", {})
    if strategy_analysis:
        metadata = strategy_analysis.get("metadata", {})
        trailing_stop_pct = metadata.get("trailing_stop_pct", 0.5)

    # 5. Zwrot pełnego planu z parametrami soft TP i trailing stop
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

        # Parametry soft TP (mechanika systemu)
        "soft_tp_trigger_ratio": SOFT_TP_TRIGGER_RATIO,
        "max_pullback_after_soft_tp_percent": MAX_PULLBACK_AFTER_SOFT_TP_PERCENT,
        
        # Trailing stop (z strategy, np. Kameleon = 0.5%)
        "trailing_stop_pct": trailing_stop_pct,
    }
