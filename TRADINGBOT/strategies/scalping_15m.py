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
from typing import Dict, Any

from strategies.base_strategy import BaseStrategy

logger = logging.getLogger("scalping_15m")


class Scalping15mStrategy(BaseStrategy):
    """Scalping strategy for 15m timeframe."""

    def __init__(self):
        super().__init__(name="SCALPING_15M", timeframe="15m")

        self.sl_percent_tight = 0.35  # 0.35% SL
        self.tp_percent_quick = 1.0   # 1.0% TP
        self.max_hold_bars = 16       # 4 hours max

        self.rsi_oversold = 30
        self.rsi_overbought = 70
        self.volume_spike_multiplier = 1.5

    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        candles_15m = candles.get("15m", candles.get("5m", []))
        if len(candles_15m) < 30:
            return self._reject("Insufficient 15m data")

        closes = [c[4] if isinstance(c, list) else c.get("close") for c in candles_15m]
        volumes = [c[5] if isinstance(c, list) else c.get("volume") for c in candles_15m]

        current_price = float(closes[-1])
        current_volume = float(volumes[-1])
        avg_volume = sum(float(v) for v in volumes[-20:]) / 20

        rsi_values = self.calculate_indicator(candles_15m, "rsi", period=14)
        if not rsi_values:
            return self._reject("Cannot calculate RSI")
        current_rsi = float(rsi_values[-1])

        ema20 = self.calculate_indicator(candles_15m, "ema", period=20)
        if not ema20:
            return self._reject("Cannot calculate EMA20")
        current_ema20 = float(ema20[-1])

        tactical_bias = strategic_context.get("tactical_perspective", {}).get("bias", "NEUTRAL")

        filters_passed = []
        filters_failed = []

        if direction == "LONG":
            if tactical_bias == "BEARISH":
                filters_failed.append("Tactical bias is BEARISH")
                return self._reject("Counter-tactical: bias BEARISH for LONG")
            filters_passed.append(f"Tactical bias: {tactical_bias}")

            if current_rsi > self.rsi_oversold + 5:
                filters_failed.append(f"RSI not oversold: {current_rsi:.1f}")
                return self._reject(f"RSI {current_rsi:.1f} not oversold")
            filters_passed.append(f"RSI oversold: {current_rsi:.1f}")

            distance_from_ema = ((current_price - current_ema20) / current_ema20) * 100
            if distance_from_ema > 0.3:
                filters_failed.append(f"Price {distance_from_ema:.2f}% above EMA20")
                return self._reject(f"Price too far above EMA20: {distance_from_ema:.2f}%")
            filters_passed.append(f"Price at EMA20: {distance_from_ema:.2f}%")

            volume_ratio = current_volume / avg_volume
            if volume_ratio < self.volume_spike_multiplier:
                filters_failed.append(f"No volume spike: {volume_ratio:.2f}x")
                return self._reject(f"Volume too low: {volume_ratio:.2f}x avg")
            filters_passed.append(f"Volume spike: {volume_ratio:.2f}x")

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
                    "reasoning": "Tight scalping SL",
                },
                "tp_params": {
                    "type": "fixed",
                    "price": tp_price,
                    "percent": self.tp_percent_quick,
                    "reasoning": "Quick scalping TP",
                },
                "reasoning": f"15m Scalping LONG: RSI {current_rsi:.1f}, Volume {volume_ratio:.1f}x, EMA20 pullback",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed,
            }

        if direction == "SHORT":
            if tactical_bias == "BULLISH":
                filters_failed.append("Tactical bias is BULLISH")
                return self._reject("Counter-tactical: bias BULLISH for SHORT")
            filters_passed.append(f"Tactical bias: {tactical_bias}")

            if current_rsi < self.rsi_overbought - 5:
                filters_failed.append(f"RSI not overbought: {current_rsi:.1f}")
                return self._reject(f"RSI {current_rsi:.1f} not overbought")
            filters_passed.append(f"RSI overbought: {current_rsi:.1f}")

            distance_from_ema = ((current_price - current_ema20) / current_ema20) * 100
            if distance_from_ema < -0.3:
                filters_failed.append(f"Price {abs(distance_from_ema):.2f}% below EMA20")
                return self._reject(f"Price too far below EMA20: {distance_from_ema:.2f}%")
            filters_passed.append(f"Price at EMA20: {distance_from_ema:.2f}%")

            volume_ratio = current_volume / avg_volume
            if volume_ratio < self.volume_spike_multiplier:
                filters_failed.append(f"No volume spike: {volume_ratio:.2f}x")
                return self._reject(f"Volume too low: {volume_ratio:.2f}x avg")
            filters_passed.append(f"Volume spike: {volume_ratio:.2f}x")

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
                    "reasoning": "Tight scalping SL",
                },
                "tp_params": {
                    "type": "fixed",
                    "price": tp_price,
                    "percent": self.tp_percent_quick,
                    "reasoning": "Quick scalping TP",
                },
                "reasoning": f"15m Scalping SHORT: RSI {current_rsi:.1f}, Volume {volume_ratio:.1f}x, EMA20 rejection",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed,
            }

        return self._reject("Unknown direction")

    def _calculate_confidence(self, rsi_value: float, volume_ratio: float, ema_distance: float) -> float:
        confidence = 0.5
        if rsi_value < 25 or rsi_value > 75:
            confidence += 0.15
        if volume_ratio > 2.0:
            confidence += 0.2
        elif volume_ratio > 1.5:
            confidence += 0.1
        if abs(ema_distance) < 0.1:
            confidence += 0.15
        return min(confidence, 0.95)

    def _reject(self, reason: str) -> Dict[str, Any]:
        return {
            "should_trade": False,
            "confidence": 0.0,
            "entry_conditions": {},
            "sl_params": {},
            "tp_params": {},
            "reasoning": reason,
            "filters_passed": [],
            "filters_failed": [reason],
        }

    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        if not analysis.get("should_trade"):
            return f"\n\n**15m Scalping REJECTED:** {analysis.get('reasoning','')}"

        return f"""

**15m SCALPING Strategy:**
- Style: Aggressive, quick in-and-out
- SL: {self.sl_percent_tight}% (tight)
- TP: {self.tp_percent_quick}% (quick profit)
- Max hold: {self.max_hold_bars} candles (4 hours)
- Confidence: {analysis.get('confidence',0)*100:.0f}%

Filters Passed: {', '.join(analysis.get('filters_passed', []))}

⚡ SCALPING MODE: Fast execution required, tight risk management.
"""
