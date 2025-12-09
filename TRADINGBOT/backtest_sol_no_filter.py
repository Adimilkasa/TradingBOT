"""
SOL 1H - Test BEZ FILTRA KORPUSU - BASELINE
Strategia decyduje sama bez dodatkowych filtrów
"""

import logging
from datetime import datetime, timedelta
from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_sol_nofilter")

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

print("=" * 80)
print(f"SOL KAMELEON BACKTEST - 1H - BEZ FILTRA KORPUSU (BASELINE)")
print("=" * 80)
print(f"Configuration:")
print(f"  Symbol: {SYMBOL}")
print(f"  Timeframe: {TIMEFRAME}")
print(f"  Days: {DAYS}")
print(f"  Initial Capital: ${INITIAL_CAPITAL}")
print(f"  Leverage: {LEVERAGE}x")
print(f"  Trailing Stop: {TRAILING_STOP_PCT}%")
print(f"  Risk: {RISK_PER_TRADE}%")
print(f"  Candle Body Filter: DISABLED (strategia decyduje)")
print("=" * 80)

# Initialize strategy
strategy = KameleonStrategy(
    timeframe=TIMEFRAME,
    atr_filter=False
)

# Fetch candles
end_time = datetime.now()
start_time = end_time - timedelta(days=DAYS)

logger.info(f"Fetching candles from {start_time} to {end_time}")

all_candles = []
current_time = start_time

while current_time < end_time:
    try:
        since = int(current_time.timestamp() * 1000)
        candles_batch = exchange.fetch_ohlcv(SYMBOL, TIMEFRAME, since=since, limit=1000)
        
        if not candles_batch:
            break
        
        all_candles.extend(candles_batch)
        logger.info(f"Fetched {len(candles_batch)} candles, total: {len(all_candles)}")
        
        last_timestamp = candles_batch[-1][0]
        current_time = datetime.fromtimestamp(last_timestamp / 1000) + timedelta(hours=1)
        
        if len(candles_batch) < 1000:
            break
    except Exception as e:
        logger.error(f"Error fetching candles: {e}")
        break

logger.info(f"Total candles fetched: {len(all_candles)}")

# Backtest simulation
equity = INITIAL_CAPITAL
position = None
trades = []

logger.info("Starting backtest simulation...")

