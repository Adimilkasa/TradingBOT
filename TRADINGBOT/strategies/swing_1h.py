"""
1H Swing Strategy
=================
Balanced swing trades for trend continuation.

Characteristics:
- Moderate SL: 0.8-1.2%
- Balanced TP: 2-3%
- Max hold: 12 hours (12 candles)
- Indicators: MACD + Support/Resistance + Volume
- Use case: Trend continuation, structure retests
"""

import logging
from typing import Dict, Any, List
from strategies.base_strategy import BaseStrategy

logger = logging.getLogger("swing_1h")


class Swing1hStrategy(BaseStrategy):
    """
    Swing trading strategy for 1H timeframe.
    Balanced risk/reward for trend continuation.
    """
    
    def __init__(self):
        super().__init__(name="SWING_1H", timeframe="1h")
        
        # Swing parameters
        self.sl_percent_moderate = 1.0   # 1.0% SL
        self.tp_percent_balanced = 2.5   # 2.5% TP (2.5:1 RR)
        self.max_hold_bars = 12          # 12 hours max
        
        # Technical parameters
        self.ema_fast = 20
        self.ema_slow = 50
    
    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Swing analysis: trend continuation with EMA confirmation.
        """
        
        # Extract candles
        candles_1h = candles.get("1h", candles.get("15m", []))
        
        if len(candles_1h) < 50:
            return self._reject("Insufficient 1h data")
        
        # Calculate indicators
        closes = [c["close"] if isinstance(c, dict) else c[4] for c in candles_1h]
        highs = [c["high"] if isinstance(c, dict) else c[2] for c in candles_1h]
        lows = [c["low"] if isinstance(c, dict) else c[3] for c in candles_1h]
        volumes = [c["volume"] if isinstance(c, dict) else c[5] for c in candles_1h]
        
        current_price = closes[-1]
        current_high = highs[-1]
        current_low = lows[-1]
        avg_volume = sum(volumes[-20:]) / 20
        current_volume = volumes[-1]
        
        # EMA 20 and 50
        ema20 = self.calculate_indicator(candles_1h, "ema", period=self.ema_fast)
        ema50 = self.calculate_indicator(candles_1h, "ema", period=self.ema_slow)
        
        if not ema20 or not ema50:
            return self._reject("Cannot calculate EMAs")
        
        current_ema20 = ema20[-1]
        current_ema50 = ema50[-1]
        
        # RSI for divergence check
        rsi_values = self.calculate_indicator(candles_1h, "rsi", period=14)
        if not rsi_values:
            return self._reject("Cannot calculate RSI")
        
        current_rsi = rsi_values[-1]
        
        # Strategic context
        daily_bias = strategic_context.get("daily_perspective", {}).get("bias", "NEUTRAL")
        tactical_bias = strategic_context.get("tactical_perspective", {}).get("bias", "NEUTRAL")
        
        filters_passed = []
        filters_failed = []
        
        # === LONG SWING CONDITIONS ===
        if direction == "LONG":
            
            # Filter 1: Daily bias alignment (strict for swings)
            if daily_bias == "BEARISH":
                filters_failed.append("Daily bias BEARISH")
                return self._reject("Counter-trend: Daily bias BEARISH for LONG")
            
            filters_passed.append(f"Daily bias: {daily_bias}")
            
            # Filter 2: EMA trend (20 > 50 for uptrend)
            if current_ema20 < current_ema50:
                filters_failed.append("EMA20 below EMA50 (no uptrend)")
                return self._reject("No uptrend: EMA20 < EMA50")
            
            filters_passed.append("EMA20 > EMA50 (uptrend)")
            
            # Filter 3: Price above EMAs (pullback completed)
            if current_price < current_ema20 * 0.998:  # More than 0.2% below
                filters_failed.append("Price still below EMA20")
                return self._reject("Pullback not complete: price below EMA20")
            
            filters_passed.append("Price above EMA20")
            
            # Filter 4: RSI healthy (not overbought)
            if current_rsi > 70:
                filters_failed.append(f"RSI overbought: {current_rsi:.1f}")
                return self._reject(f"RSI overbought: {current_rsi:.1f}")
            
            filters_passed.append(f"RSI healthy: {current_rsi:.1f}")
            
            # Filter 5: Volume confirmation
            volume_ratio = current_volume / avg_volume
            if volume_ratio < 0.8:  # Too low volume
                filters_failed.append(f"Low volume: {volume_ratio:.2f}x")
                return self._reject(f"Volume too low: {volume_ratio:.2f}x avg")
            
            filters_passed.append(f"Volume OK: {volume_ratio:.2f}x")
            
            # Calculate SL/TP
            # SL: below recent swing low or EMA20
            swing_low = min(lows[-5:])  # Last 5 hours low
            sl_price = min(swing_low * 0.999, current_ema20 * 0.995)
            sl_percent = ((current_price - sl_price) / current_price) * 100
            
            # Clamp SL to strategy range
            if sl_percent > 1.5:
                sl_percent = self.sl_percent_moderate
                sl_price = current_price * (1 - sl_percent / 100)
            
            tp_price = current_price * (1 + self.tp_percent_balanced / 100)
            
            confidence = self._calculate_confidence(
                ema_alignment=True,
                rsi_value=current_rsi,
                volume_ratio=volume_ratio,
                bias_alignment=(daily_bias == "BULLISH" and tactical_bias == "BULLISH")
            )
            
            return {
                "should_trade": True,
                "confidence": confidence,
                "entry_conditions": {"type": "market"},
                "sl_params": {
                    "type": "structure",
                    "price": sl_price,
                    "percent": sl_percent,
                    "reasoning": "Below swing low / EMA20"
                },
                "tp_params": {
                    "type": "fixed",
                    "price": tp_price,
                    "percent": self.tp_percent_balanced,
                    "reasoning": f"Swing TP ({self.tp_percent_balanced / sl_percent:.1f}:1 RR)"
                },
                "reasoning": f"1H Swing LONG: Uptrend (EMA20>{current_ema20:.0f} > EMA50>{current_ema50:.0f}), RSI {current_rsi:.1f}, Vol {volume_ratio:.1f}x",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed
            }
        
        # === SHORT SWING CONDITIONS ===
        elif direction == "SHORT":
            
            # Filter 1: Daily bias
            if daily_bias == "BULLISH":
                filters_failed.append("Daily bias BULLISH")
                return self._reject("Counter-trend: Daily bias BULLISH for SHORT")
            
            filters_passed.append(f"Daily bias: {daily_bias}")
            
            # Filter 2: EMA trend (20 < 50 for downtrend)
            if current_ema20 > current_ema50:
                filters_failed.append("EMA20 above EMA50 (no downtrend)")
                return self._reject("No downtrend: EMA20 > EMA50")
            
            filters_passed.append("EMA20 < EMA50 (downtrend)")
            
            # Filter 3: Price below EMAs
            if current_price > current_ema20 * 1.002:
                filters_failed.append("Price still above EMA20")
                return self._reject("Pullback not complete: price above EMA20")
            
            filters_passed.append("Price below EMA20")
            
            # Filter 4: RSI healthy (not oversold)
            if current_rsi < 30:
                filters_failed.append(f"RSI oversold: {current_rsi:.1f}")
                return self._reject(f"RSI oversold: {current_rsi:.1f}")
            
            filters_passed.append(f"RSI healthy: {current_rsi:.1f}")
            
            # Filter 5: Volume confirmation
            volume_ratio = current_volume / avg_volume
            if volume_ratio < 0.8:
                filters_failed.append(f"Low volume: {volume_ratio:.2f}x")
                return self._reject(f"Volume too low: {volume_ratio:.2f}x avg")
            
            filters_passed.append(f"Volume OK: {volume_ratio:.2f}x")
            
            # Calculate SL/TP
            swing_high = max(highs[-5:])
            sl_price = max(swing_high * 1.001, current_ema20 * 1.005)
            sl_percent = ((sl_price - current_price) / current_price) * 100
            
            if sl_percent > 1.5:
                sl_percent = self.sl_percent_moderate
                sl_price = current_price * (1 + sl_percent / 100)
            
            tp_price = current_price * (1 - self.tp_percent_balanced / 100)
            
            confidence = self._calculate_confidence(
                ema_alignment=True,
                rsi_value=100 - current_rsi,
                volume_ratio=volume_ratio,
                bias_alignment=(daily_bias == "BEARISH" and tactical_bias == "BEARISH")
            )
            
            return {
                "should_trade": True,
                "confidence": confidence,
                "entry_conditions": {"type": "market"},
                "sl_params": {
                    "type": "structure",
                    "price": sl_price,
                    "percent": sl_percent,
                    "reasoning": "Above swing high / EMA20"
                },
                "tp_params": {
                    "type": "fixed",
                    "price": tp_price,
                    "percent": self.tp_percent_balanced,
                    "reasoning": f"Swing TP ({self.tp_percent_balanced / sl_percent:.1f}:1 RR)"
                },
                "reasoning": f"1H Swing SHORT: Downtrend (EMA20<{current_ema20:.0f} < EMA50<{current_ema50:.0f}), RSI {current_rsi:.1f}, Vol {volume_ratio:.1f}x",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed
            }
        
        return self._reject("Unknown direction")
    
    def _calculate_confidence(
        self,
        ema_alignment: bool,
        rsi_value: float,
        volume_ratio: float,
        bias_alignment: bool
    ) -> float:
        """Calculate confidence for swing trades."""
        confidence = 0.5
        
        if ema_alignment:
            confidence += 0.15
        
        if 40 <= rsi_value <= 60:  # Healthy RSI range
            confidence += 0.15
        
        if volume_ratio > 1.2:
            confidence += 0.1
        
        if bias_alignment:  # Daily + Tactical aligned
            confidence += 0.1
        
        return min(confidence, 0.95)
    
    def _reject(self, reason: str) -> Dict[str, Any]:
        """Helper to return rejection."""
        return {
            "should_trade": False,
            "confidence": 0.0,
            "entry_conditions": {},
            "sl_params": {},
            "tp_params": {},
            "reasoning": reason,
            "filters_passed": [],
            "filters_failed": [reason]
        }
    
    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        """Returns swing-specific context for AI."""
        if not analysis.get("should_trade"):
            return f"\n\n**1H Swing REJECTED:** {analysis['reasoning']}"
        
        return f"""

**1H SWING Strategy:**
- Style: Balanced, trend continuation
- SL: {analysis['sl_params'].get('percent', 1.0):.2f}% (structure-based)
- TP: {self.tp_percent_balanced}% (swing target)
- Max hold: {self.max_hold_bars} hours
- Confidence: {analysis['confidence']*100:.0f}%

Filters Passed: {', '.join(analysis['filters_passed'])}

🎯 SWING MODE: Hold for larger move, trail stop at breakeven after 50% gain.
"""
