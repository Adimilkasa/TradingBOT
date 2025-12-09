import os
import json
from pathlib import Path
from typing import Dict, List
import logging
from logging_config import setup_logging

# Configure logging
setup_logging()
logger = logging.getLogger(__name__)

import ccxt
import statistics


# ===== Typ świecy =====
# [timestamp_ms, open, high, low, close, volume]
Candle = List[float]

DATA_DIR = Path(__file__).parent / "data_cache"
DATA_DIR.mkdir(exist_ok=True)


# ================== POMOCNICZE: CACHE ==================


def symbol_to_filename(symbol: str) -> str:
    """
    'BTC/USDT' -> 'BTCUSDT'
    """
    return symbol.replace("/", "")


def get_cache_path(symbol: str, timeframe: str) -> Path:
    fname = f"{symbol_to_filename(symbol)}_{timeframe}.json"
    return DATA_DIR / fname


def load_cached_candles(symbol: str, timeframe: str) -> List[Candle]:
    """
    Ładuje świece z pliku cache utworzonego przez data_warmer.py
    (albo podobną strukturę).
    Zwraca listę świec [ts, o, h, l, c, v].
    """
    path = get_cache_path(symbol, timeframe)
    if not path.exists():
        return []

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # data_warmer zapisuje pod kluczem "candles"
    if isinstance(data, dict) and "candles" in data:
        candles = data["candles"]
    elif isinstance(data, list):
        candles = data
    else:
        candles = []

    # sortujemy po timestamp
    candles = sorted(candles, key=lambda c: c[0])
    return candles


def save_cached_candles(symbol: str, timeframe: str, candles: List[Candle]) -> None:
    """
    Fallback – jeśli musieliśmy pobrać z Bybit, zapisujemy tak jak data_warmer.py
    (żeby nie było dwóch formatów).
    """
    path = get_cache_path(symbol, timeframe)
    payload = {
        "symbol": symbol,
        "timeframe": timeframe,
        "candles": candles,
        "last_updated_utc": __import__("datetime").datetime.utcnow().isoformat() + "Z",
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    logger.info(f"[SAVE] {symbol} {timeframe}: {len(candles)} świec -> {path}")


def fetch_ohlcv_from_bybit(symbol: str, timeframe: str, limit: int = 1000) -> List[Candle]:
    """
    Awaryjne pobranie świec z Bybit, gdy cache jest pusty.
    Używamy rzadko – normalnie dane dogrzewa data_warmer.py.
    """
    logger.warning(f"[FALLBACK] Brak cache {symbol} {timeframe}, pobieram {limit} świec z Bybit...")

    exchange = ccxt.bybit({"enableRateLimit": True})
    ohlcv = exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
    ohlcv = sorted(ohlcv, key=lambda c: c[0])

    # Zapisujemy do cache, żeby kolejne wywołania już nie waliły w API
    save_cached_candles(symbol, timeframe, ohlcv)
    return ohlcv


def load_or_fetch(symbol: str, timeframe: str) -> List[Candle]:
    """
    1. Próbuje wczytać świece z lokalnego cache (data_cache).
    2. Jeśli brak – robi jednorazowy request do Bybit i zapisuje do cache.
    """
    candles = load_cached_candles(symbol, timeframe)
    if candles:
        return candles

    # fallback – pobierz z Bybit
    return fetch_ohlcv_from_bybit(symbol, timeframe, limit=1000)


# ================== WSKAŹNIKI TECHNICZNE ==================


def ema(values: List[float], period: int) -> float:
    if not values:
        return 0.0
    if len(values) < period:
        # jak za mało danych – użyj po prostu ostatniej ceny
        return values[-1]

    k = 2 / (period + 1)
    ema_val = sum(values[:period]) / period
    for price in values[period:]:
        ema_val = price * k + ema_val * (1 - k)
    return ema_val


def rsi(values: List[float], period: int = 14) -> float:
    if len(values) <= period:
        return 50.0  # neutral

    gains = []
    losses = []
    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        if change > 0:
            gains.append(change)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(-change)

    gains = gains[-period:]
    losses = losses[-period:]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period if sum(losses) != 0 else 0.0

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def atr(candles: List[Candle], period: int = 14) -> float:
    if len(candles) <= period:
        return 0.0

    trs = []
    for i in range(1, len(candles)):
        _, _, high, low, close, _ = candles[i]
        _, _, _, _, prev_close, _ = candles[i - 1]

        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close),
        )
        trs.append(tr)

    if len(trs) < period:
        return 0.0
    return sum(trs[-period:]) / period