for i in range(100, len(all_candles)):
    candle = all_candles[i]
    timestamp, open_, high, low, close, volume = candle
    dt = datetime.fromtimestamp(timestamp / 1000)
    
    # Check existing position
    if position:
        if position['direction'] == 'LONG':
            # Check stop loss
            if low <= position['sl_price']:
                exit_price = position['sl_price']
                pnl = (exit_price - position['entry_price']) * position['size'] * LEVERAGE
                equity += pnl
                
                trades.append({
                    'entry_time': position['entry_time'],
                    'exit_time': dt,
                    'direction': 'LONG',
                    'entry_price': position['entry_price'],
                    'exit_price': exit_price,
                    'size': position['size'],
                    'pnl': pnl,
                    'pnl_pct': (pnl / INITIAL_CAPITAL) * 100,
                    'bars_held': i - position['entry_index']
                })
                
                logger.info(f"[{dt}] LONG EXIT: {exit_price:.4f}, P&L: ${pnl:.2f}")
                position = None
                continue
        
        else:  # SHORT
            # Check stop loss
            if high >= position['sl_price']:
                exit_price = position['sl_price']
                pnl = (position['entry_price'] - exit_price) * position['size'] * LEVERAGE
                equity += pnl
                
                trades.append({
                    'entry_time': position['entry_time'],
                    'exit_time': dt,
                    'direction': 'SHORT',
                    'entry_price': position['entry_price'],
                    'exit_price': exit_price,
                    'size': position['size'],
                    'pnl': pnl,
                    'pnl_pct': (pnl / INITIAL_CAPITAL) * 100,
                    'bars_held': i - position['entry_index']
                })
                
                logger.info(f"[{dt}] SHORT EXIT: {exit_price:.4f}, P&L: ${pnl:.2f}")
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
        
        # BEZ FILTRA - przyjmij każdy sygnał strategii
        if signal_long.get('should_trade', False):
            # Pobierz korpus dla logu
            metadata = signal_long.get('metadata', {})
            signal_candle = metadata.get('signal_candle', {})
            body_size = signal_candle.get('body_size', 0)
            total_size = signal_candle.get('total_size', 1)
            candle_body_pct = (body_size / total_size * 100) if total_size > 0 else 0
            
            logger.info(f"[{dt}] LONG signal accepted: body={candle_body_pct:.1f}%")
            
            entry_price = close
            sl_distance_pct = TRAILING_STOP_PCT
            sl_price = entry_price * (1 - sl_distance_pct / 100)
            
            position = {
                'entry_time': dt,
                'entry_price': entry_price,
                'direction': 'LONG',
                'sl_price': sl_price,
                'entry_index': i,
                'size': 1.0  # Simplified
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
            # Pobierz korpus dla logu
            metadata = signal_short.get('metadata', {})
            signal_candle = metadata.get('signal_candle', {})
            body_size = signal_candle.get('body_size', 0)
            total_size = signal_candle.get('total_size', 1)
            candle_body_pct = (body_size / total_size * 100) if total_size > 0 else 0
            
            logger.info(f"[{dt}] SHORT signal accepted: body={candle_body_pct:.1f}%")
            
            entry_price = close
            sl_distance_pct = TRAILING_STOP_PCT
            sl_price = entry_price * (1 + sl_distance_pct / 100)
            
            position = {
                'entry_time': dt,
                'entry_price': entry_price,
                'direction': 'SHORT',
                'sl_price': sl_price,
                'entry_index': i,
                'size': 1.0  # Simplified
            }
            logger.info(f"[{dt}] SHORT ENTRY: {entry_price:.4f}, SL: {sl_price:.4f}")
            continue

logger.info(f"Backtest completed! Total trades: {len(trades)}")

# Calculate statistics
if trades:
    winning_trades = [t for t in trades if t['pnl'] > 0]
    losing_trades = [t for t in trades if t['pnl'] <= 0]
    
    total_wins = sum(t['pnl'] for t in winning_trades)
    total_losses = abs(sum(t['pnl'] for t in losing_trades))
    
    win_rate = (len(winning_trades) / len(trades)) * 100
    profit_factor = total_wins / total_losses if total_losses > 0 else float('inf')
    
    avg_win = total_wins / len(winning_trades) if winning_trades else 0
    avg_loss = total_losses / len(losing_trades) if losing_trades else 0
    
    print("\n" + "=" * 80)
    print("Configuration:")
    print(f"  Symbol: {SYMBOL}")
    print(f"  Timeframe: {TIMEFRAME}")
    print(f"  Candle Body Filter: DISABLED")
    print("=" * 80)
    print(f"Final Equity:     ${equity:.2f}")
    print(f"Net P&L:          ${equity - INITIAL_CAPITAL:+.2f} ({((equity - INITIAL_CAPITAL) / INITIAL_CAPITAL) * 100:+.2f}%)")
    print()
    print(f"Total Trades:     {len(trades)}")
    print(f"Winning Trades:   {len(winning_trades)}")
    print(f"Losing Trades:    {len(losing_trades)}")
    print(f"Win Rate:         {win_rate:.1f}%")
    print()
    print(f"Profit Factor:    {profit_factor:.2f}")
    print(f"Avg Win:          ${avg_win:.2f}")
    print(f"Avg Loss:         ${avg_loss:.2f}")
    print(f"Largest Win:      ${max(t['pnl'] for t in trades):.2f}")
    print(f"Largest Loss:     ${min(t['pnl'] for t in trades):.2f}")
    print("=" * 80)
    
else:
    print("\n" + "=" * 80)
    print("Configuration:")
    print(f"  Symbol: {SYMBOL}")
    print(f"  Timeframe: {TIMEFRAME}")
    print(f"  Candle Body Filter: DISABLED")
    print("=" * 80)
    print("No trades executed!")
    print("=" * 80)

print("\nBacktest completed successfully!")
