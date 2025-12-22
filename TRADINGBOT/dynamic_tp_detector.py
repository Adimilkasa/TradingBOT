# dynamic_tp_detector.py

"""
Dynamic Take Profit Detection - wykrywa warunki wyjścia bez sztywnego TP.

Logika oparta na 4 warunkach:
1. Rejection Wick - silne odrzucenie ceny (duży knot przeciwny)
2. Momentum Fade - zanik momentum (body maleje)
3. Market Structure Shift - zmiana struktury rynku (HH/HL → LH/LL)
4. Volatility Compression - zanik zmienności (body << ATR)

Author: Dynamic TP System v1.0
"""

import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("dynamic_tp")


def calculate_atr(candles: List[Dict], period: int = 14) -> float:
    """
    Oblicza Average True Range (ATR).
    
    Args:
        candles: Lista świec
        period: Okres ATR (domyślnie 14)
    
    Returns:
        Aktualna wartość ATR
    """
    if len(candles) < period + 1:
        return 0.0
    
    true_ranges = []
    for i in range(1, len(candles)):
        high = candles[i]['high']
        low = candles[i]['low']
        prev_close = candles[i-1]['close']
        
        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close)
        )
        true_ranges.append(tr)
    
    # ATR jako średnia z ostatnich 'period' TR
    if len(true_ranges) >= period:
        atr = sum(true_ranges[-period:]) / period
        return atr
    
    return 0.0


def check_dynamic_tp_conditions(
    candles: List[Dict],
    direction: str,
    entry_price: float,
    current_price: float,
    rejection_wick_ratio: float = 0.6,
    rejection_body_ratio: float = 0.5,
    momentum_fade_ratio: float = 0.5,
    momentum_body_ratio: float = 0.6,
    mss_threshold: float = 0.002,
    volatility_compression_ratio: float = 0.4,
    volatility_compression_candles: int = 2
) -> Tuple[bool, str]:
    """
    Sprawdza warunki dynamicznego TP.
    
    Args:
        candles: Lista świec (min 6)
        direction: "LONG" lub "SHORT"
        entry_price: Cena wejścia
        current_price: Aktualna cena
        rejection_wick_ratio: Threshold dla rejection wick (0.6 = 60%)
        rejection_body_ratio: Threshold dla body ratio (0.5 = 50%)
        momentum_fade_ratio: Threshold dla momentum fade (0.5 = 50%)
        momentum_body_ratio: Threshold dla body vs avg (0.6 = 60%)
        mss_threshold: Threshold dla MSS detection (0.002 = 0.2%)
        volatility_compression_ratio: Threshold dla volatility (0.4 = 40%)
        volatility_compression_candles: Min liczba świec z niską zmiennością
    
    Returns:
        (should_exit: bool, reason: str)
    """
    
    if len(candles) < 6:
        return (False, "insufficient_data")
    
    last_candle = candles[-1]
    prev_candle = candles[-2]
    
    # Oblicz metryki dla ostatniej świecy
    body = abs(last_candle['close'] - last_candle['open'])
    full_range = last_candle['high'] - last_candle['low']
    
    if full_range == 0:
        return (False, "zero_range_candle")
    
    upper_wick = last_candle['high'] - max(last_candle['open'], last_candle['close'])
    lower_wick = min(last_candle['open'], last_candle['close']) - last_candle['low']
    
    # Oblicz średnie body z ostatnich 5 świec
    bodies = [abs(c['close'] - c['open']) for c in candles[-5:]]
    body_avg = sum(bodies) / len(bodies) if bodies else 0.0
    
    # Oblicz ATR
    atr = calculate_atr(candles, period=14)
    
    # Oblicz momentum ratio
    prev_body = abs(prev_candle['close'] - prev_candle['open'])
    momentum_ratio = body / prev_body if prev_body > 0 else 1.0
    
    # ============================================
    # WARUNEK 1: Silny przeciwny knot (Rejection Wick)
    # ============================================
    if direction == "LONG":
        wick_ratio = upper_wick / full_range
        body_ratio = body / body_avg if body_avg > 0 else 1.0
        
        if wick_ratio >= rejection_wick_ratio and body_ratio <= rejection_body_ratio:
            logger.info(
                f"[DYNAMIC_TP] Rejection Wick detected! "
                f"Upper wick: {wick_ratio*100:.1f}% | Body: {body_ratio*100:.1f}% of avg"
            )
            return (True, "rejection_wick_long")
    
    elif direction == "SHORT":
        wick_ratio = lower_wick / full_range
        body_ratio = body / body_avg if body_avg > 0 else 1.0
        
        if wick_ratio >= rejection_wick_ratio and body_ratio <= rejection_body_ratio:
            logger.info(
                f"[DYNAMIC_TP] Rejection Wick detected! "
                f"Lower wick: {wick_ratio*100:.1f}% | Body: {body_ratio*100:.1f}% of avg"
            )
            return (True, "rejection_wick_short")
    
    # ============================================
    # WARUNEK 2: Spadek momentum (Momentum Fade)
    # ============================================
    body_ratio_vs_avg = body / body_avg if body_avg > 0 else 1.0
    
    if momentum_ratio <= momentum_fade_ratio and body_ratio_vs_avg <= momentum_body_ratio:
        logger.info(
            f"[DYNAMIC_TP] Momentum Fade detected! "
            f"Momentum ratio: {momentum_ratio:.2f} | Body: {body_ratio_vs_avg*100:.1f}% of avg"
        )
        return (True, "momentum_fade")
    
    # ============================================
    # WARUNEK 3: Market Structure Shift (MSS)
    # ============================================
    mss_detected = detect_market_structure_shift(candles, direction, mss_threshold)
    if mss_detected:
        logger.info("[DYNAMIC_TP] Market Structure Shift detected!")
        return (True, "market_structure_shift")
    
    # ============================================
    # WARUNEK 4: Zanik zmienności (Volatility Compression)
    # ============================================
    if atr > 0:
        volatility_ratio = body / atr
        
        # Sprawdź czy kilka świec z rzędu ma małe body
        small_body_count = 0
        for c in candles[-min(len(candles), volatility_compression_candles+1):]:
            c_body = abs(c['close'] - c['open'])
            if c_body <= volatility_compression_ratio * atr:
                small_body_count += 1
        
        if small_body_count >= volatility_compression_candles:
            logger.info(
                f"[DYNAMIC_TP] Volatility Compression detected! "
                f"{small_body_count} candles with body <= {volatility_compression_ratio*100:.0f}% ATR"
            )
            return (True, "volatility_compression")
    
    # Brak sygnału wyjścia - trzymamy pozycję
    return (False, "")


