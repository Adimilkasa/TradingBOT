"""
Strategia KAMELEON - Heikin-Ashi + EMA50 + Breakout Korpusu + Trailing Stop
================================================================================

KONCEPCJA:
- Świece Heikin-Ashi zamiast zwykłych świec
- EMA50 jako filtr trendu
- Wejście przez breakout korpusu świecy sygnałowej (Buy Stop / Sell Stop)
- Trailing Stop 0.5% (domyślnie)
- Brak sztywnego Take Profit

ZASADY TRENDU:
- LONG: Cena powyżej EMA50, EMA50 nie nachylona w dół
- SHORT: Cena poniżej EMA50, EMA50 nie nachylona w górę  
- NEUTRAL: Cena oscyluje wokół EMA50 → brak transakcji

WARUNKI WEJŚCIA LONG:
1. Trend wzrostowy (cena > EMA50)
2. Korekta w dół (min 1 czerwona świeca HA)
3. Pierwsza zielona świeca HA po korekcie = świeca sygnałowa
4. Cena zamknięcia świecy sygnałowej > EMA50 (lub przywraca cenę ponad EMA50)

PARAMETRY WEJŚCIA LONG:
- ENTRY = body_high (górna część korpusu zielonej świecy) → Buy Stop
- SL = wick_low (najniższy punkt knota świecy)
- Trailing Stop = 0.5% od najwyższej ceny

WARUNKI WEJŚCIA SHORT:
1. Trend spadkowy (cena < EMA50)
2. Korekta w górę (min 1 zielona świeca HA)
3. Pierwsza czerwona świeca HA po korekcie = świeca sygnałowa

PARAMETRY WEJŚCIA SHORT:
- ENTRY = body_low (dolna część korpusu czerwonej świecy) → Sell Stop
- SL = wick_high (najwyższy punkt knota świecy)
- Trailing Stop = 0.5% od najniższej ceny

RYZYKO:
- Domyślnie 1% kapitału na transakcję
- Pozycja obliczana na podstawie dystansu ENTRY → SL

Author: Strategia Kameleon v1.0
"""

import logging
from typing import Dict, Any, List, Optional
from strategies.base_strategy import BaseStrategy

logger = logging.getLogger("kameleon")


