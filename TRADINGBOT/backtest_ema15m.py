"""
Backtest for EMA + BX Trender M15 Strategy
==========================================

Tests the strategy on historical M15 data.
"""

import argparse
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import List, Dict
import time

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_ema15m")

import ccxt
from strategies.ema_bxtrender_15m import EMABxTrender15mStrategy


# Initialize exchange
exchange = ccxt.bybit({
    'enableRateLimit': True,
    'options': {'defaultType': 'linear'}
})


@dataclass
class Trade:
    entry_time: int
    entry_price: float
    direction: str
    sl_price: float
    tp_price: float
    exit_time: int = 0
    exit_price: float = 0.0
    exit_reason: str = ""
    pnl: float = 0.0
    bars_held: int = 0
    pattern: str = ""
    trend: str = ""


@dataclass
class BacktestStats:
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    timeouts: int = 0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    max_drawdown: float = 0.0
    
    patterns: Dict[str, int] = None
    trends: Dict[str, int] = None
    
    def __post_init__(self):
        if self.patterns is None:
            self.patterns = {}
        if self.trends is None:
            self.trends = {}


def fetch_historical_data(symbol: str, start_timestamp: int, end_timestamp: int) -> List[List]:
    """Fetch M15 candles"""
    logger.info(f"Fetching historical data for {symbol}...")
    
    try:
        exchange_symbol = symbol.replace("USDT", "/USDT:USDT")
        
        # M15 candles
        since_15m = start_timestamp * 1000
        
        logger.info(f"Fetching 15m candles since timestamp={since_15m}")
        candles_15m = exchange.fetch_ohlcv(
            symbol=exchange_symbol,
            timeframe='15m',
            since=since_15m,
            limit=5000  # Max for most exchanges
        )
        
        end_timestamp_ms = end_timestamp * 1000
        candles_15m_filtered = [c for c in candles_15m if c[0] <= end_timestamp_ms]
        
        logger.info(f"Loaded {len(candles_15m_filtered)} M15 candles")
        
        return candles_15m_filtered
    
    except Exception as e:
        logger.error(f"Failed to fetch historical data: {e}")
        raise


