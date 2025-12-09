"""
WARIANT 2: RELAXED ENTRY (2-3 świece)
======================================
Logika: Bot sprawdza ostatnie 2-3 świece i szuka DOWOLNEJ która ma:
        1. Zmianę koloru vs poprzednia seria
        2. Body ≥30%

Przykład SHORT:
  14:00 ZIELONA
  15:00 ZIELONA  
  16:00 CZERWONA body 15% → Za słaba
  17:00 CZERWONA body 45% → OK! (czerwona po serii zielonych)
  18:00 CZERWONA body 20% → OK! (patrząc wstecz, 17:00 miała 45%)

Bardziej agresywne, łapie więcej sygnałów.
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategies.kameleon import KameleonStrategy
from typing import Dict, List, Any


class KameleonV2Relaxed(KameleonStrategy):
    """
    Wariant 2: Sprawdza ostatnie 2-3 świece, akceptuje dowolną silną świecę zmiany koloru
    """
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.variant_name = "V2_RELAXED"
        self.lookback_candles = 3  # Ile świec wstecz sprawdzać
        
    def _detect_signal_candle(self, ha_candles: List[Dict], ema50: List[float], 
                             direction: str) -> Dict[str, Any]:
        """
        WARIANT 2: Wykrywa sygnał w ostatnich 2-3 świecach
        
        Logika:
        1. Sprawdź ostatnie N świec (domyślnie 3)
        2. Dla każdej świecy sprawdź:
           - Czy ma body ≥30%
           - Czy zmieniła kolor vs poprzednia seria
        3. Jeśli którakolwiek spełnia warunki → SYGNAŁ
        """
        if len(ha_candles) < 5:
            return {"found": False, "reason": "Not enough HA candles"}
        
        current_ema50 = ema50[-1]
        
        # Sprawdzamy ostatnie N świec (od najnowszej do najstarszej)
        for lookback in range(1, self.lookback_candles + 1):
            check_idx = -lookback
            signal_candle = ha_candles[check_idx]
            
            # Oblicz body percentage
            body_pct = (signal_candle["body_size"] / signal_candle["total_size"] * 100) if signal_candle["total_size"] > 0 else 0
            
            # Pomiń słabe świece
            if body_pct < 30:
                continue
            
            if direction == "LONG":
                # Szukamy zielonej świecy po czerwonych
                if not signal_candle["is_green"]:
                    continue
                
                # Sprawdź czy cena > EMA50 (używamy aktualnej EMA50 dla spójności)
                if signal_candle["close"] < current_ema50 * 0.995:
                    continue
                
                # Sprawdź czy przed tą świecą była seria czerwonych
                color_changed = False
                for i in range(check_idx - 1, max(check_idx - 4, -len(ha_candles)), -1):
                    if ha_candles[i]["is_red"]:
                        color_changed = True
                        break
                
                if color_changed:
                    candles_ago = lookback
                    self.logger.info(f"[{self.variant_name}] ✅ LONG signal found {candles_ago} candle(s) ago: Green {body_pct:.1f}% body after red correction")
                    return {
                        "found": True,
                        "type": f"GREEN_LOOKBACK_{candles_ago}",
                        "body_high": signal_candle["body_high"],
                        "body_low": signal_candle["body_low"],
                        "wick_high": signal_candle["wick_high"],
                        "wick_low": signal_candle["wick_low"],
                        "body_size": signal_candle["body_size"],
                        "total_size": signal_candle["total_size"],
                        "close": signal_candle["close"],
                        "open": signal_candle["open"],
                        "lookback": candles_ago
                    }
            
            elif direction == "SHORT":
                # Szukamy czerwonej świecy po zielonych
                if not signal_candle["is_red"]:
                    continue
                
                # Sprawdź czy cena < EMA50
                if signal_candle["close"] > current_ema50 * 1.005:
                    continue
                
                # Sprawdź czy przed tą świecą była seria zielonych
                color_changed = False
                for i in range(check_idx - 1, max(check_idx - 4, -len(ha_candles)), -1):
                    if ha_candles[i]["is_green"]:
                        color_changed = True
                        break
                
                if color_changed:
                    candles_ago = lookback
                    self.logger.info(f"[{self.variant_name}] ✅ SHORT signal found {candles_ago} candle(s) ago: Red {body_pct:.1f}% body after green correction")
                    return {
                        "found": True,
                        "type": f"RED_LOOKBACK_{candles_ago}",
                        "body_high": signal_candle["body_high"],
                        "body_low": signal_candle["body_low"],
                        "wick_high": signal_candle["wick_high"],
                        "wick_low": signal_candle["wick_low"],
                        "body_size": signal_candle["body_size"],
                        "total_size": signal_candle["total_size"],
                        "close": signal_candle["close"],
                        "open": signal_candle["open"],
                        "lookback": candles_ago
                    }
        
        return {"found": False, "reason": f"No strong signal (≥30% body) with color change in last {self.lookback_candles} candles"}
