"""
15m Scalping Strategy
=====================
Aggressive short-term entries for quick profits.

Characteristics:
- Tight SL: 0.3-0.5%
- Quick TP: 0.8-1.2%
- Max hold: 4 hours (16 candles)
- Indicators: RSI extremes + Volume spike + EMA rejection
- Use case: High-frequency opportunities, strong momentum
"""

import logging
from typing import Dict, Any, List
from strategies.base_strategy import BaseStrategy

logger = logging.getLogger("scalping_15m")


class Scalping15mStrategy(BaseStrategy):
    """
    Scalping strategy for 15m timeframe.
    Fast entries on micro-structure rejections.
    """
    
    def __init__(self):
        super().__init__(name="SCALPING_15M", timeframe="15m")
        
        # Scalping parameters
        self.sl_percent_tight = 0.35  # 0.35% SL
        self.tp_percent_quick = 1.0   # 1.0% TP (2.8:1 RR)
        self.max_hold_bars = 16       # 4 hours max
        
        # Technical thresholds
        self.rsi_oversold = 30
        self.rsi_overbought = 70
        self.volume_spike_multiplier = 1.5  # 50% above average
    
    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Scalping analysis: quick entries on RSI extremes + volume.
        """
        
        # Extract candles
        candles_15m = candles.get("15m", candles.get("5m", []))
        
        if len(candles_15m) < 30:
            return self._reject("Insufficient 15m data")
        
        # Calculate indicators
        closes = [c["close"] if isinstance(c, dict) else c[4] for c in candles_15m]
        volumes = [c["volume"] if isinstance(c, dict) else c[5] for c in candles_15m]
        
        current_price = closes[-1]
        current_volume = volumes[-1]
        avg_volume = sum(volumes[-20:]) / 20
        
        # RSI
        rsi_values = self.calculate_indicator(candles_15m, "rsi", period=14)
        if not rsi_values:
            return self._reject("Cannot calculate RSI")
        
        current_rsi = rsi_values[-1]
        
        # EMA 20
        ema20 = self.calculate_indicator(candles_15m, "ema", period=20)
        if not ema20:
            return self._reject("Cannot calculate EMA20")
        
        current_ema20 = ema20[-1]
        
        # Strategic bias check
        tactical_bias = strategic_context.get("tactical_perspective", {}).get("bias", "NEUTRAL")
        
        filters_passed = []
        filters_failed = []
        
        # === LONG SCALPING CONDITIONS ===
        if direction == "LONG":
            
            # Filter 1: Tactical bias
            if tactical_bias == "BEARISH":
                filters_failed.append("Tactical bias is BEARISH")
                return self._reject("Counter-tactical: bias BEARISH for LONG")
            
            filters_passed.append(f"Tactical bias: {tactical_bias}")
            
            # Filter 2: RSI oversold
            if current_rsi > self.rsi_oversold + 5:  # Not oversold enough
                filters_failed.append(f"RSI not oversold: {current_rsi:.1f}")
                return self._reject(f"RSI {current_rsi:.1f} not oversold (need <{self.rsi_oversold + 5})")
            
            filters_passed.append(f"RSI oversold: {current_rsi:.1f}")
            
            # Filter 3: Price near/below EMA20 (pullback zone)
            distance_from_ema = ((current_price - current_ema20) / current_ema20) * 100
            if distance_from_ema > 0.3:  # Too far above EMA
                filters_failed.append(f"Price {distance_from_ema:.2f}% above EMA20")
                return self._reject(f"Price too far above EMA20: {distance_from_ema:.2f}%")
            
            filters_passed.append(f"Price at EMA20: {distance_from_ema:.2f}%")
            
            # Filter 4: Volume spike (momentum confirmation)
            volume_ratio = current_volume / avg_volume
            if volume_ratio < self.volume_spike_multiplier:
                filters_failed.append(f"No volume spike: {volume_ratio:.2f}x")
                return self._reject(f"Volume too low: {volume_ratio:.2f}x avg")
            
            filters_passed.append(f"Volume spike: {volume_ratio:.2f}x")
            
            # All filters passed → calculate SL/TP
            sl_price = current_price * (1 - self.sl_percent_tight / 100)
            tp_price = current_price * (1 + self.tp_percent_quick / 100)
            
            confidence = self._calculate_confidence(current_rsi, volume_ratio, distance_from_ema)
            
            return {
                "should_trade": True,
                "confidence": confidence,
                "entry_conditions": {"type": "market"},
                "sl_params": {
                    "type": "fixed",
                    "price": sl_price,
                    "percent": self.sl_percent_tight,
                    "reasoning": "Tight scalping SL"
                },
                "tp_params": {
                    "type": "fixed",
                    "price": tp_price,
                    "percent": self.tp_percent_quick,
                    "reasoning": f"Quick scalping TP ({self.tp_percent_quick / self.sl_percent_tight:.1f}:1 RR)"
                },
                "reasoning": f"15m Scalping LONG: RSI oversold {current_rsi:.1f}, Volume {volume_ratio:.1f}x, Price at EMA20",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed
            }
        
        # === SHORT SCALPING CONDITIONS ===
        elif direction == "SHORT":
            
            # Filter 1: Tactical bias
            if tactical_bias == "BULLISH":
                filters_failed.append("Tactical bias is BULLISH")
                return self._reject("Counter-tactical: bias BULLISH for SHORT")
            
            filters_passed.append(f"Tactical bias: {tactical_bias}")
            
            # Filter 2: RSI overbought
            if current_rsi < self.rsi_overbought - 5:
                filters_failed.append(f"RSI not overbought: {current_rsi:.1f}")
                return self._reject(f"RSI {current_rsi:.1f} not overbought (need >{self.rsi_overbought - 5})")
            
            filters_passed.append(f"RSI overbought: {current_rsi:.1f}")
            
            # Filter 3: Price near/above EMA20 (rejection zone)
            distance_from_ema = ((current_price - current_ema20) / current_ema20) * 100
            if distance_from_ema < -0.3:  # Too far below EMA
                filters_failed.append(f"Price {abs(distance_from_ema):.2f}% below EMA20")
                return self._reject(f"Price too far below EMA20: {distance_from_ema:.2f}%")
            
            filters_passed.append(f"Price at EMA20: {distance_from_ema:.2f}%")
            
            # Filter 4: Volume spike
            volume_ratio = current_volume / avg_volume
            if volume_ratio < self.volume_spike_multiplier:
                filters_failed.append(f"No volume spike: {volume_ratio:.2f}x")
                return self._reject(f"Volume too low: {volume_ratio:.2f}x avg")
            
            filters_passed.append(f"Volume spike: {volume_ratio:.2f}x")
            
            # All filters passed → calculate SL/TP
            sl_price = current_price * (1 + self.sl_percent_tight / 100)
            tp_price = current_price * (1 - self.tp_percent_quick / 100)
            
            confidence = self._calculate_confidence(100 - current_rsi, volume_ratio, abs(distance_from_ema))
            
            return {
                "should_trade": True,
                "confidence": confidence,
                "entry_conditions": {"type": "market"},
                "sl_params": {
                    "type": "fixed",
                    "price": sl_price,
                    "percent": self.sl_percent_tight,
                    "reasoning": "Tight scalping SL"
                },
                "tp_params": {
                    "type": "fixed",
                    "price": tp_price,
                    "percent": self.tp_percent_quick,
                    "reasoning": f"Quick scalping TP ({self.tp_percent_quick / self.sl_percent_tight:.1f}:1 RR)"
                },
                "reasoning": f"15m Scalping SHORT: RSI overbought {current_rsi:.1f}, Volume {volume_ratio:.1f}x, Price at EMA20",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed
            }
        
        return self._reject("Unknown direction")
    
    def _calculate_confidence(self, rsi_extreme: float, volume_ratio: float, ema_distance: float) -> float:
        """Calculate confidence based on indicator strength."""
        confidence = 0.5
        
        # RSI extreme strength
        if rsi_extreme < 25 or rsi_extreme > 75:
            confidence += 0.15
        
        # Volume strength
        if volume_ratio > 2.0:
            confidence += 0.2
        elif volume_ratio > 1.5:
            confidence += 0.1
        
        # EMA proximity
        if abs(ema_distance) < 0.1:
            confidence += 0.15
        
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
        """Returns scalping-specific context for AI."""
        if not analysis.get("should_trade"):
            return f"\n\n**15m Scalping REJECTED:** {analysis['reasoning']}"
        
        return f"""

**15m SCALPING Strategy:**
- Style: Aggressive, quick in-and-out
- SL: {self.sl_percent_tight}% (tight)
- TP: {self.tp_percent_quick}% (quick profit)
- Max hold: {self.max_hold_bars} candles (4 hours)
- Confidence: {analysis['confidence']*100:.0f}%

Filters Passed: {', '.join(analysis['filters_passed'])}

⚡ SCALPING MODE: Fast execution required, tight risk management.
"""
