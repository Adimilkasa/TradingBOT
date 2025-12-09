"""
Kompaktowa analiza swieczek 1h - pokazuje tylko klucz informacje
"""

import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import sys
import os

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'strategies'))

from strategies.kameleon import KameleonStrategy

def analyze_compact(symbol, timeframe='1h', days=7):
    """Kompaktowa analiza"""
    
    print(f"\n{'='*80}")
    print(f"ANALIZA: {symbol} {timeframe} - ostatnie {days} dni")
    print(f"{'='*80}")
    
    try:
        exchange = ccxt.bybit({'enableRateLimit': True})
        strategy = KameleonStrategy(timeframe=timeframe, atr_filter=True)
        
        since = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
        candles = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        
        if not candles or len(candles) < 200:
            print(f"[!] Za malo danych: {len(candles) if candles else 0} swieczek")
            return
        
        df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        
        print(f"[OK] Pobrano {len(df)} swieczek")
        print(f"     Od: {df['timestamp'].iloc[0]}")
        print(f"     Do: {df['timestamp'].iloc[-1]}")
        
        # Analyze only last 20 candles
        signals = []
        blocks = []
        
        for i in range(len(df)-20, len(df)):
            current_candles = df.iloc[:i+1].copy().reset_index(drop=True)
            current_time = current_candles['timestamp'].iloc[-1]
            current_close = current_candles['close'].iloc[-1]
            
            long_result = strategy.analyze(current_candles, "LONG")
            short_result = strategy.analyze(current_candles, "SHORT")
            
            if long_result:
                signals.append({
                    'time': current_time,
                    'type': 'LONG',
                    'price': current_close,
                    'data': long_result
                })
            elif short_result:
                signals.append({
                    'time': current_time,
                    'type': 'SHORT',
                    'price': current_close,
                    'data': short_result
                })
            else:
                # Calculate why blocked
                ema_12 = current_candles['close'].ewm(span=12, adjust=False).mean().iloc[-1]
                ema_26 = current_candles['close'].ewm(span=26, adjust=False).mean().iloc[-1]
                
                delta = current_candles['close'].diff()
                gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
                loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
                rs = gain / loss
                rsi = 100 - (100 / (1 + rs))
                rsi_val = rsi.iloc[-1] if not pd.isna(rsi.iloc[-1]) else 50
                
                blocks.append({
                    'time': current_time,
                    'price': current_close,
                    'ema_12': ema_12,
                    'ema_26': ema_26,
                    'rsi': rsi_val
                })
        
        # Print summary
        print(f"\n[SYGNALY] Znaleziono {len(signals)} sygnalow w ostatnich 20 swieczkach:")
        for sig in signals:
            print(f"  {sig['type']:5s} @ {sig['time'].strftime('%Y-%m-%d %H:%M')} | ${sig['price']:.4f}")
            entry_cond = sig['data'].get('entry_conditions', {})
            if 'indicators' in entry_cond:
                ind = entry_cond['indicators']
                print(f"         EMA: {ind.get('ema_12', 0):.2f}/{ind.get('ema_26', 0):.2f} | RSI: {ind.get('rsi', 0):.1f} | ATR: {ind.get('atr', 0):.4f}")
        
        print(f"\n[ZABLOKOWANE] {len(blocks)} swieczek bez sygnalu:")
        print(f"{'Data/Czas':<17} {'Cena':>10} {'EMA12':>10} {'EMA26':>10} {'RSI':>7} {'Powod':<50}")
        print("-" * 120)
        
        for block in blocks[-10:]:  # Last 10 blocks
            ema_diff = block['ema_12'] - block['ema_26']
            reason = []
            
            if abs(ema_diff) < block['price'] * 0.001:  # EMA too close
                reason.append("EMA za blisko")
            if block['ema_12'] < block['ema_26']:
                reason.append("Trend spadkowy (EMA12<EMA26)")
            if block['ema_12'] > block['ema_26']:
                reason.append("Trend wzrostowy (EMA12>EMA26)")
            if 40 <= block['rsi'] <= 60:
                reason.append("RSI neutralny (40-60)")
            if block['rsi'] < 35:
                reason.append(f"RSI zbyt niski ({block['rsi']:.1f})")
            if block['rsi'] > 65:
                reason.append(f"RSI zbyt wysoki ({block['rsi']:.1f})")
            
            print(f"{block['time'].strftime('%Y-%m-%d %H:%M')} "
                  f"${block['price']:9.4f} "
                  f"{block['ema_12']:10.4f} "
                  f"{block['ema_26']:10.4f} "
                  f"{block['rsi']:7.2f} "
                  f"{' | '.join(reason[:2])}")
        
        # Statistics
        long_count = sum(1 for s in signals if s['type'] == 'LONG')
        short_count = sum(1 for s in signals if s['type'] == 'SHORT')
        
        print(f"\n{'='*80}")
        print(f"STATYSTYKI (ostatnie 20 swieczek):")
        print(f"  LONG:  {long_count:2d} ({long_count/20*100:5.1f}%)")
        print(f"  SHORT: {short_count:2d} ({short_count/20*100:5.1f}%)")
        print(f"  BRAK:  {len(blocks):2d} ({len(blocks)/20*100:5.1f}%)")
        print(f"{'='*80}\n")
        
    except Exception as e:
        print(f"[ERROR] {symbol}: {str(e)}\n")

if __name__ == "__main__":
    symbols = [
        'SOL/USDT',
        '1000BONK/USDT',
        'BOBAOPPA/USDT'
    ]
    
    for symbol in symbols:
        analyze_compact(symbol, timeframe='1h', days=7)
    
    print("\n[INFO] POROWNAJ W TRADINGVIEW:")
    print("  1. Otworz wykres 1h symbolu")
    print("  2. Dodaj: EMA(12), EMA(26), RSI(14), ATR(14)")
    print("  3. Sprawdz daty/godziny gdzie NIE bylo sygnalu")
    print("  4. Zweryfikuj czy blokada byla prawidlowa")
