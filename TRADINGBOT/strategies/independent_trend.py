"""
Niezalezna strategia TREND_BREAKER
- Utrzymuje pelna separacje od KAMELEON (osobny plik, logger, parametry).
- Prosta logika EMA/ATR bez Heikin-Ashi.
- Moze byc rozszerzana bez dotykania kameleon.py.
"""
import logging
from typing import Dict, Any, List, Optional

from strategies.base_strategy import BaseStrategy

logger = logging.getLogger("trend_breaker")


class TrendBreakerStrategy(BaseStrategy):
    """Prosta strategia wybicia trendu oparta o EMA i ATR."""

    def __init__(
        self,
        timeframe: str = "5m",
        ema_fast: int = 50,
        ema_slow: int = 200,
        atr_period: int = 14,
        atr_multiplier_sl: float = 1.5,
        atr_rr_tp: float = 2.0,
        min_body_pct: float = 20.0,
        min_confidence: float = 0.55,
    ):
        super().__init__(name="TREND_BREAKER", timeframe=timeframe)
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self.atr_period = atr_period
        self.atr_multiplier_sl = atr_multiplier_sl
        self.atr_rr_tp = atr_rr_tp
        self.min_body_pct = min_body_pct
        self.min_confidence = min_confidence

    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        tf_candles = candles.get(self.timeframe, [])
        if len(tf_candles) < max(self.ema_slow, self.atr_period) + 5:
            return self._reject("Za malo swiec do analizy", [])

        closes = [c["close"] for c in tf_candles]
        highs = [c["high"] for c in tf_candles]
        lows = [c["low"] for c in tf_candles]

        ema_fast = self.calculate_indicator(tf_candles, "ema", period=self.ema_fast)
        ema_slow = self.calculate_indicator(tf_candles, "ema", period=self.ema_slow)
        if not ema_fast or not ema_slow:
            return self._reject("Brak EMA", [])

        atr_values = self.calculate_indicator(
            [{"high": h, "low": l, "close": c} for h, l, c in zip(highs, lows, closes)],
            "atr",
            period=self.atr_period,
        )
        if not atr_values:
            return self._reject("Brak ATR", [])

        price = closes[-1]
        ema_fast_val = ema_fast[-1]
        ema_slow_val = ema_slow[-1]
        atr = atr_values[-1]

        bullish = tf_candles[-1]["close"] > tf_candles[-1]["open"]
        bearish = tf_candles[-1]["close"] < tf_candles[-1]["open"]
        body = abs(tf_candles[-1]["close"] - tf_candles[-1]["open"])
        total = tf_candles[-1]["high"] - tf_candles[-1]["low"]
        body_pct = (body / total * 100) if total > 0 else 0.0

        filters_passed: List[str] = []
        filters_failed: List[str] = []

        if body_pct < self.min_body_pct:
            return self._reject(
                f"Korpus za maly: {body_pct:.1f}% < {self.min_body_pct}%",
                filters_passed,
            )

        long_trend = price > ema_fast_val > ema_slow_val
        short_trend = price < ema_fast_val < ema_slow_val

        if direction == "LONG" and not (long_trend and bullish):
            return self._reject("Brak warunkow LONG (trend/bullish)", filters_passed)
        if direction == "SHORT" and not (short_trend and bearish):
            return self._reject("Brak warunkow SHORT (trend/bearish)", filters_passed)

        filters_passed.append(f"Trend OK ({direction})")

        if direction == "LONG":
            entry_price = price
            sl_price = max(price - atr * self.atr_multiplier_sl, 0)
            tp_price = price + (entry_price - sl_price) * self.atr_rr_tp
        else:
            entry_price = price
            sl_price = price + atr * self.atr_multiplier_sl
            tp_price = price - (sl_price - entry_price) * self.atr_rr_tp

        sl_distance_pct = abs(entry_price - sl_price) / entry_price * 100
        tp_distance_pct = abs(tp_price - entry_price) / entry_price * 100

        confidence = self._calculate_confidence(direction, body_pct, ema_fast_val, ema_slow_val)
        if confidence < self.min_confidence:
            return self._reject(
                f"Niska pewnosc: {confidence:.2f} < {self.min_confidence:.2f}", filters_passed
            )

        result = {
            "should_trade": True,
            "consult_ai": False,
            "confidence": confidence,
            "direction": direction,
            "signal": direction,
            "entry_price": entry_price,
            "stop_loss": sl_price,
            "sl_distance_pct": sl_distance_pct,
            "entry_conditions": {
                "type": "market",
                "price": entry_price,
                "wait_for_breakout": False,
            },
            "sl_params": {
                "type": "fixed_price",
                "price": sl_price,
                "percent": sl_distance_pct,
            },
            "tp_params": {
                "type": "fixed_price",
                "price": tp_price,
                "percent": tp_distance_pct,
            },
            "reasoning": self._build_reasoning(direction, body_pct, sl_distance_pct, tp_distance_pct),
            "filters_passed": filters_passed,
            "filters_failed": filters_failed,
            "metadata": {
                "strategy": "TREND_BREAKER",
                "timeframe": self.timeframe,
                "ema_fast": ema_fast_val,
                "ema_slow": ema_slow_val,
                "atr": atr,
                "body_pct": body_pct,
            },
        }
        return result

    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        return (
            "Strategia TREND_BREAKER: EMA50/200 trend filter, ATR SL x1.5, TP = 2R, min korpus"
            f" {self.min_body_pct}% na swiecy sygnalowej."
        )

    def _calculate_confidence(
        self,
        direction: str,
        body_pct: float,
        ema_fast_val: float,
        ema_slow_val: float,
    ) -> float:
        slope_bias = 0.05 if ema_fast_val > ema_slow_val else -0.05
        body_score = min(body_pct / 100, 1.0)
        trend_score = 0.6 if ((direction == "LONG" and ema_fast_val > ema_slow_val) or (direction == "SHORT" and ema_fast_val < ema_slow_val)) else 0.4
        return max(0.0, min(1.0, body_score * 0.5 + trend_score * 0.5 + slope_bias))

    def _build_reasoning(self, direction: str, body_pct: float, sl_pct: float, tp_pct: float) -> str:
        return (
            f"Direction {direction}, korpus {body_pct:.1f}% >= {self.min_body_pct}%, "
            f"SL {sl_pct:.2f}%, TP {tp_pct:.2f}% (RR~{self.atr_rr_tp}:1)."
        )

    def _reject(self, reason: str, passed: List[str]) -> Dict[str, Any]:
        return {
            "should_trade": False,
            "consult_ai": False,
            "confidence": 0.0,
            "reasoning": reason,
            "filters_passed": passed,
            "filters_failed": [reason],
            "metadata": {"strategy": "TREND_BREAKER"},
        }