def avg_volume(candles: List[Candle], period: int = 20) -> float:
    if not candles:
        return 0.0
    vols = [c[5] for c in candles[-period:]]
    return statistics.mean(vols)


# ================== GŁÓWNE API: fetch_all_timeframes + market ==================


def fetch_all_timeframes(symbol: str) -> Dict[str, List[Candle]]:
    """
    Zwraca:
    {
      "1m": [...],
      "5m": [...],
      "15m": [...],
      "1h": [...],
      "4h": [...]
    }
    Korzysta z cache (data_cache), a jak trzeba – jednorazowo dociąga z Bybit.
    """
    result: Dict[str, List[Candle]] = {}
    for tf in ["1m", "5m", "15m", "1h", "4h"]:
        candles = load_or_fetch(symbol, tf)
        # dla bezpieczeństwa przycinamy do jakiejś rozsądnej liczby (np. ostatnie 2000)
        candles = sorted(candles, key=lambda c: c[0])[-2000:]
        result[tf] = candles
    return result


def build_market_with_indicators(symbol: str) -> Dict:
    """
    Buduje strukturę "market" zgodną z tym, co Twój BRAIN już łyka:
    {
      "symbol": ...,
      "exchange": "Bybit",
      "candles": {...},
      "timeframes": {...},
      "indicators": {...}
    }
    """
    tfs = fetch_all_timeframes(symbol)

    tf_1m = tfs.get("1m", [])
    tf_5m = tfs.get("5m", [])
    tf_15m = tfs.get("15m", [])
    tf_1h = tfs.get("1h", [])
    tf_4h = tfs.get("4h", [])

    def closes(candles: List[Candle]) -> List[float]:
        return [c[4] for c in candles]

    closes_1m = closes(tf_1m)
    closes_5m = closes(tf_5m)
    closes_15m = closes(tf_15m)
    closes_1h = closes(tf_1h)

    last_close_1m = closes_1m[-1] if closes_1m else 0.0
    last_close_5m = closes_5m[-1] if closes_5m else 0.0
    last_close_15m = closes_15m[-1] if closes_15m else 0.0
    last_close_1h = closes_1h[-1] if closes_1h else 0.0
    last_close_4h = tf_4h[-1][4] if tf_4h else 0.0

    indicators = {
        # ceny zamknięcia
        "last_close_1m": last_close_1m,
        "last_close_5m": last_close_5m,
        "last_close_15m": last_close_15m,
        "last_close_1h": last_close_1h,
        "last_close_4h": last_close_4h,
        # EMA
        "ema_20_1m": ema(closes_1m, 20) if closes_1m else 0.0,
        "ema_50_1m": ema(closes_1m, 50) if closes_1m else 0.0,
        "ema_20_5m": ema(closes_5m, 20) if closes_5m else 0.0,
        "ema_50_5m": ema(closes_5m, 50) if closes_5m else 0.0,
        # RSI
        "rsi_14_1m": rsi(closes_1m, 14) if closes_1m else 50.0,
        "rsi_14_5m": rsi(closes_5m, 14) if closes_5m else 50.0,
        "rsi_14_15m": rsi(closes_15m, 14) if closes_15m else 50.0,
        # ATR
        "atr_14_15m": atr(tf_15m, 14),
        "atr_14_1h": atr(tf_1h, 14),
        # wolumen
        "volume_avg_20_1m": avg_volume(tf_1m, 20),
        "volume_avg_20_5m": avg_volume(tf_5m, 20),
    }

    # dla zgodności z różnymi wersjami promptu dajemy i "candles", i "timeframes"
    candles_dict = {
        "1m": tf_1m,
        "5m": tf_5m,
        "15m": tf_15m,
        "1h": tf_1h,
        "4h": tf_4h,
    }

    market = {
        "symbol": symbol,
        "exchange": "Bybit",
        "candles": candles_dict,      # dla starego promptu
        "timeframes": candles_dict,   # dla nowego promptu
        "indicators": indicators,
    }

    return market


if __name__ == "__main__":
    # Mały test lokalny
    test_symbol = "BTC/USDT"
    logger.info(f"Test fetch_all_timeframes({test_symbol})...")
    tfs = fetch_all_timeframes(test_symbol)
    logger.info(f"Ilość świec na TF: {dict({k: len(v) for k, v in tfs.items()})}")

    market = build_market_with_indicators(test_symbol)
    print("\nWskaźniki:")
    logger.info("\nWskaźniki:")
    print(json.dumps(market["indicators"], indent=2, ensure_ascii=False))