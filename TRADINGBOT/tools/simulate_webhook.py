#!/usr/bin/env python3
"""
Simple simulator that posts example TradingView webhook payloads
to the local `tv_webhook` and prints responses and final metrics.
"""
import time
import json

try:
    import requests
except Exception:
    raise SystemExit("requests library is required to run this script. Install with: pip install requests")

WEBHOOK_URL = "http://127.0.0.1:8000/tv-webhook"
METRICS_URL = "http://127.0.0.1:8000/metrics"

payloads = [
    # invalid symbol -> should increment invalid symbol counter
    {"symbol": "", "direction": "LONG", "timeframe": "5"},
    # 1m timeframe -> should be ignored and increment 1m counter
    {"symbol": "BTC/USDT", "direction": "LONG", "timeframe": "1"},
    # unsupported symbol (ETH not in SUPPORTED_SYMBOLS set) -> unsupported counter
    {"symbol": "ETH/USDT", "direction": "LONG", "timeframe": "5"},
    # valid symbol -> may trigger stale payload handling depending on candles cache
    {"symbol": "BTC/USDT", "direction": "LONG", "timeframe": "5"},
]

def post(payload):
    print("POST ->", json.dumps(payload, ensure_ascii=False))
    try:
        r = requests.post(WEBHOOK_URL, json=payload, timeout=10)
        print(f"  HTTP {r.status_code} | {r.text}")
    except Exception as e:
        print(f"  ERROR posting: {e}")

if __name__ == '__main__':
    print("Running webhook simulation. Will POST 4 payloads with 1s spacing...")
    for p in payloads:
        post(p)
        time.sleep(1)

    print("\nFetching metrics:")
    try:
        r = requests.get(METRICS_URL, timeout=5)
        print(r.status_code)
        print(json.dumps(r.json(), indent=2, ensure_ascii=False))
    except Exception as e:
        print(f"Failed to fetch metrics: {e}")
