# utils/candles.py

"""
Jednolity moduł świec i wskaźników dla całego bota.
LIVE i BACKTEST używają dokładnie tej samej logiki.

Zawiera:
- ładowanie cache (data_cache)
- fallback z Bybit, gdy brakuje danych
- wskaźniki: EMA, RSI, ATR, śr. wolumen
- definicję trendu 1h/4h
- fetch_all_timeframes()
- build_market_with_indicators()
"""

import os
import json
from pathlib import Path
from typing import Dict, List, Any, Optional
import ccxt

# ===============================
# KONFIGURACJA ŚCIEŻEK
# ===============================
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_CACHE = BASE_DIR / "data_cache"
DATA_CACHE.mkdir(exist_ok=True)

Candle = List[float]


# ===============================
# POMOCNICZE – CACHE
# ===============================

def symbol_to_filename(symbol: str) -> str:
    """BTC/USDT → BTCUSDT"""
    return symbol.replace("/", "").upper()


def cache_path(symbol: str, timeframe: str) -> Path:
    fname = f"{symbol_to_filename(symbol)}_{timeframe}.json"
    return DATA_CACHE / fname


def load_cached(symbol: str, timeframe: str) -> List[Candle]:
    """Ładuje świece z cache data_cache."""
    path = cache_path(symbol, timeframe)
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and "candles" in data:
                return data["candles"]
            if isinstance(data, list):
                return data
    except Exception:
        return []
    return []


def save_cached(symbol: str, timeframe: str, candles: List[Candle]):
    """Zapisuje świece do cache w jednolitym formacie."""
    path = cache_path(symbol, timeframe)
    payload = {
        "symbol": symbol,
        "timeframe": timeframe,
        "candles": candles,
    }
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


# ===============================
# Fallback: pobranie z Bybit
# ===============================

def fetch_ohlcv_fallback(symbol: str, timeframe: str, limit: int = 1000) -> List[Candle]:
    """Pobiera świece z Bybit, jeśli cache jest pusty."""
    try:
        exchange = ccxt.bybit({"enableRateLimit": True})
        candles = exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        candles = sorted(candles, key=lambda c: c[0])
        save_cached(symbol, timeframe, candles)
        return candles
    except Exception as e:
        print(f"[CANDLES] ERROR fallback fetch {symbol} {timeframe}: {e}")
        return []


# ===============================
# API – Ładowanie świec
# ===============================

TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h"]

def load_or_fetch(symbol: str, timeframe: str) -> List[Candle]:
    """Tries cache first, then fallback live fetch."""
    candles = load_cached(symbol, timeframe)
    if candles:
        return candles[-2000:]    # limitujemy, aby nie przesadzić
    return fetch_ohlcv_fallback(symbol, timeframe)


def fetch_all_timeframes(symbol: str) -> Dict[str, List[Candle]]:
    """Zwraca słownik świec dla 1m/5m/15m/1h/4h."""
    out = {}
    for tf in TIMEFRAMES:
        out[tf] = load_or_fetch(symbol, tf)
    return out


# ===============================
# WSKAŹNIKI TECHNICZNE
# ===============================

def ema(values: List[float], period: int) -> Optional[float]:
    if not values or len(values) < period:
        return None
    k = 2 / (period + 1)
    e = sum(values[:period]) / period
    for p in values[period:]:
        e = p * k + e * (1 - k)
    return float(e)


def rsi(values: List[float], period: int = 14) -> Optional[float]:
    if len(values) < period + 1:
        return None
    recent = values[-(period + 1):]
    gains, losses = [], []
    for i in range(1, len(recent)):
        d = recent[i] - recent[i - 1]
        if d > 0:
            gains.append(d)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(d))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def atr(candles: List[Candle], period: int = 14) -> Optional[float]:
    if len(candles) < period + 1:
        return None
    recent = candles[-(period + 1):]
    trs = []
    for i in range(1, len(recent)):
        _, _, h, l, c, _ = recent[i]
        _, _, _, _, prev_c, _ = recent[i - 1]
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        trs.append(tr)
    return float(sum(trs) / len(trs))


def volume_avg(candles: List[Candle], period: int = 20) -> Optional[float]:
    if len(candles) < period:
        return None
    recent = candles[-period:]
    return float(sum(c[5] for c in recent) / period)


# ===============================
# TREND CONTEXT
# ===============================

def _trend_direction_change(closes: List[float], bars: int) -> str:
    if len(closes) < bars + 1:
        return "unknown"
    a = closes[-(bars + 1)]
    b = closes[-1]
    if a == 0:
        return "unknown"
    change = (b - a) / a * 100
    if change > 0.5:
        return "up"
    if change < -0.5:
        return "down"
    return "sideways"


def build_trend_context(closes_1h: List[float], closes_4h: List[float]) -> Dict[str, str]:
    return {
        "trend_1h_last_8h": _trend_direction_change(closes_1h, 8),
        "trend_1h_last_12h": _trend_direction_change(closes_1h, 12),
        "trend_4h_last_8h": _trend_direction_change(closes_4h, 2),
        "trend_4h_last_12h": _trend_direction_change(closes_4h, 3),
        "trend_4h_last_48h": _trend_direction_change(closes_4h, 12),
    }


# ===============================
# MARKET + INDYKATORY (dla AI)
# ===============================

def build_market_with_indicators(symbol: str) -> Dict[str, Any]:
    """
    Jednolity market, taki sam dla LIVE i BACKTEST.
    """
    tfs = fetch_all_timeframes(symbol)

    closes_1m = [c[4] for c in tfs["1m"]]
    closes_5m = [c[4] for c in tfs["5m"]]
    closes_15m = [c[4] for c in tfs["15m"]]
    closes_1h = [c[4] for c in tfs["1h"]]
    closes_4h = [c[4] for c in tfs["4h"]]

    indicators = {
        "last_close_1m": closes_1m[-1] if closes_1m else None,
        "last_close_5m": closes_5m[-1] if closes_5m else None,
        "last_close_15m": closes_15m[-1] if closes_15m else None,
        "last_close_1h": closes_1h[-1] if closes_1h else None,
        "last_close_4h": closes_4h[-1] if closes_4h else None,
        "ema_20_1m": ema(closes_1m, 20),
        "ema_50_1m": ema(closes_1m, 50),
        "ema_20_5m": ema(closes_5m, 20),
        "ema_50_5m": ema(closes_5m, 50),
        "rsi_14_1m": rsi(closes_1m, 14),
        "rsi_14_5m": rsi(closes_5m, 14),
        "rsi_14_15m": rsi(closes_15m, 14),
        "atr_14_15m": atr(tfs["15m"], 14),
        "atr_14_1h": atr(tfs["1h"], 14),
        "volume_avg_20_1m": volume_avg(tfs["1m"], 20),
        "volume_avg_20_5m": volume_avg(tfs["5m"], 20),
    }

    trend_context = build_trend_context(closes_1h, closes_4h)

    return {
        "symbol": symbol,
        "exchange": "Bybit",
        "timeframes": tfs,
        "indicators": indicators,
        "trend_context": trend_context,
    }
