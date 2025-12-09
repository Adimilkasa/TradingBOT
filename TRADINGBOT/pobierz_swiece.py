import os
import json
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
import logging
from logging_config import setup_logging

setup_logging()
logger = logging.getLogger(__name__)

import ccxt


# Ten sam katalog cache, co w data_warmer.py
DATA_DIR = os.path.join(os.path.dirname(__file__), "data_cache")

# Interwały, które wspieramy
TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h"]


# ==========================
#   POMOCNICZE – CACHE
# ==========================

def symbol_to_filename(symbol: str) -> str:
    """
    'BTC/USDT' -> 'BTCUSDT'
    """
    return symbol.replace("/", "")


def get_cache_path(symbol: str, timeframe: str) -> str:
    fname = f"{symbol_to_filename(symbol)}_{timeframe}.json"
    return os.path.join(DATA_DIR, fname)


def load_cached_candles(symbol: str, timeframe: str) -> List[List[float]]:
    """
    Ładuje świece z cache, jeśli plik istnieje.
    Zwraca listę świec: [ [ts, o, h, l, c, v], ... ]
    """
    path = get_cache_path(symbol, timeframe)
    if not os.path.exists(path):
        return []

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        candles = data.get("candles", [])
        return candles
    except Exception as e:
        logger.warning(f"[WARN] Nie udało się wczytać cache {path}: {e}")
        return []


# ==========================
#   POBIERANIE Z BYBIT
# ==========================

def fetch_recent_ohlcv(
    exchange,
    symbol: str,
    timeframe: str,
    limit: int = 500
) -> List[List[float]]:
    """
    Pobiera ostatnie 'limit' świec OHLCV z Bybit.
    Używane tylko, jeśli nie ma cache.
    """
    logger.info(f"[LIVE FETCH] {symbol} {timeframe} (ostatnie {limit} świec)")
    try:
        candles = exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        return candles
    except Exception as e:
        logger.error(f"[ERROR] fetch_ohlcv dla {symbol} {timeframe}: {e}")
        return []


def get_candles(symbol: str, timeframe: str, lookback_bars: int = 500) -> List[List[float]]:
    """
    Pobiera świeczki dla danego symbolu i interwału:

    1. Próbuje wczytać z cache (data_cache).
    2. Jeśli nie ma wystarczającej ilości świec, dociąga z Bybit.
    3. Zwraca max lookback_bars ostatnich świec.
    """
    os.makedirs(DATA_DIR, exist_ok=True)

    cached = load_cached_candles(symbol, timeframe)
    if cached:
        # Bierzemy "ogon" – ostatnie świeczki
        if len(cached) > lookback_bars:
            cached = cached[-lookback_bars:]
        return cached

    # Brak cache – pobieramy z Bybit
    exchange = ccxt.bybit({"enableRateLimit": True})
    live = fetch_recent_ohlcv(exchange, symbol, timeframe, limit=lookback_bars)

    return live


# ==========================
#   WSKAŹNIKI TECHNICZNE
# ==========================

def ema(values: List[float], period: int) -> Optional[float]:
    """
    Prosta EMA: liczymy EMA z końca listy.
    """
    if not values or len(values) < period:
        return None

    k = 2 / (period + 1)
    ema_val = sum(values[:period]) / period

    for price in values[period:]:
        ema_val = price * k + ema_val * (1 - k)

    return float(ema_val)


def rsi(values: List[float], period: int = 14) -> Optional[float]:
    """
    RSI(14) wg klasycznej formuły Wldera.
    Liczymy na końcu serii.
    """
    if len(values) < period + 1:
        return None

    closes = values[-(period + 1):]
    gains = []
    losses = []

    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        if change > 0:
            gains.append(change)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(change))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100.0  # ekstremalny overbought

    rs = avg_gain / avg_loss
    rsi_val = 100.0 - (100.0 / (1.0 + rs))
    return float(rsi_val)


def atr(candles: List[List[float]], period: int = 14) -> Optional[float]:
    """
    ATR(14) – korzysta z OHLC i poprzedniego close.
    candles: [ [ts, o, h, l, c, v], ...]
    """
    if len(candles) < period + 1:
        return None

    recent = candles[-(period + 1):]
    trs = []

    for i in range(1, len(recent)):
        _ts, _o, h, l, c, _v = recent[i]
        _pts, _po, _ph, _pl, prev_c, _pv = recent[i - 1]

        tr = max(
            h - l,
            abs(h - prev_c),
            abs(l - prev_c)
        )
        trs.append(tr)

    if not trs:
        return None

    atr_val = sum(trs) / len(trs)
    return float(atr_val)


def volume_avg(candles: List[List[float]], period: int = 20) -> Optional[float]:
    """
    Średni wolumen z ostatnich 'period' świec.
    """
    if len(candles) < period:
        return None

    recent = candles[-period:]
    vols = [c[5] for c in recent]
    return float(sum(vols) / len(vols))


# ==========================
#   PROSTA DETEKCJA TRENDU
# ==========================

def _calc_trend_label(closes: List[float], window_bars: int) -> str:
    """
    Bardzo prosta ocena trendu na podstawie zmian % w oknie:
    - > +0.5%  → 'up'
    - < -0.5%  → 'down'
    - w środku → 'sideways'
    Jeśli za mało danych → 'unknown'.
    """
    if not closes or len(closes) < 2:
        return "unknown"

    if len(closes) < window_bars:
        window_bars = len(closes)

    sub = closes[-window_bars:]
    if len(sub) < 2 or sub[0] == 0:
        return "unknown"

    change_pct = (sub[-1] - sub[0]) / sub[0] * 100.0

    if change_pct > 0.5:
        return "up"
    if change_pct < -0.5:
        return "down"
    return "sideways"


