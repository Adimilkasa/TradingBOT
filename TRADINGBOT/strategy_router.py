"""
Strategy Router - Wybiera strategię na podstawie timeframe
"""
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger("strategy_router")

# Import strategies
from strategies.scalping_15m import Scalping15mStrategy
from strategies.swing_1h import Swing1hStrategy
from strategies.cest_4h import CEST4hStrategy
from strategies.ema_bxtrender_15m import EMABxTrender15mStrategy
from strategies.kameleon import KameleonStrategy

STRATEGIES = {
    "15m": KameleonStrategy(timeframe="15m", trailing_stop_pct=0.5, risk_pct=1.0),  # NEW: Kameleon strategy (Heikin-Ashi + EMA50)
    "30m": KameleonStrategy(timeframe="30m", trailing_stop_pct=0.5, risk_pct=1.0),  # Kameleon dla M30
    "1h": Swing1hStrategy(),
    "4h": CEST4hStrategy(),
    
    # Backup: Poprzednia strategia dostępna jako "ema15m"
    "ema15m": EMABxTrender15mStrategy(),
}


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
