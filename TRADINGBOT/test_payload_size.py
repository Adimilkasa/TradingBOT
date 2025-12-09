# test_payload_size.py
"""
Test rozmiaru payload'u po optymalizacji
"""

import json
from utils.candles import build_market_with_indicators

def test_payload():
    print("=" * 70)
    print("TEST ROZMIARU PAYLOAD'U PO OPTYMALIZACJI")
    print("=" * 70)
    
    # Budujemy market z ignore_ttl (używamy cache z backtestu)
    market = build_market_with_indicators("BTC/USDT", ignore_ttl=True)
    
    if not market:
        print("ERROR: Nie udalo sie zbudowac market data")
        return
    
    # Zliczamy swiec
    print("\nLiczba swiec w kazdym timeframe:")
    for tf, candles in market["timeframes"].items():
        print(f"  {tf}: {len(candles)} swiec")
    
    total_candles = sum(len(c) for c in market["timeframes"].values())
    print(f"  SUMA: {total_candles} swiec")
    
    # Rozmiar JSON
    market_json = json.dumps(market, ensure_ascii=False)
    size_bytes = len(market_json.encode('utf-8'))
    size_kb = size_bytes / 1024
    estimated_tokens = len(market_json) / 4
    
    print(f"\nRozmiar market data:")
    print(f"  Bajty: {size_bytes:,}")
    print(f"  KB: {size_kb:.2f}")
    print(f"  Szacowane tokeny: ~{estimated_tokens:,.0f}")
    
    # System prompt + payload
    system_prompt_tokens = 2000
    capital_tokens = 100
    position_tokens = 50
    signal_tokens = 50
    
    total_tokens = system_prompt_tokens + estimated_tokens + capital_tokens + position_tokens + signal_tokens
    
    print(f"\nCaly payload (z system prompt):")
    print(f"  System prompt: ~{system_prompt_tokens} tokenow")
    print(f"  Market data: ~{estimated_tokens:.0f} tokenow")
    print(f"  Reszta (capital, position, signal): ~{capital_tokens + position_tokens + signal_tokens} tokenow")
    print(f"  TOTAL: ~{total_tokens:.0f} tokenow")
    
    print(f"\nOpenAI limit: 200,000 tokenow/minute")
    print(f"Jeden request: ~{total_tokens:.0f} tokenow")
    print(f"Mozemy wyslac: {200000 / total_tokens:.1f} requestow/minute")
    
    print("=" * 70)

if __name__ == "__main__":
    test_payload()