def run_backtest_ema15m(
    symbol: str = "BTCUSDT",
    days: int = 30
) -> Dict:
    """
    Run backtest for EMA + BX Trender strategy.
    """
    
    logger.info(f"Starting EMA+BXTrender M15 backtest: {symbol}, {days} days")
    
    # Initialize strategy
    strategy = EMABxTrender15mStrategy()
    
    # Date range
    end_time = int(time.time())
    start_time = end_time - (days * 24 * 60 * 60)
    
    start_date = datetime.fromtimestamp(start_time).strftime("%Y-%m-%d")
    end_date = datetime.fromtimestamp(end_time).strftime("%Y-%m-%d")
    
    logger.info(f"Period: {start_date} to {end_date}")
    
    # Fetch data
    try:
        candles_15m = fetch_historical_data(symbol, start_time, end_time)
    except Exception as e:
        logger.error(f"Failed to fetch data: {e}")
        return {"error": str(e)}
    
    if len(candles_15m) < 250:
        logger.error(f"Insufficient M15 data: {len(candles_15m)} candles")
        return {"error": "insufficient_data"}
    
    # Convert to dict format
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
    
    candles_15m_dict = convert_candles(candles_15m)
    
    logger.info(f"Walking through {len(candles_15m_dict)} M15 candles...")
    logger.info(f"First candle: {candles_15m_dict[0]}")
    logger.info(f"Last candle: {candles_15m_dict[-1]}")
    
    # Backtest state
    equity = 1000.0
    peak_equity = equity
    trades: List[Trade] = []
    in_position = False
    current_trade = None
    
    check_interval = 1  # Check every M15 candle (more frequent than 4H)
    max_bars = 200  # Max hold: ~50 hours
    
    # Mock strategic context
    strategic_context = {
        "daily_perspective": {"bias": "NEUTRAL"},
        "tactical_perspective": {"bias": "NEUTRAL"}
    }
    
    for idx in range(220, len(candles_15m_dict) - 50):  # Need 220 for EMA200
        
        if idx % check_interval != 0:
            continue
        
        current_candle = candles_15m_dict[idx]
        current_time = current_candle["timestamp"]
        current_price = current_candle["close"]
        
        # Check if we need to exit current trade
        if in_position and current_trade:
            # Check SL/TP hit
            for bar_idx in range(idx, min(idx + max_bars, len(candles_15m_dict))):
                bar = candles_15m_dict[bar_idx]
                
                if current_trade.direction == "LONG":
                    if bar["low"] <= current_trade.sl_price:
                        # SL hit
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.sl_price
                        current_trade.exit_reason = "sl_hit"
                        current_trade.pnl = ((current_trade.exit_price - current_trade.entry_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"Trade #{len(trades)} | {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: {current_trade.exit_reason} | PnL: {current_trade.pnl:.2f}% | "
                            f"Pattern: {current_trade.pattern} | Trend: {current_trade.trend}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
                    
                    if bar["high"] >= current_trade.tp_price:
                        # TP hit
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.tp_price
                        current_trade.exit_reason = "tp_hit"
                        current_trade.pnl = ((current_trade.exit_price - current_trade.entry_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"Trade #{len(trades)} | {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: {current_trade.exit_reason} | PnL: {current_trade.pnl:.2f}% | "
                            f"Pattern: {current_trade.pattern} | Trend: {current_trade.trend}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
                
                else:  # SHORT
                    if bar["high"] >= current_trade.sl_price:
                        # SL hit
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.sl_price
                        current_trade.exit_reason = "sl_hit"
                        current_trade.pnl = ((current_trade.entry_price - current_trade.exit_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"Trade #{len(trades)} | {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: {current_trade.exit_reason} | PnL: {current_trade.pnl:.2f}% | "
                            f"Pattern: {current_trade.pattern} | Trend: {current_trade.trend}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
                    
                    if bar["low"] <= current_trade.tp_price:
                        # TP hit
                        current_trade.exit_time = bar["timestamp"]
                        current_trade.exit_price = current_trade.tp_price
                        current_trade.exit_reason = "tp_hit"
                        current_trade.pnl = ((current_trade.entry_price - current_trade.exit_price) / current_trade.entry_price) * 100
                        current_trade.bars_held = bar_idx - idx
                        
                        equity *= (1 + current_trade.pnl / 100)
                        trades.append(current_trade)
                        
                        logger.info(
                            f"Trade #{len(trades)} | {current_trade.direction} @ {current_trade.entry_price:.2f} | "
                            f"Exit: {current_trade.exit_reason} | PnL: {current_trade.pnl:.2f}% | "
                            f"Pattern: {current_trade.pattern} | Trend: {current_trade.trend}"
                        )
                        
                        in_position = False
                        current_trade = None
                        break
            
            # If still in position after loop, timeout
            if in_position and current_trade:
                current_trade.exit_time = candles_15m_dict[min(idx + max_bars, len(candles_15m_dict) - 1)]["timestamp"]
                current_trade.exit_price = current_price
                current_trade.exit_reason = "timeout"
                current_trade.bars_held = max_bars
                
                if current_trade.direction == "LONG":
                    current_trade.pnl = ((current_price - current_trade.entry_price) / current_trade.entry_price) * 100
                else:
                    current_trade.pnl = ((current_trade.entry_price - current_price) / current_trade.entry_price) * 100
                
                equity *= (1 + current_trade.pnl / 100)
                trades.append(current_trade)
                
                in_position = False
                current_trade = None
        
        # Skip if already in position
        if in_position:
            continue
        
        # Get historical data up to current point
        historical_15m = candles_15m_dict[:idx + 1]
        
        # Test both LONG and SHORT
        for direction in ["LONG", "SHORT"]:
            
            # Run strategy analysis
            try:
                analysis = strategy.analyze(
                    symbol=symbol,
                    direction=direction,
                    candles={"15m": historical_15m},
                    strategic_context=strategic_context
                )
            except Exception as e:
                logger.error(f"Strategy analysis failed: {e}")
                continue
            
            if not analysis.get("should_trade"):
                continue
            
            # Entry signal!
            sl_params = analysis["sl_params"]
            tp_params = analysis["tp_params"]
            
            metadata = analysis.get("metadata", {})
            trend_state = metadata.get("trend", {}).get("type", "UNKNOWN")
            
            trade = Trade(
                entry_time=current_time,
                entry_price=current_price,
                direction=direction,
                sl_price=sl_params["price"],
                tp_price=tp_params["price"],
                pattern="EMA+BXTrender",
                trend=trend_state
            )
            
            current_trade = trade
            in_position = True
            break  # Take first valid signal
    
    # Calculate statistics
    logger.info("Calculating statistics...")
    
    stats = BacktestStats()
    stats.total_trades = len(trades)
    
    for trade in trades:
        if trade.pnl > 0:
            stats.wins += 1
            stats.gross_profit += trade.pnl
        else:
            stats.losses += 1
            stats.gross_loss += abs(trade.pnl)
        
        if trade.exit_reason == "timeout":
            stats.timeouts += 1
        
        # Track patterns/trends
        if trade.pattern not in stats.patterns:
            stats.patterns[trade.pattern] = 0
        stats.patterns[trade.pattern] += 1
        
        if trade.trend not in stats.trends:
            stats.trends[trade.trend] = 0
        stats.trends[trade.trend] += 1
        
        # Drawdown
        if equity < peak_equity:
            drawdown = peak_equity - equity
            if drawdown > stats.max_drawdown:
                stats.max_drawdown = drawdown
        else:
            peak_equity = equity
    
    # Print results
    print("\n" + "=" * 70)
    print("EMA + BX TRENDER M15 BACKTEST RESULTS")
    print("=" * 70)
    print(f"Symbol: {symbol}")
    print(f"Period: {start_date} to {end_date}")
    print(f"Strategy: M15 EMA21/89/200 + BX Trender simulation")
    print()
    print(f"Starting Equity: $1,000")
    print(f"Final Equity: ${equity:.2f}")
    print(f"Net P&L: ${equity - 1000:.2f} ({(equity - 1000) / 10:.2f}%)")
    print()
    print(f"Total Candles: {len(candles_15m_dict)} (M15)")
    print(f"Total Trades: {stats.total_trades}")
    print(f"Wins: {stats.wins} | Losses: {stats.losses} | Timeouts: {stats.timeouts}")
    print(f"Win Rate: {(stats.wins / stats.total_trades * 100) if stats.total_trades > 0 else 0:.1f}%")
    
    if stats.gross_loss > 0:
        pf = stats.gross_profit / stats.gross_loss
        print(f"Profit Factor: {pf:.2f}")
    else:
        print("Profit Factor: N/A (no losses)")
    
    print()
    print(f"Gross Profit: ${stats.gross_profit:.2f}")
    print(f"Gross Loss: ${stats.gross_loss:.2f}")
    
    if stats.wins > 0:
        print(f"Avg Win: ${stats.gross_profit / stats.wins:.2f}")
    if stats.losses > 0:
        print(f"Avg Loss: ${stats.gross_loss / stats.losses:.2f}")
    
    if stats.total_trades > 0:
        avg_bars = sum(t.bars_held for t in trades) / len(trades)
        print(f"Avg Bars Held: {avg_bars:.1f} (M15 candles)")
    
    print()
    print(f"Max Drawdown: ${stats.max_drawdown:.2f} ({stats.max_drawdown / 10:.2f}%)")
    print()
    
    if stats.trends:
        print("Trend Distribution:")
        for trend, count in stats.trends.items():
            print(f"  {trend}: {count}")
    
    print("=" * 70)
    
    return {
        "equity": equity,
        "trades": len(trades),
        "wins": stats.wins,
        "losses": stats.losses,
        "win_rate": (stats.wins / stats.total_trades * 100) if stats.total_trades > 0 else 0
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backtest EMA+BXTrender M15 strategy")
    parser.add_argument("--symbol", default="BTCUSDT", help="Symbol to test")
    parser.add_argument("--days", type=int, default=30, help="Days to backtest")
    
    args = parser.parse_args()
    
    run_backtest_ema15m(
        symbol=args.symbol,
        days=args.days
    )
