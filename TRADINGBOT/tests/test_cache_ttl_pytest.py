import time
import json
from pathlib import Path

import utils.candles as candles


def make_dummy_candles(n=20):
    now_ms = int(time.time() * 1000)
    candles_list = []
    for i in range(n):
        t = now_ms - (n - i) * 60000
        # ohlcv: [ts, open, high, low, close, volume]
        candles_list.append([t, 1.0 + i, 1.1 + i, 0.9 + i, 1.05 + i, 100 + i])
    return candles_list


def test_fresh_cache_returns_candles(tmp_path, monkeypatch):
    # Point DATA_CACHE to temporary path
    monkeypatch.setattr(candles, "DATA_CACHE", tmp_path)

    symbol = "BTC/USDT"
    tf = "5m"
    dummy = make_dummy_candles()

    # Save fresh
    candles.save_cached_candles(symbol, tf, dummy)

    # Load respecting TTL
    res = candles.load_cached_candles(symbol, tf, ignore_ttl=False)
    assert res is not None and len(res) == len(dummy)


def test_stale_cache_returns_none_but_ignore_ttl_allows(tmp_path, monkeypatch):
    monkeypatch.setattr(candles, "DATA_CACHE", tmp_path)

    symbol = "BTC/USDT"
    tf = "1m"
    dummy = make_dummy_candles()

    candles.save_cached_candles(symbol, tf, dummy)

    # Make retrieved_at old
    path = candles.cache_path(symbol, tf)
    assert path.exists()

    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    # set older than TTL
    ttl = candles.TTL_PER_TIMEFRAME.get(tf, 60)
    data["retrieved_at"] = time.time() - (ttl + 120)

    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    # Now load respecting TTL -> should be None
    res = candles.load_cached_candles(symbol, tf, ignore_ttl=False)
    assert res is None

    # But with ignore_ttl=True -> returns data
    res2 = candles.load_cached_candles(symbol, tf, ignore_ttl=True)
    assert res2 is not None and len(res2) == len(dummy)
