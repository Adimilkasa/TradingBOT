"""
Szczegółowa analiza sytuacji dla 1000BONKUSDT - co bot widzi i jak interpretuje
"""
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

print("="*80)
print("ANALIZA SYTUACJI: 1000BONKUSDT")
print("="*80)
print()

# Pobierz ostatnie 50 świec 1h dla 1000BONK
candles = ex.fetch_ohlcv('1000BONK/USDT:USDT', '1h', limit=50)

# Konwertuj do formatu strategii
candles_data = []
for c in candles:
    candles_data.append({
        'timestamp': c[0],
        'open': c[1],
        'high': c[2],
        'low': c[3],
        'close': c[4],
        'volume': c[5]
    })

# Użyj strategii do konwersji na HA
strategy = KameleonStrategy(timeframe='1h', trailing_stop_pct=0.5)
ha_candles = strategy._convert_to_heikin_ashi(candles_data)

# Pokaż ostatnie 10 świec HA
print("OSTATNIE 10 ŚWIEC HEIKIN-ASHI:")
print("-"*80)
for i in range(10):
    ha = ha_candles[-(10-i)]
    color = '🟢 GREEN' if ha['close'] >= ha['open'] else '🔴 RED  '
    ts = datetime.fromtimestamp(ha['timestamp']/1000)
    body_size = abs(ha['close'] - ha['open'])
    full_size = ha['high'] - ha['low']
    body_pct = (body_size / full_size * 100) if full_size > 0 else 0
    
    print(f"{i+1:2}. {ts.strftime('%Y-%m-%d %H:%M')} | {color} | "
          f"O:{ha['open']:.7f} C:{ha['close']:.7f} | Body:{body_pct:5.1f}%")

print()
print("="*80)
print("ZAMKNIĘTA ŚWIECA (przedostatnia - ta którą bot analizuje):")
print("="*80)
closed = ha_candles[-2]
closed_color = '🟢 GREEN' if closed['close'] >= closed['open'] else '🔴 RED'
closed_body = abs(closed['close'] - closed['open'])
closed_full = closed['high'] - closed['low']
closed_body_pct = (closed_body / closed_full * 100) if closed_full > 0 else 0

print(f"Kolor:       {closed_color}")
print(f"Open:        {closed['open']:.7f}")
print(f"Close:       {closed['close']:.7f}")
print(f"High:        {closed['high']:.7f}")
print(f"Low:         {closed['low']:.7f}")
print(f"Body:        {closed_body:.7f} ({closed_body_pct:.1f}% całej świecy)")
print()

print("BIEŻĄCA ŚWIECA (ostatnia - jeszcze nie zamknięta):")
print("-"*80)
current = ha_candles[-1]
current_color = '🟢 GREEN' if current['close'] >= current['open'] else '🔴 RED'
current_body = abs(current['close'] - current['open'])
current_full = current['high'] - current['low']
current_body_pct = (current_body / current_full * 100) if current_full > 0 else 0

print(f"Kolor:       {current_color}")
print(f"Open:        {current['open']:.7f}")
print(f"Close:       {current['close']:.7f}")
print(f"Body:        {current_body:.7f} ({current_body_pct:.1f}% całej świecy)")
print("⚠️  Uwaga: Ta świeca jeszcze się nie zamknęła - bot jej nie analizuje!")
print()

# Oblicz EMA50
closes = [c['close'] for c in candles_data]
ema50 = strategy._calculate_ema(closes, 50)

print("="*80)
print("EMA50 i POZYCJA CENY:")
print("="*80)
print(f"EMA50:                        {ema50:.7f}")
print(f"Cena zamkniętej świecy:       {closed['close']:.7f}")
print(f"Czy cena > EMA50?             {'✅ TAK' if closed['close'] > ema50 else '❌ NIE'}")
distance_from_ema = ((closed['close'] - ema50) / ema50 * 100)
print(f"Dystans od EMA50:             {distance_from_ema:+.2f}%")
print()

# Policz sekwencję świec
print("="*80)
print("SEKWENCJA ŚWIEC (licząc od końca):")
print("="*80)
green_count = 0
red_count = 0
sequence = []

for i in range(min(10, len(ha_candles)-1)):
    ha = ha_candles[-(i+2)]  # -2 bo ostatnia nie zamknięta
    color = 'GREEN' if ha['close'] >= ha['open'] else 'RED'
    sequence.append(color)
    
print(f"Ostatnie 10 świec: {' → '.join(reversed(sequence))}")
print()

# Znajdź ostatnią korektę
last_color = sequence[0]
correction_found = False
correction_length = 0

for i, color in enumerate(sequence):
    if color != last_color:
        correction_found = True
        correction_length = i
        break

