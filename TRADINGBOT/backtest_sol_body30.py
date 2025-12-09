"""
SOL 1H - Test z korpusem 30% (MINIMUM) - BASELINE
Porównanie: Obecne ustawienie
"""

import logging
from datetime import datetime, timedelta
from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_sol_30")

import ccxt
from strategies.kameleon import KameleonStrategy

exchange = ccxt.bybit({
    'enableRateLimit': True,
    'options': {'defaultType': 'linear'}
})

# KONFIGURACJA
SYMBOL = "SOLUSDT"
TIMEFRAME = "1h"
DAYS = 30
INITIAL_CAPITAL = 1000
LEVERAGE = 10
TRAILING_STOP_PCT = 0.5
RISK_PER_TRADE = 1.0

# KORPUS ŚWIECY: 30% MINIMUM (BASELINE)
CANDLE_BODY_MIN_PCT = 30

print("=" * 80)
print(f"SOL KAMELEON BACKTEST - 1H - KORPUS 30% MIN (BASELINE)")
print("=" * 80)
print(f"Configuration:")
print(f"  Symbol: {SYMBOL}")
print(f"  Timeframe: {TIMEFRAME}")
print(f"  Days: {DAYS}")
print(f"  Initial Capital: ${INITIAL_CAPITAL}")
print(f"  Leverage: {LEVERAGE}x")
print(f"  Trailing Stop: {TRAILING_STOP_PCT}%")
print(f"  Risk: {RISK_PER_TRADE}%")
print(f"  Candle Body MIN: {CANDLE_BODY_MIN_PCT}%")
print("=" * 80)

# Initialize strategy
strategy = KameleonStrategy(
    timeframe=TIMEFRAME,
    atr_filter=False
)

logger.info(f"Strategy initialized: ATR Filter = {strategy.atr_filter}")

# Fetch candles
end_time = datetime.now()
start_time = end_time - timedelta(days=DAYS)

logger.info(f"Fetching candles from {start_time} to {end_time}")

all_candles = []
since = int(start_time.timestamp() * 1000)
limit = 1000

while True:
    candles = exchange.fetch_ohlcv(SYMBOL, TIMEFRAME, since=since, limit=limit)
    if not candles:
        break
    
    all_candles.extend(candles)
    logger.info(f"Fetched {len(candles)} candles, total: {len(all_candles)}")
    
    if len(candles) < limit:
        break
    
    since = candles[-1][0] + 1
    time.sleep(0.1)

logger.info(f"Total candles fetched: {len(all_candles)}")

# Backtest simulation
capital = INITIAL_CAPITAL
position = None
trades = []

import time

logger.info("Starting backtest simulation...")

