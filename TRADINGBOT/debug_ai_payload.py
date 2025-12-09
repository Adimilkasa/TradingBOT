# debug_ai_payload.py
"""
Debug - sprawdzamy co dokładnie wysyłamy do AI
"""

import json
from utils.candles import build_market_with_indicators

# Używamy ignore_ttl=True aby użyć cache z backtestu
market = build_market_with_indicators("BTC/USDT", ignore_ttl=True)

if market:
    print("MARKET STRUCTURE:")
    print("=" * 70)
    
    # Pokazujemy indicators
    print("\nINDICATORS:")
    for key, value in market['indicators'].items():
        if isinstance(value, dict):
            print(f"\n{key}:")
            for k, v in value.items():
                print(f"  {k}: {v}")
        else:
            print(f"{key}: {value}")
    
    # Pokazujemy trend_context
    print("\n\nTREND_CONTEXT:")
    for key, value in market['trend_context'].items():
        print(f"  {key}: {value}")
    
    # Pokazujemy timeframes (ile swiec)
    print("\n\nTIMEFRAMES (liczba swiec):")
    for tf, candles in market['timeframes'].items():
        print(f"  {tf}: {len(candles)} swiec")
        # Pierwsza swiecaPRZYKLAD swieca z kazdego TF
        if candles:
            print(f"    Przyklad: {candles[0]}")
    
    # Full market JSON (pierwsze 3000 znakow)
    full_json = json.dumps(market, ensure_ascii=False, indent=2)
    print("\n\nFULL MARKET JSON (pierwsze 3000 znakow):")
    print(full_json[:3000])
    print("\n...")
    print(f"\n\nCaly market ma {len(full_json)} znakow")
else:
    print("ERROR: market is None")
