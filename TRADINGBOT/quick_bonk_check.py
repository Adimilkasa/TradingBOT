import ccxt
from dotenv import load_dotenv
import os
from strategies.kameleon import KameleonStrategy
from datetime import datetime

load_dotenv(r'C:\Users\mm\Documents\secret\.env')
ex = ccxt.bybit({
    'apiKey': os.getenv('BYBIT_API_KEY'),
    'secret': os.getenv('BYBIT_API_SECRET'),
    'options': {'defaultType': 'linear'}
})

# Pobierz świece
candles = ex.fetch_ohlcv('1000BONK/USDT:USDT', '1h', limit=50)
candles_data = [{'timestamp': c[0], 'open': c[1], 'high': c[2], 'low': c[3], 'close': c[4], 'volume': c[5]} for c in candles]

# Konwertuj na HA
strategy = KameleonStrategy(timeframe='1h', trailing_stop_pct=0.5)
ha_candles = strategy._convert_to_heikin_ashi(candles_data)

print("\nOSTATNIE 8 ŚWIEC HEIKIN-ASHI:")
print("="*70)
for i in range(8):
    ha = ha_candles[-(8-i)]
    color = 'GREEN' if ha['close'] >= ha['open'] else 'RED  '
    ts = datetime.fromtimestamp(ha['timestamp']/1000)
    print(f"{ts.strftime('%H:%M')} | {color} | O:{ha['open']:.7f} C:{ha['close']:.7f}")

# Zamknięta świeca (ta którą bot analizuje)
closed = ha_candles[-2]
closed_color = 'GREEN' if closed['close'] >= closed['open'] else 'RED'
print(f"\nZAMKNIĘTA ŚWIECA: {closed_color}")
print(f"Open: {closed['open']:.7f}, Close: {closed['close']:.7f}")

# EMA50
closes = [c['close'] for c in candles_data]
ema50 = strategy._calculate_ema(closes, 50)
print(f"\nEMA50: {ema50:.7f}")
print(f"Cena: {closed['close']:.7f}")
print(f"Cena > EMA50? {'TAK' if closed['close'] > ema50 else 'NIE'}")

# Testuj sygnały
print("\n" + "="*70)
long_signal = strategy.analyze(candles_data, direction='LONG')
if long_signal and long_signal.get('signal') == 'LONG':
    print(f"LONG: TAK (confidence {long_signal.get('confidence'):.2f})")
else:
    print(f"LONG: NIE")
    
short_signal = strategy.analyze(candles_data, direction='SHORT')
if short_signal and short_signal.get('signal') == 'SHORT':
    print(f"SHORT: TAK (confidence {short_signal.get('confidence'):.2f})")
else:
    print(f"SHORT: NIE")
