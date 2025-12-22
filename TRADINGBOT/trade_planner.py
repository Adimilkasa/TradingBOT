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
import os
from typing import Dict, Any

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("trade_planner")


# =====================================================================
# ZAKRESY SL/TP PER TIMEFRAME (CLAMPING)
# =====================================================================
SL_TP_RANGES = {
    "5m": {
        # 5m scalps often use tighter SL/TP than 15m.
        # Keep a floor above pure noise (validate_and_clamp_sl_tp already rejects <0.1%).
        # NOTE: For high-volatility alts, 5m can legitimately require wider stops.
        # Hard safety cap is still enforced below (sl_percent > 5% -> invalid).
        "sl_range": (0.3, 5.0),
        "tp_range": (0.6, 8.0),
    },
    "15m": {
        "sl_range": (0.6, 3.5),
        "tp_range": (1.0, 6.0),
    },
}

DEFAULT_SL_TP_RANGE = {
    "sl_range": (0.6, 2.0),
    "tp_range": (1.0, 3.0),
}

# =====================================================================
# MINIMALNE R:R (RISK:REWARD) PER STRATEGIA
# =====================================================================
MIN_RR_BY_STRATEGY = {
    # Pod cel "kilka trade'ów dziennie" i TP 1–3% nie narzucamy wysokiego R:R.
    "trend_follow": 1.2,
    "mean_reversion": 1.0,
    "range": 1.0,
    "breakout_scalp": 1.0,
}

