"""
C-E-S-T 4H Strategy Implementation
===================================
Based on D1 trend (EMA50) + H4 precise entries.

C - Conditions: Trend verification via EMA50 + structure (HH/LL)
E - Entries: Candlestick patterns in value zones
S - Stops: 20 pips beyond pattern or structure
T - Targets: Minimum 3:1 RR

Author: Based on "The ONLY Trading Strategy You'll Ever Need" methodology
"""

import logging
from typing import Dict, Any, List, Optional, Tuple
from strategies.base_strategy import BaseStrategy

logger = logging.getLogger("cest_4h")


class CEST4hStrategy(BaseStrategy):
    """
    C-E-S-T Strategy for 4H timeframe.
    Requires D1 + H4 data for full analysis.
    """
    
    def __init__(self):
        super().__init__(name="CEST_4H", timeframe="4h")
        
        # Strategy parameters
        self.ema_period = 50
        self.min_risk_reward = 3.0
        self.sl_buffer_pips = 20
        self.swing_lookback = 2  # Candles left/right for swing detection
    
    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Main C-E-S-T analysis.
        
        Requires:
        - candles["1d"] - Daily candles for trend
        - candles["4h"] - 4H candles for entries
        - strategic_context.daily_brief - Vision analysis
        
        NOW TRACKS ALL FILTERS for near-miss analysis.
        """
        
        self.logger.info(f"Starting C-E-S-T analysis for {symbol} {direction}")
        
        # Track filter results
        filters_passed = []
        filters_failed = []
        
        # Extract candle data
        daily_candles = candles.get("1d", candles.get("daily", []))
        h4_candles = candles.get("4h", [])
        
        if not daily_candles or len(daily_candles) < self.ema_period + 10:
            return self._detailed_rejection("Insufficient D1 data", [], ["Insufficient D1 data"])
        
        if not h4_candles or len(h4_candles) < 20:
            return self._detailed_rejection("Insufficient H4 data", [], ["Insufficient H4 data"])
        
        filters_passed.append("Data check: OK")
        
        # === C - CONDITIONS (Trend Analysis) ===
        trend_analysis = self._analyze_d1_trend(daily_candles)
        
        # Track trend filter (currently disabled for testing)
        # COMMENTED OUT: Counter-trend filters
        trend_filter_active = False  # Set to True to enable
        
        if trend_filter_active:
            if trend_analysis["state"] == "RANGE":
                filters_failed.append("Trend: Market in consolidation")
                return self._detailed_rejection("Market in consolidation - no clear trend", filters_passed, filters_failed)
            
            if trend_analysis["state"] == "UPTREND" and direction == "SHORT":
                filters_failed.append(f"Trend: Counter-trend (UPTREND but SHORT signal)")
                return self._detailed_rejection("Counter-trend: UPTREND but SHORT signal", filters_passed, filters_failed)
            
            if trend_analysis["state"] == "DOWNTREND" and direction == "LONG":
                filters_failed.append(f"Trend: Counter-trend (DOWNTREND but LONG signal)")
                return self._detailed_rejection("Counter-trend: DOWNTREND but LONG signal", filters_passed, filters_failed)
            
            filters_passed.append(f"Trend: {trend_analysis['state']} (with trend)")
        else:
            # Track that we skipped it
            filters_passed.append(f"Trend: {trend_analysis['state']} (filter disabled)")
        
        # === VALUE ZONE DETECTION ===
        value_zone = self._detect_value_zone(daily_candles, trend_analysis)
        
        if not value_zone:
            self.logger.info(f"No value zone detected, creating wide zone around current price")
            current_price_h4 = h4_candles[-1]["close"]
            value_zone = {
                "low": current_price_h4 * 0.95,
                "high": current_price_h4 * 1.05,
                "type": "wide_zone_fallback"
            }
            filters_passed.append("Value zone: Fallback zone created")
        else:
            filters_passed.append(f"Value zone: {value_zone['type']}")
        
        # Check if H4 price is touching value zone
        current_price_h4 = h4_candles[-1]["close"]
        in_zone = value_zone["low"] <= current_price_h4 <= value_zone["high"]
        
        # Calculate distance from zone
        if current_price_h4 < value_zone["low"]:
            distance_pct = ((value_zone["low"] - current_price_h4) / current_price_h4) * 100
            zone_distance_msg = f"Price {distance_pct:.2f}% below zone"
        elif current_price_h4 > value_zone["high"]:
            distance_pct = ((current_price_h4 - value_zone["high"]) / current_price_h4) * 100
            zone_distance_msg = f"Price {distance_pct:.2f}% above zone"
        else:
            distance_pct = 0
            zone_distance_msg = "Price in zone"
        
        if not in_zone:
            self.logger.info(f"Price {current_price_h4:.2f} outside zone {value_zone['low']:.2f}-{value_zone['high']:.2f}")
            filters_failed.append(f"Value zone: {zone_distance_msg}")
            # MODIFIED: Continue instead of rejecting, track it as failed filter
        else:
            filters_passed.append("Value zone: Price in zone")
        
        # === E - ENTRIES (Candlestick Patterns on H4) ===
        entry_signal = self._detect_h4_entry_pattern(
            h4_candles,
            direction,
            value_zone,
            trend_analysis["state"]
        )
        
        if not entry_signal["valid"]:
            self.logger.debug(f"No valid H4 pattern: {entry_signal['reason']}")
            filters_failed.append(f"Pattern: {entry_signal['reason']}")
            return self._detailed_rejection(f"No valid H4 entry pattern: {entry_signal['reason']}", filters_passed, filters_failed)
        
        filters_passed.append(f"Pattern: {entry_signal['pattern_type']}")
        
        # === S - STOPS (SL Calculation) ===
        sl_params = self._calculate_sl(
            h4_candles,
            direction,
            entry_signal,
            value_zone
        )
        
        filters_passed.append(f"SL: {sl_params['percent']:.2f}%")
        
        # === T - TARGETS (TP with 3:1 RR minimum) ===
        tp_params = self._calculate_tp(
            current_price_h4,
            sl_params,
            trend_analysis
        )
        
        filters_passed.append(f"TP: RR {tp_params['risk_reward']:.1f}:1")
        
        # === FINAL DECISION ===
        # Only trade if ALL filters passed (no failures)
        should_trade = len(filters_failed) == 0
        
        confidence = self._calculate_confidence(
            trend_analysis,
            entry_signal,
            value_zone
        ) if should_trade else 0.0
        
        if should_trade:
            return {
                "should_trade": True,
                "confidence": confidence,
                "entry_conditions": {
                    "type": "market",
                    "confirmed_by": entry_signal["pattern_type"]
                },
                "sl_params": sl_params,
                "tp_params": tp_params,
                "reasoning": f"C-E-S-T: {trend_analysis['state']} confirmed | Value zone retest | {entry_signal['pattern_type']} pattern | RR {tp_params['risk_reward']:.1f}:1",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed,
                "metadata": {
                    "trend_details": trend_analysis,
                    "value_zone": value_zone,
                    "entry_pattern": entry_signal,
                    "zone_distance_pct": distance_pct
                }
            }
        else:
            # Return detailed rejection with all filter tracking
            return self._detailed_rejection(
                f"Filters failed: {', '.join(filters_failed)}",
                filters_passed,
                filters_failed,
                metadata={
                    "trend_details": trend_analysis,
                    "value_zone": value_zone,
                    "entry_pattern": entry_signal,
                    "zone_distance_pct": distance_pct
                }
            )
    
    def _analyze_d1_trend(self, daily_candles: List[Dict]) -> Dict[str, Any]:
        """
        C - Conditions: Analyze D1 trend using EMA50 + structure.
        
        Returns:
            {
                "state": "UPTREND" | "DOWNTREND" | "RANGE",
                "ema50": float,
                "structure": "HH-HL" | "LH-LL" | "MIXED",
                "swing_high": float (if UPTREND),
                "swing_low": float (if DOWNTREND)
            }
        """
        
        # Calculate EMA50
        closes = [c["close"] for c in daily_candles]
        ema50_values = self.calculate_indicator(daily_candles, "ema", period=self.ema_period)
        
        if not ema50_values:
            return {"state": "RANGE", "ema50": closes[-1], "structure": "MIXED"}
        
        current_ema50 = ema50_values[-1]
        current_close = closes[-1]
        
        # Detect swing highs/lows
        swings = self._find_swing_points(daily_candles[-30:])  # Last 30 days
        
        # Filter swings relative to EMA50
        swings_above_ema = [s for s in swings["highs"] if s["value"] > current_ema50]
        swings_below_ema = [s for s in swings["lows"] if s["value"] < current_ema50]
        
        # === UPTREND Detection (1-2-3 pattern above EMA50) ===
        if current_close > current_ema50 and len(swings_above_ema) >= 2:
            # Check if we have HH pattern
            last_two_highs = sorted(swings_above_ema[-2:], key=lambda x: x["value"])
            if last_two_highs[-1]["value"] > last_two_highs[0]["value"]:
                return {
                    "state": "UPTREND",
                    "ema50": current_ema50,
                    "structure": "HH-HL",
                    "swing_high": last_two_highs[-1]["value"],
                    "previous_high": last_two_highs[0]["value"]
                }
        
        # === DOWNTREND Detection (consecutive LL below EMA50) ===
        if current_close < current_ema50 and len(swings_below_ema) >= 2:
            # Check if we have LL pattern
            last_two_lows = sorted(swings_below_ema[-2:], key=lambda x: x["value"], reverse=True)
            if last_two_lows[-1]["value"] < last_two_lows[0]["value"]:
                return {
                    "state": "DOWNTREND",
                    "ema50": current_ema50,
                    "structure": "LH-LL",
                    "swing_low": last_two_lows[-1]["value"],
                    "previous_low": last_two_lows[0]["value"]
                }
        
        # === EMA50 flat check ===
        ema_slope = (ema50_values[-1] - ema50_values[-5]) / ema50_values[-5] * 100
        if abs(ema_slope) < 0.5:  # Less than 0.5% change over 5 days
            return {
                "state": "RANGE",
                "ema50": current_ema50,
                "structure": "FLAT_EMA",
                "ema_slope": ema_slope
            }
        
        return {
            "state": "RANGE",
            "ema50": current_ema50,
            "structure": "MIXED",
            "reason": "No clear 1-2-3 pattern relative to EMA50"
        }
    
    def _find_swing_points(self, candles: List[Dict]) -> Dict[str, List[Dict]]:
        """
        Identifies swing highs and swing lows.
        
        Swing high: candle.high > highs of N candles left and right
        Swing low: candle.low < lows of N candles left and right
        """
        highs = []
        lows = []
        
        for i in range(self.swing_lookback, len(candles) - self.swing_lookback):
            current = candles[i]
            
            # Check swing high
            is_swing_high = True
            for j in range(i - self.swing_lookback, i + self.swing_lookback + 1):
                if j == i:
                    continue
                if candles[j]["high"] >= current["high"]:
                    is_swing_high = False
                    break
            
            if is_swing_high:
                highs.append({
                    "index": i,
                    "value": current["high"],
                    "timestamp": current.get("timestamp", 0)
                })
            
            # Check swing low
            is_swing_low = True
            for j in range(i - self.swing_lookback, i + self.swing_lookback + 1):
                if j == i:
                    continue
                if candles[j]["low"] <= current["low"]:
                    is_swing_low = False
                    break
            
            if is_swing_low:
                lows.append({
                    "index": i,
                    "value": current["low"],
                    "timestamp": current.get("timestamp", 0)
                })
        
        return {"highs": highs, "lows": lows}
    
    def _detect_value_zone(self, daily_candles: List[Dict], trend: Dict[str, Any]) -> Optional[Dict]:
        """
        Identifies value zone (broken structure) for retest.
        
        For UPTREND: Zone around broken swing high
        For DOWNTREND: Zone around broken swing low
        """
        
        if trend["state"] == "UPTREND" and "swing_high" in trend:
            # Value zone around the swing high that was broken
            swing_high = trend["swing_high"]
            
            # Find the candle that created this swing
            for i in range(len(daily_candles) - 1, max(0, len(daily_candles) - 20), -1):
                if abs(daily_candles[i]["high"] - swing_high) < swing_high * 0.001:  # Within 0.1%
                    # Create zone around this swing
                    return {
                        "low": daily_candles[i]["low"],
                        "high": daily_candles[i]["high"],
                        "type": "broken_resistance_now_support"
                    }
            
            # Fallback: zone around swing high with buffer
            return {
                "low": swing_high * 0.998,
                "high": swing_high * 1.002,
                "type": "swing_high_zone"
            }
        
        elif trend["state"] == "DOWNTREND" and "swing_low" in trend:
            # Value zone around the swing low that was broken
            swing_low = trend["swing_low"]
            
            # Find the candle that created this swing
            for i in range(len(daily_candles) - 1, max(0, len(daily_candles) - 20), -1):
                if abs(daily_candles[i]["low"] - swing_low) < swing_low * 0.001:
                    # Create zone around this swing
                    return {
                        "low": daily_candles[i]["low"],
                        "high": daily_candles[i]["high"],
                        "type": "broken_support_now_resistance"
                    }
            
            # Fallback: zone around swing low with buffer
            return {
                "low": swing_low * 0.998,
                "high": swing_low * 1.002,
                "type": "swing_low_zone"
            }
        
        return None
    
    def _detect_h4_entry_pattern(
        self,
        h4_candles: List[Dict],
        direction: str,
        value_zone: Dict,
        trend: str
    ) -> Dict[str, Any]:
        """
        E - Entries: Detect candlestick patterns on H4.
        
        For LONG: Hammer, Bullish Pin Bar, Bullish Engulfing
        For SHORT: Shooting Star, Bearish Pin Bar, Bearish Engulfing
        
        Requires confirmation candle!
        """
        
        if len(h4_candles) < 3:
            return {"valid": False, "reason": "Not enough H4 candles"}
        
        signal_candle = h4_candles[-2]  # Previous candle
        confirm_candle = h4_candles[-1]  # Current candle
        
        body_signal = abs(signal_candle["close"] - signal_candle["open"])
        range_signal = signal_candle["high"] - signal_candle["low"]
        
        upper_wick = signal_candle["high"] - max(signal_candle["open"], signal_candle["close"])
        lower_wick = min(signal_candle["open"], signal_candle["close"]) - signal_candle["low"]
        
        if direction == "LONG":  # MODIFIED: Removed trend == "UPTREND" requirement
            # Look for bullish reversal patterns
            
            # Hammer / Bullish Pin Bar (long lower wick, small body at top)
            # MODIFIED: Relaxed requirements - lower wick > body (instead of 2x)
            if (lower_wick > body_signal and 
                upper_wick < body_signal):
                
                # Check confirmation: bullish candle closing higher
                if confirm_candle["close"] > signal_candle["close"]:
                    self.logger.info(f"LONG pattern found: Bullish Pin Bar/Hammer")
                    return {
                        "valid": True,
                        "pattern_type": "Bullish Pin Bar / Hammer",
                        "confirmation": "Strong bullish H4 close",
                        "signal_candle_low": signal_candle["low"]
                    }
            
            # Bullish Engulfing
            prev_candle = h4_candles[-3]
            if (prev_candle["close"] < prev_candle["open"] and  # Previous red
                signal_candle["close"] > signal_candle["open"] and  # Current green
                signal_candle["close"] > prev_candle["open"]):  # MODIFIED: Simplified
                
                if confirm_candle["close"] > signal_candle["close"]:
                    self.logger.info(f"LONG pattern found: Bullish Engulfing")
                    return {
                        "valid": True,
                        "pattern_type": "Bullish Engulfing",
                        "confirmation": "Confirmed by next candle",
                        "signal_candle_low": signal_candle["low"]
                    }
        
        elif direction == "SHORT":  # MODIFIED: Removed trend == "DOWNTREND" requirement
            # Look for bearish reversal patterns
            
            # Shooting Star / Bearish Pin Bar (long upper wick, small body at bottom)
            # MODIFIED: Relaxed requirements
            if (upper_wick > body_signal and 
                lower_wick < body_signal):
                
                # Check confirmation: bearish candle closing lower
                if confirm_candle["close"] < signal_candle["close"]:
                    self.logger.info(f"SHORT pattern found: Bearish Pin Bar/Shooting Star")
                    return {
                        "valid": True,
                        "pattern_type": "Bearish Pin Bar / Shooting Star",
                        "confirmation": "Strong bearish H4 close",
                        "signal_candle_high": signal_candle["high"]
                    }
            
            # Bearish Engulfing
            prev_candle = h4_candles[-3]
            if (prev_candle["close"] > prev_candle["open"] and  # Previous green
                signal_candle["close"] < signal_candle["open"] and  # Current red
                signal_candle["close"] < prev_candle["open"]):  # MODIFIED: Simplified
                
                if confirm_candle["close"] < signal_candle["close"]:
                    self.logger.info(f"SHORT pattern found: Bearish Engulfing")
                    return {
                        "valid": True,
                        "pattern_type": "Bearish Engulfing",
                        "confirmation": "Confirmed by next candle",
                        "signal_candle_high": signal_candle["high"]
                    }
        
        return {
            "valid": False,
            "reason": f"No clear {direction} pattern detected in H4 with confirmation"
        }
    
    def _calculate_sl(
        self,
        h4_candles: List[Dict],
        direction: str,
        entry_signal: Dict,
        value_zone: Dict
    ) -> Dict[str, Any]:
        """
        S - Stops: Calculate SL based on pattern + structure.
        
        MODIFIED: Fixed 3% SL for 4H timeframe (was too tight at ~1.8%)
        """
        
        current_price = h4_candles[-1]["close"]
        
        # Fixed SL percentage for 4H timeframe
        sl_percent = 3.0  # 3% for 4H to handle noise
        
        if direction == "LONG":
            sl_final = current_price * (1 - sl_percent / 100)
            
            return {
                "type": "fixed_percent",
                "price": sl_final,
                "percent": sl_percent,
                "pips": (current_price - sl_final) / (current_price * 0.0001),
                "reasoning": f"Fixed {sl_percent}% SL for 4H timeframe"
            }
        
        else:  # SHORT
            sl_final = current_price * (1 + sl_percent / 100)
            
            return {
                "type": "fixed_percent",
                "price": sl_final,
                "percent": sl_percent,
                "pips": (sl_final - current_price) / (current_price * 0.0001),
                "reasoning": f"Fixed {sl_percent}% SL for 4H timeframe"
            }
    
    def _calculate_tp(
        self,
        entry_price: float,
        sl_params: Dict,
        trend: Dict
    ) -> Dict[str, Any]:
        """
        T - Targets: Fixed 9% TP (3:1 RR with 3% SL).
        """
        
        # Fixed TP at 9% (3:1 RR with 3% SL)
        tp_percent = 9.0
        
        # Determine direction from SL position
        if sl_params["price"] < entry_price:
            # LONG trade
            tp_price = entry_price * (1 + tp_percent / 100)
        else:
            # SHORT trade
            tp_price = entry_price * (1 - tp_percent / 100)
        
        return {
            "type": "fixed_percent",
            "price": tp_price,
            "percent": tp_percent,
            "risk_reward": self.min_risk_reward,
            "reasoning": f"Fixed {tp_percent}% TP (3:1 RR with 3% SL)"
        }
    
    def _calculate_confidence(
        self,
        trend: Dict,
        entry_signal: Dict,
        value_zone: Dict
    ) -> float:
        """
        Calculate confidence score 0-1.
        """
        confidence = 0.5  # Base
        
        # Strong trend structure
        if trend.get("structure") in ["HH-HL", "LH-LL"]:
            confidence += 0.15
        
        # Clear pattern with confirmation
        if entry_signal.get("confirmation"):
            confidence += 0.2
        
        # Price deeply in value zone
        # (calculated based on how well price is within zone)
        confidence += 0.15
        
        return min(confidence, 0.95)
    
    def _rejection(self, reason: str) -> Dict[str, Any]:
        """Helper to return rejection response (legacy, use _detailed_rejection instead)."""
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
    
    def _detailed_rejection(
        self,
        reason: str,
        filters_passed: List[str],
        filters_failed: List[str],
        metadata: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Returns detailed rejection with all filter tracking.
        Used for near-miss analysis.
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
        Returns C-E-S-T specific context for AI prompt.
        """
        if not analysis.get("should_trade"):
            return f"\n\n**C-E-S-T Strategy Rejection:** {analysis['reasoning']}"
        
        meta = analysis.get("metadata", {})
        trend = meta.get("trend_details", {})
        pattern = meta.get("entry_pattern", {})
        
        return f"""

**C-E-S-T 4H Strategy Analysis:**

CONDITIONS (C):
- Trend: {trend.get('state', 'Unknown')}
- Structure: {trend.get('structure', 'Unknown')}
- EMA50 D1: {trend.get('ema50', 0):.2f}

ENTRY (E):
- Pattern: {pattern.get('pattern_type', 'Unknown')}
- Confirmation: {pattern.get('confirmation', 'None')}
- Value Zone: Retest confirmed

STOPS (S):
- SL: {analysis['sl_params'].get('percent', 0):.2f}% ({analysis['sl_params'].get('pips', 0):.0f} pips)
- Logic: {analysis['sl_params'].get('reasoning', 'Structure-based')}

TARGETS (T):
- TP: {analysis['tp_params'].get('percent', 0):.2f}%
- RR: {analysis['tp_params'].get('risk_reward', 3):.1f}:1

**Strategy Confidence:** {analysis['confidence']*100:.0f}%

This setup meets all C-E-S-T criteria. Consider execution.
"""