class KameleonStrategy(BaseStrategy):
    """
    Strategia Kameleon - Heikin-Ashi + EMA50 + Breakout + Trailing Stop 0.5%
    """
    
    def __init__(
        self,
        timeframe: str = "15m",
        trailing_stop_pct: float = 0.5,
        risk_pct: float = 1.0,
        min_confidence: float = 0.75,
        atr_filter: bool = True,
        entry_threshold: float = 0.1,
        max_sl_pct: Optional[float] = None,
    ):
        super().__init__(name="KAMELEON", timeframe=timeframe)
        
        # Parametry strategii
        self.ema50_period = 50
        self.trailing_stop_pct = trailing_stop_pct  # Domyślnie 0.5%
        self.risk_pct = risk_pct  # Domyślnie 1% kapitału
        self.min_confidence = min_confidence  # Domyślnie 0.75 (75%)
        self.atr_filter = atr_filter  # Domyślnie True - filtr ATR expansion
        self.entry_threshold = entry_threshold  # Procent korpusu dla wejścia (np. 0.1 = 10%)
        self.max_sl_pct = max_sl_pct  # Opcjonalny limit SL jako % ceny wejścia
        
        # Parametry wykrywania trendu
        self.ema_slope_threshold = 0.001  # Min nachylenie EMA50 (0.1%)
        self.neutral_zone_threshold = 0.005  # Strefa neutralna: cena +/- 0.5% od EMA50
        
        # Parametry filtra ATR
        self.atr_period = 14
        self.atr_ema_period = 20  # EMA over ATR to detect expansion
    
    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any],
        consult_ai: bool = True
    ) -> Dict[str, Any]:
        """
        Główna analiza strategii Kameleon.
        
        Args:
            symbol: Para walutowa (np. BTCUSDT)
            direction: LONG lub SHORT
            candles: Słownik świec dla różnych timeframe'ów
            strategic_context: Kontekst strategiczny z innych timeframe'ów
            consult_ai: Czy konsultować decyzję z AI (domyślnie True)
        
        Returns:
            Wynik analizy z parametrami wejścia, SL, trailing stop
        """
        
        self.logger.info(f"[KAMELEON] Starting analysis for {symbol} {direction} on {self.timeframe}")
        
        filters_passed = []
        filters_failed = []
        
        # Pobierz świece dla timeframe
        timeframe_candles = candles.get(self.timeframe, [])
        
        if not timeframe_candles or len(timeframe_candles) < self.ema50_period + 10:
            return self._detailed_rejection(
                f"Insufficient {self.timeframe} data",
                [],
                [f"Need {self.ema50_period + 10}+ candles, got {len(timeframe_candles)}"]
            )
        
        filters_passed.append(f"Data check: {len(timeframe_candles)} candles OK")
        
        # Konwertuj świece na Heikin-Ashi
        ha_candles = self._convert_to_heikin_ashi(timeframe_candles)
        
        # Oblicz EMA50 na podstawie oryginalnych świec (nie HA)
        ema50 = self.calculate_indicator(timeframe_candles, "ema", period=self.ema50_period)
        
        # Oblicz ATR i EMA(ATR) dla filtra zmienności
        atr_values = self.calculate_indicator(timeframe_candles, "atr", period=self.atr_period)
        ema_atr = None
        if atr_values and len(atr_values) >= self.atr_ema_period:
            ema_atr = self._ema(atr_values, self.atr_ema_period)
        
        if not ema50 or len(ema50) < 5:
            return self._detailed_rejection(
                "EMA50 calculation failed",
                filters_passed,
                ["Failed to calculate EMA50"]
            )
        
        filters_passed.append("EMA50 calculated")
        
        # Aktualne wartości
        current_price = timeframe_candles[-1]["close"]
        current_ema50 = ema50[-1]
        
        # Wykryj trend
        trend_state = self._detect_trend(ha_candles, ema50, current_price, current_ema50)
        
        if trend_state["trend"] == "NEUTRAL":
            return self._detailed_rejection(
                "Market in neutral zone near EMA50 - no trades",
                filters_passed,
                [f"Neutral zone: price oscillating around EMA50 (within {self.neutral_zone_threshold*100}%)"]
            )
        
        filters_passed.append(f"Trend detected: {trend_state['trend']}")
        
        # Sprawdź zgodność kierunku z trendem
        if direction == "LONG" and trend_state["trend"] != "UPTREND":
            return self._detailed_rejection(
                "LONG signal but market not in UPTREND",
                filters_passed,
                [f"Market trend: {trend_state['trend']}, required: UPTREND"]
            )
        
        if direction == "SHORT" and trend_state["trend"] != "DOWNTREND":
            return self._detailed_rejection(
                "SHORT signal but market not in DOWNTREND",
                filters_passed,
                [f"Market trend: {trend_state['trend']}, required: DOWNTREND"]
            )
        
        filters_passed.append(f"Direction {direction} matches trend {trend_state['trend']}")
        
        # ✅ FILTR EMA50 DIRECTION: Blokuj sygnały przeciwne do pozycji EMA50
        # Jeśli cena > EMA50 → tylko LONG (SHORT blokowany)
        # Jeśli cena < EMA50 → tylko SHORT (LONG blokowany)
        if direction == "LONG" and current_price < current_ema50:
            return self._detailed_rejection(
                f"LONG blocked: price {current_price:.2f} < EMA50 {current_ema50:.2f}",
                filters_passed,
                [f"ema50_direction_filter: LONG requires price > EMA50"]
            )
        
        if direction == "SHORT" and current_price > current_ema50:
            return self._detailed_rejection(
                f"SHORT blocked: price {current_price:.2f} > EMA50 {current_ema50:.2f}",
                filters_passed,
                [f"ema50_direction_filter: SHORT requires price < EMA50"]
            )
        
        filters_passed.append(f"EMA50 direction filter passed: price vs EMA50 allows {direction}")
        
        # Wykryj świecę sygnałową
        signal_candle = self._detect_signal_candle(ha_candles, ema50, direction)
        
        if not signal_candle["found"]:
            return self._detailed_rejection(
                signal_candle["reason"],
                filters_passed,
                [signal_candle["reason"]]
            )
        
        filters_passed.append(f"Signal candle found: {signal_candle['type']}")
        
        # Oblicz parametry wejścia
        entry_params = self._calculate_entry_params(
            signal_candle,
            direction,
            current_ema50,
            entry_threshold=self.entry_threshold,
        )
        
        if not entry_params["valid"]:
            return self._detailed_rejection(
                entry_params["reason"],
                filters_passed,
                [entry_params["reason"]]
            )
        
        filters_passed.append("Entry parameters calculated")
        
        # Oblicz confidence (jakość setupu)
        confidence = self._calculate_confidence(trend_state, signal_candle, entry_params)
        
        # ✅ FILTR CONFIDENCE: Odrzuć sygnały < min_confidence (domyślnie 0.75)
        if confidence < self.min_confidence:
            return self._detailed_rejection(
                f"Confidence {confidence:.2f} < minimum {self.min_confidence:.2f}",
                filters_passed,
                filters_failed + [f"confidence_too_low: {confidence:.2f} < {self.min_confidence:.2f}"]
            )
        
        filters_passed.append(f"Confidence sufficient: {confidence:.2f} >= {self.min_confidence:.2f}")
        
        # ✅ FILTR ATR EXPANSION: Wymagaj rosnącej zmienności (ATR > EMA_ATR)
        if self.atr_filter and ema_atr and len(ema_atr) > 0 and atr_values and len(atr_values) > 0:
            current_atr = atr_values[-1]
            current_ema_atr = ema_atr[-1]
            
            if current_atr <= current_ema_atr:
                return self._detailed_rejection(
                    f"ATR expansion required: {current_atr:.2f} <= EMA(ATR) {current_ema_atr:.2f}",
                    filters_passed,
                    filters_failed + [f"atr_expansion_missing: ATR {current_atr:.2f} <= EMA_ATR {current_ema_atr:.2f}"]
                )
            
            atr_expansion_pct = ((current_atr - current_ema_atr) / current_ema_atr) * 100
            filters_passed.append(f"ATR expansion detected: {atr_expansion_pct:.1f}% above EMA")
        
        # Przygotuj metadata dla AI
        metadata = {}
        if atr_values and ema_atr and len(atr_values) > 0 and len(ema_atr) > 0:
            atr_data = {
                "atr": atr_values[-1],
                "ema_atr": ema_atr[-1],
                "atr_expansion_pct": ((atr_values[-1] - ema_atr[-1]) / ema_atr[-1]) * 100
            }
        
        metadata = {
            "strategy": "KAMELEON",
            "timeframe": self.timeframe,
            "trend": trend_state["trend"],
            "ema50": current_ema50,
            "ema50_slope": trend_state.get("ema_slope", 0),
            "atr_filter": atr_data,
            "signal_candle": {
                "type": signal_candle["type"],
                "body_high": signal_candle["body_high"],
                "body_low": signal_candle["body_low"],
                "wick_high": signal_candle["wick_high"],
                "wick_low": signal_candle["wick_low"],
                "body_size": signal_candle["body_size"],
                "total_size": signal_candle["total_size"]
            },
            "entry_type": entry_params["order_type"],
            "entry_price": entry_params["entry_price"],
            "sl_price": entry_params["sl_price"],
            "sl_distance_pct": entry_params["sl_distance_pct"],
            "sl_capped": entry_params.get("sl_capped", False),
            "trailing_stop_pct": self.trailing_stop_pct,
            "risk_pct": self.risk_pct
        }
        
        # Zwróć wynik analizy
        return {
            "should_trade": True,
            "consult_ai": consult_ai,
            "confidence": confidence,
            "direction": direction,
            # Ujednolicenie struktury sygnału na potrzeby egzekutora
            "signal": direction,  # kompatybilność wsteczna
            "entry_price": entry_params["entry_price"],
            "stop_loss": entry_params["sl_price"],
            "sl_distance_pct": entry_params["sl_distance_pct"],
            "entry_conditions": {
                "type": entry_params["order_type"],  # "buy_stop" lub "sell_stop"
                "price": entry_params["entry_price"],
                "wait_for_breakout": True  # Czekamy na wybicie korpusu
            },
            "sl_params": {
                "type": "fixed_price",
                "price": entry_params["sl_price"],
                "percent": entry_params["sl_distance_pct"],
                "capped": entry_params.get("sl_capped", False),
            },
            "tp_params": {
                "type": "trailing",
                "trailing_stop_pct": self.trailing_stop_pct,
                "no_fixed_tp": True  # Brak sztywnego TP
            },
            "reasoning": self._build_reasoning(direction, trend_state, signal_candle, entry_params),
            "filters_passed": filters_passed,
            "filters_failed": [],
            "metadata": metadata
        }
    
    def _convert_to_heikin_ashi(self, candles: List[Dict]) -> List[Dict]:
        """
        Konwertuje zwykłe świece na Heikin-Ashi.
        
        Formuły Heikin-Ashi:
        - HA_Close = (Open + High + Low + Close) / 4
        - HA_Open = (Previous HA_Open + Previous HA_Close) / 2
        - HA_High = max(High, HA_Open, HA_Close)
        - HA_Low = min(Low, HA_Open, HA_Close)
        """
        ha_candles = []
        
        for i, candle in enumerate(candles):
            if i == 0:
                # Pierwsza świeca: HA = zwykła świeca
                ha_open = candle["open"]
                ha_close = (candle["open"] + candle["high"] + candle["low"] + candle["close"]) / 4
                ha_high = candle["high"]
                ha_low = candle["low"]
            else:
                # Kolejne świece
                prev_ha = ha_candles[-1]
                ha_close = (candle["open"] + candle["high"] + candle["low"] + candle["close"]) / 4
                ha_open = (prev_ha["open"] + prev_ha["close"]) / 2
                ha_high = max(candle["high"], ha_open, ha_close)
                ha_low = min(candle["low"], ha_open, ha_close)
            
            ha_candles.append({
                "timestamp": candle["timestamp"],
                "open": ha_open,
                "high": ha_high,
                "low": ha_low,
                "close": ha_close,
                "volume": candle["volume"],
                "is_green": ha_close > ha_open,
                "is_red": ha_close < ha_open,
                "body_high": max(ha_open, ha_close),
                "body_low": min(ha_open, ha_close),
                "wick_high": ha_high,
                "wick_low": ha_low,
                "body_size": abs(ha_close - ha_open),
                "total_size": ha_high - ha_low
            })
        
        return ha_candles
    
    def _detect_trend(self, ha_candles: List[Dict], ema50: List[float], 
                     current_price: float, current_ema50: float) -> Dict[str, Any]:
        """
        Wykrywa trend na podstawie EMA50 i świec Heikin-Ashi.
        
        Returns:
            {
                "trend": "UPTREND" | "DOWNTREND" | "NEUTRAL",
                "ema_slope": float,
                "price_distance_from_ema": float (%)
            }
        """
        # Oblicz nachylenie EMA50 (ostatnie 5 świec)
        if len(ema50) >= 5:
            ema_slope = (ema50[-1] - ema50[-5]) / ema50[-5]
        else:
            ema_slope = 0
        
        # Odległość ceny od EMA50
        price_distance_pct = (current_price - current_ema50) / current_ema50
        
        # Strefa neutralna: cena oscyluje wokół EMA50
        if abs(price_distance_pct) < self.neutral_zone_threshold:
            # Sprawdź czy ostatnie świece przebijają EMA50
            recent_crossings = 0
            for i in range(-10, 0):
                if i < -len(ha_candles):
                    break
                candle = ha_candles[i]
                ema_val = ema50[i]
                if (candle["high"] > ema_val > candle["low"]):
                    recent_crossings += 1
            
            if recent_crossings >= 3:
                return {
                    "trend": "NEUTRAL",
                    "ema_slope": ema_slope,
                    "price_distance_from_ema": price_distance_pct,
                    "reason": f"Price crossing EMA50 {recent_crossings} times in last 10 candles"
                }
        
        # Trend wzrostowy
        if price_distance_pct > 0 and ema_slope > -self.ema_slope_threshold:
            return {
                "trend": "UPTREND",
                "ema_slope": ema_slope,
                "price_distance_from_ema": price_distance_pct
            }
        
        # Trend spadkowy
        if price_distance_pct < 0 and ema_slope < self.ema_slope_threshold:
            return {
                "trend": "DOWNTREND",
                "ema_slope": ema_slope,
                "price_distance_from_ema": price_distance_pct
            }
        
        # Brak wyraźnego trendu
        return {
            "trend": "NEUTRAL",
            "ema_slope": ema_slope,
            "price_distance_from_ema": price_distance_pct,
            "reason": "EMA50 flat or conflicting with price position"
        }
    
    def _detect_signal_candle(self, ha_candles: List[Dict], ema50: List[float], 
                             direction: str) -> Dict[str, Any]:
        """
        Wykrywa świecę sygnałową po korekcie.
        
        LONG: Po korekcie w dół (czerwone świece) → pierwsza zielona świeca
        SHORT: Po korekcie w górę (zielone świece) → pierwsza czerwona świeca
        
        Returns:
            {
                "found": bool,
                "reason": str,
                "type": "GREEN_AFTER_RED" | "RED_AFTER_GREEN",
                "body_high": float,
                "body_low": float,
                "wick_high": float,
                "wick_low": float,
                "body_size": float,
                "total_size": float
            }
        """
        if len(ha_candles) < 3:
            return {"found": False, "reason": "Not enough HA candles"}
        
        # Ostatnia zamknięta świeca = potencjalna świeca sygnałowa
        signal = ha_candles[-1]
        
        if direction == "LONG":
            # LONG: szukamy zielonej świecy po czerwonej (korekta w dół)
            if not signal["is_green"]:
                return {"found": False, "reason": "Last HA candle not green (waiting for bullish signal)"}
            
            # Sprawdź czy była korekta (min 1 czerwona świeca przed)
            correction_found = False
            for i in range(-2, max(-6, -len(ha_candles)), -1):
                if ha_candles[i]["is_red"]:
                    correction_found = True
                    break
            
            if not correction_found:
                return {"found": False, "reason": "No red HA correction before green signal candle"}
            
            # Sprawdź czy cena zamknięcia > EMA50 (lub przywraca cenę ponad EMA50)
            current_ema50 = ema50[-1]
            if signal["close"] < current_ema50 * 0.995:  # Tolerancja 0.5%
                return {
                    "found": False, 
                    "reason": f"Signal candle close {signal['close']:.2f} below EMA50 {current_ema50:.2f}"
                }
            
            return {
                "found": True,
                "type": "GREEN_AFTER_RED",
                "body_high": signal["body_high"],
                "body_low": signal["body_low"],
                "wick_high": signal["wick_high"],
                "wick_low": signal["wick_low"],
                "body_size": signal["body_size"],
                "total_size": signal["total_size"],
                "close": signal["close"],
                "open": signal["open"]
            }
        
        elif direction == "SHORT":
            # SHORT: szukamy czerwonej świecy po zielonej (korekta w górę)
            if not signal["is_red"]:
                return {"found": False, "reason": "Last HA candle not red (waiting for bearish signal)"}
            
            # Sprawdź czy była korekta (min 1 zielona świeca przed)
            correction_found = False
            for i in range(-2, max(-6, -len(ha_candles)), -1):
                if ha_candles[i]["is_green"]:
                    correction_found = True
                    break
            
            if not correction_found:
                return {"found": False, "reason": "No green HA correction before red signal candle"}
            
            # Sprawdź czy cena zamknięcia < EMA50
            current_ema50 = ema50[-1]
            if signal["close"] > current_ema50 * 1.005:  # Tolerancja 0.5%
                return {
                    "found": False,
                    "reason": f"Signal candle close {signal['close']:.2f} above EMA50 {current_ema50:.2f}"
                }
            
            return {
                "found": True,
                "type": "RED_AFTER_GREEN",
                "body_high": signal["body_high"],
                "body_low": signal["body_low"],
                "wick_high": signal["wick_high"],
                "wick_low": signal["wick_low"],
                "body_size": signal["body_size"],
                "total_size": signal["total_size"],
                "close": signal["close"],
                "open": signal["open"]
            }
        
        return {"found": False, "reason": f"Invalid direction: {direction}"}
    
    def _calculate_entry_params(self, signal_candle: Dict, direction: str, 
                                current_ema50: float, entry_threshold: Optional[float] = None) -> Dict[str, Any]:
        """
        Oblicza parametry wejścia: ENTRY (na % korpusu świecy) i SL.
        
        LONG:
        - ENTRY = body_low + (body_size * entry_threshold) - wejście na % korpusu
        - SL = wick_low (najniższy punkt knota)
        
        SHORT:
        - ENTRY = body_high - (body_size * entry_threshold) - wejście na % korpusu
        - SL = wick_high (najwyższy punkt knota)
        
        Args:
            entry_threshold: Próg wejścia (0.5 = 50% korpusu, 0.3 = 30%, 0.2 = 20%, 0.1 = 10%).
                Jeśli None, używa self.entry_threshold.
        """
        threshold = entry_threshold if entry_threshold is not None else getattr(self, "entry_threshold", 0.1)
        max_sl_pct = getattr(self, "max_sl_pct", None)
        sl_capped = False

        if direction == "LONG":
            # Wejście na % korpusu od dołu
            entry_price = signal_candle["body_low"] + (signal_candle["body_size"] * threshold)
            sl_price = signal_candle["wick_low"]
            order_type = "market"
            
            # Walidacja: entry musi być > SL
            if entry_price <= sl_price:
                return {
                    "valid": False,
                    "reason": f"Invalid LONG setup: entry {entry_price:.2f} <= SL {sl_price:.2f}"
                }
            
            sl_distance_pct = ((entry_price - sl_price) / entry_price) * 100

            # Cap SL distance if max_sl_pct is set
            if max_sl_pct is not None and sl_distance_pct > max_sl_pct:
                sl_price = entry_price * (1 - max_sl_pct / 100)
                sl_distance_pct = max_sl_pct
                sl_capped = True
            
            return {
                "valid": True,
                "order_type": order_type,
                "entry_price": entry_price,
                "sl_price": sl_price,
                "sl_distance_pct": sl_distance_pct,
                "sl_capped": sl_capped,
            }
        
        elif direction == "SHORT":
            # Wejście na % korpusu od góry
            entry_price = signal_candle["body_high"] - (signal_candle["body_size"] * threshold)
            sl_price = signal_candle["wick_high"]
            order_type = "market"
            
            # Walidacja: entry musi być < SL
            if entry_price >= sl_price:
                return {
                    "valid": False,
                    "reason": f"Invalid SHORT setup: entry {entry_price:.2f} >= SL {sl_price:.2f}"
                }
            
            sl_distance_pct = ((sl_price - entry_price) / entry_price) * 100

            # Cap SL distance if max_sl_pct is set
            if max_sl_pct is not None and sl_distance_pct > max_sl_pct:
                sl_price = entry_price * (1 + max_sl_pct / 100)
                sl_distance_pct = max_sl_pct
                sl_capped = True
            
            return {
                "valid": True,
                "order_type": order_type,
                "entry_price": entry_price,
                "sl_price": sl_price,
                "sl_distance_pct": sl_distance_pct,
                "sl_capped": sl_capped,
            }
        
        return {"valid": False, "reason": f"Invalid direction: {direction}"}
    
    def _calculate_confidence(self, trend_state: Dict, signal_candle: Dict, 
                             entry_params: Dict) -> float:
        """
        Oblicza confidence (0-1) na podstawie jakości setupu.
        
        Czynniki:
        - Siła trendu (nachylenie EMA50)
        - Wielkość korpusu świecy sygnałowej
        - Stosunek korpusu do całkowitej wielkości świecy
        - Dystans do SL (im mniejszy, tym lepiej)
        """
        confidence = 0.5  # Bazowa wartość
        
        # 1. Siła trendu (max +0.2)
        ema_slope = abs(trend_state.get("ema_slope", 0))
        if ema_slope > 0.01:  # Silne nachylenie (>1%)
            confidence += 0.2
        elif ema_slope > 0.005:  # Średnie nachylenie (>0.5%)
            confidence += 0.1
        
        # 2. Wielkość korpusu świecy (max +0.15)
        body_ratio = signal_candle["body_size"] / signal_candle["total_size"] if signal_candle["total_size"] > 0 else 0
        if body_ratio > 0.7:  # Korpus > 70% całkowitej wielkości
            confidence += 0.15
        elif body_ratio > 0.5:
            confidence += 0.1
        
        # 3. Dystans do SL (max +0.15)
        sl_distance = entry_params["sl_distance_pct"]
        if sl_distance < 1.0:  # SL < 1%
            confidence += 0.15
        elif sl_distance < 2.0:  # SL < 2%
            confidence += 0.1
        elif sl_distance < 3.0:  # SL < 3%
            confidence += 0.05
        
        return min(confidence, 1.0)  # Max 1.0
    
    def _build_reasoning(self, direction: str, trend_state: Dict, 
                        signal_candle: Dict, entry_params: Dict) -> str:
        """
        Buduje tekstowe uzasadnienie dla setupu.
        """
        reasoning = f"[KAMELEON {self.timeframe}] {direction} setup:\n"
        reasoning += f"- Trend: {trend_state['trend']} (EMA50 slope: {trend_state['ema_slope']*100:.2f}%)\n"
        reasoning += f"- Signal: {signal_candle['type']} (body: {signal_candle['body_size']:.2f}, total: {signal_candle['total_size']:.2f})\n"
        reasoning += f"- Entry: {entry_params['order_type'].upper()} @ {entry_params['entry_price']:.2f}\n"
        reasoning += f"- SL: {entry_params['sl_price']:.2f} (distance: {entry_params['sl_distance_pct']:.2f}%)\n"
        reasoning += f"- Trailing Stop: {self.trailing_stop_pct}%\n"
        reasoning += f"- Risk: {self.risk_pct}% of capital"
        
        return reasoning
    
    def _detailed_rejection(self, reason: str, filters_passed: List[str], 
                           filters_failed: List[str]) -> Dict[str, Any]:
        """
        Zwraca szczegółową odpowiedź odrzucenia.
        """
        return {
            "should_trade": False,
            "confidence": 0.0,
            "reasoning": reason,
            "filters_passed": filters_passed,
            "filters_failed": filters_failed
        }
    
    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        """
        Zwraca dodatkowe informacje dla AI o strategii Kameleon.
        """
        if not analysis.get("should_trade"):
            return ""
        
        metadata = analysis.get("metadata", {})
        
        prompt = f"""
STRATEGIA: KAMELEON (Heikin-Ashi + EMA50 + Breakout + Trailing Stop)

KONTEKST SETUPU:
- Timeframe: {metadata.get('timeframe', 'N/A')}
- Trend: {metadata.get('trend', 'N/A')}
- EMA50: {metadata.get('ema50', 0):.2f}
- EMA50 slope: {metadata.get('ema50_slope', 0)*100:.2f}%

ŚWIECA SYGNAŁOWA (Heikin-Ashi):
- Typ: {metadata.get('signal_candle', {}).get('type', 'N/A')}
- Body: {metadata.get('signal_candle', {}).get('body_low', 0):.2f} - {metadata.get('signal_candle', {}).get('body_high', 0):.2f}
- Wick: {metadata.get('signal_candle', {}).get('wick_low', 0):.2f} - {metadata.get('signal_candle', {}).get('wick_high', 0):.2f}
- Body size: {metadata.get('signal_candle', {}).get('body_size', 0):.2f}

PARAMETRY WEJŚCIA:
- Entry type: {metadata.get('entry_type', 'N/A').upper()} (czeka na breakout korpusu)
- Entry price: {metadata.get('entry_price', 0):.2f}
- SL price: {metadata.get('sl_price', 0):.2f}
- SL distance: {metadata.get('sl_distance_pct', 0):.2f}%
- Trailing Stop: {metadata.get('trailing_stop_pct', 0.5)}%

UWAGI:
- Wejście następuje TYLKO po wybiciu korpusu świecy (Buy Stop / Sell Stop)
- BRAK sztywnego Take Profit - tylko Trailing Stop
- Risk: {metadata.get('risk_pct', 1.0)}% kapitału na transakcję
"""
        return prompt
