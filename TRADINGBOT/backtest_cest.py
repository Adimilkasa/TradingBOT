"""
Backtest C-E-S-T Strategy (4H Timeframe)
=========================================

Tests C-E-S-T strategy on historical data:
- D1 trend analysis (EMA50, 1-2-3 pattern)
- H4 entry patterns (pin bars, engulfing)
- Structure-based SL/TP
- 3:1 minimum RR

Usage:
    python backtest_cest.py --symbol BTCUSDT --days 90
    python backtest_cest.py --symbol XRPUSDT --days 60 --output results.json
"""

import argparse
import json
import logging
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
import time

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_cest")

import ccxt
from strategies.cest_4h import CEST4hStrategy


# Initialize exchange
exchange = ccxt.bybit({
    'enableRateLimit': True,
    'options': {'defaultType': 'linear'}
})


@dataclass
class Trade:
    """Single trade record"""
    entry_time: int
    entry_price: float
    direction: str
    sl_price: float
    tp_price: float
    sl_percent: float
    tp_percent: float
    exit_time: Optional[int] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None  # 'sl_hit', 'tp_hit', 'timeout'
    pnl: float = 0.0
    pnl_percent: float = 0.0
    bars_held: int = 0
    
    # Strategy metadata
    pattern_type: Optional[str] = None
    confidence: float = 0.0
    trend_state: Optional[str] = None


@dataclass
class BacktestStats:
    """Backtest performance statistics"""
    start_date: str
    end_date: str
    total_candles: int
    total_trades: int
    wins: int
    losses: int
    timeouts: int
    
    win_rate: float
    profit_factor: float
    
    gross_profit: float
    gross_loss: float
    net_pnl: float
    net_pnl_percent: float
    
    max_drawdown: float
    max_drawdown_percent: float
    
    avg_win: float
    avg_loss: float
    avg_bars_held: float
    
    # Strategy-specific
    patterns_detected: Dict[str, int]
    trend_distribution: Dict[str, int]
    
    # Equity curve
    equity_curve: List[float]


def fetch_historical_data(
    symbol: str,
    start_timestamp: int,
    end_timestamp: int
) -> Dict[str, List[List]]:
    """
    Fetch historical candle data for backtesting using ccxt directly.
    
    Returns:
        {
            "1d": [[timestamp, open, high, low, close, volume], ...],
            "4h": [[timestamp, open, high, low, close, volume], ...]
        }
    """
    logger.info(f"Fetching historical data for {symbol}...")
    
    try:
        # Convert to exchange format
        exchange_symbol = symbol.replace("USDT", "/USDT:USDT")
        
        # Fetch D1 candles (need extra for EMA50)
        since_1d = (start_timestamp - 60 * 86400) * 1000  # 60 days before start, in ms
        logger.info(f"Fetching 1d candles since timestamp={since_1d}")
        
        try:
            candles_1d = exchange.fetch_ohlcv(
                symbol=exchange_symbol,
                timeframe='1d',
                since=since_1d,
                limit=1000
            )
        except Exception as e:
            logger.error(f"Error fetching 1d candles: {e}")
            raise
        
        # Fetch 4H candles
        since_4h = start_timestamp * 1000  # Convert to ms
        logger.info(f"Fetching 4h candles since timestamp={since_4h}")
        
        try:
            candles_4h = exchange.fetch_ohlcv(
                symbol=exchange_symbol,
                timeframe='4h',
                since=since_4h,
                limit=1000
            )
        except Exception as e:
            logger.error(f"Error fetching 4h candles: {e}")
            raise
        
        # Filter by date range (timestamps already in ms)
        end_timestamp_ms = end_timestamp * 1000
        candles_4h_filtered = [c for c in candles_4h if c[0] <= end_timestamp_ms]
        
        logger.info(f"Loaded {len(candles_1d)} D1 candles, {len(candles_4h_filtered)} 4H candles")
        
        return {
            "1d": candles_1d,
            "4h": candles_4h_filtered
        }
    
    except Exception as e:
        logger.error(f"Failed to fetch historical data: {e}")
        raise


