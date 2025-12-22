# tactical_executor.py
"""
Lekki moduł wykonawczy dla decyzji taktycznych.
Używa Strategic Brief z Vision API + minimalne dane OHLCV do timing entry.
"""

import time
import logging
from typing import Optional, Dict, Any, List
import json
import os
from pathlib import Path

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("tactical_executor")

from strategic_analyst import get_combined_strategic_context
from utils.candles import load_or_fetch, ema, rsi, atr, volume_spike_analysis, breakout_detection
from utils.normalization import normalize_symbol
from account_info import fetch_total_equity_usdt


STATE_PATH = Path("ai_state.json")


Candle = List[float]


# =============================================================================
# LIGHTWEIGHT PAYLOAD BUILDER
# =============================================================================

def build_tactical_payload(
    symbol: str,
    direction: str,
    timeframe: str,
    *,
    skip_strategic_context: bool = False,
    skip_bias_filter: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Buduje LEKKI payload dla tactical decision.
    
    Składniki:
    1. Strategic Brief (z Vision API) - daily + tactical context
    2. Minimalne OHLCV:
       - 1m: ostatnie 30 świec (30 min)
       - 5m: ostatnie 12 świec (1h)
    3. Podstawowe wskaźniki:
       - EMA 20/50 na 5m (pullback zones)
       - RSI 14 na 1m (overbought/oversold)
    4. Capital profile (uproszczony)
    5. Proste cechy pod SL/TP (ATR/regime + breakout/volume)
    
    Brak:
    - Volume spike analysis
    - Breakout detection
    - Multi-TF confluence
    - Trend classification
    (To wszystko mamy z Vision!)
    """
    
    symbol_norm = normalize_symbol(symbol)
    if not symbol_norm:
        logger.warning(f"Cannot build tactical payload: unsupported/unparsable symbol: {symbol}")
        return None
    direction = direction.upper()

    # Optional: include latest Bybit prices from price monitor (ai_state.json)
    live_price_snapshot = None
    try:
        if STATE_PATH.exists():
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            pm = state.get("price_monitor")
            if isinstance(pm, dict):
                pm_syms = pm.get("symbols") or {}
                if isinstance(pm_syms, dict):
                    # Try multiple key forms
                    candidates = [
                        symbol_norm,
                        f"{symbol_norm}:USDT",
                        symbol_norm.replace("/", "") + ":USDT",  # defensive
                    ]
                    for k in candidates:
                        if k in pm_syms:
                            live_price_snapshot = {
                                "timestamp_utc": pm.get("timestamp_utc"),
                                "symbol_key": k,
                                "data": pm_syms.get(k),
                            }
                            break
    except Exception as e:
        logger.debug(f"Could not load price_monitor snapshot: {e}")
    
    # 1. STRATEGIC CONTEXT (Vision)
    # When running in collage-driven mode, we may skip per-symbol Vision briefs entirely.
    strategic_context: Dict[str, Any] = {}
    if not skip_strategic_context:
        # Use the same tactical timeframe as the payload (e.g. 5m vs 15m) to avoid mixing contexts.
        strategic_context = get_combined_strategic_context(symbol, tactical_timeframe=timeframe) or {}  # Use original symbol (BTC/USDT)

    if (not skip_strategic_context) and (not strategic_context):
        logger.warning(f"Cannot build tactical payload: missing strategic context for {symbol_norm}")
        logger.warning("Please ensure screenshots are available and analyzed.")
        return None

    # 2. PRE-FILTER: Sprawdź zgodność sygnału z bias
    tactical_bias = (strategic_context.get("tactical_perspective", {}) or {}).get("bias", "NEUTRAL")

    # When enabled, let the AI evaluate both directions even if they disagree with the current bias.
    # This is useful for DRY-RUN exploration and for explicit user choice.
    allow_both_directions = str(os.getenv("AI_ALLOW_BOTH_DIRECTIONS", "0")).strip() in {"1", "true", "True", "YES", "yes"}
    
    if not skip_bias_filter:
        if (not allow_both_directions) and direction == "LONG" and tactical_bias == "BEARISH":
            logger.info(f"Signal LONG rejected: tactical bias is BEARISH")
            return None

        if (not allow_both_directions) and direction == "SHORT" and tactical_bias == "BULLISH":
            logger.info(f"Signal SHORT rejected: tactical bias is BULLISH")
            return None
    
    # 3. MINIMAL OHLCV DATA
    try:
        candles_1m_all = load_or_fetch(symbol_norm, "1m", ignore_ttl=True) or []
        candles_5m_all = load_or_fetch(symbol_norm, "5m", ignore_ttl=True) or []
        candles_1m = candles_1m_all[-30:]  # 30 min
        candles_5m = candles_5m_all[-12:]  # 1h
    except Exception as e:
        logger.error(f"Failed to load candles: {e}")
        return None
    
    if len(candles_1m) < 20 or len(candles_5m) < 10:
        logger.warning("Insufficient candle data")
        return None
    
    # 4. SIMPLE INDICATORS
    closes_1m = [c[4] for c in candles_1m]
    closes_5m = [c[4] for c in candles_5m]
    closes_5m_all = [c[4] for c in candles_5m_all]
    
    last_price = closes_1m[-1]
    
    ema20_5m = ema(closes_5m_all, 20, symbol=symbol_norm, timeframe="5m")
    ema50_5m = ema(closes_5m_all, 50, symbol=symbol_norm, timeframe="5m")
    # Kameleon "EMA50" in code uses period=90 (historical reason); we expose it as ema90_5m.
    ema90_5m = ema(closes_5m_all, 90, symbol=symbol_norm, timeframe="5m")
    rsi14_1m = rsi(closes_1m, 14, symbol=symbol_norm, timeframe="1m")

    # Slope approximation: compare EMA now vs EMA ~1h ago (12 candles back)
    ema50_prev = None
    if len(closes_5m_all) >= 50 + 12:
        ema50_prev = ema(closes_5m_all[:-12], 50, symbol=symbol_norm, timeframe="5m").get("value")

    ema50_now = ema50_5m.get("value")
    ema50_slope_pct = None
    if ema50_now is not None and ema50_prev is not None and float(ema50_prev) != 0.0:
        ema50_slope_pct = (float(ema50_now) - float(ema50_prev)) / float(ema50_prev) * 100.0

    price_vs_ema50_pct = None
    if ema50_now is not None and float(ema50_now) != 0.0:
        price_vs_ema50_pct = (float(last_price) - float(ema50_now)) / float(ema50_now) * 100.0

    indicators = {
        "last_close": float(last_price),
        "ema20_5m": ema20_5m.get("value"),
        "ema50_5m": ema50_now,
        "ema90_5m": ema90_5m.get("value"),
        "ema50_slope_pct_5m": ema50_slope_pct,
        "price_vs_ema50_pct_5m": price_vs_ema50_pct,
        "rsi14_1m": rsi14_1m.get("value"),
    }

    indicator_quality = {
        "ema20_5m": {"confidence": ema20_5m.get("confidence"), "valid": ema20_5m.get("valid")},
        "ema50_5m": {"confidence": ema50_5m.get("confidence"), "valid": ema50_5m.get("valid")},
        "ema90_5m": {"confidence": ema90_5m.get("confidence"), "valid": ema90_5m.get("valid")},
        "rsi14_1m": {"confidence": rsi14_1m.get("confidence"), "valid": rsi14_1m.get("valid")},
    }

    # 4b. RISK/SL-TP FEATURES (minimal, but high-leverage)
    atr_14_1m = atr(candles_1m_all[-60:], 14) if len(candles_1m_all) >= 16 else None
    atr_14_5m = atr(candles_5m_all[-120:], 14) if len(candles_5m_all) >= 16 else None
    atr_pct_5m = (float(atr_14_5m) / float(last_price) * 100.0) if (atr_14_5m and last_price) else None

    vol_1m = volume_spike_analysis(candles_1m_all[-60:], period=20, symbol=symbol_norm, timeframe="1m")
    vol_5m = volume_spike_analysis(candles_5m_all[-200:], period=20, symbol=symbol_norm, timeframe="5m")
    brk_5m = breakout_detection(candles_5m_all[-250:], lookback=20, symbol=symbol_norm, timeframe="5m")

    # Simple regime label based on ATR% (helps AI pick tighter SL/TP for scalps)
    regime = None
    if atr_pct_5m is not None:
        if atr_pct_5m < 0.35:
            regime = "LOW_VOL"
        elif atr_pct_5m < 0.9:
            regime = "MID_VOL"
        else:
            regime = "HIGH_VOL"

    # Provide explicit system goal + guardrails for AI: several trades/day, TP 1-3%.
    # AI will output concrete prices, but this guidance anchors it.
    tp_target_min = 1.0
    tp_target_max = 3.0
    # SL preference per user:
    # - prefer 0.6–1.0% for scalps
    # - allow up to 1.5% max if needed (gives more trades; still strict-validated in trade_planner)
    preferred_sl_min = 0.6
    preferred_sl_target_max = 1.0
    preferred_sl_hard_max = 1.5

    # Provide an ATR-based suggestion, but keep it inside the hard envelope.
    atr_based_sl = None
    if atr_pct_5m is not None:
        atr_based_sl = max(preferred_sl_min, min(preferred_sl_hard_max, atr_pct_5m * 1.0))

    risk_guidance = {
        "goal": "several_trades_per_day",
        "target_tp_pct_range": [tp_target_min, tp_target_max],
        "preferred_sl_pct_range": [preferred_sl_min, preferred_sl_target_max],
        "max_sl_pct": preferred_sl_hard_max,
        "atr_based_sl_pct": round(float(atr_based_sl), 3) if atr_based_sl is not None else None,
        "kameleon_defaults": {"trailing_stop_pct": 0.5, "risk_pct": 1.0},
        "regime": regime,
    }

    features = {
        "atr_14_1m": atr_14_1m,
        "atr_14_5m": atr_14_5m,
        "atr_pct_5m": atr_pct_5m,
        "volume_1m": vol_1m,
        "volume_5m": vol_5m,
        "breakout_5m": brk_5m,
        "regime": regime,
    }
    
    # 5. CAPITAL PROFILE (simplified)
    try:
        equity = fetch_total_equity_usdt()
    except Exception as e:
        logger.warning(f"Could not fetch equity (using default 1000 USDT): {e}")
        equity = 1000.0
    
    capital_profile = {
        "total_equity": equity,
        "risk_per_trade_pct": 1.0,  # Kameleon default (safer)
    }
    
    # 6. PAYLOAD
    payload = {
        "timestamp": int(time.time() * 1000),
        "symbol": symbol_norm,
        
        "signal": {
            "direction": direction,
            "timeframe": timeframe,
        },
        
        # KEY: Strategic context z Vision
        "strategic_context": strategic_context,
        
        # Minimal market data (tylko do timing)
        "candles": {
            "1m": candles_1m,
            "5m": candles_5m,
        },
        
        "indicators": indicators,
        "indicator_quality": indicator_quality,
        "features": features,
        "risk_guidance": risk_guidance,
        "capital_profile": capital_profile,
        "live_price_snapshot": live_price_snapshot,
    }
    
    try:
        daily_bias = (strategic_context.get("daily_perspective", {}) or {}).get("bias")
    except Exception:
        daily_bias = None

    logger.info(
        f"Tactical payload built | {symbol} {direction} | "
        f"Daily bias: {daily_bias} | "
        f"Tactical bias: {tactical_bias} | "
        f"Candles: {len(candles_1m)}×1m + {len(candles_5m)}×5m | "
        f"strategic={'skipped' if skip_strategic_context else 'included'}"
    )
    
    return payload


# =============================================================================
# DECISION VALIDATOR
# =============================================================================

def validate_decision_against_strategic_context(
    decision: Dict[str, Any],
    strategic_context: Dict[str, Any]
) -> bool:
    """
    Waliduje decyzję AI względem Strategic Context.
    
    Zasady (GO/NO only):
    - Jeśli daily/tactical bias BEARISH → preferuj SHORT, blokuj LONG przy GO
    - Jeśli confidence tactical < 0.5 → blokuj GO
    - Jeśli entry_setup.type == "wait" → blokuj GO
    """
    
    action = decision.get("decision", "NO").upper()
    direction = decision.get("direction")  # może być w decision
    
    daily = strategic_context.get("daily_perspective", {})
    tactical = strategic_context.get("tactical_perspective", {})
    
    daily_bias = daily.get("bias", "NEUTRAL")
    tactical_bias = tactical.get("bias", "NEUTRAL")
    tactical_confidence = tactical.get("confidence", 0.0)
    entry_setup = tactical.get("entry_setup", {})
    setup_type = entry_setup.get("type", "wait")
    
    # Rule 1: Low confidence → block GO
    if tactical_confidence < 0.5 and action == "GO":
        logger.warning(f"Decision GO rejected: tactical confidence too low ({tactical_confidence})")
        return False
    
    # Rule 2: Entry setup = "wait" → block GO
    if setup_type == "wait" and action == "GO":
        logger.warning("Decision GO rejected: entry_setup type is 'wait'")
        return False
    
    # Rule 3: Direction vs. bias alignment
    if action == "GO" and direction:
        if direction == "LONG" and (daily_bias == "BEARISH" or tactical_bias == "BEARISH"):
            logger.warning("Decision GO LONG rejected: bias is BEARISH")
            return False
        
        if direction == "SHORT" and (daily_bias == "BULLISH" or tactical_bias == "BULLISH"):
            logger.warning("Decision GO SHORT rejected: bias is BULLISH")
            return False
    
    return True


# =============================================================================
# MAIN (for testing)
# =============================================================================

if __name__ == "__main__":
    import sys
    import json
    
    # Test: python tactical_executor.py BTC/USDT SHORT 15m
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTC/USDT"
    direction = sys.argv[2] if len(sys.argv) > 2 else "SHORT"
    timeframe = sys.argv[3] if len(sys.argv) > 3 else "15m"
    
    print("=" * 70)
    print(f"TACTICAL EXECUTOR TEST")
    print(f"Symbol: {symbol} | Direction: {direction} | TF: {timeframe}")
    print("=" * 70)
    
    payload = build_tactical_payload(symbol, direction, timeframe)
    
    if payload:
        print("\n✅ Payload built successfully!")
        print(f"\nPayload size estimate:")
        print(f"  - Candles 1m: {len(payload['candles']['1m'])} × 6 values")
        print(f"  - Candles 5m: {len(payload['candles']['5m'])} × 6 values")
        print(f"  - Strategic context: ~300-500 tokens")
        print(f"  - Total estimate: ~800-1000 tokens")
        
        print(f"\nStrategic Context Summary:")
        daily = payload["strategic_context"]["daily_perspective"]
        tactical = payload["strategic_context"]["tactical_perspective"]
        print(f"  Daily bias: {daily['bias']} (confidence: {daily['confidence']})")
        print(f"  Tactical bias: {tactical['bias']} (confidence: {tactical['confidence']})")
        print(f"  Entry setup: {tactical['entry_setup']['type']} → {tactical['entry_setup'].get('direction', 'N/A')}")
        
        print(f"\nIndicators:")
        for key, val in payload["indicators"].items():
            print(f"  {key}: {val}")
        
        # Zapisz do pliku dla inspekcji
        output_file = "tactical_payload_example.json"
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        print(f"\n💾 Full payload saved to: {output_file}")
        
    else:
        print("\n❌ Failed to build payload")
        print("Possible reasons:")
        print("  1. No screenshots available (daily or 15m)")
        print("  2. Strategic context not analyzed yet")
        print("  3. Signal direction conflicts with bias")
        print("\nRun: python strategic_analyst.py BTC/USDT")
