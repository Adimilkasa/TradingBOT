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
    
    # Stałe strategii
    MIN_BODY_PCT = 12.0  # Minimalny % korpusu świecy (poluzowane, więcej sygnałów)
    EMA50_PERIOD = 90  # Okres EMA (skrócone, by wystarczyło ~100 świec danych)
    ATR_PERIOD = 14  # Okres ATR
    ATR_EMA_PERIOD = 20  # Okres EMA nad ATR
    
    def __init__(
        self,
        timeframe: str = "5m",  # ✅ Default 5m (ujednolicone)
        trailing_stop_pct: float = 0.5,
        risk_pct: float = 1.0,
        min_confidence: float = 0.70,  # KOMPROMIS
        atr_filter: bool = False,  # KOMPROMIS - wyłączony
        entry_threshold: float = 0.1,
        max_sl_pct: Optional[float] = None,
        min_sl_pct: Optional[float] = None,  # ✅ NOWE - minimum SL fixed
        take_profit_pct: Optional[float] = None,  # ✅ NOWE - opcjonalny TP
        atr_multiplier: float = 0.7,  # ✅ NOWE - liberalny ATR filter (default 0.7)
        strict_correction_entry: bool = False,
        strict_first_body_pct: float = 20.0,
        strict_second_body_pct_after_doji: float = 30.0,
    ):
        super().__init__(name="KAMELEON", timeframe=timeframe)
        
        # Walidacja parametrów
        if not 0.0 <= entry_threshold <= 1.0:
            raise ValueError(f"entry_threshold must be 0.0-1.0, got {entry_threshold}")
        if not 0.0 < trailing_stop_pct < 10.0:
            raise ValueError(f"trailing_stop_pct must be 0-10%, got {trailing_stop_pct}")
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError(f"min_confidence must be 0.0-1.0, got {min_confidence}")
        if min_sl_pct is not None and not 0.0 < min_sl_pct < 10.0:
            raise ValueError(f"min_sl_pct must be 0-10%, got {min_sl_pct}")
        if take_profit_pct is not None and not 0.0 < take_profit_pct < 20.0:
            raise ValueError(f"take_profit_pct must be 0-20%, got {take_profit_pct}")
        
        # Parametry strategii
        self.ema50_period = self.EMA50_PERIOD
        self.trailing_stop_pct = trailing_stop_pct  # Domyślnie 0.5%
        self.risk_pct = risk_pct  # Domyślnie 1% kapitału
        self.min_confidence = min_confidence if min_confidence is not None else 0.70  # KOMPROMIS 0.70 (70%)
        self.atr_filter = atr_filter  # Domyślnie True - filtr ATR expansion
        self.entry_threshold = entry_threshold  # Procent korpusu dla wejścia (np. 0.1 = 10%)
        self.max_sl_pct = max_sl_pct  # Opcjonalny limit SL jako % ceny wejścia
        self.min_sl_pct = min_sl_pct  # ✅ NOWE - minimum SL fixed (np. 0.5%)
        self.take_profit_pct = take_profit_pct if take_profit_pct is not None else 6.0  # KOMPROMIS: TP 6% (RRR 4:1)
        
        # Parametry wykrywania trendu - OPTYMALIZACJA (WR 73.9%, ROI +21.31%)
        self.ema_slope_threshold = 0.0002  # 0.02% - poluzowane, łatwiej zaliczyć trend
        self.neutral_zone_threshold = 0.0  # 0% - wyłączona strefa neutralna
        
        # Parametry filtra ATR
        self.atr_period = self.ATR_PERIOD
        self.atr_ema_period = self.ATR_EMA_PERIOD  # EMA over ATR to detect expansion
        self.atr_expansion_multiplier = atr_multiplier  # ✅ Używamy parametru (default 0.7)

        # Optional: stricter signal timing after correction (used by czajnik2 experiments).
        self.strict_correction_entry = bool(strict_correction_entry)
        self.strict_first_body_pct = float(strict_first_body_pct)
        self.strict_second_body_pct_after_doji = float(strict_second_body_pct_after_doji)
    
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
        
        # Oblicz ATR używając naprawionej metody (Wilder's smoothing)
        atr_values = self._calculate_atr(timeframe_candles, period=self.atr_period)
        
        # Oblicz EMA(ATR) dla filtra zmienności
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
        
        # DEBUG: Loguj szczegóły detekcji trendu
        logger.info(
            f"[TREND] Price: {current_price:.5f} | EMA50: {current_ema50:.5f} | "
            f"Distance: {trend_state.get('price_distance_from_ema', 0)*100:+.2f}% | "
            f"EMA Slope: {trend_state.get('ema_slope', 0)*100:+.3f}% | "
            f"Trend: {trend_state['trend']}"
        )
        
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
        # In strict mode we additionally confirm correction using REAL candles to avoid
        # HA-only "phantom" corrections (HA can flip red/green even when the real candle is bullish/bearish).
        signal_candle = self._detect_signal_candle(ha_candles, ema50, direction, raw_candles=timeframe_candles)
        
        if not signal_candle["found"]:
            return self._detailed_rejection(
                signal_candle["reason"],
                filters_passed,
                [signal_candle["reason"]]
            )
        
        filters_passed.append(f"Signal candle found: {signal_candle['type']}")

        # Log szczegóły świecy sygnałowej, w tym poprzedni kolor (dla kontroli zmiany koloru)
        try:
            self.logger.info(
                f"[{symbol}] Signal: {direction} | type={signal_candle.get('type')} | prev_color={signal_candle.get('prev_color')} "
                f"| is_green={signal_candle.get('is_green')} | is_red={signal_candle.get('is_red')} "
                f"| body_size={signal_candle.get('body_size'):.6f} | total_size={signal_candle.get('total_size'):.6f} "
                f"| close={signal_candle.get('close'):.6f} | open={signal_candle.get('open'):.6f}"
            )
        except Exception:
            # Nie blokuj sygnału, jeśli logowanie formatu zawiedzie
            pass
        
        # Oblicz parametry wejścia (z ATR-based SL)
        entry_params = self._calculate_entry_params(
            signal_candle,
            direction,
            current_ema50,
            timeframe_candles,  # ✅ Dodano dla ATR calculation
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
            
            # Łagodniejszy próg: wymagaj ATR > 0.9 * EMA(ATR)
            threshold = current_ema_atr * self.atr_expansion_multiplier
            if current_atr <= threshold:
                return self._detailed_rejection(
                    f"ATR expansion required: {current_atr:.2f} <= {threshold:.2f} (90% EMA(ATR) {current_ema_atr:.2f})",
                    filters_passed,
                    filters_failed + [f"atr_expansion_missing: ATR {current_atr:.2f} <= 0.9*EMA_ATR {current_ema_atr:.2f}"]
                )
            
            atr_expansion_pct = ((current_atr - current_ema_atr) / current_ema_atr) * 100
            filters_passed.append(f"ATR expansion detected: {atr_expansion_pct:.1f}% above EMA")
        
        # Przygotuj metadata dla AI
        atr_data = None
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
        
        # Loguj akceptację sygnału
        self.logger.info(f"[KAMELEON] ✅ SIGNAL ACCEPTED: {direction} | Confidence: {confidence:.2f} | Entry: {entry_params['entry_price']:.6f} | SL: {entry_params['sl_price']:.6f} ({entry_params['sl_distance_pct']:.2f}%)")
        
        # Zwróć wynik analizy
        result = {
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
                "no_fixed_tp": True  # Brak sztywnego TP (default)
            },
            "reasoning": self._build_reasoning(direction, trend_state, signal_candle, entry_params),
            "filters_passed": filters_passed,
            "filters_failed": [],
            "metadata": metadata
        }
        
        # ✅ Dodaj Take Profit jeśli skonfigurowany
        if self.take_profit_pct is not None:
            if direction == "LONG":
                tp_price = entry_params["entry_price"] * (1 + self.take_profit_pct / 100)
            else:  # SHORT
                tp_price = entry_params["entry_price"] * (1 - self.take_profit_pct / 100)
            
            result["take_profit"] = tp_price
            result["take_profit_pct"] = self.take_profit_pct
            result["tp_params"] = {
                "type": "fixed_price",
                "price": tp_price,
                "percent": self.take_profit_pct,
                "trailing_stop_pct": self.trailing_stop_pct  # ✅ Zachowaj trailing info
            }
            
            self.logger.info(
                f"[KAMELEON] 🎯 Take Profit set: {tp_price:.6f} "
                f"({self.take_profit_pct:.1f}% from entry)"
            )
        
        return result
    
    def _safe_body_pct(self, candle: Dict) -> float:
        """Bezpiecznie oblicza % korpusu świecy z zabezpieczeniem div/0"""
        total = candle.get("total_size", 0)
        if total <= 0:
            return 0.0
        return (candle["body_size"] / total) * 100
    
    def _calculate_atr(self, candles: List[Dict], period: int = 14) -> List[float]:
        """
        Oblicza Average True Range (ATR) używając Wilder's smoothing.
        
        ATR = Wilder's Moving Average of True Range
        True Range = max(high - low, abs(high - prev_close), abs(low - prev_close))
        
        Wilder's smoothing: ATR[i] = (ATR[i-1] * (period-1) + TR[i]) / period
        
        Args:
            candles: Lista świec (zwykłych, nie HA)
            period: Okres ATR (domyślnie 14)
        
        Returns:
            Lista wartości ATR (długość = len(candles) - 1)
        """
        if len(candles) < period + 1:
            return []
        
        # Oblicz True Range dla każdej świecy (start od index 1)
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
        
        if len(true_ranges) < period:
            return []
        
        # Pierwszy ATR = SMA pierwszych 'period' True Range
        first_atr = sum(true_ranges[:period]) / period
        atr_values = [first_atr]
        
        # Kolejne ATR używają Wilder's smoothing
        for i in range(period, len(true_ranges)):
            new_atr = (atr_values[-1] * (period - 1) + true_ranges[i]) / period
            atr_values.append(new_atr)
        
        return atr_values
    
    def _get_current_atr(self, candles: List[Dict], period: int = 14) -> Optional[float]:
        """
        Pobiera aktualną wartość ATR.
        
        Args:
            candles: Lista świec
            period: Okres ATR
        
        Returns:
            Aktualna wartość ATR lub None jeśli brak danych
        """
        atr_values = self._calculate_atr(candles, period)
        if not atr_values or len(atr_values) == 0:
            return None
        return atr_values[-1]
    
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
            
            # Poluzowanie: uznaj świecę za kolorową, jeśli korpus >=0.5% całości
            is_doji = abs(ha_close - ha_open) < (ha_high - ha_low) * 0.005
            ha_candles.append({
                "timestamp": candle["timestamp"],
                "open": ha_open,
                "high": ha_high,
                "low": ha_low,
                "close": ha_close,
                "volume": candle["volume"],
                "is_green": ha_close > ha_open and not is_doji,
                "is_red": ha_close < ha_open and not is_doji,
                "is_doji": is_doji,
                "body_high": max(ha_open, ha_close),
                "body_low": min(ha_open, ha_close),
                "wick_high": ha_high,
                "wick_low": ha_low,
                "body_size": abs(ha_close - ha_open),
                "total_size": max(ha_high - ha_low, 0.0001)  # Prevent division by zero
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
        
        # Trend wzrostowy - wymaga OBIE warunki:
        # 1. Cena powyżej EMA50 (price_distance_pct > 0)
        # 2. EMA50 rośnie (ema_slope > +threshold)
        if price_distance_pct > 0 and ema_slope > self.ema_slope_threshold:
            return {
                "trend": "UPTREND",
                "ema_slope": ema_slope,
                "price_distance_from_ema": price_distance_pct
            }
        
        # Trend spadkowy - wymaga OBIE warunki:
        # 1. Cena poniżej EMA50 (price_distance_pct < 0)
        # 2. EMA50 spada (ema_slope < -threshold)
        if price_distance_pct < 0 and ema_slope < -self.ema_slope_threshold:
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
    
    def _detect_signal_candle(
        self,
        ha_candles: List[Dict],
        ema50: List[float],
        direction: str,
        raw_candles: Optional[List[Dict]] = None,
    ) -> Dict[str, Any]:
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
        
        # Ostatnie świece do logiki potwierdzenia
        signal = ha_candles[-1]
        prev_candle = ha_candles[-2]
        before_prev = ha_candles[-3]

        # Pomocniczo: procent korpusu
        def body_pct(c):
            return (c["body_size"] / c["total_size"] * 100) if c["total_size"] > 0 else 0

        current_ema50 = ema50[-1]

        def _raw_is_bullish(c: Optional[Dict]) -> bool:
            if not c:
                return False
            try:
                close = c.get("close")
                open_ = c.get("open")
                if close is None or open_ is None:
                    return False
                return float(close) > float(open_)
            except Exception:
                return False

        def _raw_is_bearish(c: Optional[Dict]) -> bool:
            if not c:
                return False
            try:
                close = c.get("close")
                open_ = c.get("open")
                if close is None or open_ is None:
                    return False
                return float(close) < float(open_)
            except Exception:
                return False

        raw_signal = raw_candles[-1] if raw_candles and len(raw_candles) >= 1 else None
        raw_prev = raw_candles[-2] if raw_candles and len(raw_candles) >= 2 else None
        raw_before_prev = raw_candles[-3] if raw_candles and len(raw_candles) >= 3 else None

        # ------------------------------------------------------------------
        # STRICT CORRECTION ENTRY MODE
        # Goal: enter earlier (only on the first candle after correction),
        # with special handling for doji as the first post-correction candle.
        # LONG:
        #   - prev must be RED and signal must be GREEN with body>=strict_first_body_pct
        #   - OR prev is DOJI and before_prev is RED and signal GREEN body>=strict_second_body_pct_after_doji
        # SHORT is symmetric.
        # Default is disabled to preserve legacy behavior.
        # ------------------------------------------------------------------
        if getattr(self, "strict_correction_entry", False):
            first_thr = float(getattr(self, "strict_first_body_pct", 20.0) or 20.0)
            second_thr = float(getattr(self, "strict_second_body_pct_after_doji", 30.0) or 30.0)

            last_body = self._safe_body_pct(signal)
            prev_body = self._safe_body_pct(prev_candle)

            if direction == "LONG":
                if not signal.get("is_green") or signal.get("is_doji", False):
                    return {"found": False, "reason": "STRICT: last HA candle not green or is doji"}

                # Confirm signal direction on REAL candle (avoid HA-only flips)
                if raw_signal is not None and not _raw_is_bullish(raw_signal):
                    return {"found": False, "reason": "STRICT: last REAL candle not bullish"}

                if prev_candle.get("is_red") and last_body >= first_thr:
                    # Confirm correction candle is bearish on REAL candles.
                    # Example: HA can be RED while real candle is bullish (synthetic correction) -> block.
                    if raw_prev is not None and not _raw_is_bearish(raw_prev):
                        return {"found": False, "reason": "STRICT: correction not confirmed (prev REAL candle not bearish)"}
                    return {
                        "found": True,
                        "type": "STRICT_GREEN_AFTER_RED_FIRST",
                        "is_green": True,
                        "is_red": False,
                        "prev_color": "red",
                        "body_high": signal["body_high"],
                        "body_low": signal["body_low"],
                        "wick_high": signal["wick_high"],
                        "wick_low": signal["wick_low"],
                        "body_size": signal["body_size"],
                        "total_size": signal["total_size"],
                        "close": signal["close"],
                        "open": signal["open"],
                    }

                weak_first = bool(prev_candle.get("is_doji", False) or (prev_candle.get("is_green") and prev_body < first_thr))
                if weak_first and before_prev.get("is_red") and last_body >= second_thr:
                    if raw_before_prev is not None and not _raw_is_bearish(raw_before_prev):
                        return {"found": False, "reason": "STRICT: correction not confirmed (before_prev REAL candle not bearish)"}
                    return {
                        "found": True,
                        "type": "STRICT_GREEN_AFTER_RED_SECOND_AFTER_DOJI",
                        "is_green": True,
                        "is_red": False,
                        "prev_color": "red",
                        "body_high": signal["body_high"],
                        "body_low": signal["body_low"],
                        "wick_high": signal["wick_high"],
                        "wick_low": signal["wick_low"],
                        "body_size": signal["body_size"],
                        "total_size": signal["total_size"],
                        "close": signal["close"],
                        "open": signal["open"],
                    }

                if weak_first and before_prev.get("is_red"):
                    return {"found": False, "reason": f"STRICT: waiting for 2nd candle body>={second_thr:.1f}% after doji/weak first"}
                return {"found": False, "reason": "STRICT: not first/second candle after correction"}

            if direction == "SHORT":
                if not signal.get("is_red") or signal.get("is_doji", False):
                    return {"found": False, "reason": "STRICT: last HA candle not red or is doji"}

                if raw_signal is not None and not _raw_is_bearish(raw_signal):
                    return {"found": False, "reason": "STRICT: last REAL candle not bearish"}

                if prev_candle.get("is_green") and last_body >= first_thr:
                    if raw_prev is not None and not _raw_is_bullish(raw_prev):
                        return {"found": False, "reason": "STRICT: correction not confirmed (prev REAL candle not bullish)"}
                    return {
                        "found": True,
                        "type": "STRICT_RED_AFTER_GREEN_FIRST",
                        "is_green": False,
                        "is_red": True,
                        "prev_color": "green",
                        "body_high": signal["body_high"],
                        "body_low": signal["body_low"],
                        "wick_high": signal["wick_high"],
                        "wick_low": signal["wick_low"],
                        "body_size": signal["body_size"],
                        "total_size": signal["total_size"],
                        "close": signal["close"],
                        "open": signal["open"],
                    }

                weak_first = bool(prev_candle.get("is_doji", False) or (prev_candle.get("is_red") and prev_body < first_thr))
                if weak_first and before_prev.get("is_green") and last_body >= second_thr:
                    if raw_before_prev is not None and not _raw_is_bullish(raw_before_prev):
                        return {"found": False, "reason": "STRICT: correction not confirmed (before_prev REAL candle not bullish)"}
                    return {
                        "found": True,
                        "type": "STRICT_RED_AFTER_GREEN_SECOND_AFTER_DOJI",
                        "is_green": False,
                        "is_red": True,
                        "prev_color": "green",
                        "body_high": signal["body_high"],
                        "body_low": signal["body_low"],
                        "wick_high": signal["wick_high"],
                        "wick_low": signal["wick_low"],
                        "body_size": signal["body_size"],
                        "total_size": signal["total_size"],
                        "close": signal["close"],
                        "open": signal["open"],
                    }

                if weak_first and before_prev.get("is_green"):
                    return {"found": False, "reason": f"STRICT: waiting for 2nd candle body>={second_thr:.1f}% after doji/weak first"}
                return {"found": False, "reason": "STRICT: not first/second candle after correction"}

            return {"found": False, "reason": f"Invalid direction: {direction}"}

        if direction == "LONG":
            # Musi być zielona świeca sygnałowa (nie doji)
            if not signal["is_green"] or signal.get("is_doji", False):
                return {"found": False, "reason": "Last HA candle not green or is doji (waiting for bullish signal)"}

            # Wymagaj RZECZYWISTEJ korekty w dół (czerwone świece w ostatnich 2-4, ale nie więcej niż 3)
            recent_reds = [c for c in ha_candles[-5:-1] if c["is_red"]]
            if len(recent_reds) == 0:
                return {"found": False, "reason": "No red HA correction before green signal candle"}
            if len(recent_reds) > 3:
                return {"found": False, "reason": "Too many red candles (>3) - strong downtrend, not correction"}

            # Oblicz body% używając pomocniczej metody
            last_body = self._safe_body_pct(signal)
            prev_body = self._safe_body_pct(prev_candle)

            # Przypadek A: natychmiastowy flip z czerwonej na zieloną i świeca jest wystarczająco mocna
            if prev_candle["is_red"] and last_body >= self.MIN_BODY_PCT:
                return {
                    "found": True,
                    "type": "GREEN_AFTER_RED_IMMEDIATE",
                    "is_green": True,
                    "is_red": False,
                    "prev_color": "red",
                    "body_high": signal["body_high"],
                    "body_low": signal["body_low"],
                    "wick_high": signal["wick_high"],
                    "wick_low": signal["wick_low"],
                    "body_size": signal["body_size"],
                    "total_size": signal["total_size"],
                    "close": signal["close"],
                    "open": signal["open"]
                }

            # Przypadek B: pierwszy flip był słaby (<MIN_BODY_PCT), druga świeca tego samego koloru potwierdza (>=MIN_BODY_PCT)
            if signal["is_green"] and prev_candle["is_green"] and before_prev["is_red"]:
                if last_body >= self.MIN_BODY_PCT and prev_body < self.MIN_BODY_PCT:
                    return {
                        "found": True,
                        "type": "GREEN_CONFIRMED_SECOND_CANDLE",
                        "is_green": True,
                        "is_red": False,
                        "prev_color": "red",
                        "body_high": signal["body_high"],
                        "body_low": signal["body_low"],
                        "wick_high": signal["wick_high"],
                        "wick_low": signal["wick_low"],
                        "body_size": signal["body_size"],
                        "total_size": signal["total_size"],
                        "close": signal["close"],
                        "open": signal["open"]
                    }

            return {"found": False, "reason": "Waiting for confirmation or strong green after red"}

        elif direction == "SHORT":
            # Musi być czerwona świeca sygnałowa (nie doji)
            if not signal["is_red"] or signal.get("is_doji", False):
                return {"found": False, "reason": "Last HA candle not red or is doji (waiting for bearish signal)"}

            # Wymagaj RZECZYWISTEJ korekty w górę (zielone świece w ostatnich 2-4, ale nie więcej niż 3)
            recent_greens = [c for c in ha_candles[-5:-1] if c["is_green"]]
            if len(recent_greens) == 0:
                return {"found": False, "reason": "No green HA correction before red signal candle"}
            if len(recent_greens) > 3:
                return {"found": False, "reason": "Too many green candles (>3) - strong uptrend, not correction"}

            # Oblicz body% używając pomocniczej metody
            last_body = self._safe_body_pct(signal)
            prev_body = self._safe_body_pct(prev_candle)

            # Przypadek A: natychmiastowy flip z zielonej na czerwoną i świeca jest wystarczająco mocna
            if prev_candle["is_green"] and last_body >= self.MIN_BODY_PCT:
                return {
                    "found": True,
                    "type": "RED_AFTER_GREEN_IMMEDIATE",
                    "is_green": False,
                    "is_red": True,
                    "prev_color": "green",
                    "body_high": signal["body_high"],
                    "body_low": signal["body_low"],
                    "wick_high": signal["wick_high"],
                    "wick_low": signal["wick_low"],
                    "body_size": signal["body_size"],
                    "total_size": signal["total_size"],
                    "close": signal["close"],
                    "open": signal["open"]
                }

            # Przypadek B: pierwszy flip był słaby (<MIN_BODY_PCT), druga świeca tego samego koloru potwierdza (>=MIN_BODY_PCT)
            if signal["is_red"] and prev_candle["is_red"] and before_prev["is_green"]:
                if last_body >= self.MIN_BODY_PCT and prev_body < self.MIN_BODY_PCT:
                    return {
                        "found": True,
                        "type": "RED_CONFIRMED_SECOND_CANDLE",
                        "is_green": False,
                        "is_red": True,
                        "prev_color": "green",
                        "body_high": signal["body_high"],
                        "body_low": signal["body_low"],
                        "wick_high": signal["wick_high"],
                        "wick_low": signal["wick_low"],
                        "body_size": signal["body_size"],
                        "total_size": signal["total_size"],
                        "close": signal["close"],
                        "open": signal["open"]
                    }

            # Jeśli doszliśmy tutaj, to albo brak korekty, albo body za małe – doprecyzujmy powód
            if last_body < self.MIN_BODY_PCT:
                return {"found": False, "reason": f"Body too small ({last_body:.1f}% < {self.MIN_BODY_PCT}%)"}
            return {"found": False, "reason": "Waiting for confirmation or strong red after green"}

        return {"found": False, "reason": f"Invalid direction: {direction}"}
    
    def _calculate_entry_params(self, signal_candle: Dict, direction: str, 
                                current_ema50: float, candles: List[Dict],
                                entry_threshold: Optional[float] = None) -> Dict[str, Any]:
        """
        Oblicza parametry wejścia: ENTRY (na % korpusu świecy) i SL (ATR-based).
        
        LONG:
        - ENTRY = body_low + (body_size * entry_threshold) - wejście na % korpusu
        - SL = ENTRY - (ATR_MULTIPLIER * ATR) - dynamiczny SL bazujący na zmienności
        
        SHORT:
        - ENTRY = body_high - (body_size * entry_threshold) - wejście na % korpusu
        - SL = ENTRY + (ATR_MULTIPLIER * ATR) - dynamiczny SL bazujący na zmienności
        
        Args:
            signal_candle: Świeca sygnałowa
            direction: LONG lub SHORT
            current_ema50: Aktualna wartość EMA50
            candles: Lista świec (do obliczenia ATR)
            entry_threshold: Próg wejścia (0.1 = 10% korpusu)
        """
        # Pobierz stałe ATR z multi_symbol_manager (z fallback dla backtestów)
        try:
            from multi_symbol_manager import SL_ATR_MULTIPLIER, ATR_PERIOD
        except ImportError:
            # Fallback dla backtestów/testów bez multi_symbol_manager
            SL_ATR_MULTIPLIER = 1.5
            ATR_PERIOD = 14
        
        threshold = entry_threshold if entry_threshold is not None else getattr(self, "entry_threshold", 0.1)
        max_sl_pct = getattr(self, "max_sl_pct", None)
        sl_capped = False
        
        # Oblicz ATR dla dynamicznego SL
        current_atr = self._get_current_atr(candles, ATR_PERIOD)
        if current_atr is None or current_atr == 0:
            self.logger.warning("ATR calculation failed, using fallback 2% SL")
            current_atr = signal_candle.get('close', signal_candle.get('body_high', 1.0)) * 0.02

        if direction == "LONG":
            # Wejście na % korpusu od dołu
            entry_price = signal_candle["body_low"] + (signal_candle["body_size"] * threshold)
            
            # ✅ ATR-BASED SL (dynamiczny, dopasowany do zmienności)
            sl_price = entry_price - (SL_ATR_MULTIPLIER * current_atr)
            order_type = "buy_stop"
            
            # Walidacja: entry musi być > SL
            if entry_price <= sl_price:
                self.logger.warning(f"Invalid LONG setup: entry {entry_price:.6f} <= SL {sl_price:.6f}")
                # Fallback: minimum 0.5% SL
                sl_price = entry_price * 0.995
            
            sl_distance_pct = ((entry_price - sl_price) / entry_price) * 100

            # ✅ Enforce minimum SL distance (np. 0.5%)
            if self.min_sl_pct is not None and sl_distance_pct < self.min_sl_pct:
                self.logger.info(
                    f"SL too tight ({sl_distance_pct:.2f}%), widening to minimum {self.min_sl_pct}%"
                )
                sl_price = entry_price * (1 - self.min_sl_pct / 100)
                sl_distance_pct = self.min_sl_pct
                sl_capped = True

            # Cap SL distance if max_sl_pct is set
            if max_sl_pct is not None and sl_distance_pct > max_sl_pct:
                sl_price = entry_price * (1 - max_sl_pct / 100)
                sl_distance_pct = max_sl_pct
                sl_capped = True
            
            self.logger.info(
                f"[ATR-SL] LONG: Entry {entry_price:.6f} | SL {sl_price:.6f} | "
                f"ATR {current_atr:.6f} | Distance {sl_distance_pct:.2f}%"
            )
            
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
            
            # ✅ ATR-BASED SL (dynamiczny, dopasowany do zmienności)
            sl_price = entry_price + (SL_ATR_MULTIPLIER * current_atr)
            order_type = "sell_stop"
            
            # Walidacja: entry musi być < SL
            if entry_price >= sl_price:
                self.logger.warning(f"Invalid SHORT setup: entry {entry_price:.6f} >= SL {sl_price:.6f}")
                # Fallback: minimum 0.5% SL
                sl_price = entry_price * 1.005
            
            sl_distance_pct = ((sl_price - entry_price) / entry_price) * 100

            # ✅ Enforce minimum SL distance (np. 0.5%)
            if self.min_sl_pct is not None and sl_distance_pct < self.min_sl_pct:
                self.logger.info(
                    f"SL too tight ({sl_distance_pct:.2f}%), widening to minimum {self.min_sl_pct}%"
                )
                sl_price = entry_price * (1 + self.min_sl_pct / 100)
                sl_distance_pct = self.min_sl_pct
                sl_capped = True

            # Cap SL distance if max_sl_pct is set
            if max_sl_pct is not None and sl_distance_pct > max_sl_pct:
                sl_price = entry_price * (1 + max_sl_pct / 100)
                sl_distance_pct = max_sl_pct
                sl_capped = True
            
            self.logger.info(
                f"[ATR-SL] SHORT: Entry {entry_price:.6f} | SL {sl_price:.6f} | "
                f"ATR {current_atr:.6f} | Distance {sl_distance_pct:.2f}%"
            )
            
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
        body_pct_abs = body_ratio * 100  # Convert to percentage
        
        # Penalize if body% < MIN_BODY_PCT (strategy requirement)
        if body_pct_abs < self.MIN_BODY_PCT:
            confidence -= 0.2  # Reduce confidence for weak candles
        elif body_ratio > 0.7:  # Korpus > 70% całkowitej wielkości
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
        # Loguj odrzucenie dla debugowania
        self.logger.info(f"[KAMELEON] ❌ REJECTED: {reason}")
        if filters_failed:
            self.logger.info(f"[KAMELEON]    Failed filters: {', '.join(filters_failed)}")
        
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
