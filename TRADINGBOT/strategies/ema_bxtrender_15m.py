"""
EMA + BX Trender Strategy for M15 timeframe
============================================

Indicators:
- 3M n1: EMA21 (green), EMA89 (white), EMA200 (red)
- bx trender: signal dots + trend line

LONG Entry:
- Uptrend: EMA21 > EMA89 > EMA200 (clear separation)
- Price pullback to EMA89 (touches or very close)
- bx trender: green dot + green line above 0
- Price above EMA21 at entry

SHORT Entry:
- Downtrend: EMA21 < EMA89 < EMA200 (clear separation)
- Price pullback to EMA89 (touches or very close)
- bx trender: red dot + red line below 0
- Price below EMA21 at entry

SL: 2% fixed
TP: Opposite signal from bx trender (only if position in profit)

Author: Based on Jesus Mercado's 3M n1 + quantTherapy's bx trender
"""

import logging
from typing import Dict, Any, List, Optional
from strategies.base_strategy import BaseStrategy

logger = logging.getLogger("ema_bxtrender_15m")


class EMABxTrender15mStrategy(BaseStrategy):
    """
    EMA + BX Trender strategy for 15-minute timeframe.
    """
    
    def __init__(self):
        super().__init__(name="EMA_BXTRENDER_15M", timeframe="15m")
        
        # EMA periods
        self.ema21_period = 21
        self.ema89_period = 89
        self.ema200_period = 200
        
        # Strategy parameters
        self.sl_percent = 2.0  # Fixed 2% SL
        self.ema89_pullback_threshold = 2.0  # Price within 2% of EMA89 (relaxed)
        self.ema_separation_threshold = 0.3  # EMAs must be 0.3%+ apart (relaxed from 1%)
    
    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Main analysis for EMA + BX Trender strategy.
        
        Requires:
        - candles["15m"] - 15-minute candles (min 200+ for EMA200)
        """
        
        self.logger.info(f"Starting EMA+BXTrender analysis for {symbol} {direction}")
        
        filters_passed = []
        filters_failed = []
        
        # Extract candle data
        m15_candles = candles.get("15m", [])
        
        if not m15_candles or len(m15_candles) < self.ema200_period + 20:
            return self._detailed_rejection(
                "Insufficient M15 data",
                [],
                ["Insufficient M15 data (need 220+ candles)"]
            )
        
        filters_passed.append("Data check: OK")
        
        # Calculate EMAs
        ema21 = self.calculate_indicator(m15_candles, "ema", period=self.ema21_period)
        ema89 = self.calculate_indicator(m15_candles, "ema", period=self.ema89_period)
        ema200 = self.calculate_indicator(m15_candles, "ema", period=self.ema200_period)
        
        if not ema21 or not ema89 or not ema200:
            return self._detailed_rejection(
                "Failed to calculate EMAs",
                filters_passed,
                ["EMA calculation failed"]
            )
        
        # Current values
        current_price = m15_candles[-1]["close"]
        current_ema21 = ema21[-1]
        current_ema89 = ema89[-1]
        current_ema200 = ema200[-1]
        
        filters_passed.append("EMAs calculated")
        
        # === TREND CHECK ===
        trend_state = self._analyze_trend(
            current_ema21,
            current_ema89,
            current_ema200,
            direction
        )
        
        if not trend_state["valid"]:
            filters_failed.append(f"Trend: {trend_state['reason']}")
            return self._detailed_rejection(
                trend_state["reason"],
                filters_passed,
                filters_failed,
                metadata={"trend": trend_state}
            )
        
        filters_passed.append(f"Trend: {trend_state['type']}")
        
        # === PULLBACK TO EMA89 CHECK ===
        pullback_check = self._check_ema89_pullback(
            current_price,
            current_ema89,
            m15_candles[-5:]  # Last 5 candles
        )
        
        if not pullback_check["valid"]:
            filters_failed.append(f"Pullback: {pullback_check['reason']}")
            return self._detailed_rejection(
                pullback_check["reason"],
                filters_passed,
                filters_failed,
                metadata={
                    "trend": trend_state,
                    "pullback": pullback_check
                }
            )
        
        filters_passed.append("Pullback: Price touched/near EMA89")
        
        # === BX TRENDER SIGNAL ===
        # Note: Since we don't have actual bx trender indicator,
        # we'll simulate it using price action + momentum
        bx_signal = self._simulate_bxtrender_signal(
            m15_candles[-30:],  # Last 30 candles
            direction,
            current_ema21,
            current_ema89
        )
        
        if not bx_signal["valid"]:
            filters_failed.append(f"BXTrender: {bx_signal['reason']}")
            return self._detailed_rejection(
                bx_signal["reason"],
                filters_passed,
                filters_failed,
                metadata={
                    "trend": trend_state,
                    "pullback": pullback_check,
                    "bx_signal": bx_signal
                }
            )
        
        filters_passed.append(f"BXTrender: {direction} signal detected")
        
        # === PRICE POSITION VS EMA21 ===
        if direction == "LONG":
            if current_price <= current_ema21:
                filters_failed.append(f"Price position: Below EMA21 ({current_price:.2f} vs {current_ema21:.2f})")
                return self._detailed_rejection(
                    "Price below EMA21 for LONG",
                    filters_passed,
                    filters_failed,
                    metadata={
                        "trend": trend_state,
                        "pullback": pullback_check,
                        "bx_signal": bx_signal
                    }
                )
            filters_passed.append(f"Price position: Above EMA21")
        
        else:  # SHORT
            if current_price >= current_ema21:
                filters_failed.append(f"Price position: Above EMA21 ({current_price:.2f} vs {current_ema21:.2f})")
                return self._detailed_rejection(
                    "Price above EMA21 for SHORT",
                    filters_passed,
                    filters_failed,
                    metadata={
                        "trend": trend_state,
                        "pullback": pullback_check,
                        "bx_signal": bx_signal
                    }
                )
            filters_passed.append(f"Price position: Below EMA21")
        
        # === CALCULATE SL/TP ===
        sl_params = self._calculate_sl(current_price, direction, m15_candles[-20:])
        tp_params = self._calculate_tp(current_price, sl_params, direction)
        
        filters_passed.append(f"SL: {sl_params['percent']:.2f}%")
        filters_passed.append(f"TP: Dynamic (opposite bx signal)")
        
        # === ALL FILTERS PASSED - GENERATE SIGNAL FOR AI CONSULTATION ===
        confidence = self._calculate_confidence(trend_state, pullback_check, bx_signal)
        
        return {
            "should_trade": True,
            "consult_ai": True,  # AI będzie finalnym arbitrem
            "confidence": confidence,
            "entry_conditions": {
                "type": "market",
                "confirmed_by": "EMA trend + EMA89 pullback + BXTrender signal"
            },
            "sl_params": sl_params,
            "tp_params": tp_params,
            "reasoning": f"M15 {direction}: {trend_state['type']} + EMA89 pullback + BXTrender {direction} signal",
            "filters_passed": filters_passed,
            "filters_failed": [],
            "metadata": {
                "trend": trend_state,
                "pullback": pullback_check,
                "bx_signal": bx_signal,
                "ema21": current_ema21,
                "ema89": current_ema89,
                "ema200": current_ema200
            }
        }
    
    def _analyze_trend(
        self,
        ema21: float,
        ema89: float,
        ema200: float,
        direction: str
    ) -> Dict[str, Any]:
        """
        Check if EMAs show clear trend (not consolidation).
        """
        
        if direction == "LONG":
            # UPTREND: EMA21 > EMA89 > EMA200
            if not (ema21 > ema89 > ema200):
                return {
                    "valid": False,
                    "reason": f"No uptrend: EMA21={ema21:.0f}, EMA89={ema89:.0f}, EMA200={ema200:.0f}",
                    "type": "invalid"
                }
            
            # Check separation (not consolidation)
            sep1 = ((ema21 - ema89) / ema89) * 100
            sep2 = ((ema89 - ema200) / ema200) * 100
            
            if sep1 < self.ema_separation_threshold or sep2 < self.ema_separation_threshold:
                return {
                    "valid": False,
                    "reason": f"EMAs too close (consolidation): {sep1:.2f}%, {sep2:.2f}%",
                    "type": "consolidation"
                }
            
            return {
                "valid": True,
                "type": "UPTREND",
                "separation": [sep1, sep2],
                "ema_order": "21 > 89 > 200"
            }
        
        else:  # SHORT
            # DOWNTREND: EMA21 < EMA89 < EMA200
            if not (ema21 < ema89 < ema200):
                return {
                    "valid": False,
                    "reason": f"No downtrend: EMA21={ema21:.0f}, EMA89={ema89:.0f}, EMA200={ema200:.0f}",
                    "type": "invalid"
                }
            
            # Check separation
            sep1 = ((ema89 - ema21) / ema21) * 100
            sep2 = ((ema200 - ema89) / ema89) * 100
            
            if sep1 < self.ema_separation_threshold or sep2 < self.ema_separation_threshold:
                return {
                    "valid": False,
                    "reason": f"EMAs too close (consolidation): {sep1:.2f}%, {sep2:.2f}%",
                    "type": "consolidation"
                }
            
            return {
                "valid": True,
                "type": "DOWNTREND",
                "separation": [sep1, sep2],
                "ema_order": "21 < 89 < 200"
            }
    
    def _check_ema89_pullback(
        self,
        current_price: float,
        ema89: float,
        recent_candles: List[Dict]
    ) -> Dict[str, Any]:
        """
        Check if price touched or is very close to EMA89 (pullback).
        """
        
        # Check current distance
        distance_pct = abs((current_price - ema89) / ema89) * 100
        
        if distance_pct <= self.ema89_pullback_threshold:
            return {
                "valid": True,
                "distance_pct": distance_pct,
                "reason": f"Price at EMA89 (distance: {distance_pct:.2f}%)"
            }
        
        # Check if any recent candle touched EMA89
        for candle in recent_candles[-5:]:
            if candle["low"] <= ema89 <= candle["high"]:
                return {
                    "valid": True,
                    "distance_pct": distance_pct,
                    "reason": f"Recent candle touched EMA89 (current distance: {distance_pct:.2f}%)"
                }
        
        return {
            "valid": False,
            "distance_pct": distance_pct,
            "reason": f"No pullback to EMA89 (distance: {distance_pct:.2f}%)"
        }
    
    def _simulate_bxtrender_signal(
        self,
        recent_candles: List[Dict],
        direction: str,
        ema21: float,
        ema89: float
    ) -> Dict[str, Any]:
        """
        IMPROVED bx trender simulation v2.0
        
        BX Trender logic:
        1. Trend strength: price distance from EMA89
        2. Momentum: ROC over 5 candles
        3. Candle quality: body ratio (strong moves vs wicks)
        4. Volume confirmation: surge vs average
        5. Pullback completion: EMA21 breakout
        """
        
        if len(recent_candles) < 20:
            return {"valid": False, "reason": "Not enough data for bx signal"}
        
        current_candle = recent_candles[-1]
        prev_candle = recent_candles[-2]
        
        # Calculate trend strength (price distance from EMA89)
        trend_strength = ((current_candle["close"] - ema89) / ema89) * 100
        
        # Calculate momentum (rate of change over 5 candles)
        momentum_5 = self._calculate_roc(recent_candles[-6:])
        
        # Calculate candle body strength
        body = abs(current_candle["close"] - current_candle["open"])
        candle_range = current_candle["high"] - current_candle["low"]
        body_ratio = (body / candle_range) if candle_range > 0 else 0
        
        # Volume surge check (current vs average)
        avg_volume = sum(c["volume"] for c in recent_candles[-10:-1]) / 9
        volume_ratio = current_candle["volume"] / avg_volume if avg_volume > 0 else 1.0
        
        if direction == "LONG":
            # BX Trender LONG signal requirements (RELAXED for AI filtering):
            
            # 1. Trend line positive (price above EMA89)
            if trend_strength < 0:
                return {"valid": False, "reason": "Price below EMA89 (bearish trend)"}
            
            # 2. Positive momentum shift (RELAXED: 0.2% threshold)
            if momentum_5 < 0.2:
                return {"valid": False, "reason": f"Weak momentum (ROC {momentum_5:.2f}% < 0.2%)"}
            
            # 3. Decent bullish candle (RELAXED: 25% body ratio)
            if body_ratio < 0.25:
                return {"valid": False, "reason": f"Weak candle body ({body_ratio:.0%} < 25%)"}
            
            if current_candle["close"] < current_candle["open"]:
                return {"valid": False, "reason": "Bearish candle (red)"}
            
            # 4. Price relationship with EMA21 (RELAXED: just above is OK)
            if current_candle["close"] < ema21:
                return {"valid": False, "reason": "Price below EMA21"}
            
            # 5. Volume confirmation (optional but preferred)
            volume_confirmed = volume_ratio > 1.2
            
            return {
                "valid": True,
                "signal": "LONG",
                "trend_strength": trend_strength,
                "momentum": momentum_5,
                "body_ratio": body_ratio,
                "volume_surge": volume_confirmed,
                "reason": f"BX LONG: trend={trend_strength:.2f}%, mom={momentum_5:.2f}%, body={body_ratio:.0%}"
            }
        
        else:  # SHORT
            # BX Trender SHORT signal requirements (RELAXED for AI filtering):
            
            # 1. Trend line negative (price below EMA89)
            if trend_strength > 0:
                return {"valid": False, "reason": "Price above EMA89 (bullish trend)"}
            
            # 2. Negative momentum shift (RELAXED: -0.2% threshold)
            if momentum_5 > -0.2:
                return {"valid": False, "reason": f"Weak momentum (ROC {momentum_5:.2f}% > -0.2%)"}
            
            # 3. Decent bearish candle (RELAXED: 25% body ratio)
            if body_ratio < 0.25:
                return {"valid": False, "reason": f"Weak candle body ({body_ratio:.0%} < 25%)"}
            
            if current_candle["close"] > current_candle["open"]:
                return {"valid": False, "reason": "Bullish candle (green)"}
            
            # 4. Price relationship with EMA21 (RELAXED: just below is OK)
            if current_candle["close"] > ema21:
                return {"valid": False, "reason": "Price above EMA21"}
            
            # 5. Volume confirmation
            volume_confirmed = volume_ratio > 1.2
            
            return {
                "valid": True,
                "signal": "SHORT",
                "trend_strength": trend_strength,
                "momentum": momentum_5,
                "body_ratio": body_ratio,
                "volume_surge": volume_confirmed,
                "reason": f"BX SHORT: trend={trend_strength:.2f}%, mom={momentum_5:.2f}%, body={body_ratio:.0%}"
            }
    
    def _calculate_momentum(self, candles: List[Dict]) -> float:
        """
        Simple momentum: (current_close - avg_close_10) / avg_close_10
        Positive = upward momentum, Negative = downward momentum
        """
        closes = [c["close"] for c in candles]
        avg_close = sum(closes) / len(closes)
        current_close = closes[-1]
        
        momentum = ((current_close - avg_close) / avg_close) * 100
        return momentum
    
    def _calculate_roc(self, candles: List[Dict]) -> float:
        """
        Rate of Change (ROC) over period.
        Measures momentum: (current - previous) / previous * 100
        """
        if len(candles) < 2:
            return 0.0
        
        current_close = candles[-1]["close"]
        previous_close = candles[0]["close"]
        
        roc = ((current_close - previous_close) / previous_close) * 100
        return roc
    
    def _calculate_signal_confidence(self, trend_info: Dict, bx_signal: Dict, direction: str) -> float:
        """
        Calculate confidence score (0-1) for the signal based on quality metrics.
        Higher confidence = stronger signal for AI to consider.
        """
        confidence = 0.5  # Base confidence
        
        # Trend strength contribution (0-0.2)
        trend_strength = abs(trend_info.get("trend_strength", 0))
        if trend_strength > 1.0:
            confidence += 0.1
        if trend_strength > 2.0:
            confidence += 0.1
        
        # BX signal quality contribution (0-0.2)
        momentum = abs(bx_signal.get("momentum", 0))
        if momentum > 1.0:
            confidence += 0.1
        if momentum > 2.0:
            confidence += 0.1
        
        # Body ratio contribution (0-0.1)
        body_ratio = bx_signal.get("body_ratio", 0)
        if body_ratio > 0.6:
            confidence += 0.1
        
        return min(confidence, 1.0)
    
    def _calculate_sl(
        self,
        entry_price: float,
        direction: str,
        recent_candles: List[Dict]
    ) -> Dict[str, Any]:
        """
        SL: Fixed 2% for M15 timeframe.
        """
        
        sl_percent = self.sl_percent
        
        if direction == "LONG":
            sl_price = entry_price * (1 - sl_percent / 100)
        else:
            sl_price = entry_price * (1 + sl_percent / 100)
        
        return {
            "type": "fixed_percent",
            "price": sl_price,
            "percent": sl_percent,
            "reasoning": f"Fixed {sl_percent}% SL for M15"
        }
    
    def _calculate_tp(
        self,
        entry_price: float,
        sl_params: Dict,
        direction: str
    ) -> Dict[str, Any]:
        """
        TP: Dynamic - opposite bx trender signal (when in profit).
        For backtest purposes, we'll use 3:1 RR as initial target.
        """
        
        risk = sl_params["percent"]
        reward = risk * 3  # 3:1 RR
        
        if direction == "LONG":
            tp_price = entry_price * (1 + reward / 100)
        else:
            tp_price = entry_price * (1 - reward / 100)
        
        return {
            "type": "dynamic_or_3to1",
            "price": tp_price,
            "percent": reward,
            "risk_reward": 3.0,
            "reasoning": "TP at opposite bx signal (or 3:1 RR)"
        }
    
    def _calculate_confidence(
        self,
        trend: Dict,
        pullback: Dict,
        bx_signal: Dict
    ) -> float:
        """
        Calculate confidence 0-1.
        """
        confidence = 0.5
        
        # Strong trend separation
        if trend.get("valid"):
            avg_sep = sum(trend.get("separation", [0])) / len(trend.get("separation", [1]))
            if avg_sep > 2.0:
                confidence += 0.2
            else:
                confidence += 0.1
        
        # Good pullback (close to EMA89)
        if pullback.get("distance_pct", 999) < 0.3:
            confidence += 0.15
        else:
            confidence += 0.05
        
        # Strong momentum
        momentum = abs(bx_signal.get("momentum", 0))
        if momentum > 2.0:
            confidence += 0.15
        else:
            confidence += 0.05
        
        return min(confidence, 0.95)
    
    def _detailed_rejection(
        self,
        reason: str,
        filters_passed: List[str],
        filters_failed: List[str],
        metadata: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Returns detailed rejection with filter tracking.
        """
        return {
            "should_trade": False,
            "confidence": 0.0,
            "entry_conditions": {},
            "sl_params": {},
            "tp_params": {},
            "reasoning": reason,
            "filters_passed": filters_passed,
            "filters_failed": filters_failed,
            "metadata": metadata or {}
        }
    
    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        """
        Returns strategy-specific context for AI prompt.
        """
        if not analysis.get("should_trade"):
            return f"\n\n**EMA+BXTrender M15 Rejection:** {analysis['reasoning']}"
        
        meta = analysis.get("metadata", {})
        trend = meta.get("trend", {})
        
        return f"""

**EMA + BX Trender M15 Strategy Analysis:**

TREND: {trend.get('type', 'N/A')}
- EMA Order: {trend.get('ema_order', 'N/A')}
- Separation: {trend.get('separation', [])}

ENTRY:
- Pullback to EMA89 confirmed
- BX Trender signal: {meta.get('bx_signal', {}).get('signal', 'N/A')}
- Momentum: {meta.get('bx_signal', {}).get('momentum', 0):.2f}%

RISK MANAGEMENT:
- SL: {analysis.get('sl_params', {}).get('percent', 2)}%
- TP: Dynamic (opposite signal) or 3:1 RR

Confidence: {analysis.get('confidence', 0):.0%}
"""
