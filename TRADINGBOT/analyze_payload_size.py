# analyze_payload_size.py
"""
Skrypt analizujący rozmiar payload'u wysyłanego do AI
"""

import json
import sys
from utils.candles import build_market_with_indicators


def count_candles_in_payload(payload):
    """Liczy ile świec jest w payload'dzie"""
    if not payload or "market" not in payload:
        return {}
    
    timeframes = payload["market"].get("timeframes", {})
    counts = {}
    for tf, candles in timeframes.items():
        counts[tf] = len(candles) if candles else 0
    
    return counts


def analyze_payload_size(symbol="BTC/USDT", direction="LONG", timeframe="15m"):
    """Analizuje rozmiar payload'u"""
    
    print("=" * 70)
    print("ANALIZA ROZMIARU PAYLOAD'U WYSYŁANEGO DO AI")
    print("=" * 70)
    print()
    
    # Budujemy market (z ignore_ttl aby użyć cache z backtestu)
    print(f"📦 Buduję market data dla: {symbol}")
    market = build_market_with_indicators(symbol, ignore_ttl=True)
    
    if not market:
        print("❌ Nie udało się zbudować market data (brak danych w cache)")
        return
    
    # Tworzymy uproszczony payload (tylko market)
    payload = {
        "timestamp": 1234567890000,
        "symbol": symbol,
        "signal": {"direction": direction, "timeframe": timeframe},
        "market": market,
        "capital_profile": {"balance_total": 10000, "total_equity": 10000},
        "position_context": {"has_open_position": False}
    }
    
    if not payload:
        print("❌ Nie udało się zbudować payload'u (brak danych w cache)")
        return
    
    print("✅ Payload zbudowany pomyślnie")
    print()
    
    # Konwertujemy do JSON (tak jak wysyłamy do AI)
    payload_json = json.dumps(payload, ensure_ascii=False)
    
    # Rozmiary
    print("📊 ROZMIARY:")
    print("-" * 70)
    payload_size_bytes = len(payload_json.encode('utf-8'))
    payload_size_kb = payload_size_bytes / 1024
    print(f"  Rozmiar całego payload'u: {payload_size_bytes:,} bajtów ({payload_size_kb:.2f} KB)")
    
    # Przybliżona liczba tokenów (1 token ≈ 4 znaki dla angielskiego tekstu)
    estimated_tokens = len(payload_json) / 4
    print(f"  Szacowana liczba tokenów: ~{estimated_tokens:,.0f} tokenów")
    print()
    
    # Ile świec wysyłamy
    print("🕯️ LICZBA ŚWIEC W KAŻDYM TIMEFRAME:")
    print("-" * 70)
    candle_counts = count_candles_in_payload(payload)
    total_candles = 0
    for tf, count in sorted(candle_counts.items()):
        print(f"  {tf:>4s}: {count:>6,} świec")
        total_candles += count
    print(f"  {'SUMA':>4s}: {total_candles:>6,} świec")
    print()
    
    # Struktura payload'u
    print("📋 STRUKTURA PAYLOAD'U:")
    print("-" * 70)
    print(f"  1. timestamp: {payload.get('timestamp')}")
    print(f"  2. symbol: {payload.get('symbol')}")
    print(f"  3. signal:")
    print(f"       - direction: {payload['signal']['direction']}")
    print(f"       - timeframe: {payload['signal']['timeframe']}")
    print(f"  4. market:")
    print(f"       - symbol: {payload['market']['symbol']}")
    print(f"       - exchange: {payload['market']['exchange']}")
    print(f"       - timeframes: {len(payload['market']['timeframes'])} timeframe'ów")
    print(f"       - indicators: {len(payload['market']['indicators'])} wskaźników")
    print(f"       - trend_context: {len(payload['market']['trend_context'])} trendów")
    print(f"  5. capital_profile:")
    for key in payload['capital_profile']:
        print(f"       - {key}: {payload['capital_profile'][key]}")
    print(f"  6. position_context:")
    for key in payload['position_context']:
        print(f"       - {key}: {payload['position_context'][key]}")
    print()
    
    # Wskaźniki
    print("📈 WSKAŹNIKI (z quality metrics):")
    print("-" * 70)
    indicators = payload['market']['indicators']
    for key, value in indicators.items():
        if isinstance(value, dict):
            # Quality metrics format
            print(f"  {key}:")
            print(f"    value: {value.get('value')}")
            print(f"    confidence: {value.get('confidence')}")
            print(f"    data_points: {value.get('data_points')}/{value.get('required_points')}")
            print(f"    outliers_removed: {value.get('outliers_removed')}")
            print(f"    valid: {value.get('valid')}")
        else:
            # Simple value
            print(f"  {key}: {value}")
    print()
    
    # Ostrzeżenia
    print("⚠️ PROBLEM:")
    print("-" * 70)
    print(f"  OpenAI ma limit: 200,000 tokenów/minutę")
    print(f"  Jeden request: ~{estimated_tokens:,.0f} tokenów")
    print(f"  To oznacza maksymalnie {200000/estimated_tokens:.1f} requestów/minutę")
    print()
    print("  W backteście próbujemy wysłać 81 sygnałów szybko,")
    print("  co przekracza limit i dlatego dostajemy błąd 429.")
    print()
    
    # Przykład pojedynczej świecy
    print("💡 PRZYKŁAD POJEDYNCZEJ ŚWIECY:")
    print("-" * 70)
    if payload['market']['timeframes']['1m']:
        example_candle = payload['market']['timeframes']['1m'][0]
        candle_json = json.dumps(example_candle, ensure_ascii=False)
        print(f"  Jedna świeca 1m: {candle_json}")
        print(f"  Rozmiar: {len(candle_json)} znaków")
        print(f"  Struktura: [timestamp, open, high, low, close, volume]")
    print()
    
    print("=" * 70)
    print("WNIOSKI:")
    print("=" * 70)
    print("1. Wysyłamy WSZYSTKIE świece z cache (14,400 z 1m, 2,880 z 5m, etc.)")
    print("2. To daje ogromny payload (~85k tokenów)")
    print("3. OpenAI ma limit 200k tokenów/minutę")
    print("4. 81 sygnałów × 85k tokenów = 6,885,000 tokenów (!)")
    print("5. To ponad 34× więcej niż dozwolony limit")
    print()
    print("ROZWIĄZANIE:")
    print("Musimy ograniczyć liczbę świec w payload'dzie.")
    print("Zamiast ALL świec → wysyłamy tylko OSTATNIE N świec z każdego TF")
    print("Np. ostatnie 100 świec z 1m wystarczy do obliczenia EMA(50)")
    print("=" * 70)


if __name__ == "__main__":
    analyze_payload_size()