def detect_market_structure_shift(candles: List[Dict], direction: str, threshold: float = 0.002) -> bool:
    """
    Wykrywa zmianę struktury rynku:
    LONG: HH/HL → LH/LL (niższe szczyty, przebite dołki)
    SHORT: LL/LH → HH/HL (wyższe dołki, przebite szczyty)
    
    Args:
        candles: Lista świec (min 6)
        direction: "LONG" lub "SHORT"
        threshold: Próg zmiany (0.002 = 0.2%)
    
    Returns:
        True jeśli wykryto MSS
    """
    
    if len(candles) < 6:
        return False
    
    # Znajdź ostatnie swing points
    highs = [c['high'] for c in candles[-6:]]
    lows = [c['low'] for c in candles[-6:]]
    
    if direction == "LONG":
        # Szukamy LH (lower high) - niższy szczyt niż poprzedni
        recent_highs = highs[-3:]
        if len(recent_highs) >= 3:
            # Sprawdź czy ostatni szczyt jest niższy niż przedostatni
            if recent_highs[-1] < recent_highs[-2] * (1 - threshold):
                # Sprawdź czy przebito ostatni HL (higher low)
                recent_lows = lows[-3:]
                if len(recent_lows) >= 3:
                    # Ostatni dołek niższy niż poprzedni
                    if recent_lows[-1] < recent_lows[-2]:
                        logger.info(
                            f"[MSS] LONG → LH: {recent_highs[-2]:.4f} → {recent_highs[-1]:.4f} | "
                            f"LL: {recent_lows[-2]:.4f} → {recent_lows[-1]:.4f}"
                        )
                        return True
    
    elif direction == "SHORT":
        # Odwrotna logika dla SHORT
        recent_lows = lows[-3:]
        if len(recent_lows) >= 3:
            # Sprawdź czy ostatni dołek jest wyższy niż przedostatni
            if recent_lows[-1] > recent_lows[-2] * (1 + threshold):
                # Sprawdź czy przebito ostatni LH (lower high)
                recent_highs = highs[-3:]
                if len(recent_highs) >= 3:
                    # Ostatni szczyt wyższy niż poprzedni
                    if recent_highs[-1] > recent_highs[-2]:
                        logger.info(
                            f"[MSS] SHORT → HH: {recent_highs[-2]:.4f} → {recent_highs[-1]:.4f} | "
                            f"HL: {recent_lows[-2]:.4f} → {recent_lows[-1]:.4f}"
                        )
                        return True
    
    return False
