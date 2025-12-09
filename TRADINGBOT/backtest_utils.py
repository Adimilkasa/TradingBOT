from typing import List, Optional
from utils.candles import load_cached_candles, save_cached_candles, fetch_ohlcv_fallback


def get_candles_for_backtest(symbol: str, timeframe: str, cache_path: Optional[str] = None) -> List:
    """Helper for backtests: load cached candles ignoring TTL; if missing -> fetch historical and save."""
    # load_cached_candles with ignore_ttl=True
    candles = load_cached_candles(symbol, timeframe, ignore_ttl=True)
    if candles is not None:
        return candles

    # cache miss -> try fallback (fetch from exchange or historical source)
    fetched = fetch_ohlcv_fallback(symbol, timeframe)
    if fetched:
        try:
            save_cached_candles(symbol, timeframe, fetched)
        except Exception:
            pass
        return fetched

    return []