def simulate_trade_execution(
    trade: Trade,
    future_candles: List[List],
    max_bars: int = 100
) -> Trade:
    """
    Simulates trade execution: checks if SL/TP hit across future candles.
    
    Args:
        trade: Trade object with entry, SL, TP
        future_candles: 4H candles after entry
        max_bars: Maximum bars to hold (timeout after this)
    
    Returns:
        Updated Trade with exit_time, exit_price, exit_reason, pnl
    """
    
    for i, candle in enumerate(future_candles):
        if i >= max_bars:
            # Timeout: exit at current close
            trade.exit_time = candle[0]
            trade.exit_price = candle[4]
            trade.exit_reason = "timeout"
            trade.bars_held = i
            break
        
        timestamp, open_, high, low, close, volume = candle
        
        if trade.direction == "LONG":
            # Check SL hit (low touches SL)
            if low <= trade.sl_price:
                trade.exit_time = timestamp
                trade.exit_price = trade.sl_price
                trade.exit_reason = "sl_hit"
                trade.bars_held = i + 1
                break
            
            # Check TP hit (high touches TP)
            if high >= trade.tp_price:
                trade.exit_time = timestamp
                trade.exit_price = trade.tp_price
                trade.exit_reason = "tp_hit"
                trade.bars_held = i + 1
                break
        
        else:  # SHORT
            # Check SL hit (high touches SL)
            if high >= trade.sl_price:
                trade.exit_time = timestamp
                trade.exit_price = trade.sl_price
                trade.exit_reason = "sl_hit"
                trade.bars_held = i + 1
                break
            
            # Check TP hit (low touches TP)
            if low <= trade.tp_price:
                trade.exit_time = timestamp
                trade.exit_price = trade.tp_price
                trade.exit_reason = "tp_hit"
                trade.bars_held = i + 1
                break
    
    # If no exit found (not enough future candles), timeout at last available
    if trade.exit_time is None and len(future_candles) > 0:
        last_candle = future_candles[-1]
        trade.exit_time = last_candle[0]
        trade.exit_price = last_candle[4]
        trade.exit_reason = "timeout_end_of_data"
        trade.bars_held = len(future_candles)
    
    # Calculate PnL
    if trade.exit_price:
        if trade.direction == "LONG":
            trade.pnl_percent = ((trade.exit_price - trade.entry_price) / trade.entry_price) * 100
        else:  # SHORT
            trade.pnl_percent = ((trade.entry_price - trade.exit_price) / trade.entry_price) * 100
        
        trade.pnl = trade.pnl_percent  # Simplified (% = $$ for comparison)
    
    return trade


