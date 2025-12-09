"""
Analiza świeczek 1h dla SOL, BONK, BOBBOB
Pokazuje kiedy strategia NIE weszła i dlaczego (które wskaźniki zablokowały)
"""

import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import sys
import os

# Setup path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'strategies'))

from strategies.kameleon import KameleonStrategy

def analyze_candles_with_indicators(symbol, timeframe='1h', days=7):
    """Analizuje świeczki i pokazuje dlaczego strategia nie weszła"""
    
    print(f"\n{'='*80}")
    print(f"ANALIZA ŚWIECZEK: {symbol} {timeframe} (ostatnie {days} dni)")
    print(f"{'='*80}\n")
    
    # Initialize
    exchange = ccxt.bybit({'enableRateLimit': True})
    strategy = KameleonStrategy(timeframe=timeframe, atr_filter=True)
    
    # Fetch data
    since = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
    candles = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
    
    if not candles or len(candles) < 200:
        print(f"[!] Insufficient data: {len(candles) if candles else 0} candles")
        return
    
    df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    
    print(f"[OK] Fetched {len(df)} candles from {df['timestamp'].iloc[0]} to {df['timestamp'].iloc[-1]}\n")
    
    # Calculate all indicators for each candle
    analysis_results = []
    
    for i in range(200, len(df)):  # Start after warmup period
        current_candles = df.iloc[:i+1].copy()
        current_candles = current_candles.reset_index(drop=True)
        
        current_time = current_candles['timestamp'].iloc[-1]
        current_close = current_candles['close'].iloc[-1]
        current_high = current_candles['high'].iloc[-1]
        current_low = current_candles['low'].iloc[-1]
        
        # Try LONG
        long_result = strategy.analyze(current_candles, "LONG")
        # Try SHORT
        short_result = strategy.analyze(current_candles, "SHORT")
        
        # Store analysis
        analysis_results.append({
            'timestamp': current_time,
            'close': current_close,
            'high': current_high,
            'low': current_low,
            'long_signal': long_result is not None,
            'short_signal': short_result is not None,
            'long_data': long_result,
            'short_data': short_result
        })
    
    # Print detailed analysis
    print(f"{'='*80}")
    print("SZCZEGÓŁOWA ANALIZA SYGNAŁÓW")
    print(f"{'='*80}\n")
    
    signal_count = {'long': 0, 'short': 0, 'none': 0}
    
    for result in analysis_results[-50:]:  # Last 50 candles for detailed view
        timestamp = result['timestamp'].strftime('%Y-%m-%d %H:%M')
        close = result['close']
        
        if result['long_signal']:
            signal_count['long'] += 1
            long_data = result['long_data']
            entry_cond = long_data.get('entry_conditions', {})
            
            print(f"[LONG] [{timestamp}] LONG SIGNAL @ ${close:.4f}")
            print(f"   Entry: ${entry_cond.get('price', 0):.4f}, SL: ${entry_cond.get('sl_price', 0):.4f}")
            
            # Show indicators
            if 'indicators' in entry_cond:
                ind = entry_cond['indicators']
                print(f"   [IND] EMA: {ind.get('ema_12', 0):.4f} / {ind.get('ema_26', 0):.4f}")
                print(f"   [IND] RSI: {ind.get('rsi', 0):.2f}")
                print(f"   [IND] ATR: {ind.get('atr', 0):.4f}")
                if 'macd' in ind:
                    print(f"   [IND] MACD: {ind['macd']:.4f} / Signal: {ind.get('macd_signal', 0):.4f}")
            print()
            
        elif result['short_signal']:
            signal_count['short'] += 1
            short_data = result['short_data']
            entry_cond = short_data.get('entry_conditions', {})
            
            print(f"[SHORT] [{timestamp}] SHORT SIGNAL @ ${close:.4f}")
            print(f"   Entry: ${entry_cond.get('price', 0):.4f}, SL: ${entry_cond.get('sl_price', 0):.4f}")
            
            # Show indicators
            if 'indicators' in entry_cond:
                ind = entry_cond['indicators']
                print(f"   [IND] EMA: {ind.get('ema_12', 0):.4f} / {ind.get('ema_26', 0):.4f}")
                print(f"   [IND] RSI: {ind.get('rsi', 0):.2f}")
                print(f"   [IND] ATR: {ind.get('atr', 0):.4f}")
                if 'macd' in ind:
                    print(f"   [IND] MACD: {ind['macd']:.4f} / Signal: {ind.get('macd_signal', 0):.4f}")
            print()
        else:
            signal_count['none'] += 1
            # Show why no signal (check what failed)
            print(f"[NONE] [{timestamp}] NO SIGNAL @ ${close:.4f}")
            
            # Calculate indicators manually to show why it failed
            candles_subset = df[df['timestamp'] <= result['timestamp']].copy()
            
            # Calculate EMA
            ema_12 = candles_subset['close'].ewm(span=12, adjust=False).mean().iloc[-1]
            ema_26 = candles_subset['close'].ewm(span=26, adjust=False).mean().iloc[-1]
            
            # Calculate RSI
            delta = candles_subset['close'].diff()
            gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
            rs = gain / loss
            rsi = 100 - (100 / (1 + rs))
            rsi_val = rsi.iloc[-1] if not pd.isna(rsi.iloc[-1]) else 50
            
            # Calculate ATR
            high_low = candles_subset['high'] - candles_subset['low']
            high_close = np.abs(candles_subset['high'] - candles_subset['close'].shift())
            low_close = np.abs(candles_subset['low'] - candles_subset['close'].shift())
            ranges = pd.concat([high_low, high_close, low_close], axis=1)
            true_range = np.max(ranges, axis=1)
            atr = true_range.rolling(14).mean().iloc[-1]
            
            print(f"   [IND] EMA12: {ema_12:.4f} vs EMA26: {ema_26:.4f} (diff: {(ema_12-ema_26):.4f})")
            print(f"   [IND] RSI: {rsi_val:.2f}")
            print(f"   [IND] ATR: {atr:.4f}")
            
            # Check conditions
            print(f"   [BLOCKED] Brak spelnionych warunkow:")
            if ema_12 <= ema_26:
                print(f"      - EMA12 <= EMA26 (brak trendu wzrostowego dla LONG)")
            if ema_12 >= ema_26:
                print(f"      - EMA12 >= EMA26 (brak trendu spadkowego dla SHORT)")
            if rsi_val < 30:
                print(f"      - RSI < 30 (oversold - za niski dla SHORT)")
            if rsi_val > 70:
                print(f"      - RSI > 70 (overbought - za wysoki dla LONG)")
            if 40 <= rsi_val <= 60:
                print(f"      - RSI w neutralnej strefie (40-60)")
            
            print()
    
    # Summary
    print(f"\n{'='*80}")
    print("PODSUMOWANIE OSTATNICH 50 SWIECZEK")
    print(f"{'='*80}")
    print(f"[LONG] LONG signals:  {signal_count['long']:3d} ({signal_count['long']/50*100:5.1f}%)")
    print(f"[SHORT] SHORT signals: {signal_count['short']:3d} ({signal_count['short']/50*100:5.1f}%)")
    print(f"[NONE] NO signals:    {signal_count['none']:3d} ({signal_count['none']/50*100:5.1f}%)")
    print(f"{'='*80}\n")

if __name__ == "__main__":
    symbols = [
        'SOL/USDT',
        '1000BONK/USDT',
        'BOBAOPPA/USDT'  # Trying correct symbol name
    ]
    
    for symbol in symbols:
        try:
            analyze_candles_with_indicators(symbol, timeframe='1h', days=7)
        except Exception as e:
            print(f"\n[ERROR] Error analyzing {symbol}: {str(e)}\n")
            
            # Try alternative symbol names for BOBBOB
            if 'BOBA' in symbol:
                alternatives = ['BOBO/USDT', 'BOBBY/USDT', 'BOB/USDT']
                for alt in alternatives:
                    try:
                        print(f"Trying alternative: {alt}")
                        analyze_candles_with_indicators(alt, timeframe='1h', days=7)
                        break
                    except:
                        continue
    
    print("\n[OK] Analiza zakonczona!")
    print("\nTeraz mozesz porownac te dane w TradingView:")
    print("1. Otworz wykres 1h dla danego symbolu")
    print("2. Dodaj wskazniki: EMA(12), EMA(26), RSI(14), ATR(14)")
    print("3. Sprawdz swieczki gdzie NIE bylo sygnalu")
    print("4. Zweryfikuj czy nasze warunki sa prawidlowe\n")
