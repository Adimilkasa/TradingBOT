import time
import json
import os
from pathlib import Path

from utils.candles import (
    save_cached_candles,
    load_cached_candles,
    build_market_with_indicators,
    TTL_PER_TIMEFRAME,
    DATA_CACHE,
    TIMEFRAMES,
)


def make_dummy_candles(n=10):
    now_ms = int(time.time() * 1000)
    candles = []
    for i in range(n):
        t = now_ms - (n - i) * 60000
        # ohlcv: [ts, open, high, low, close, volume]
        candles.append([t, 1.0 + i, 1.1 + i, 0.9 + i, 1.05 + i, 100 + i])
    return candles


def print_ok(msg):
    print(f"[OK] {msg}")


def print_fail(msg):
    print(f"[FAIL] {msg}")


def run_tests():
    symbol = "BTC/USDT"

    # 1) Ensure cache dir exists
    DATA_CACHE.mkdir(parents=True, exist_ok=True)

    # 2) Save fresh candles for all timeframes
    dummy = make_dummy_candles(20)
    for tf in TIMEFRAMES:
        save_cached_candles(symbol, tf, dummy)
    print_ok("Saved fresh cache for all timeframes")

    # 3) Validate load_cached_candles returns data when fresh
    tf = "5m"
    res = load_cached_candles(symbol, tf, ignore_ttl=False)
    if res and len(res) > 0:
        print_ok(f"Fresh load_cached_candles returned {len(res)} candles for {tf}")
    else:
        print_fail(f"Fresh load_cached_candles returned empty/None for {tf}")

    # 4) Validate build_market_with_indicators returns market when fresh
    market = build_market_with_indicators(symbol, ignore_ttl=False)
    if market is not None:
        print_ok("build_market_with_indicators returned market with fresh data")
    else:
        print_fail("build_market_with_indicators returned None on fresh data")

    # 5) Invalidate one timeframe (make retrieved_at old)
    stale_tf = "1m"
    path = DATA_CACHE / f"{symbol.replace('/', '').upper()}_{stale_tf}.json"
    if path.exists():
        with path.open('r', encoding='utf-8') as f:
            data = json.load(f)
        old_ts = time.time() - (TTL_PER_TIMEFRAME.get(stale_tf, 60) + 60)
        data['retrieved_at'] = old_ts
        with path.open('w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print_ok(f"Set retrieved_at old for {stale_tf}")
    else:
        print_fail(f"Expected cache file for {stale_tf} not found: {path}")

    # 6) Now build_market_with_indicators(ignore_ttl=False) should return None
    market2 = build_market_with_indicators(symbol, ignore_ttl=False)
    if market2 is None:
        print_ok("build_market_with_indicators returned None when one timeframe is stale (expected)")
    else:
        print_fail("build_market_with_indicators returned market despite stale timeframe")

    # 7) But with ignore_ttl=True it should still return market
    market3 = build_market_with_indicators(symbol, ignore_ttl=True)
    if market3 is not None:
        print_ok("build_market_with_indicators returned market with ignore_ttl=True (expected)")
    else:
        print_fail("build_market_with_indicators returned None even with ignore_ttl=True")


if __name__ == '__main__':
    run_tests()
