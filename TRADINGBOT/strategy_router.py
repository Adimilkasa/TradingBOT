"""Strategy Router - wybiera strategię na podstawie timeframe.

W tej wersji repo trzymamy routing odporny na brak "legacy" strategii.
Jeśli moduł strategii nie istnieje w `strategies/`, router nadal się ładuje.
"""

import logging
from typing import Any, Dict

logger = logging.getLogger("strategy_router")

from strategies.kameleon import KameleonStrategy

try:
    from strategies.scalping_15m import Scalping15mStrategy
except Exception:
    Scalping15mStrategy = None


STRATEGIES = {
    "15m": KameleonStrategy(timeframe="15m", trailing_stop_pct=0.5, risk_pct=1.0),
    "30m": KameleonStrategy(timeframe="30m", trailing_stop_pct=0.5, risk_pct=1.0),
}

if Scalping15mStrategy is not None:
    STRATEGIES["scalping15m"] = Scalping15mStrategy()


def get_strategy(timeframe: str):
    """
    Returns appropriate strategy instance for given timeframe.
    """
    strategy = STRATEGIES.get(timeframe)
    
    if not strategy:
        logger.warning(f"No strategy found for timeframe {timeframe}, using default 15m")
        strategy = STRATEGIES["15m"]
    
    return strategy


def analyze_with_strategy(
    timeframe: str,
    symbol: str,
    direction: str,
    candles: Dict[str, list],
    strategic_context: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Analyzes market conditions using timeframe-specific strategy.
    
    Returns:
        {
            "should_trade": bool,
            "confidence": float,
            "entry_conditions": {...},
            "sl_params": {...},
            "tp_params": {...},
            "reasoning": str
        }
    """
    strategy = get_strategy(timeframe)
    
    logger.info(f"Using {strategy.__class__.__name__} for {symbol} {timeframe}")
    
    return strategy.analyze(
        symbol=symbol,
        direction=direction,
        candles=candles,
        strategic_context=strategic_context
    )
