"""
Analiza dzisiejszej sesji tradingowej (od 22:00 do teraz)
Pokazuje jakie sygnaly pojawily sie DZISIAJ i dlaczego inne zostaly zablokowane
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

def analyze_today_session(symbol, timeframe='1h'):
    """Analizuje dzisiejsza sesje od 22:00"""
    
    print(f"\n{'='*100}")
    print(f"DZISIEJSZA SESJA: {symbol} {timeframe}")
    print(f"{'='*100}")
    
    try:
        exchange = ccxt.bybit({'enableRateLimit': True})
        strategy = KameleonStrategy(timeframe=timeframe, atr_filter=True)
        
        # Pobierz dane od wczoraj 22:00 do teraz
        now = datetime.now()
        yesterday_22 = now.replace(hour=22, minute=0, second=0, microsecond=0) - timedelta(days=1)
        
        # Jesli teraz jest przed 22:00, to bierzemy od wczoraj 22:00
        # Jesli po 22:00, to od dzisiejszej 22:00
        if now.hour < 22:
            session_start = yesterday_22
        else:
            session_start = now.replace(hour=22, minute=0, second=0, microsecond=0)
        
        print(f"Sesja od: {session_start.strftime('%Y-%m-%d %H:%M')}")
        print(f"Teraz:    {now.strftime('%Y-%m-%d %H:%M')}")
        
        # Pobierz wiecej danych (potrzebne do obliczen EMA/RSI - warmup)
        since = int((session_start - timedelta(days=30)).timestamp() * 1000)
        candles = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        
        if not candles or len(candles) < 200:
            print(f"[!] Za malo danych: {len(candles) if candles else 0} swieczek")
            return
        
        df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        
        # Filtruj tylko swieczki z dzisiejszej sesji
        session_candles = df[df['timestamp'] >= session_start].copy()
        
        if len(session_candles) == 0:
            print(f"[!] Brak swieczek od {session_start}")
            return
        
        print(f"[OK] Znaleziono {len(session_candles)} swieczek w tej sesji")
        print()
        
        # Analizuj kazda swieczke z sesji
        results = []
        
        for i in range(len(df)):
            candle_time = df.iloc[i]['timestamp']
            
            # Pomijamy swieczki sprzed sesji (ale uzywamy ich do obliczen)
            if candle_time < session_start:
                continue
            
            current_candles = df.iloc[:i+1].copy().reset_index(drop=True)
            current_close = current_candles['close'].iloc[-1]
            current_high = current_candles['high'].iloc[-1]
            current_low = current_candles['low'].iloc[-1]
            
            # Przygotuj dane w formacie slownika (jak w backtest)
            candles_list = []
            for _, row in current_candles.iterrows():
                candles_list.append({
                    'timestamp': int(row['timestamp'].timestamp() * 1000),
                    'open': row['open'],
                    'high': row['high'],
                    'low': row['low'],
                    'close': row['close'],
                    'volume': row['volume']
                })
            
            candles_dict = {timeframe: candles_list}
            
            # Wywolaj strategie z poprawnymi parametrami
            long_result = strategy.analyze(symbol, "LONG", candles_dict, {}, consult_ai=False)
            short_result = strategy.analyze(symbol, "SHORT", candles_dict, {}, consult_ai=False)
            
            # Sprawdz czy strategia chce tradowac
            has_long = long_result and long_result.get('should_trade', False)
            has_short = short_result and short_result.get('should_trade', False)
            
            # Oblicz wskazniki
            ema_12 = current_candles['close'].ewm(span=12, adjust=False).mean().iloc[-1]
            ema_26 = current_candles['close'].ewm(span=26, adjust=False).mean().iloc[-1]
            
            delta = current_candles['close'].diff()
            gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
            rs = gain / loss
            rsi = 100 - (100 / (1 + rs))
            rsi_val = rsi.iloc[-1] if not pd.isna(rsi.iloc[-1]) else 50
            
            # ATR
            high_low = current_candles['high'] - current_candles['low']
            high_close = np.abs(current_candles['high'] - current_candles['close'].shift())
            low_close = np.abs(current_candles['low'] - current_candles['close'].shift())
            ranges = pd.concat([high_low, high_close, low_close], axis=1)
            true_range = np.max(ranges, axis=1)
            atr = true_range.rolling(14).mean().iloc[-1]
            
            results.append({
                'time': candle_time,
                'close': current_close,
                'high': current_high,
                'low': current_low,
                'long_signal': long_result if has_long else None,
                'short_signal': short_result if has_short else None,
                'ema_12': ema_12,
                'ema_26': ema_26,
                'ema_diff': ema_12 - ema_26,
                'rsi': rsi_val,
                'atr': atr
            })
        
        # Wyswietl wyniki
        print(f"{'Data/Czas':<17} {'Cena':>10} {'EMA12':>10} {'EMA26':>10} {'Roznica':>10} {'RSI':>7} {'ATR':>8} {'Sygnal':<15} {'Blokada':<40}")
        print("=" * 140)
        
        signal_count = {'long': 0, 'short': 0, 'none': 0}
        
        for r in results:
            time_str = r['time'].strftime('%Y-%m-%d %H:%M')
            
            signal_type = ""
            block_reason = []
            
            if r['long_signal']:
                signal_type = "[LONG]"
                signal_count['long'] += 1
                
                entry = r['long_signal'].get('entry_conditions', {})
                if 'indicators' in entry:
                    ind = entry['indicators']
                    r['ema_12'] = ind.get('ema_12', r['ema_12'])
                    r['ema_26'] = ind.get('ema_26', r['ema_26'])
                    r['rsi'] = ind.get('rsi', r['rsi'])
                    r['atr'] = ind.get('atr', r['atr'])
                
            elif r['short_signal']:
                signal_type = "[SHORT]"
                signal_count['short'] += 1
                
                entry = r['short_signal'].get('entry_conditions', {})
                if 'indicators' in entry:
                    ind = entry['indicators']
                    r['ema_12'] = ind.get('ema_12', r['ema_12'])
                    r['ema_26'] = ind.get('ema_26', r['ema_26'])
                    r['rsi'] = ind.get('rsi', r['rsi'])
                    r['atr'] = ind.get('atr', r['atr'])
            else:
                signal_type = "[BRAK]"
                signal_count['none'] += 1
                
                # Okresl dlaczego brak sygnalu
                ema_diff_pct = abs(r['ema_diff']) / r['close'] * 100
                
                if ema_diff_pct < 0.1:
                    block_reason.append("EMA zbyt blisko")
                if r['ema_12'] < r['ema_26']:
                    block_reason.append("Trend DOWN (brak LONG)")
                elif r['ema_12'] > r['ema_26']:
                    block_reason.append("Trend UP (brak SHORT)")
                    
                if 40 <= r['rsi'] <= 60:
                    block_reason.append(f"RSI neutralny ({r['rsi']:.1f})")
                elif r['rsi'] < 35:
                    block_reason.append(f"RSI za niski ({r['rsi']:.1f})")
                elif r['rsi'] > 65:
                    block_reason.append(f"RSI za wysoki ({r['rsi']:.1f})")
                
                if r['atr'] < r['close'] * 0.005:
                    block_reason.append(f"ATR za maly (niska zmiennosc)")
            
            block_text = " | ".join(block_reason[:2]) if block_reason else "OK"
            
            print(f"{time_str} "
                  f"${r['close']:9.4f} "
                  f"{r['ema_12']:10.4f} "
                  f"{r['ema_26']:10.4f} "
                  f"{r['ema_diff']:10.4f} "
                  f"{r['rsi']:7.2f} "
                  f"{r['atr']:8.4f} "
                  f"{signal_type:<15} "
                  f"{block_text:<40}")
        
        # Podsumowanie
        total = len(results)
        print("\n" + "=" * 140)
        print(f"PODSUMOWANIE SESJI ({total} swieczek):")
        print(f"  [LONG]  {signal_count['long']:2d} sygnalow ({signal_count['long']/total*100:5.1f}%)")
        print(f"  [SHORT] {signal_count['short']:2d} sygnalow ({signal_count['short']/total*100:5.1f}%)")
        print(f"  [BRAK]  {signal_count['none']:2d} swieczek bez sygnalu ({signal_count['none']/total*100:5.1f}%)")
        print("=" * 140 + "\n")
        
    except Exception as e:
        print(f"[ERROR] {symbol}: {str(e)}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    print("\n" + "="*100)
    print("ANALIZA DZISIEJSZEJ SESJI TRADINGOWEJ (od 22:00)")
    print("="*100)
    
    symbols = [
        'SOLUSDT',
        '1000BONKUSDT',
        'BOBBOBUSDT',
    ]
    
    for symbol in symbols:
        analyze_today_session(symbol, timeframe='1h')
    
    print("\n" + "="*100)
    print("JAK POROWNAC W TRADINGVIEW:")
    print("="*100)
    print("1. Otworz wykres 1h dla symbolu (SOL, BONK, BOBBOB)")
    print("2. Dodaj wskazniki: EMA(12) czerwona, EMA(26) niebieska, RSI(14), ATR(14)")
    print("3. Znajdz swieczki z DZISIEJSZEJ SESJI (od 22:00)")
    print("4. Sprawdz czy:")
    print("   - Tam gdzie byl [LONG] - EMA12 > EMA26, RSI ~40-50, ATR dobry")
    print("   - Tam gdzie byl [SHORT] - EMA12 < EMA26, RSI ~50-60, ATR dobry")
    print("   - Tam gdzie byl [BRAK] - sprawdz czy blokada byla prawidlowa")
    print("="*100 + "\n")
