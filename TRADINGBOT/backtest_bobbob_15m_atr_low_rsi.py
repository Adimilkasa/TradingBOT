"""
Backtest BOBBOB 15m Z FILTREM ATR + niższy próg RSI dla SHORT
Test strategii Kameleon z modyfikacją: SHORT dozwolony przy RSI 25-30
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
logger = logging.getLogger('backtest_bobbob_atr')

def create_bybit_client():
    """Create Bybit client"""
    return ccxt.bybit({'enableRateLimit': True})

def run_backtest():
    """Run backtest for BOBBOB 15m WITH ATR filter and lower RSI threshold for SHORT"""
    
    print("=" * 80)
    print("BOBBOB KAMELEON BACKTEST - 15 MINUTES - NO ATR (FINAL)")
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
    print("  RSI Filter: DISABLED")
    print("=" * 80)
    
    # Configuration
    symbol = "BOBBOBUSDT"
    timeframe = "15m"
    days = 7
    initial_capital = 1000.0
    leverage = 10.0
    
    # Create strategy WITHOUT ATR filter
    strategy = KameleonStrategy(
        atr_filter=False  # WYŁĄCZONY filtr ATR
    )
    
    logger.info(f"Strategy initialized: ATR Filter = {strategy.atr_filter}")
    logger.info("OK: ATR Filter is DISABLED")
    
    # Fetch candles
    bybit = create_bybit_client()
    
    end_date = datetime.now()
    start_date = end_date - timedelta(days=days)
    
    logger.info(f"Fetching candles from {start_date} to {end_date}")
    
    all_candles = []
    current_start = start_date
    
    while current_start < end_date:
        since = int(current_start.timestamp() * 1000)
        candles = bybit.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        
        if not candles:
            break
            
        all_candles.extend(candles)
        logger.info(f"Fetched {len(candles)} candles, total: {len(all_candles)}")
        
        last_timestamp = candles[-1][0]
        current_start = datetime.fromtimestamp(last_timestamp / 1000) + timedelta(minutes=15)
        
        if len(candles) < 1000:
            break
    
    logger.info(f"Total candles fetched: {len(all_candles)}")
    
    # Prepare candles dict
    candles_dict = {}
    for candle in all_candles:
        timestamp = candle[0]
        dt = datetime.fromtimestamp(timestamp / 1000)
        candles_dict[dt] = {
            'open': candle[1],
            'high': candle[2],
            'low': candle[3],
            'close': candle[4],
            'volume': candle[5]
        }
    
    # Backtest simulation
    logger.info("Starting backtest simulation...")
    
    equity = initial_capital
    position = None
    position_entry_price = None
    position_sl = None
    position_direction = None
    position_entry_time = None
    position_size = 0
    
    trades = []
    
    sorted_times = sorted(candles_dict.keys())
    
    for i, current_time in enumerate(sorted_times):
        if i < 30:  # Need history for indicators
            continue
        
        # Get historical candles for analysis
        historical_candles = {}
        for j in range(max(0, i-100), i+1):
            hist_time = sorted_times[j]
            historical_candles[hist_time] = candles_dict[hist_time]
        
        current_price = candles_dict[current_time]['close']
        
        # Check if we have a position
        if position is not None:
            # Check stop loss
            if position_direction == "LONG":
                if current_price <= position_sl:
                    # Exit LONG
                    pnl = (current_price - position_entry_price) * position_size * leverage
                    equity += pnl
                    
                    bars_held = i - position_entry_time
                    
                    trades.append({
                        'entry_time': sorted_times[position_entry_time],
                        'exit_time': current_time,
                        'direction': 'LONG',
                        'entry_price': position_entry_price,
                        'exit_price': current_price,
                        'pnl': pnl,
                        'equity': equity,
                        'bars_held': bars_held,
                        'exit_reason': 'SL'
                    })
                    
                    logger.info(f"[{current_time}] LONG EXIT (SL): {current_price:.6f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
                    
                    position = None
                    position_entry_price = None
                    position_sl = None
                    position_direction = None
                    position_entry_time = None
                    position_size = 0
                    continue
                else:
                    # Update trailing stop
                    new_sl = current_price * 0.995  # 0.5% trailing
                    if new_sl > position_sl:
                        position_sl = new_sl
            
            elif position_direction == "SHORT":
                if current_price >= position_sl:
                    # Exit SHORT
                    pnl = (position_entry_price - current_price) * position_size * leverage
                    equity += pnl
                    
                    bars_held = i - position_entry_time
                    
                    trades.append({
                        'entry_time': sorted_times[position_entry_time],
                        'exit_time': current_time,
                        'direction': 'SHORT',
                        'entry_price': position_entry_price,
                        'exit_price': current_price,
                        'pnl': pnl,
                        'equity': equity,
                        'bars_held': bars_held,
                        'exit_reason': 'SL'
                    })
                    
                    logger.info(f"[{current_time}] SHORT EXIT (SL): {current_price:.6f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
                    
                    position = None
                    position_entry_price = None
                    position_sl = None
                    position_direction = None
                    position_entry_time = None
                    position_size = 0
                    continue
                else:
                    # Update trailing stop
                    new_sl = current_price * 1.005  # 0.5% trailing
                    if new_sl < position_sl:
                        position_sl = new_sl
        
        # If no position, check for entry signals
        if position is None:
            # Check LONG
            long_result = strategy.analyze(symbol, 'LONG', historical_candles, {}, consult_ai=False)
            if long_result.get('should_trade', False):
                # Enter LONG
                position_size = equity * 0.01 / current_price  # 1% risk
                position_entry_price = current_price
                position_sl = current_price * 0.995  # 0.5% SL
                position_direction = "LONG"
                position = "LONG"
                position_entry_time = i
                
                logger.info(f"[{current_time}] LONG ENTRY: {position_entry_price:.6f}, SL: {position_sl:.6f}")
                continue
            
            # Check SHORT
            short_result = strategy.analyze(symbol, 'SHORT', historical_candles, {}, consult_ai=False)
            if short_result.get('should_trade', False):
                # Enter SHORT
                position_size = equity * 0.01 / current_price  # 1% risk
                position_entry_price = current_price
                position_sl = current_price * 1.005  # 0.5% SL
                position_direction = "SHORT"
                position = "SHORT"
                position_entry_time = i
                
                logger.info(f"[{current_time}] SHORT ENTRY: {position_entry_price:.6f}, SL: {position_sl:.6f}")
                continue
    
    logger.info(f"Backtest completed!")
    logger.info(f"Total trades: {len(trades)}")
    
    # Calculate statistics
    if len(trades) > 0:
        wins = [t for t in trades if t['pnl'] > 0]
        losses = [t for t in trades if t['pnl'] <= 0]
        
        win_rate = len(wins) / len(trades) * 100
        
        avg_win = sum(t['pnl'] for t in wins) / len(wins) if wins else 0
        avg_loss = sum(t['pnl'] for t in losses) / len(losses) if losses else 0
        
        total_win = sum(t['pnl'] for t in wins)
        total_loss = abs(sum(t['pnl'] for t in losses))
        profit_factor = total_win / total_loss if total_loss > 0 else 0
        
        avg_bars = sum(t['bars_held'] for t in trades) / len(trades)
        
        net_pnl = equity - initial_capital
        net_pnl_pct = (net_pnl / initial_capital) * 100
        
        # Print results
        print("\n" + "=" * 80)
        print("BACKTEST RESULTS")
        print("=" * 80)
        print(f"Initial Capital:  ${initial_capital:.2f}")
        print(f"Final Equity:     ${equity:.2f}")
        print(f"Net P&L:          ${net_pnl:+.2f} ({net_pnl_pct:+.2f}%)")
        print()
        print(f"Total Trades:     {len(trades)}")
        print(f"Winning Trades:   {len(wins)}")
        print(f"Losing Trades:    {len(losses)}")
        print(f"Win Rate:         {win_rate:.1f}%")
        print()
        print(f"Avg Win:          ${avg_win:.2f}")
        print(f"Avg Loss:         ${avg_loss:.2f}")
        print(f"Profit Factor:    {profit_factor:.2f}")
        print()
        print(f"Avg Bars Held:    {avg_bars:.1f} bars (~{int(avg_bars * 15)} minutes)")
        print("=" * 80)
        
        # Save trades to CSV
        df = pd.DataFrame(trades)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"trades_{symbol}_{timeframe}_7d_NO_ATR_LOW_RSI_{timestamp}.csv"
        df.to_csv(filename, index=False)
        print(f"\nTrades saved to: {filename}")
    else:
        print("\nNo trades executed!")
    
    print("\nBacktest completed successfully!")

if __name__ == "__main__":
    run_backtest()
