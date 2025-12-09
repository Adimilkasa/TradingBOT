"""
Backtest XRP Scalping - 7 dni - BEZ ATR FILTER
===============================================
Test strategii XRP Scalping z wyłączonym filtrem ATR (zoptymalizowana dla 5m)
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

from strategies.kameleon_xrp_scalping import KameleonXRPScalping
from account_info import create_bybit_client

def run_backtest_xrp_7days():
    """
    Backtest XRP Scalping na 7 dni z wyłączonym ATR
    """
    logger = logging.getLogger("backtest_xrp")
    
    print("="*80)
    print("XRP SCALPING BACKTEST - 7 DAYS - NO ATR FILTER")
    print("="*80)
    print("Configuration:")
    print("  Symbol: XRPUSDT")
    print("  Timeframe: 5m")
    print("  Days: 7")
    print("  Initial Capital: $1000")
    print("  Leverage: 10x")
    print("  Trailing Stop: 0.3%")
    print("  Take Profit: 2.0% (R:R 1:2)")
    print("  Max Hold: 12 bars (60 min)")
    print("  ATR Filter: DISABLED ✅")
    print("="*80)
    
    # Initialize
    symbol = "XRPUSDT"
    timeframe = "5m"
    days = 7
    initial_capital = 1000.0
    leverage = 10.0
    
    # Create strategy
    strategy = KameleonXRPScalping(timeframe=timeframe)
    
    # Verify ATR is disabled
    logger.info(f"Strategy initialized: ATR Filter = {strategy.atr_filter}")
    if strategy.atr_filter:
        logger.warning("⚠️  ATR Filter is ENABLED! Expected DISABLED for XRP 5m")
    else:
        logger.info("✅ ATR Filter is DISABLED (optimized for 5m)")
    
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
                    
                    logger.info(f"[{current_time}] LONG EXIT (SL): {current_price:.4f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
                    position = None
                    continue
                
                # Check TP hit
                if current_price >= position['take_profit']:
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
                        'exit_reason': 'Take Profit'
                    })
                    
                    logger.info(f"[{current_time}] LONG EXIT (TP): {current_price:.4f}, P&L: ${pnl:.2f}, Bars: {bars_held}")
                    position = None
                    continue
            
            # Check max hold time
            if bars_held >= strategy.max_bars_hold:
                pnl = (current_price - position['entry_price']) * position['size'] * leverage * (1 if position['direction'] == 'LONG' else -1)
                equity += pnl
                
                trades.append({
                    'entry_time': position['entry_time'],
                    'exit_time': current_time,
                    'direction': position['direction'],
                    'entry_price': position['entry_price'],
                    'exit_price': current_price,
                    'size': position['size'],
                    'pnl': pnl,
                    'pnl_pct': (pnl / initial_capital) * 100,
                    'bars_held': bars_held,
                    'exit_reason': 'Max Hold Time'
                })
                
                logger.info(f"[{current_time}] {position['direction']} EXIT (MaxTime): {current_price:.4f}, P&L: ${pnl:.2f}")
                position = None
                continue
        
        # Look for new signals if no position
        if not position:
            # Try LONG
            long_result = strategy.analyze(symbol, "LONG", candles_dict, {}, consult_ai=False)
            
            if long_result and long_result.get('should_trade'):
                entry_price = long_result.get('entry_conditions', {}).get('price')
                sl_price = long_result.get('sl_params', {}).get('price')
                
                if not entry_price or not sl_price:
                    continue
                
                # Calculate position size (1% risk)
                risk_amount = equity * 0.01
                sl_distance = abs(entry_price - sl_price)
                size = risk_amount / (sl_distance * leverage)
                
                # Calculate TP
                tp_distance = sl_distance * 2
                tp_price = entry_price + tp_distance
                
                position = {
                    'direction': 'LONG',
                    'entry_time': current_time,
                    'entry_bar': current_bar,
                    'entry_price': entry_price,
                    'stop_loss': sl_price,
                    'take_profit': tp_price,
                    'size': size,
                    'highest_price': entry_price
                }
                
                logger.info(f"[{current_time}] LONG ENTRY: {entry_price:.4f}, SL: {sl_price:.4f}, TP: {tp_price:.4f}")
                continue
            
            # Try SHORT
            short_result = strategy.analyze(symbol, "SHORT", candles_dict, {}, consult_ai=False)
            
            if short_result and short_result.get('should_trade'):
                entry_price = short_result.get('entry_conditions', {}).get('price')
                sl_price = short_result.get('sl_params', {}).get('price')
                
                if not entry_price or not sl_price:
                    continue
                
                risk_amount = equity * 0.01
                sl_distance = abs(entry_price - sl_price)
                size = risk_amount / (sl_distance * leverage)
                
                tp_distance = sl_distance * 2
                tp_price = entry_price - tp_distance
                
                position = {
                    'direction': 'SHORT',
                    'entry_time': current_time,
                    'entry_bar': current_bar,
                    'entry_price': entry_price,
                    'stop_loss': sl_price,
                    'take_profit': tp_price,
                    'size': size,
                    'lowest_price': entry_price
                }
                
                logger.info(f"[{current_time}] SHORT ENTRY: {entry_price:.4f}, SL: {sl_price:.4f}, TP: {tp_price:.4f}")
    
    # Results
    logger.info("Backtest completed!")
    logger.info(f"Total trades: {len(trades)}")
    
    if not trades:
        print("\n⚠️  NO TRADES EXECUTED!")
        print("Strategy did not find any valid entry signals in 7 days.")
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
    print(f"Avg Bars Held:    {df['bars_held'].mean():.1f} bars (~{df['bars_held'].mean() * 5:.0f} min)")
    print("="*80)
    
    # Save to CSV
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"trades_XRPUSDT_5m_7d_NO_ATR_{timestamp}.csv"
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
        results = run_backtest_xrp_7days()
        
        if results:
            print("\n✅ Backtest completed successfully!")
        else:
            print("\n⚠️  Backtest completed but no trades were executed.")
            
    except Exception as e:
        print(f"\n❌ Backtest failed: {e}")
        import traceback
        traceback.print_exc()
