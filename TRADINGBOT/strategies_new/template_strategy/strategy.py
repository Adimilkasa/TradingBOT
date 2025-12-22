from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from strategies.base_strategy import BaseStrategy


@dataclass(frozen=True)
class StrategyConfig:
    name: str = "TEMPLATE_NEW"
    timeframe: str = "15m"
    risk_pct: float = 1.0
    sl_percent_max: float = 1.5
    tp_percent_target: float = 2.0


class TemplateNewStrategy(BaseStrategy):
    """Minimalny szablon strategii.

    Zwraca wyłącznie ocenę: czy warto handlować + parametry SL/TP jako propozycję.
    Wykonanie zlecenia pozostaje w istniejących modułach (planner/executor).
    """

    def __init__(self, cfg: Optional[StrategyConfig] = None):
        cfg = cfg or StrategyConfig()
        super().__init__(name=cfg.name, timeframe=cfg.timeframe)
        self.cfg = cfg

    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        # Minimalna, bezpieczna implementacja: NIE blokuje handlu z powodu braku danych.
        tf = self.timeframe
        tf_candles: List[dict] = candles.get(tf) or []  # jeżeli runner dostarcza dict-candles

        confidence = 0.5
        filters_passed: List[str] = []
        filters_failed: List[str] = []

        if len(tf_candles) < 50:
            filters_failed.append("insufficient_candles")
            return {
                "should_trade": False,
                "confidence": 0.0,
                "entry_conditions": {"type": "market"},
                "sl_params": {"type": "fixed", "percent": self.cfg.sl_percent_max},
                "tp_params": {"type": "fixed", "percent": self.cfg.tp_percent_target},
                "reasoning": f"Not enough candles for {tf} (need ~50, got {len(tf_candles)})",
                "filters_passed": filters_passed,
                "filters_failed": filters_failed,
                "metadata": {"timeframe": tf},
            }

        filters_passed.append("basic_candle_sufficiency")

        # Tu wstawiasz realną logikę (trend/struktura/volatility/etc.)
        # Zwracaj zawsze stabilny schema (klucze), bo to łatwiej integruje się z plannerem/AI.
        return {
            "should_trade": True,
            "confidence": confidence,
            "entry_conditions": {"type": "market"},
            "sl_params": {"type": "fixed", "percent": min(self.cfg.sl_percent_max, 1.5)},
            "tp_params": {"type": "fixed", "percent": self.cfg.tp_percent_target},
            "reasoning": "Template strategy: passed basic checks (replace with real logic)",
            "filters_passed": filters_passed,
            "filters_failed": filters_failed,
            "metadata": {
                "strategy": self.cfg.name,
                "timeframe": tf,
                "risk_pct": self.cfg.risk_pct,
            },
        }

    def get_ai_prompt_enhancement(self, analysis: Dict[str, Any]) -> str:
        # Jeśli kiedyś zechcesz “dodać kontekst strategii” do promptu Tactical AI.
        # Obecnie w tym repo tactical_executor nie dokleja strategii, więc to jest opcjonalne.
        should_trade = analysis.get("should_trade")
        confidence = analysis.get("confidence")
        reasoning = analysis.get("reasoning")
        return (
            "\n\n[STRATEGY_HINT]\n"
            f"strategy={self.cfg.name} timeframe={self.cfg.timeframe} should_trade={should_trade} confidence={confidence}\n"
            f"reason={reasoning}\n"
        )