if correction_found:
    print(f"✅ Ostatnia korekta: {correction_length} świec {'RED' if last_color == 'GREEN' else 'GREEN'}")
else:
    print(f"❌ Brak korekty - wszystkie świece są {last_color}")

print()
print("="*80)
print("ANALIZA STRATEGII KAMELEON:")
print("="*80)

# Sprawdź warunki LONG
print("\n🟢 WARUNKI SYGNAŁU LONG:")
print("-"*80)
print(f"1. Ostatnia świeca GREEN?           {closed_color == '🟢 GREEN' and '✅ TAK' or '❌ NIE'}")
print(f"2. Cena > EMA50?                    {closed['close'] > ema50 and '✅ TAK' or '❌ NIE'}")
print(f"3. Body >= 30% całej świecy?        {closed_body_pct >= 30 and f'✅ TAK ({closed_body_pct:.1f}%)' or f'❌ NIE ({closed_body_pct:.1f}%)'}")
print(f"4. Była korekta RED przed GREEN?    {correction_found and sequence[correction_length] == 'RED' and '✅ TAK' or '❌ NIE'}")

# Sprawdź sygnał LONG
print("\n📊 TESTOWANIE SYGNAŁU LONG:")
long_signal = strategy.analyze(candles_data, direction='LONG')
if long_signal and long_signal.get('signal') == 'LONG':
    print('✅ SYGNAŁ LONG WYKRYTY!')
    print(f'   Entry Price:    ${long_signal.get("entry_price", 0):.7f}')
    print(f'   Stop Loss:      ${long_signal.get("stop_loss", 0):.7f}')
    print(f'   Confidence:     {long_signal.get("confidence", 0):.2f}')
    print(f'   ATR:            ${long_signal.get("atr", 0):.7f}')
else:
    print('❌ BRAK SYGNAŁU LONG')
    if long_signal:
        print(f'   Powód odrzucenia: {long_signal.get("reason", "nie podano")}')

# Sprawdź warunki SHORT
print("\n🔴 WARUNKI SYGNAŁU SHORT:")
print("-"*80)
print(f"1. Ostatnia świeca RED?             {closed_color == '🔴 RED' and '✅ TAK' or '❌ NIE'}")
print(f"2. Cena < EMA50?                    {closed['close'] < ema50 and '✅ TAK' or '❌ NIE'}")
print(f"3. Body >= 30% całej świecy?        {closed_body_pct >= 30 and f'✅ TAK ({closed_body_pct:.1f}%)' or f'❌ NIE ({closed_body_pct:.1f}%)'}")
print(f"4. Była korekta GREEN przed RED?    {correction_found and sequence[correction_length] == 'GREEN' and '✅ TAK' or '❌ NIE'}")

# Sprawdź sygnał SHORT
print("\n📊 TESTOWANIE SYGNAŁU SHORT:")
short_signal = strategy.analyze(candles_data, direction='SHORT')
if short_signal and short_signal.get('signal') == 'SHORT':
    print('✅ SYGNAŁ SHORT WYKRYTY!')
    print(f'   Entry Price:    ${short_signal.get("entry_price", 0):.7f}')
    print(f'   Stop Loss:      ${short_signal.get("stop_loss", 0):.7f}')
    print(f'   Confidence:     {short_signal.get("confidence", 0):.2f}')
    print(f'   ATR:            ${short_signal.get("atr", 0):.7f}')
else:
    print('❌ BRAK SYGNAŁU SHORT')
    if short_signal:
        print(f'   Powód odrzucenia: {short_signal.get("reason", "nie podano")}')

print()
print("="*80)
print("PODSUMOWANIE:")
print("="*80)
print(f"• Bot analizuje ZAMKNIĘTĄ świecę (przedostatnią)")
print(f"• Bieżąca świeca ({current_color}) jeszcze się nie zamknęła")
print(f"• Zamknięta świeca: {closed_color} z body {closed_body_pct:.1f}%")
print(f"• Pozycja względem EMA50: {distance_from_ema:+.2f}%")
print(f"• Sekwencja ostatnich 5: {' → '.join(reversed(sequence[:5]))}")

if long_signal and long_signal.get('signal') == 'LONG':
    print(f"\n✅ BOT WYKRYŁ SYGNAŁ LONG - POZYCJA ZOSTANIE OTWARTA!")
elif short_signal and short_signal.get('signal') == 'SHORT':
    print(f"\n✅ BOT WYKRYŁ SYGNAŁ SHORT - POZYCJA ZOSTANIE OTWARTA!")
else:
    print(f"\n❌ BOT NIE WYKRYŁ SYGNAŁU - CZEKA NA LEPSZE WARUNKI")
    
print("="*80)
