"""
Backtest SOL 1h - 30 dni - Z ATR FILTER (dla porównania)
=========================================================
Test strategii Kameleon na SOLUSDT 1h z włączonym filtrem ATR (domyślnie)
"""

import sys
import logging
from datetime import datetime, timedelta
import pandas as pd
from typing import Dict, Any

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

from strategies.kameleon import KameleonStrategy
from account_info import create_bybit_client

def run_backtest_sol_with_atr():
    """
    Backtest SOL 1h na 30 dni z włączonym ATR (domyślnie)
    """
    logger = logging.getLogger("backtest_sol")
    
    print("="*80)
    print("SOL KAMELEON BACKTEST - 30 DAYS - WITH ATR FILTER (COMPARISON)")
    print("="*80)
    print("Configuration:")
    print("  Symbol: SOLUSDT")
    print("  Timeframe: 1h")
    print("  Days: 30")
    print("  Initial Capital: $1000")
    print("  Leverage: 10x")
    print("  Trailing Stop: 0.5%")
    print("  Risk: 1%")
    print("  Max Hold: Not limited")
    print("  ATR Filter: ENABLED ⚠️ (default)")
    print("="*80)
    
    # Initialize
    symbol = "SOLUSDT"
    timeframe = "1h"
    days = 30
    initial_capital = 1000.0
    leverage = 10.0
    
    # Create strategy WITH ATR filter (default)
    strategy = KameleonStrategy(timeframe=timeframe, atr_filter=True)
    
    # Verify ATR is enabled
    logger.info(f"Strategy initialized: ATR Filter = {strategy.atr_filter}")
    if not strategy.atr_filter:
        logger.warning("⚠️  ATR Filter is DISABLED! Expected ENABLED for comparison test")
    else:
        logger.info("✅ ATR Filter is ENABLED (default)")
    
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
    
    if len(all_candles) < 200:
        logger.error("Not enough data for backtest!")
        return None
    
    # Convert to strategy format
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
            bars_held = current_bar - position['entry_bar']
            
            # Check trailing stop
            if position['direction'] == 'LONG':
                # Update highest price
                if current_price > position['highest_price']:
                    position['highest_price'] = current_price
                    trailing_sl = position['highest_price'] * (1 - strategy.trailing_stop_pct / 100)
                    position['stop_loss'] = max(position['stop_loss'], trailing_sl)
                
                # Check SL hit
                if current_price <= position['stop_loss']:
                    pnl = (current_price - position['entry_price']) * position['size'] * leverage
                    equity += pnl
                    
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
                    
                    logger.info(f"[{current_time}] LONG EXIT (SL): {current_price:.2f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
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
                    
                    logger.info(f"[{current_time}] SHORT EXIT (SL): {current_price:.2f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
                    position = None
                    continue
        
        # Look for new signals if no position
        if not position:
            # Try LONG
            long_result = strategy.analyze(symbol, "LONG", candles_dict, {}, consult_ai=False)
            
            if long_result and long_result.get('should_trade'):
                entry_price = long_result.get('entry_conditions', {}).get('price')
                sl_price = long_result.get('sl_params', {}).get('price')
                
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
                        'highest_price': entry_price
                    }
                    
                    logger.info(f"[{current_time}] LONG ENTRY: {entry_price:.2f}, SL: {sl_price:.2f}")
                    continue
            
            # Try SHORT
            short_result = strategy.analyze(symbol, "SHORT", candles_dict, {}, consult_ai=False)
            
            if short_result and short_result.get('should_trade'):
                entry_price = short_result.get('entry_conditions', {}).get('price')
                sl_price = short_result.get('sl_params', {}).get('price')
                
                if entry_price and sl_price:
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
                        'lowest_price': entry_price
                    }
                    
                    logger.info(f"[{current_time}] SHORT ENTRY: {entry_price:.2f}, SL: {sl_price:.2f}")
    
    # Results
    logger.info("Backtest completed!")
    logger.info(f"Total trades: {len(trades)}")
    
    if not trades:
        print("\n⚠️  NO TRADES EXECUTED!")
        print("Strategy did not find any valid entry signals in 30 days.")
        return None
    
    # Calculate statistics
    df = pd.DataFrame(trades)
    
    wins = df[df['pnl'] > 0]
    losses = df[df['pnl'] < 0]
    
    total_pnl = df['pnl'].sum()
    win_rate = (len(wins) / len(df)) * 100 if len(df) > 0 else 0
    
    avg_win = wins['pnl'].mean() if len(wins) > 0 else 0
    avg_loss = losses['pnl'].mean() if len(losses) > 0 else 0
    
    total_wins = wins['pnl'].sum() if len(wins) > 0 else 0
    total_losses = abs(losses['pnl'].sum()) if len(losses) > 0 else 0
    profit_factor = total_wins / total_losses if total_losses > 0 else 0
    
    final_equity = initial_capital + total_pnl
    return_pct = (total_pnl / initial_capital) * 100
    
    # Print results
    print("\n" + "="*80)
    print("BACKTEST RESULTS")
    print("="*80)
    print(f"Initial Capital:  ${initial_capital:.2f}")
    print(f"Final Equity:     ${final_equity:.2f}")
    print(f"Net P&L:          ${total_pnl:+.2f} ({return_pct:+.2f}%)")
    print(f"")
    print(f"Total Trades:     {len(df)}")
    print(f"Winning Trades:   {len(wins)}")
    print(f"Losing Trades:    {len(losses)}")
    print(f"Win Rate:         {win_rate:.1f}%")
    print(f"")
    print(f"Avg Win:          ${avg_win:.2f}")
    print(f"Avg Loss:         ${avg_loss:.2f}")
    print(f"Profit Factor:    {profit_factor:.2f}")
    print(f"")
    print(f"Avg Bars Held:    {df['bars_held'].mean():.1f} bars (~{df['bars_held'].mean():.0f} hours)")
    print("="*80)
    
    # Save to CSV
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"trades_SOLUSDT_1h_30d_WITH_ATR_{timestamp}.csv"
    df.to_csv(filename, index=False)
    print(f"\n✅ Trades saved to: {filename}")
    
    return {
        'final_equity': final_equity,
        'total_pnl': total_pnl,
        'return_pct': return_pct,
        'trades': len(df),
        'win_rate': win_rate,
        'profit_factor': profit_factor
    }

if __name__ == "__main__":
    try:
        results = run_backtest_sol_with_atr()
        
        if results:
            print("\n✅ Backtest completed successfully!")
        else:
            print("\n⚠️  Backtest completed but no trades were executed.")
            
    except Exception as e:
        print(f"\n❌ Backtest failed: {e}")
        import traceback
        traceback.print_exc()