BREAKOUT_SCALP_RULES = {
    "min_sl_percent": 0.6,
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


def choose_leverage(symbol: str, sl_percent: float) -> int:
    """Choose informational leverage for margin calculations.

    Policy (per user request):
    - SL <= 1.5% => 10x
    - SL  > 1.5% => 6x (covers 1.5–3.5% range)

    Safety/compat:
    - Apply this dynamic rule only for symbols whose default leverage is 10x.
      This avoids changing BTC's 25x (and any other custom defaults).
    """

    default = int(SYMBOL_DEFAULT_LEVERAGE.get(symbol, 3))
    if default != 10:
        return default

    try:
        sl = float(sl_percent)
    except Exception:
        return default

    if sl <= 1.5:
        return 10
    return 6


def choose_risk_usdt(total_equity: float) -> float:
    """Wybór ryzyka per trade.

    Domyślnie bezpiecznie (jak Kameleon): 1% kapitału.

    Env:
    - RISK_PER_TRADE_PCT (default 1.0)
    - RISK_MAX_USDT (default 25)
    - RISK_MIN_USDT (default 2)
    """

    if total_equity <= 0:
        return 0.0

    try:
        pct = float(os.getenv("RISK_PER_TRADE_PCT", "1.0"))
    except Exception:
        pct = 1.0
    try:
        max_usdt = float(os.getenv("RISK_MAX_USDT", "25"))
    except Exception:
        max_usdt = 25.0
    try:
        min_usdt = float(os.getenv("RISK_MIN_USDT", "2"))
    except Exception:
        min_usdt = 2.0

    pct = max(0.0, min(5.0, pct))
    risk = total_equity * (pct / 100.0)
    risk = max(min_usdt, min(max_usdt, risk))
    return float(risk)


def validate_and_clamp_sl_tp(
    sl_percent: float,
    tp_percent: float,
    timeframe: str,
    strategy_type: str = "trend_follow",
    strict: bool = False,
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

    # Strategy-specific adjustments (range trading prefers smaller TPs).
    if str(strategy_type or "").strip().lower() == "range":
        tp_min = min(tp_min, 0.6)
        tp_max = min(tp_max, 2.0)

    # 3. Clamping (przycięcie do zakresy) albo strict rejection
    sl_clamped = max(min(sl_percent, sl_max), sl_min)
    tp_clamped = max(min(tp_percent, tp_max), tp_min)

    if strict and (sl_clamped != sl_percent or tp_clamped != tp_percent):
        return {
            "status": "invalid",
            "reason": (
                f"SL/TP out of range for tf={timeframe} "
                f"(SL {sl_min}-{sl_max}%, TP {tp_min}-{tp_max}%)"
            ),
        }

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

    # Optional execution hints
    entry_type = str(decision.get("entry_type") or "market").strip().lower()
    entry_zone = decision.get("entry_zone") or []
    wait_for_price = decision.get("wait_for_price")
    ttl_minutes = decision.get("ttl_minutes")
    max_chase_pct = decision.get("max_chase_pct")
    trade_style = str(decision.get("trade_style") or "").strip().lower()

    # Map trade_style -> strategy_type when provided.
    if trade_style == "range":
        strategy_type = "range"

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
        
        # Validate against SL/TP ranges (strict: do NOT silently clamp AI prices)
        validation_result = validate_and_clamp_sl_tp(
            sl_percent=sl_percent,
            tp_percent=tp_percent,
            timeframe=timeframe,
            strategy_type=strategy_type,
            strict=True,
        )

        if validation_result["status"] != "ok":
            return {
                "status": "invalid",
                "reason": validation_result["reason"],
            }

        # Validate R:R minimum
        min_rr = MIN_RR_BY_STRATEGY.get(strategy_type, 1.2)
        if rr_ratio < min_rr:
            logger.warning(f"[trade_planner] R:R {rr_ratio:.2f} < minimum {min_rr} for {strategy_type}")
            return {
                "status": "invalid",
                "reason": f"R:R {rr_ratio:.2f} below minimum {min_rr} for {strategy_type}",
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
    capital_profile = payload.get("capital_profile", {}) or {}
    total_equity = float(capital_profile.get("total_equity", 0))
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
    leverage = choose_leverage(symbol, sl_percent)

    # Wartość i margin
    position_value_usdt = qty * entry_price
    margin_usdt = position_value_usdt / leverage if leverage > 0 else position_value_usdt

    # Prefer using Bybit-reported available (free) USDT for sizing/caps.
    # NOTE: Some account types report total equity separately from free margin.
    available_usdt = None
    try:
        available_usdt = float(capital_profile.get("available_usdt"))
        if available_usdt <= 0:
            available_usdt = None
    except Exception:
        available_usdt = None

    # Optional: hard target margin as % of available funds (free margin).
    # Env:
    # - TARGET_MARGIN_PCT (e.g. 40) => scale qty so margin ~= 40% of available_usdt
    target_margin_pct = None
    try:
        raw = (os.getenv("TARGET_MARGIN_PCT", "") or "").strip()
        if raw:
            target_margin_pct = float(raw)
    except Exception:
        target_margin_pct = None

    # Optional safety cap: do not allocate more than X% of available (or equity) as margin for a single trade.
    # This is a *cap* (not a target).
    max_margin_pct = None
    try:
        raw = (os.getenv("MAX_MARGIN_PCT", "") or "").strip()
        if raw:
            max_margin_pct = float(raw)
    except Exception:
        max_margin_pct = None

    cap_base_usdt = float(available_usdt if available_usdt is not None else total_equity)
    cap_base_usdt = max(0.0, cap_base_usdt)

    # Apply target margin (if configured) using cap_base_usdt as the reference.
    if target_margin_pct is not None and cap_base_usdt > 0 and margin_usdt > 0:
        target_margin_pct = max(0.0, min(100.0, target_margin_pct))
        desired_margin_usdt = cap_base_usdt * (target_margin_pct / 100.0)

        # If a cap is configured too, enforce it as an upper bound.
        if max_margin_pct is not None:
            max_margin_pct = max(1.0, min(100.0, max_margin_pct))
            desired_margin_usdt = min(desired_margin_usdt, cap_base_usdt * (max_margin_pct / 100.0))

        if desired_margin_usdt > 0 and desired_margin_usdt != margin_usdt:
            scale = float(desired_margin_usdt) / float(margin_usdt)
            qty = float(qty) * float(scale)
            position_value_usdt = qty * float(entry_price)
            margin_usdt = position_value_usdt / leverage if leverage > 0 else position_value_usdt
            risk_usdt = qty * float(risk_per_unit)
            logger.warning(
                f"[planner_margin_target] symbol={symbol} | target_margin={target_margin_pct:.1f}% base={cap_base_usdt:.4f} | "
                f"qty_scaled={qty:.6f} | margin_usdt={margin_usdt:.2f}/{desired_margin_usdt:.2f}"
            )

    # Apply cap-only behavior (when TARGET_MARGIN_PCT is not set).
    if target_margin_pct is None and max_margin_pct is not None and cap_base_usdt > 0 and margin_usdt > 0:
        max_margin_pct = max(1.0, min(100.0, max_margin_pct))
        max_margin_usdt = float(cap_base_usdt) * (max_margin_pct / 100.0)

        if margin_usdt > max_margin_usdt:
            scale = max_margin_usdt / float(margin_usdt)
            qty = float(qty) * float(scale)
            position_value_usdt = qty * float(entry_price)
            margin_usdt = position_value_usdt / leverage if leverage > 0 else position_value_usdt
            risk_usdt = qty * float(risk_per_unit)

            logger.warning(
                f"[planner_margin_cap] symbol={symbol} | capped margin to {max_margin_pct:.1f}% base={cap_base_usdt:.4f} | "
                f"qty_scaled={qty:.6f} | margin_usdt={margin_usdt:.2f}/{max_margin_usdt:.2f}"
            )
    
    # Trailing stop: stała, bezpieczna wartość dla AI-only flow
    trailing_stop_pct = 0.5

    # 5a. Entry mode mapping (virtual limit/zone waiting)
    entry_mode = "market_now"
    parsed_zone = []
    try:
        if isinstance(entry_zone, (list, tuple)) and len(entry_zone) == 2:
            z0, z1 = float(entry_zone[0]), float(entry_zone[1])
            if z0 > z1:
                z0, z1 = z1, z0
            parsed_zone = [z0, z1]
    except Exception:
        parsed_zone = []

    if parsed_zone:
        entry_mode = "wait_for_zone"
    elif wait_for_price is not None:
        entry_mode = "wait_for_price"
    elif entry_type in {"limit", "wait_for_price"}:
        # If AI says limit but didn't provide a separate wait target, use entry_price.
        if ai_entry_price is not None:
            entry_mode = "wait_for_price"
            wait_for_price = float(ai_entry_price)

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

        # Entry scheduling / execution hints
        "entry_mode": entry_mode,
        "entry_zone": parsed_zone,
        "wait_for_price": float(wait_for_price) if wait_for_price is not None else None,
        "ttl_minutes": int(ttl_minutes) if ttl_minutes is not None else None,
        "max_chase_pct": float(max_chase_pct) if max_chase_pct is not None else None,
        "trade_style": trade_style or None,
        "chosen_strategy": strategy_type,
    }
