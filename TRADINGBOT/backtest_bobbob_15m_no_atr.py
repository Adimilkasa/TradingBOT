"""
Backtest BOBBOB 15m bez ATR filtra
Test strategii Kameleon na interwale 15-minutowym
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'strategies'))

import ccxt
from datetime import datetime, timedelta
from strategies.kameleon import KameleonStrategy
import pandas as pd
from logging_config import setup_logging
import logging

setup_logging()
logger = logging.getLogger('backtest_bobbob')

def create_bybit_client():
    """Create Bybit client"""
    return ccxt.bybit({'enableRateLimit': True})

def run_backtest():
    """Run backtest for BOBBOB 15m without ATR filter"""
    
    print("=" * 80)
    print("BOBBOB KAMELEON BACKTEST - 15 MINUTES - NO ATR FILTER")
    print("=" * 80)
    print("Configuration:")
    print("  Symbol: BOBBOBUSDT")
    print("  Timeframe: 15m")
    print("  Days: 7")
    print("  Initial Capital: $1000")
    print("  Leverage: 10x")
    print("  Trailing Stop: 0.5%")
    print("  Risk: 1%")
    print("  Max Hold: Not limited")
    print("  ATR Filter: DISABLED")
    print("=" * 80)
    
    # Configuration
    symbol = "BOBBOBUSDT"
    timeframe = "15m"
    days = 7
    initial_capital = 1000.0
    leverage = 10.0
    
    # Create strategy WITHOUT ATR filter
    strategy = KameleonStrategy(timeframe=timeframe, atr_filter=False)
    
    # Verify ATR is disabled
    logger.info(f"Strategy initialized: ATR Filter = {strategy.atr_filter}")
    if strategy.atr_filter:
        logger.warning("WARNING: ATR Filter is ENABLED! Expected DISABLED")
    else:
        logger.info("OK: ATR Filter is DISABLED")
    
    # Connect to Bybit
    exchange = create_bybit_client()
    
    # Calculate time range
    end_time = datetime.now()
    start_time = end_time - timedelta(days=days)
    
    logger.info(f"Fetching candles from {start_time} to {end_time}")
    
    # Fetch historical data
    since_ms = int(start_time.timestamp() * 1000)
    all_candles = []
    
    while since_ms < int(end_time.timestamp() * 1000):
        candles = exchange.fetch_ohlcv(symbol, timeframe, since=since_ms, limit=1000)
        if not candles:
            break
        all_candles.extend(candles)
        since_ms = candles[-1][0] + 1
        logger.info(f"Fetched {len(candles)} candles, total: {len(all_candles)}")
    
    logger.info(f"Total candles fetched: {len(all_candles)}")
    
    # Convert to dict format
    candles_data = []
    for c in all_candles:
        candles_data.append({
            'timestamp': c[0],
            'open': c[1],
            'high': c[2],
            'low': c[3],
            'close': c[4],
            'volume': c[5]
        })
    
    # Backtest variables
    equity = initial_capital
    position = None
    trades = []
    current_bar = 0
    
    logger.info("Starting backtest simulation...")
    
    # Run backtest
    for i in range(200, len(candles_data)):
        current_bar = i
        current_candle = candles_data[i]
        current_price = current_candle['close']
        current_time = datetime.fromtimestamp(current_candle['timestamp'] / 1000)
        
        # Get candle window for analysis
        window_candles = candles_data[i-150:i+1]
        candles_dict = {timeframe: window_candles}
        
        # Check existing position
        if position:
            if position['direction'] == 'LONG':
                # Update highest price for trailing stop
                if current_price > position['highest_price']:
                    position['highest_price'] = current_price
                    trailing_sl = position['highest_price'] * (1 - strategy.trailing_stop_pct / 100)
                    position['stop_loss'] = max(position['stop_loss'], trailing_sl)
                
                # Check SL hit
                if current_price <= position['stop_loss']:
                    pnl = (current_price - position['entry_price']) * position['size'] * leverage
                    equity += pnl
                    bars_held = current_bar - position['entry_bar']
                    
                    trades.append({
                        'entry_time': position['entry_time'],
                        'exit_time': current_time,
                        'direction': 'LONG',
                        'entry_price': position['entry_price'],
                        'exit_price': current_price,
                        'size': position['size'],
                        'pnl': pnl,
                        'pnl_pct': (pnl / initial_capital) * 100,
                        'bars_held': bars_held,
                        'exit_reason': 'Stop Loss'
                    })
                    
                    logger.info(f"[{current_time}] LONG EXIT (SL): {current_price:.6f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
                    position = None
                    continue
            
            else:  # SHORT
                # Update lowest price
                if current_price < position['lowest_price']:
                    position['lowest_price'] = current_price
                    trailing_sl = position['lowest_price'] * (1 + strategy.trailing_stop_pct / 100)
                    position['stop_loss'] = min(position['stop_loss'], trailing_sl)
                
                # Check SL hit
                if current_price >= position['stop_loss']:
                    pnl = (position['entry_price'] - current_price) * position['size'] * leverage
                    equity += pnl
                    bars_held = current_bar - position['entry_bar']
                    
                    trades.append({
                        'entry_time': position['entry_time'],
                        'exit_time': current_time,
                        'direction': 'SHORT',
                        'entry_price': position['entry_price'],
                        'exit_price': current_price,
                        'size': position['size'],
                        'pnl': pnl,
                        'pnl_pct': (pnl / initial_capital) * 100,
                        'bars_held': bars_held,
                        'exit_reason': 'Stop Loss'
                    })
                    
                    logger.info(f"[{current_time}] SHORT EXIT (SL): {current_price:.6f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
                    position = None
                    continue
        
        # Look for new signals if no position
        if not position:
            # Try LONG
            long_result = strategy.analyze(symbol, "LONG", candles_dict, {}, consult_ai=False)
            
            if long_result and long_result.get('should_trade'):
                entry_conditions = long_result.get('entry_conditions', {})
                sl_params = long_result.get('sl_params', {})
                
                entry_price = entry_conditions.get('price')
                sl_price = sl_params.get('price')
                
                if entry_price and sl_price:
                    # Calculate position size (1% risk)
                    risk_amount = equity * 0.01
                    sl_distance = abs(entry_price - sl_price)
                    size = risk_amount / (sl_distance * leverage)
                    
                    position = {
                        'direction': 'LONG',
                        'entry_time': current_time,
                        'entry_bar': current_bar,
                        'entry_price': entry_price,
                        'stop_loss': sl_price,
                        'size': size,
                        'highest_price': entry_price,
                        'lowest_price': entry_price
                    }
                    
                    logger.info(f"[{current_time}] LONG ENTRY: {entry_price:.6f}, SL: {sl_price:.6f}")
                    continue
            
            # Try SHORT
            short_result = strategy.analyze(symbol, "SHORT", candles_dict, {}, consult_ai=False)
            
            if short_result and short_result.get('should_trade'):
                entry_conditions = short_result.get('entry_conditions', {})
                sl_params = short_result.get('sl_params', {})
                
                entry_price = entry_conditions.get('price')
                sl_price = sl_params.get('price')
                
                if entry_price and sl_price:
                    # Calculate position size (1% risk)
                    risk_amount = equity * 0.01
                    sl_distance = abs(entry_price - sl_price)
                    size = risk_amount / (sl_distance * leverage)
                    
                    position = {
                        'direction': 'SHORT',
                        'entry_time': current_time,
                        'entry_bar': current_bar,
                        'entry_price': entry_price,
                        'stop_loss': sl_price,
                        'size': size,
                        'highest_price': entry_price,
                        'lowest_price': entry_price
                    }
                    
                    logger.info(f"[{current_time}] SHORT ENTRY: {entry_price:.6f}, SL: {sl_price:.6f}")
                    continue
    
    logger.info("Backtest completed!")
    logger.info(f"Total trades: {len(trades)}")
    
    # Calculate statistics
    if len(trades) == 0:
        print("\n" + "=" * 80)
        print("NO TRADES EXECUTED")
        print("=" * 80)
        return
    
    winning_trades = [t for t in trades if t['pnl'] > 0]
    losing_trades = [t for t in trades if t['pnl'] <= 0]
    
    total_pnl = sum(t['pnl'] for t in trades)
    win_rate = len(winning_trades) / len(trades) * 100
    
    avg_win = sum(t['pnl'] for t in winning_trades) / len(winning_trades) if winning_trades else 0
    avg_loss = sum(t['pnl'] for t in losing_trades) / len(losing_trades) if losing_trades else 0
    
    gross_profit = sum(t['pnl'] for t in winning_trades)
    gross_loss = abs(sum(t['pnl'] for t in losing_trades))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else 0
    
    avg_bars = sum(t['bars_held'] for t in trades) / len(trades)
    
    # Print results
    print("\n" + "=" * 80)
    print("BACKTEST RESULTS")
    print("=" * 80)
    print(f"Initial Capital:  ${initial_capital:.2f}")
    print(f"Final Equity:     ${equity:.2f}")
    print(f"Net P&L:          ${total_pnl:+.2f} ({(total_pnl/initial_capital)*100:+.2f}%)")
    print()
    print(f"Total Trades:     {len(trades)}")
    print(f"Winning Trades:   {len(winning_trades)}")
    print(f"Losing Trades:    {len(losing_trades)}")
    print(f"Win Rate:         {win_rate:.1f}%")
    print()
    print(f"Avg Win:          ${avg_win:.2f}")
    print(f"Avg Loss:         ${avg_loss:.2f}")
    print(f"Profit Factor:    {profit_factor:.2f}")
    print()
    print(f"Avg Bars Held:    {avg_bars:.1f} bars (~{avg_bars*15:.0f} minutes)")
    print("=" * 80)
    
    # Save trades to CSV
    if trades:
        df = pd.DataFrame(trades)
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"trades_BOBBOBUSDT_15m_{days}d_NO_ATR_{timestamp}.csv"
        df.to_csv(filename, index=False)
        print(f"\nTrades saved to: {filename}")
    
    print("\nBacktest completed successfully!")

if __name__ == "__main__":
    run_backtest()