def build_trend_context(closes_1h: List[float], closes_4h: List[float]) -> Dict[str, Any]:
    """
    Zbiorcze info o trendzie na 1h i 4h w ostatnich godzinach/dniach.

    Używane potem przez AI w promptach typu:
    - "ostatnie 8 godzin trend spadkowy/wzrostowy"
    - "ostatnie 12 godzin"
    - "ostatnie 2 dni" (4h).
    """
    trend_1h_last_8h = _calc_trend_label(closes_1h, 8)   # 8 świec 1h ~= 8 godzin
    trend_1h_last_12h = _calc_trend_label(closes_1h, 12) # 12 świec 1h ~= 12 godzin

    # 4h: 8h ≈ 2 świece, 12h ≈ 3 świece, 2 dni ≈ 12 świec
    trend_4h_last_8h = _calc_trend_label(closes_4h, 2)
    trend_4h_last_12h = _calc_trend_label(closes_4h, 3)
    trend_4h_last_48h = _calc_trend_label(closes_4h, 12)

    return {
        "trend_1h_last_8h": trend_1h_last_8h,
        "trend_1h_last_12h": trend_1h_last_12h,
        "trend_4h_last_8h": trend_4h_last_8h,
        "trend_4h_last_12h": trend_4h_last_12h,
        "trend_4h_last_48h": trend_4h_last_48h,
    }


# ==========================
#   GŁÓWNE API DLA BOTA
# ==========================

def fetch_all_timeframes(symbol: str) -> Dict[str, List[List[float]]]:
    """
    Zwraca słownik { "1m": [...], "5m": [...], "15m": [...], "1h": [...], "4h": [...] }
    – same świece, bez wskaźników.
    """
    result: Dict[str, List[List[float]]] = {}
    for tf in TIMEFRAMES:
        result[tf] = get_candles(symbol, tf)
    return result


def build_market_with_indicators(symbol: str) -> Dict[str, Any]:
    """
    Buduje obiekt 'market' dla AI:

    {
      "symbol": "BTC/USDT",
      "exchange": "Bybit",
      "timeframes": { "1m": [...], ... },
      "indicators": { ... },
      "trend_context": { ... }   # NOWE – uproszczone info o trendzie 1h/4h
    }
    """
    timeframes: Dict[str, List[List[float]]] = {}
    for tf in TIMEFRAMES:
        timeframes[tf] = get_candles(symbol, tf)

    # Wyciągamy listy close z poszczególnych interwałów
    closes_1m = [c[4] for c in timeframes["1m"]] if timeframes["1m"] else []
    closes_5m = [c[4] for c in timeframes["5m"]] if timeframes["5m"] else []
    closes_15m = [c[4] for c in timeframes["15m"]] if timeframes["15m"] else []
    closes_1h = [c[4] for c in timeframes["1h"]] if timeframes["1h"] else []
    closes_4h = [c[4] for c in timeframes["4h"]] if timeframes["4h"] else []

    indicators: Dict[str, Any] = {}

    # Ostatnie close'y
    indicators["last_close_1m"] = float(closes_1m[-1]) if closes_1m else None
    indicators["last_close_5m"] = float(closes_5m[-1]) if closes_5m else None
    indicators["last_close_15m"] = float(closes_15m[-1]) if closes_15m else None
    indicators["last_close_1h"] = float(closes_1h[-1]) if closes_1h else None
    indicators["last_close_4h"] = float(closes_4h[-1]) if closes_4h else None

    # EMA (1m, 5m)
    if closes_1m:
        indicators["ema_20_1m"] = ema(closes_1m, 20)
        indicators["ema_50_1m"] = ema(closes_1m, 50)
    else:
        indicators["ema_20_1m"] = None
        indicators["ema_50_1m"] = None

    if closes_5m:
        indicators["ema_20_5m"] = ema(closes_5m, 20)
        indicators["ema_50_5m"] = ema(closes_5m, 50)
    else:
        indicators["ema_20_5m"] = None
        indicators["ema_50_5m"] = None

    # RSI 14 (1m, 5m, 15m)
    indicators["rsi_14_1m"] = rsi(closes_1m, 14) if closes_1m else None
    indicators["rsi_14_5m"] = rsi(closes_5m, 14) if closes_5m else None
    indicators["rsi_14_15m"] = rsi(closes_15m, 14) if closes_15m else None

    # ATR 14 (15m, 1h)
    indicators["atr_14_15m"] = atr(timeframes["15m"], 14) if timeframes["15m"] else None
    indicators["atr_14_1h"] = atr(timeframes["1h"], 14) if timeframes["1h"] else None

    # Średnie wolumeny (1m, 5m)
    indicators["volume_avg_20_1m"] = volume_avg(timeframes["1m"], 20) if timeframes["1m"] else None
    indicators["volume_avg_20_5m"] = volume_avg(timeframes["5m"], 20) if timeframes["5m"] else None

    # === NOWOŚĆ: uproszczony kontekst trendu na 1h i 4h ===
    trend_context = build_trend_context(closes_1h=closes_1h, closes_4h=closes_4h)

    market = {
        "symbol": symbol,
        "exchange": "Bybit",
        "timeframes": timeframes,
        "indicators": indicators,
        "trend_context": trend_context,
    }

    return market


if __name__ == "__main__":
    # Mały test manualny:
    test_symbol = "BTC/USDT"
    mkt = build_market_with_indicators(test_symbol)
    logger.info(json.dumps(mkt, indent=2, ensure_ascii=False))