for i in range(50, len(all_candles)):
    current_candle = all_candles[i]
    timestamp = current_candle[0]
    open_price = current_candle[1]
    high = current_candle[2]
    low = current_candle[3]
    close = current_candle[4]
    
    dt = datetime.fromtimestamp(timestamp / 1000)
    
    # Check if we have open position
    if position:
        exit_price = None
        exit_reason = ""
        
        if position['direction'] == 'LONG':
            if low <= position['sl_price']:
                exit_price = position['sl_price']
                exit_reason = "SL"
        else:  # SHORT
            if high >= position['sl_price']:
                exit_price = position['sl_price']
                exit_reason = "SL"
        
        if exit_price:
            pnl_pct = (exit_price - position['entry_price']) / position['entry_price'] * 100
            if position['direction'] == 'SHORT':
                pnl_pct = -pnl_pct
            
            pnl_dollars = capital * (RISK_PER_TRADE / 100) * pnl_pct * LEVERAGE
            capital += pnl_dollars
            
            bars_held = i - position['entry_index']
            
            trade_record = {
                'entry_time': position['entry_time'],
                'entry_price': position['entry_price'],
                'exit_time': dt,
                'exit_price': exit_price,
                'direction': position['direction'],
                'pnl': pnl_dollars,
                'pnl_pct': pnl_pct,
                'bars_held': bars_held,
                'exit_reason': exit_reason
            }
            trades.append(trade_record)
            
            logger.info(f"[{dt}] {position['direction']} EXIT ({exit_reason}): {exit_price:.4f}, P&L: ${pnl_dollars:.2f}, Bars: {bars_held}")
            position = None
            continue
    
    # Look for new entry if no position
    if not position:
        # Prepare candles for strategy - convert to dict format
        candles_for_strategy = all_candles[max(0, i-100):i+1]
        
        # Convert from CCXT format to dict format
        formatted_candles = []
        for c in candles_for_strategy:
            formatted_candles.append({
                'timestamp': c[0],
                'open': c[1],
                'high': c[2],
                'low': c[3],
                'close': c[4],
                'volume': c[5]
            })
        
        # Check LONG
        signal_long = strategy.analyze(
            symbol=SYMBOL,
            direction='LONG',
            candles={TIMEFRAME: formatted_candles},
            strategic_context={},
            consult_ai=False
        )
        
        # Apply BODY filter
        if signal_long.get('should_trade', False):
            # Oblicz candle_body_pct z metadata
            metadata = signal_long.get('metadata', {})
            signal_candle = metadata.get('signal_candle', {})
            body_size = signal_candle.get('body_size', 0)
            total_size = signal_candle.get('total_size', 1)
            candle_body_pct = (body_size / total_size * 100) if total_size > 0 else 0
            
            logger.info(f"[{dt}] LONG signal: body={candle_body_pct:.1f}%, threshold={CANDLE_BODY_MIN_PCT}%")
            
            # KORPUS >= 30%
            if candle_body_pct >= CANDLE_BODY_MIN_PCT:
                entry_price = close
                sl_distance_pct = TRAILING_STOP_PCT
                sl_price = entry_price * (1 - sl_distance_pct / 100)
                
                position = {
                    'entry_time': dt,
                    'entry_price': entry_price,
                    'direction': 'LONG',
                    'sl_price': sl_price,
                    'entry_index': i
                }
                logger.info(f"[{dt}] LONG ENTRY: {entry_price:.4f}, SL: {sl_price:.4f}")
                continue
        
        # Check SHORT
        signal_short = strategy.analyze(
            symbol=SYMBOL,
            direction='SHORT',
            candles={TIMEFRAME: formatted_candles},
            strategic_context={},
            consult_ai=False
        )
        
        if signal_short.get('should_trade', False):
            # Oblicz candle_body_pct z metadata
            metadata = signal_short.get('metadata', {})
            signal_candle = metadata.get('signal_candle', {})
            body_size = signal_candle.get('body_size', 0)
            total_size = signal_candle.get('total_size', 1)
            candle_body_pct = (body_size / total_size * 100) if total_size > 0 else 0
            
            logger.info(f"[{dt}] SHORT signal: body={candle_body_pct:.1f}%, threshold={CANDLE_BODY_MIN_PCT}%")
            
            # KORPUS >= 30%
            if candle_body_pct >= CANDLE_BODY_MIN_PCT:
                entry_price = close
                sl_distance_pct = TRAILING_STOP_PCT
                sl_price = entry_price * (1 + sl_distance_pct / 100)
                
                position = {
                    'entry_time': dt,
                    'entry_price': entry_price,
                    'direction': 'SHORT',
                    'sl_price': sl_price,
                    'entry_index': i
                }
                logger.info(f"[{dt}] SHORT ENTRY: {entry_price:.4f}, SL: {sl_price:.4f}")
                continue

logger.info(f"Backtest completed! Total trades: {len(trades)}")

# Calculate statistics
if trades:
    winning_trades = [t for t in trades if t['pnl'] > 0]
    losing_trades = [t for t in trades if t['pnl'] <= 0]
    
    total_profit = sum(t['pnl'] for t in winning_trades)
    total_loss = abs(sum(t['pnl'] for t in losing_trades))
    net_pnl = sum(t['pnl'] for t in trades)
    
    win_rate = len(winning_trades) / len(trades) * 100 if trades else 0
    avg_win = total_profit / len(winning_trades) if winning_trades else 0
    avg_loss = total_loss / len(losing_trades) if losing_trades else 0
    profit_factor = total_profit / total_loss if total_loss > 0 else 0
    
    avg_bars = sum(t['bars_held'] for t in trades) / len(trades)
    
    print("\n" + "=" * 80)
    print("BACKTEST RESULTS - KORPUS 30% (BASELINE)")
    print("=" * 80)
    print(f"Initial Capital:  ${INITIAL_CAPITAL:.2f}")
    print(f"Final Equity:     ${capital:.2f}")
    print(f"Net P&L:          ${net_pnl:+.2f} ({(net_pnl/INITIAL_CAPITAL*100):+.2f}%)")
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
    print(f"Avg Bars Held:    {avg_bars:.1f} bars (~{avg_bars*1:.0f} hours)")
    print("=" * 80)
    
    # Save to CSV
    import csv
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"trades_{SYMBOL}_{TIMEFRAME}_{DAYS}d_BODY30_{timestamp_str}.csv"
    
    with open(filename, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['entry_time', 'entry_price', 'exit_time', 'exit_price', 
                                                'direction', 'pnl', 'pnl_pct', 'bars_held', 'exit_reason'])
        writer.writeheader()
        writer.writerows(trades)
    
    print(f"\nTrades saved to: {filename}")
else:
    print("\n" + "=" * 80)
    print("BACKTEST RESULTS - KORPUS 30% (BASELINE)")
    print("=" * 80)
    print("No trades executed!")
    print("=" * 80)

print("\nBacktest completed successfully!")
