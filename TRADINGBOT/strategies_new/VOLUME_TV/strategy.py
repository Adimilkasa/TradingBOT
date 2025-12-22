from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from strategies.base_strategy import BaseStrategy
from utils.candles import breakout_detection, ema, volume_spike_analysis


@dataclass
class VolumeTvConfig:
    name: str = "VOLUME_TV"
    timeframe: str = "5m"
    strategy_type: str = "breakout_scalp"

    volume_spike_ratio_min: float = 1.5
    breakout_lookback: int = 20
    require_breakout: bool = True

    ema_period: int = 50
    ema_filter: bool = True

    sl_percent: float = 1.0
    tp_percent: float = 2.0


def load_config(path: Path) -> VolumeTvConfig:
    data = json.loads(path.read_text(encoding="utf-8"))
    return VolumeTvConfig(
        name=str(data.get("name") or "VOLUME_TV"),
        timeframe=str(data.get("timeframe") or "5m"),
        strategy_type=str(data.get("strategy_type") or "breakout_scalp"),
        volume_spike_ratio_min=float(data.get("volume_spike_ratio_min") or 1.5),
        breakout_lookback=int(data.get("breakout_lookback") or 20),
        require_breakout=bool(data.get("require_breakout") if data.get("require_breakout") is not None else True),
        ema_period=int(data.get("ema_period") or 50),
        ema_filter=bool(data.get("ema_filter") if data.get("ema_filter") is not None else True),
        sl_percent=float(data.get("sl_percent") or 1.0),
        tp_percent=float(data.get("tp_percent") or 2.0),
    )


class VolumeTvStrategy(BaseStrategy):
    """VOLUME_TV – prosty filtr: spike wolumenu + (opcjonalnie) breakout + (opcjonalnie) EMA.

    Uwaga: ta strategia pracuje na świecach w formacie CCXT (listy OHLCV),
    bo takie zwraca `utils.candles.load_or_fetch`.
    """

    def __init__(self, cfg: VolumeTvConfig):
        super().__init__(name=cfg.name, timeframe=cfg.timeframe)
        self.cfg = cfg

    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        direction = (direction or "LONG").upper()
        tf = self.cfg.timeframe
        tf_candles = candles.get(tf) or []

        if len(tf_candles) < max(60, self.cfg.breakout_lookback + 2, self.cfg.ema_period + 2):
            return {
                "should_trade": False,
                "confidence": 0.0,
                "entry_conditions": {"type": "market"},
                "sl_params": {"type": "fixed", "percent": float(self.cfg.sl_percent)},
                "tp_params": {"type": "fixed", "percent": float(self.cfg.tp_percent)},
                "reasoning": f"Insufficient candles for {tf}: got {len(tf_candles)}",
                "filters_passed": [],
                "filters_failed": ["insufficient_candles"],
                "metadata": {"timeframe": tf},
            }

        last_close = float(tf_candles[-1][4])
        vol = volume_spike_analysis(tf_candles, period=20, symbol=symbol, timeframe=tf)
        ratio = vol.get("volume_ratio")

        if not vol.get("valid") or ratio is None:
            return {
                "should_trade": False,
                "confidence": 0.0,
                "entry_conditions": {"type": "market"},
                "sl_params": {"type": "fixed", "percent": float(self.cfg.sl_percent)},
                "tp_params": {"type": "fixed", "percent": float(self.cfg.tp_percent)},
                "reasoning": "Volume analysis invalid",
                "filters_passed": [],
                "filters_failed": ["volume_invalid"],
                "metadata": {"timeframe": tf},
            }

        if float(ratio) < float(self.cfg.volume_spike_ratio_min):
            return {
                "should_trade": False,
                "confidence": 0.0,
                "entry_conditions": {"type": "market"},
                "sl_params": {"type": "fixed", "percent": float(self.cfg.sl_percent)},
                "tp_params": {"type": "fixed", "percent": float(self.cfg.tp_percent)},
                "reasoning": f"No volume spike: ratio={float(ratio):.2f} < {self.cfg.volume_spike_ratio_min}",
                "filters_passed": [],
                "filters_failed": ["no_volume_spike"],
                "metadata": {"timeframe": tf, "volume_ratio": float(ratio)},
            }

        filters_failed = []
        filters_passed = ["volume_spike"]

        brk = breakout_detection(tf_candles, lookback=int(self.cfg.breakout_lookback), symbol=symbol, timeframe=tf)
        breakout_type = brk.get("breakout_type")

        if self.cfg.require_breakout:
            if direction == "LONG" and breakout_type not in {"bullish", "weak_bullish"}:
                filters_failed.append("no_bullish_breakout")
            if direction == "SHORT" and breakout_type not in {"bearish", "weak_bearish"}:
                filters_failed.append("no_bearish_breakout")
            if not filters_failed:
                filters_passed.append("breakout")

        if self.cfg.ema_filter:
            closes = [float(c[4]) for c in tf_candles]
            ema_now = ema(closes, int(self.cfg.ema_period), symbol=symbol, timeframe=tf).get("value")
            if ema_now is None:
                filters_failed.append("ema_unavailable")
            else:
                ema_now_f = float(ema_now)
                if direction == "LONG" and last_close < ema_now_f:
                    filters_failed.append("price_below_ema")
                elif direction == "SHORT" and last_close > ema_now_f:
                    filters_failed.append("price_above_ema")
                else:
                    filters_passed.append("ema_filter")

        should_trade = len(filters_failed) == 0
        confidence = 0.65 if should_trade else 0.0

        reasoning = (
            f"volume_ratio={float(ratio):.2f} breakout={breakout_type} close={last_close}"
            + ("" if should_trade else f" blocked_by={filters_failed}")
        )

        return {
            "should_trade": should_trade,
            "confidence": confidence,
            "entry_conditions": {"type": "market"},
            "sl_params": {"type": "fixed", "percent": float(self.cfg.sl_percent)},
            "tp_params": {"type": "fixed", "percent": float(self.cfg.tp_percent)},
            "reasoning": reasoning,
            "filters_passed": filters_passed,
            "filters_failed": filters_failed,
            "metadata": {
                "strategy": self.cfg.name,
                "strategy_type": self.cfg.strategy_type,
                "timeframe": tf,
                "volume_ratio": float(ratio),
                "breakout_type": breakout_type,
            },
        }

    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        # Opcjonalne: gdyby kiedyś podpiąć to do promptu tactical AI.
        return ""