def run_backtest_cest(
    symbol: str,
    days: int = 90,
    output_file: Optional[str] = None
) -> Dict[str, Any]:
    """
    Run C-E-S-T strategy backtest.
    
    Process:
    1. Load D1 + 4H historical data
    2. Walk forward through 4H candles
    3. At each candle, check if C-E-S-T conditions met
    4. If signal → open trade, simulate execution
    5. Track all trades, calculate stats
    """
    
    logger.info(f"Starting C-E-S-T backtest: {symbol}, {days} days")
    
    # Initialize strategy
    strategy = CEST4hStrategy()
    
    # Date range
    end_time = int(time.time())
    start_time = end_time - (days * 24 * 60 * 60)
    
    start_date = datetime.fromtimestamp(start_time).strftime("%Y-%m-%d")
    end_date = datetime.fromtimestamp(end_time).strftime("%Y-%m-%d")
    
    logger.info(f"Period: {start_date} to {end_date}")
    
    # Fetch data (pass unix timestamps in seconds, fetch_historical_data will convert to ms)
    try:
        data = fetch_historical_data(symbol, start_time, end_time)
    except Exception as e:
        logger.error(f"Failed to fetch data: {e}")
        return {"error": str(e)}
    
    candles_1d = data["1d"]
    candles_4h = data["4h"]
    
    if len(candles_4h) < 50:
        logger.error(f"Insufficient 4H data: {len(candles_4h)} candles")
        return {"error": "insufficient_data"}
    
    # Backtest state
    trades: List[Trade] = []
    equity = 1000.0
    equity_curve = [equity]
    
    # Convert candles to dict format for strategy
    def convert_candles(candles: List[List]) -> List[Dict]:
        return [
            {
                "timestamp": c[0],
                "open": c[1],
                "high": c[2],
                "low": c[3],
                "close": c[4],
                "volume": c[5]
            }
            for c in candles
        ]
    
    candles_1d_dict = convert_candles(candles_1d)
    candles_4h_dict = convert_candles(candles_4h)
    
    # Walk forward through 4H candles
    logger.info(f"Walking through {len(candles_4h_dict)} 4H candles...")
    
    # Check every 4 candles (every 16 hours) to reduce signals
    check_interval = 4
    
    # DEBUG: Log first few candles
    if len(candles_4h_dict) > 0:
        logger.info(f"First 4H candle: {candles_4h_dict[0]}")
        logger.info(f"Last 4H candle: {candles_4h_dict[-1]}")
    
    for idx in range(60, len(candles_4h_dict) - 50):  # Leave room for future data
        
        # Skip most candles (check only every Nth)
        if idx % check_interval != 0:
            continue
        
        current_candle = candles_4h_dict[idx]
        current_time = current_candle["timestamp"]
        current_price = current_candle["close"]
        
        # Get historical data up to current point
        historical_1d = candles_1d_dict[:idx // 6 + 60]  # Approximate D1 index
        historical_4h = candles_4h_dict[:idx + 1]
        
        if len(historical_1d) < 60:
            continue
        
        # Mock strategic context (since we don't have historical Vision data)
        strategic_context = {
            "daily_perspective": {
                "bias": "NEUTRAL",
                "confidence": 0.7,
                "trend": "mixed",
                "key_levels": {"support": [], "resistance": []},
                "summary": "Backtest mock context"
            },
            "tactical_perspective": {
                "bias": "NEUTRAL",
                "confidence": 0.6,
                "entry_setup": {"type": "wait"},
                "immediate_levels": {}
            }
        }
        
        # Test both LONG and SHORT signals
        for direction in ["LONG", "SHORT"]:
            
            # Run strategy analysis
            try:
                analysis = strategy.analyze(
                    symbol=symbol,
                    direction=direction,
                    candles={
                        "1d": historical_1d,
                        "4h": historical_4h
                    },
                    strategic_context=strategic_context
                )
            except Exception as e:
                logger.warning(f"Strategy analysis failed at idx {idx}: {e}")
                continue
            
            # Check if strategy says GO
            if not analysis.get("should_trade", False):
                continue
            
            # Extract trade parameters
            sl_params = analysis.get("sl_params", {})
            tp_params = analysis.get("tp_params", {})
            
            if not sl_params or not tp_params:
                continue
            
            # Create trade
            trade = Trade(
                entry_time=current_time,
                entry_price=current_price,
                direction=direction,
                sl_price=sl_params["price"],
                tp_price=tp_params["price"],
                sl_percent=sl_params["percent"],
                tp_percent=tp_params["percent"],
                pattern_type=analysis.get("metadata", {}).get("entry_pattern", {}).get("pattern_type", "unknown"),
                confidence=analysis.get("confidence", 0.0),
                trend_state=analysis.get("metadata", {}).get("trend_details", {}).get("state", "UNKNOWN")
            )
            
            # Simulate execution on future candles
            future_candles = [[c["timestamp"], c["open"], c["high"], c["low"], c["close"], c["volume"]] 
                             for c in candles_4h_dict[idx + 1:]]
            
            trade = simulate_trade_execution(trade, future_candles, max_bars=50)  # 50 bars = ~8 days
            
            # Update equity
            equity += trade.pnl
            equity_curve.append(equity)
            
            trades.append(trade)
            
            logger.info(
                f"Trade #{len(trades)} | {direction} @ {current_price:.2f} | "
                f"Exit: {trade.exit_reason} | PnL: {trade.pnl_percent:.2f}% | "
                f"Pattern: {trade.pattern_type} | Trend: {trade.trend_state}"
            )
            
            # Only one trade per check point
            break
    
    # Calculate statistics
    logger.info("Calculating statistics...")
    
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl < 0]
    timeouts = [t for t in trades if "timeout" in (t.exit_reason or "")]
    
    win_rate = (len(wins) / len(trades) * 100) if trades else 0
    
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = abs(sum(t.pnl for t in losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else 0
    
    net_pnl = equity - 1000.0
    net_pnl_percent = (net_pnl / 1000.0) * 100
    
    # Max drawdown
    peak = equity_curve[0]
    max_dd = 0
    for val in equity_curve:
        if val > peak:
            peak = val
        dd = peak - val
        if dd > max_dd:
            max_dd = dd
    
    max_dd_percent = (max_dd / peak * 100) if peak > 0 else 0
    
    avg_win = (gross_profit / len(wins)) if wins else 0
    avg_loss = (gross_loss / len(losses)) if losses else 0
    avg_bars = sum(t.bars_held for t in trades) / len(trades) if trades else 0
    
    # Pattern distribution
    patterns = {}
    for t in trades:
        pat = t.pattern_type or "unknown"
        patterns[pat] = patterns.get(pat, 0) + 1
    
    # Trend distribution
    trends = {}
    for t in trades:
        trend = t.trend_state or "UNKNOWN"
        trends[trend] = trends.get(trend, 0) + 1
    
    stats = BacktestStats(
        start_date=start_date,
        end_date=end_date,
        total_candles=len(candles_4h),
        total_trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        timeouts=len(timeouts),
        win_rate=win_rate,
        profit_factor=profit_factor,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        net_pnl=net_pnl,
        net_pnl_percent=net_pnl_percent,
        max_drawdown=max_dd,
        max_drawdown_percent=max_dd_percent,
        avg_win=avg_win,
        avg_loss=avg_loss,
        avg_bars_held=avg_bars,
        patterns_detected=patterns,
        trend_distribution=trends,
        equity_curve=equity_curve
    )
    
    # Print results
    print("\n" + "=" * 70)
    print("C-E-S-T BACKTEST RESULTS")
    print("=" * 70)
    print(f"Symbol: {symbol}")
    print(f"Period: {start_date} to {end_date}")
    print(f"Strategy: 4H C-E-S-T (D1 trend + H4 entries)")
    print()
    print(f"Starting Equity: $1,000")
    print(f"Final Equity: ${equity:.2f}")
    print(f"Net P&L: ${net_pnl:.2f} ({net_pnl_percent:+.2f}%)")
    print()
    print(f"Total Candles: {stats.total_candles} (4H)")
    print(f"Total Trades: {stats.total_trades}")
    print(f"Wins: {stats.wins} | Losses: {stats.losses} | Timeouts: {stats.timeouts}")
    print(f"Win Rate: {stats.win_rate:.1f}%")
    print(f"Profit Factor: {stats.profit_factor:.2f}")
    print()
    print(f"Gross Profit: ${stats.gross_profit:.2f}")
    print(f"Gross Loss: ${stats.gross_loss:.2f}")
    print(f"Avg Win: ${stats.avg_win:.2f}")
    print(f"Avg Loss: ${stats.avg_loss:.2f}")
    print(f"Avg Bars Held: {stats.avg_bars_held:.1f} (4H candles)")
    print()
    print(f"Max Drawdown: ${stats.max_drawdown:.2f} ({stats.max_drawdown_percent:.2f}%)")
    print()
    print("Patterns Detected:")
    for pattern, count in sorted(patterns.items(), key=lambda x: -x[1]):
        print(f"  {pattern}: {count}")
    print()
    print("Trend Distribution:")
    for trend, count in sorted(trends.items(), key=lambda x: -x[1]):
        print(f"  {trend}: {count}")
    print("=" * 70)
    
    # Save to file
    if output_file:
        result = {
            "stats": asdict(stats),
            "trades": [asdict(t) for t in trades]
        }
        
        with open(output_file, 'w') as f:
            json.dump(result, f, indent=2)
        
        logger.info(f"Results saved to {output_file}")
    
    return {
        "stats": stats,
        "trades": trades
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backtest C-E-S-T 4H Strategy")
    parser.add_argument("--symbol", default="BTCUSDT", help="Symbol to backtest (default: BTCUSDT)")
    parser.add_argument("--days", type=int, default=90, help="Days to backtest (default: 90)")
    parser.add_argument("--output", help="Output JSON file (optional)")
    
    args = parser.parse_args()
    
    run_backtest_cest(
        symbol=args.symbol,
        days=args.days,
        output_file=args.output
    )
