# tactical_executor.py
"""
Lekki moduł wykonawczy dla decyzji taktycznych.
Używa Strategic Brief z Vision API + minimalne dane OHLCV do timing entry.
"""

import time
import logging
from typing import Optional, Dict, Any, List

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("tactical_executor")

from strategic_analyst import get_combined_strategic_context
from utils.candles import load_or_fetch, ema, rsi
from utils.normalization import normalize_symbol
from account_info import fetch_total_equity_usdt
from strategy_router import analyze_with_strategy


Candle = List[float]


# =============================================================================
# LIGHTWEIGHT PAYLOAD BUILDER
# =============================================================================

def build_tactical_payload(
    symbol: str,
    direction: str,
    timeframe: str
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
    
    Brak:
    - Volume spike analysis
    - Breakout detection
    - Multi-TF confluence
    - Trend classification
    (To wszystko mamy z Vision!)
    """
    
    symbol_norm = normalize_symbol(symbol)
    direction = direction.upper()
    
    # 1. STRATEGIC CONTEXT (Vision)
    strategic_context = get_combined_strategic_context(symbol)  # Use original symbol (BTC/USDT)
    
    if not strategic_context:
        logger.warning(f"Cannot build tactical payload: missing strategic context for {symbol_norm}")
        logger.warning("Please ensure screenshots are available and analyzed.")
        return None
    
    # 2. PRE-FILTER: Sprawdź zgodność sygnału z bias
    tactical_bias = strategic_context["tactical_perspective"].get("bias", "NEUTRAL")
    
    if direction == "LONG" and tactical_bias == "BEARISH":
        logger.info(f"Signal LONG rejected: tactical bias is BEARISH")
        return None
    
    if direction == "SHORT" and tactical_bias == "BULLISH":
        logger.info(f"Signal SHORT rejected: tactical bias is BULLISH")
        return None
    
    # 3. MINIMAL OHLCV DATA
    try:
        candles_1m = load_or_fetch(symbol_norm, "1m", ignore_ttl=True)[-30:]  # 30 min
        candles_5m = load_or_fetch(symbol_norm, "5m", ignore_ttl=True)[-12:]  # 1h
    except Exception as e:
        logger.error(f"Failed to load candles: {e}")
        return None
    
    if len(candles_1m) < 20 or len(candles_5m) < 10:
        logger.warning("Insufficient candle data")
        return None
    
    # 4. SIMPLE INDICATORS
    closes_1m = [c[4] for c in candles_1m]
    closes_5m = [c[4] for c in candles_5m]
    
    last_price = closes_1m[-1]
    
    indicators = {
        "last_close": last_price,
        "ema20_5m": ema(closes_5m, 20) if len(closes_5m) >= 20 else None,
        "ema50_5m": ema(closes_5m, 50) if len(closes_5m) >= 50 else None,
        "rsi14_1m": rsi(closes_1m, 14) if len(closes_1m) >= 14 else None,
    }
    
    # 4b. STRATEGY ANALYSIS (timeframe-specific)
    # Load additional data for strategy (D1 for 4h C-E-S-T, etc.)
    strategy_candles = {
        "1m": candles_1m,
        "5m": candles_5m,
    }
    
    # For 4h strategy, load D1 candles for trend analysis
    if timeframe == "4h":
        try:
            candles_1d = load_or_fetch(symbol_norm, "1d", ignore_ttl=True)[-60:]  # 60 days
            candles_4h = load_or_fetch(symbol_norm, "4h", ignore_ttl=True)[-30:]  # 5 days
            strategy_candles["1d"] = [[c[0], c[1], c[2], c[3], c[4], c[5]] for c in candles_1d]  # Convert to list
            strategy_candles["4h"] = [[c[0], c[1], c[2], c[3], c[4], c[5]] for c in candles_4h]
            
            # Convert to dict format for strategy
            strategy_candles["1d"] = [{"timestamp": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4], "volume": c[5]} for c in strategy_candles["1d"]]
            strategy_candles["4h"] = [{"timestamp": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4], "volume": c[5]} for c in strategy_candles["4h"]]
        except Exception as e:
            logger.warning(f"Failed to load D1/4H candles for C-E-S-T: {e}")
            strategy_candles["1d"] = []
            strategy_candles["4h"] = []
    
    # Run strategy analysis
    try:
        strategy_analysis = analyze_with_strategy(
            timeframe=timeframe,
            symbol=symbol_norm,
            direction=direction,
            candles=strategy_candles,
            strategic_context=strategic_context
        )
        logger.info(f"Strategy analysis: {strategy_analysis.get('reasoning', 'No reasoning')}")
    except Exception as e:
        logger.warning(f"Strategy analysis failed: {e}")
        strategy_analysis = {
            "should_trade": True,  # Don't block on strategy failure
            "confidence": 0.5,
            "reasoning": f"Strategy analysis unavailable: {e}",
            "filters_passed": [],
            "filters_failed": []
        }
    
    # 5. CAPITAL PROFILE (simplified)
    try:
        equity = fetch_total_equity_usdt()
    except Exception as e:
        logger.warning(f"Could not fetch equity (using default 1000 USDT): {e}")
        equity = 1000.0
    
    capital_profile = {
        "total_equity": equity,
        "risk_per_trade_pct": 2.0,  # 2% risk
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
        
        # NEW: Strategy-specific analysis (C-E-S-T for 4h, etc.)
        "strategy_analysis": strategy_analysis,
        
        # Minimal market data (tylko do timing)
        "candles": {
            "1m": candles_1m,
            "5m": candles_5m,
        },
        
        "indicators": indicators,
        "capital_profile": capital_profile,
    }
    
    logger.info(
        f"Tactical payload built | {symbol} {direction} | "
        f"Daily bias: {strategic_context['daily_perspective']['bias']} | "
        f"Tactical bias: {tactical_bias} | "
        f"Candles: {len(candles_1m)}×1m + {len(candles_5m)}×5m"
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
    
    Zasady:
    - Jeśli daily bias BEARISH + tactical bias BEARISH → SHORT OK, LONG NO
    - Jeśli confidence tactical < 0.5 → tylko DELAY allowed
    - Jeśli entry_setup.type == "wait" → tylko DELAY allowed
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
    
    # Rule 1: Low confidence → tylko DELAY
    if tactical_confidence < 0.5 and action == "GO":
        logger.warning(f"Decision GO rejected: tactical confidence too low ({tactical_confidence})")
        return False
    
    # Rule 2: Entry setup = "wait" → tylko DELAY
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
