"""
WARIANT 1: CONFIRMATION CANDLE
================================
Logika: Jeśli pierwsza świeca zmiany koloru ma body <30%, czekamy na drugą świecę tego samego koloru.
        Jeśli druga ma body ≥30%, to jest POTWIERDZENIE i otwieramy pozycję.

Przykład SHORT:
  15:00 ZIELONA
  16:00 CZERWONA body 15% → Za słaba, czekamy
  17:00 CZERWONA body 45% → POTWIERDZENIE! Otwieramy SHORT

Przykład LONG:
  15:00 CZERWONA  
  16:00 ZIELONA body 20% → Za słaba, czekamy
  17:00 ZIELONA body 35% → POTWIERDZENIE! Otwieramy LONG
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategies.kameleon import KameleonStrategy
from typing import Dict, List, Any


class KameleonV1Confirmation(KameleonStrategy):
    """
    Wariant 1: Wymaga potwierdzenia słabego sygnału przez kolejną świecę
    """
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.variant_name = "V1_CONFIRMATION"
        
    def _detect_signal_candle(self, ha_candles: List[Dict], ema50: List[float], 
                             direction: str) -> Dict[str, Any]:
        """
        WARIANT 1: Wykrywa świecę sygnałową z potwierdzeniem
        
        Logika:
        1. Sprawdź ostatnią świecę (potencjalny sygnał)
        2. Jeśli ma body ≥30% i zmianę koloru → NATYCHMIASTOWY SYGNAŁ
        3. Jeśli ma body <30% ale zmianę koloru → Sprawdź poprzednią świecę
        4. Jeśli poprzednia ma ten sam kolor i body ≥30% → POTWIERDZONY SYGNAŁ
        """
        if len(ha_candles) < 4:
            return {"found": False, "reason": "Not enough HA candles"}
        
        last_candle = ha_candles[-1]
        prev_candle = ha_candles[-2]
        before_prev = ha_candles[-3]
        
        if direction == "LONG":
            # Szukamy zielonej świecy po czerwonej
            if not last_candle["is_green"]:
                return {"found": False, "reason": "Last HA candle not green"}
            
            # Sprawdź czy cena > EMA50
            current_ema50 = ema50[-1]
            if last_candle["close"] < current_ema50 * 0.995:
                return {"found": False, "reason": f"Close {last_candle['close']:.2f} below EMA50 {current_ema50:.2f}"}
            
            # Oblicz body percentage ostatniej świecy
            last_body_pct = (last_candle["body_size"] / last_candle["total_size"] * 100) if last_candle["total_size"] > 0 else 0
            
            # PRZYPADEK 1: Ostatnia świeca silna (≥30%) + zmiana koloru z czerwonej
            if last_body_pct >= 30:
                # Sprawdź czy była korekta (czerwona świeca przed)
                if prev_candle["is_red"] or before_prev["is_red"]:
                    self.logger.info(f"[{self.variant_name}] ✅ IMMEDIATE LONG signal: Last green candle {last_body_pct:.1f}% body")
                    return {
                        "found": True,
                        "type": "GREEN_IMMEDIATE",
                        "body_high": last_candle["body_high"],
                        "body_low": last_candle["body_low"],
                        "wick_high": last_candle["wick_high"],
                        "wick_low": last_candle["wick_low"],
                        "body_size": last_candle["body_size"],
                        "total_size": last_candle["total_size"],
                        "close": last_candle["close"],
                        "open": last_candle["open"]
                    }
            
            # PRZYPADEK 2: Ostatnia świeca słaba (<30%) ALE poprzednia zielona była silna (≥30%)
            # To znaczy: pierwsza zielona była słaba, ale druga potwierdza trend
            elif last_body_pct < 30 and prev_candle["is_green"]:
                prev_body_pct = (prev_candle["body_size"] / prev_candle["total_size"] * 100) if prev_candle["total_size"] > 0 else 0
                
                if prev_body_pct >= 30 and before_prev["is_red"]:
                    # Poprzednia zielona miała ≥30% i była po czerwonej - to jest potwierdzenie!
                    self.logger.info(f"[{self.variant_name}] ✅ CONFIRMED LONG signal: Previous green {prev_body_pct:.1f}% confirms trend (current {last_body_pct:.1f}%)")
                    return {
                        "found": True,
                        "type": "GREEN_CONFIRMED",
                        "body_high": prev_candle["body_high"],
                        "body_low": prev_candle["body_low"],
                        "wick_high": prev_candle["wick_high"],
                        "wick_low": prev_candle["wick_low"],
                        "body_size": prev_candle["body_size"],
                        "total_size": prev_candle["total_size"],
                        "close": prev_candle["close"],
                        "open": prev_candle["open"]
                    }
            
            return {"found": False, "reason": f"Waiting for confirmation: Last green {last_body_pct:.1f}%, need stronger signal"}
        
        elif direction == "SHORT":
            # Szukamy czerwonej świecy po zielonej
            if not last_candle["is_red"]:
                return {"found": False, "reason": "Last HA candle not red"}
            
            # Sprawdź czy cena < EMA50
            current_ema50 = ema50[-1]
            if last_candle["close"] > current_ema50 * 1.005:
                return {"found": False, "reason": f"Close {last_candle['close']:.2f} above EMA50 {current_ema50:.2f}"}
            
            # Oblicz body percentage ostatniej świecy
            last_body_pct = (last_candle["body_size"] / last_candle["total_size"] * 100) if last_candle["total_size"] > 0 else 0
            
            # PRZYPADEK 1: Ostatnia świeca silna (≥30%) + zmiana koloru z zielonej
            if last_body_pct >= 30:
                # Sprawdź czy była korekta (zielona świeca przed)
                if prev_candle["is_green"] or before_prev["is_green"]:
                    self.logger.info(f"[{self.variant_name}] ✅ IMMEDIATE SHORT signal: Last red candle {last_body_pct:.1f}% body")
                    return {
                        "found": True,
                        "type": "RED_IMMEDIATE",
                        "body_high": last_candle["body_high"],
                        "body_low": last_candle["body_low"],
                        "wick_high": last_candle["wick_high"],
                        "wick_low": last_candle["wick_low"],
                        "body_size": last_candle["body_size"],
                        "total_size": last_candle["total_size"],
                        "close": last_candle["close"],
                        "open": last_candle["open"]
                    }
            
            # PRZYPADEK 2: Ostatnia świeca słaba (<30%) ALE poprzednia czerwona była silna (≥30%)
            elif last_body_pct < 30 and prev_candle["is_red"]:
                prev_body_pct = (prev_candle["body_size"] / prev_candle["total_size"] * 100) if prev_candle["total_size"] > 0 else 0
                
                if prev_body_pct >= 30 and before_prev["is_green"]:
                    self.logger.info(f"[{self.variant_name}] ✅ CONFIRMED SHORT signal: Previous red {prev_body_pct:.1f}% confirms trend (current {last_body_pct:.1f}%)")
                    return {
                        "found": True,
                        "type": "RED_CONFIRMED",
                        "body_high": prev_candle["body_high"],
                        "body_low": prev_candle["body_low"],
                        "wick_high": prev_candle["wick_high"],
                        "wick_low": prev_candle["wick_low"],
                        "body_size": prev_candle["body_size"],
                        "total_size": prev_candle["total_size"],
                        "close": prev_candle["close"],
                        "open": prev_candle["open"]
                    }
            
            return {"found": False, "reason": f"Waiting for confirmation: Last red {last_body_pct:.1f}%, need stronger signal"}
        
        return {"found": False, "reason": "Unknown direction"}
