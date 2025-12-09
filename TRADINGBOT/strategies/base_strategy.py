"""
Base Strategy Class - Template dla wszystkich strategii
"""
from abc import ABC, abstractmethod
from typing import Dict, Any
import logging

logger = logging.getLogger("base_strategy")


class BaseStrategy(ABC):
    """
    Base class for all trading strategies.
    Each timeframe implements its own version.
    """
    
    def __init__(self, name: str, timeframe: str):
        self.name = name
        self.timeframe = timeframe
        self.logger = logging.getLogger(f"strategy.{name}")
    
    @abstractmethod
    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Main analysis method - must be implemented by each strategy.
        
        Returns:
            {
                "should_trade": bool,
                "confidence": float (0-1),
                "entry_conditions": {
                    "type": "market" | "limit",
                    "price_zone": [low, high] (optional for limit)
                },
                "sl_params": {
                    "type": "fixed" | "atr" | "structure",
                    "percent": float (if fixed),
                    "multiplier": float (if atr)
                },
                "tp_params": {
                    "type": "fixed" | "rr" | "structure",
                    "percent": float (if fixed),
                    "risk_reward": float (if rr)
                },
                "reasoning": str,
                "filters_passed": [str],
                "filters_failed": [str]
            }
        """
        pass
    
    @abstractmethod
    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        """
        Returns strategy-specific text to add to AI prompt.
        """
        pass
    
    def calculate_indicator(self, candles: list, indicator: str, **kwargs) -> list:
        """
        Helper method to calculate technical indicators.
        """
        closes = [c["close"] for c in candles]
        
        if indicator == "ema":
            period = kwargs.get("period", 20)
            return self._ema(closes, period)
        elif indicator == "rsi":
            period = kwargs.get("period", 14)
            return self._rsi(closes, period)
        elif indicator == "atr":
            period = kwargs.get("period", 14)
            highs = [c["high"] for c in candles]
            lows = [c["low"] for c in candles]
            return self._atr(highs, lows, closes, period)
        
        return []
    
    def _ema(self, data: list, period: int) -> list:
        """Exponential Moving Average"""
        if len(data) < period:
            return []
        
        multiplier = 2 / (period + 1)
        ema = [sum(data[:period]) / period]  # SMA as first value
        
        for price in data[period:]:
            ema.append((price - ema[-1]) * multiplier + ema[-1])
        
        return ema
    
    def _rsi(self, data: list, period: int = 14) -> list:
        """Relative Strength Index"""
        if len(data) < period + 1:
            return []
        
        deltas = [data[i] - data[i-1] for i in range(1, len(data))]
        gains = [d if d > 0 else 0 for d in deltas]
        losses = [-d if d < 0 else 0 for d in deltas]
        
        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period
        
        rsi_values = []
        
        for i in range(period, len(gains)):
            if avg_loss == 0:
                rsi_values.append(100)
            else:
                rs = avg_gain / avg_loss
                rsi = 100 - (100 / (1 + rs))
                rsi_values.append(rsi)
            
            avg_gain = (avg_gain * (period - 1) + gains[i]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        
        return rsi_values
    
    def _atr(self, highs: list, lows: list, closes: list, period: int = 14) -> list:
        """Average True Range"""
        if len(highs) < period + 1:
            return []
        
        true_ranges = []
        for i in range(1, len(highs)):
            tr = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i-1]),
                abs(lows[i] - closes[i-1])
            )
            true_ranges.append(tr)
        
        # Simple moving average of TR
        atr = [sum(true_ranges[:period]) / period]
        
        for i in range(period, len(true_ranges)):
            atr.append((atr[-1] * (period - 1) + true_ranges[i]) / period)
        
        return atr
