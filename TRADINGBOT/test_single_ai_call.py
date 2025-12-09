# test_single_ai_call.py
"""
Test pojedynczego zapytania do AI - debug response
"""

import logging
from logging_config import setup_logging

# Włączamy DEBUG level
setup_logging()
logger = logging.getLogger("ai_call")
logger.setLevel(logging.DEBUG)

from ai_call import call_ai_module
from ai_payload import build_ai_payload

print("=" * 70)
print("TEST POJEDYNCZEGO ZAPYTANIA DO AI")
print("=" * 70)

# Budujemy payload (ignore_ttl=True aby użyć cache)
from utils.candles import build_market_with_indicators

market = build_market_with_indicators("BTC/USDT", ignore_ttl=True)

if not market:
    print("ERROR: Brak market data w cache")
    exit(1)

# Prosty payload
payload = {
    "timestamp": 1234567890000,
    "symbol": "BTC/USDT",
    "signal": {
        "direction": "LONG",
        "timeframe": "15m"
    },
    "market": market,
    "capital_profile": {
        "balance_total": 10000.0,
        "total_equity": 10000.0,
        "risk_mode": "normal",
        "max_risk_per_trade_pct": 0.02,
        "scalping_bucket_pct": 0.30,
        "intra_bucket_pct": 0.30,
        "swing_bucket_pct": 0.40,
    },
    "position_context": {
        "has_open_position": False,
        "open_position": None,
        "trades_today": 0,
        "recent_losses": 0,
    }
}

print("\nWysyłam zapytanie do OpenAI...")
print(f"Payload size: {len(str(payload))} znaków")

try:
    decision = call_ai_module(payload)
    
    print("\n" + "=" * 70)
    print("ODPOWIEDŹ AI:")
    print("=" * 70)
    print(f"decision: {decision.get('decision')}")
    print(f"chosen_strategy: {decision.get('chosen_strategy')}")
    print(f"reason: {decision.get('reason')}")
    print(f"entry_hint: {decision.get('entry_hint')}")
    print(f"sl_percent: {decision.get('sl_percent')}")
    print(f"tp_percent: {decision.get('tp_percent')}")
    print("=" * 70)
    
except Exception as e:
    print(f"\nERROR: {e}")
    import traceback
    traceback.print_exc()
