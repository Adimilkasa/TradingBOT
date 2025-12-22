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
import time
import logging
from pathlib import Path
from typing import Dict, List, Any, Optional
import ccxt

logger = logging.getLogger("candles")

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
    """Return a Windows-safe filename stem for a symbol.

    Examples:
    - BTC/USDT -> BTCUSDT
    - ENA/USDT:USDT -> ENAUSDT_USDT
    """
    s = (symbol or "").upper()
    return s.replace("/", "").replace(":", "_").replace(".", "")


def _canonical_bybit_linear_symbol(symbol: str) -> str:
    """Ensure CCXT symbol targets Bybit USDT linear perps.

    - 'BTC/USDT' -> 'BTC/USDT:USDT'
    - 'BTC/USDT:USDT' -> unchanged
    """
    s = (symbol or "").strip().upper()
    if not s:
        return s
    if ":" in s:
        return s
    if s.endswith("/USDT"):
        return s + ":USDT"
    return s


def cache_path(symbol: str, timeframe: str) -> Path:
    fname = f"{symbol_to_filename(symbol)}_{timeframe}.json"
    return DATA_CACHE / fname


# TTL per timeframe (seconds)
TTL_PER_TIMEFRAME = {
    "1m": 30,
    "3m": 60,
    "5m": 120,
    "15m": 300,
    "1h": 1800,
    "4h": 7200,
}


def save_cached_candles(symbol: str, timeframe: str, candles: List[Candle]):
    """Zapisuje świece do cache z polem retrieved_at (unix timestamp)."""
    path = cache_path(symbol, timeframe)
    payload = {
        "symbol": symbol,
        "timeframe": timeframe,
        "retrieved_at": time.time(),
        "candles": candles,
    }
    try:
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Failed to save cache for {symbol} {timeframe}: {e}")


def load_cached_candles(symbol: str, timeframe: str, max_age_seconds: Optional[int] = None, ignore_ttl: bool = False) -> Optional[List[Candle]]:
    """
    Ładuje świece z cache i sprawdza TTL.

    - Jeśli plik nie istnieje -> None
    - Jeśli ignore_ttl == True -> zwraca candles lub None
    - Jeśli retrieved_at brak lub age > max_age_seconds -> None
    - W przeciwnym razie -> lista candles
    """
    path = cache_path(symbol, timeframe)
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        logger.error(f"Failed to read cache file {path}: {e}")
        return None

    if not isinstance(data, dict) or "candles" not in data:
        return None

    candles = data.get("candles")
    if ignore_ttl:
        return candles

    retrieved_at = data.get("retrieved_at")
    if not retrieved_at:
        return None

    max_age = max_age_seconds if max_age_seconds is not None else TTL_PER_TIMEFRAME.get(timeframe)
    if max_age is None:
        # no TTL defined, treat as stale-safe -> return None
        return None

    age = time.time() - float(retrieved_at)
    if age > max_age:
        logger.debug(f"Cache expired for {symbol} {timeframe}: age={age}s > max_age={max_age}s")
        return None

    return candles


# Backwards-compatible wrappers (old API)
def save_cached(symbol: str, timeframe: str, candles: List[Candle]):
    return save_cached_candles(symbol, timeframe, candles)


def load_cached(symbol: str, timeframe: str) -> List[Candle]:
    """Legacy loader — ignoruje TTL (behawior wstecznej kompatybilności).

    Zwraca listę (pusta gdy brak danych).
    """
    res = load_cached_candles(symbol, timeframe, ignore_ttl=True)
    if res is None:
        return []
    return res


# ===============================
# Fallback: pobranie z Bybit
# ===============================

def fetch_ohlcv_fallback(symbol: str, timeframe: str, limit: int = 1000) -> List[Candle]:
    """Pobiera świece z Bybit, jeśli cache jest pusty."""
    try:
        sym = _canonical_bybit_linear_symbol(symbol)
        exchange = ccxt.bybit({
            "enableRateLimit": True,
            "options": {"defaultType": "linear"},
        })
        candles = exchange.fetch_ohlcv(sym, timeframe, limit=limit)
        candles = sorted(candles, key=lambda c: c[0])
        save_cached_candles(sym, timeframe, candles)
        return candles
    except Exception as e:
        logger.error(f"[CANDLES] ERROR fallback fetch {symbol} {timeframe}: {e}")
        return []


# ===============================
# API – Ładowanie świec
# ===============================

TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h"]

def load_or_fetch(symbol: str, timeframe: str, ignore_ttl: bool = False) -> Optional[List[Candle]]:
    """Try cache (respecting TTL) first when ignore_ttl=False.

    If ignore_ttl==False and cached data expired/missing -> return None.
    If ignore_ttl==True, behave like legacy: try cache then fallback fetch.
    """
    sym = _canonical_bybit_linear_symbol(symbol)
    legacy_sym = (symbol or "").split(":", 1)[0].strip().upper()

    if ignore_ttl:
        candles = load_cached(sym, timeframe)
        if (not candles) and legacy_sym and legacy_sym != sym:
            candles = load_cached(legacy_sym, timeframe)
        if candles:
            return candles[-2000:]
        return fetch_ohlcv_fallback(sym, timeframe)

    # respect TTL
    candles = load_cached_candles(sym, timeframe, ignore_ttl=False)
    if candles is None and legacy_sym and legacy_sym != sym:
        candles = load_cached_candles(legacy_sym, timeframe, ignore_ttl=False)
    if candles is None:
        return None
    return candles[-2000:]


def fetch_all_timeframes(symbol: str, ignore_ttl: bool = False) -> Optional[Dict[str, List[Candle]]]:
    """Zwraca słownik świec dla 1m/5m/15m/1h/4h.

    If ignore_ttl==False and any timeframe is missing/stale -> returns None.
    If ignore_ttl==True -> attempts to fetch missing data.
    """
    out: Dict[str, List[Candle]] = {}
    for tf in TIMEFRAMES:
        res = load_or_fetch(symbol, tf, ignore_ttl=ignore_ttl)
        if res is None:
            # stale or missing (in TTL-respecting mode)
            return None
        out[tf] = res
    return out


# ===============================
# WSKAŹNIKI TECHNICZNE
# ===============================

def sanitize_values(values: List[float], symbol: str = "", context: str = "") -> Dict[str, Any]:
    """
    Czyści listę wartości z None, NaN, inf i outliers.
    Zwraca słownik z czystymi danymi i metrykami jakości.
    """
    import math
    import statistics
    
    original_count = len(values)
    
    # Usuń None, NaN, inf
    clean = [v for v in values if v is not None and math.isfinite(v) and v > 0]
    removed_invalid = original_count - len(clean)
    
    if not clean:
        logger.warning(f"[SANITIZE] {symbol} {context}: All values invalid (NaN/None/inf)")
        return {
            "values": [],
            "original_count": original_count,
            "cleaned_count": 0,
            "removed_invalid": removed_invalid,
            "removed_outliers": 0,
            "outliers_detected": [],
        }
    
    # Wykryj outliers (>20% odchylenia od mediany)
    median = statistics.median(clean)
    threshold = 0.20  # 20%
    outliers = []
    final_values = []
    
    for v in clean:
        deviation = abs(v - median) / median
        if deviation > threshold:
            outliers.append(v)
            logger.debug(f"[SANITIZE] {symbol} {context}: Outlier detected: {v} (median={median}, deviation={deviation:.2%})")
        else:
            final_values.append(v)
    
    if outliers and not final_values:
        # Jeśli usunęliśmy wszystko jako outliers, przywróć oryginalne (lepsze coś niż nic)
        logger.warning(f"[SANITIZE] {symbol} {context}: All values were outliers, keeping original")
        final_values = clean
        outliers = []
    
    return {
        "values": final_values,
        "original_count": original_count,
        "cleaned_count": len(final_values),
        "removed_invalid": removed_invalid,
        "removed_outliers": len(outliers),
        "outliers_detected": outliers,
    }


def ema(values: List[float], period: int, symbol: str = "", timeframe: str = "") -> Dict[str, Any]:
    """
    Oblicza EMA z quality metrics.
    Zwraca słownik z wartością, confidence, liczbą punktów danych.
    """
    context = f"EMA({period}) {timeframe}"
    sanitized = sanitize_values(values, symbol, context)
    clean_values = sanitized["values"]
    
    if not clean_values or len(clean_values) < period:
        logger.warning(f"[EMA] {symbol} {context}: Insufficient data ({len(clean_values)}/{period})")
        return {
            "value": None,
            "confidence": 0.0,
            "data_points": len(clean_values),
            "required_points": period,
            "outliers_removed": sanitized["removed_outliers"],
            "invalid_removed": sanitized["removed_invalid"],
            "valid": False,
        }
    
    # Oblicz EMA
    k = 2 / (period + 1)
    e = sum(clean_values[:period]) / period
    for p in clean_values[period:]:
        e = p * k + e * (1 - k)
    
    # Confidence = ile punktów mamy / ile potrzebujemy
    confidence = min(1.0, len(clean_values) / period)
    
    return {
        "value": float(e),
        "confidence": confidence,
        "data_points": len(clean_values),
        "required_points": period,
        "outliers_removed": sanitized["removed_outliers"],
        "invalid_removed": sanitized["removed_invalid"],
        "valid": True,
    }


def rsi(values: List[float], period: int = 14, symbol: str = "", timeframe: str = "") -> Dict[str, Any]:
    """
    Oblicza RSI z quality metrics.
    Zwraca słownik z wartością, confidence, liczbą punktów danych.
    """
    context = f"RSI({period}) {timeframe}"
    sanitized = sanitize_values(values, symbol, context)
    clean_values = sanitized["values"]
    
    if len(clean_values) < period + 1:
        logger.warning(f"[RSI] {symbol} {context}: Insufficient data ({len(clean_values)}/{period + 1})")
        return {
            "value": None,
            "confidence": 0.0,
            "data_points": len(clean_values),
            "required_points": period + 1,
            "outliers_removed": sanitized["removed_outliers"],
            "invalid_removed": sanitized["removed_invalid"],
            "valid": False,
        }
    
    recent = clean_values[-(period + 1):]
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
        rsi_value = 100.0
    else:
        rs = avg_gain / avg_loss
        rsi_value = 100 - (100 / (1 + rs))
    
    confidence = min(1.0, len(clean_values) / (period + 1))
    
    return {
        "value": float(rsi_value),
        "confidence": confidence,
        "data_points": len(clean_values),
        "required_points": period + 1,
        "outliers_removed": sanitized["removed_outliers"],
        "invalid_removed": sanitized["removed_invalid"],
        "valid": True,
    }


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


def volume_spike_analysis(candles: List[Candle], period: int = 20, symbol: str = "", timeframe: str = "") -> Dict[str, Any]:
    """
    Analizuje wolumen pod kątem spike'ów (wybić wolumenowych).
    Zwraca informacje o ostatnim wolumenie vs średnia.
    """
    if len(candles) < period + 1:
        return {
            "current_volume": None,
            "avg_volume": None,
            "volume_ratio": None,
            "is_spike": False,
            "spike_strength": 0.0,
            "valid": False,
        }
    
    avg_vol = volume_avg(candles[:-1], period)  # średnia bez ostatniej świecy
    current_vol = candles[-1][5]
    
    if avg_vol is None or avg_vol == 0 or current_vol is None:
        return {
            "current_volume": current_vol,
            "avg_volume": avg_vol,
            "volume_ratio": None,
            "is_spike": False,
            "spike_strength": 0.0,
            "valid": False,
        }
    
    ratio = float(current_vol / avg_vol)
    is_spike = ratio >= 1.5  # spike = 150%+ średniej
    spike_strength = max(0.0, ratio - 1.0)  # 0.0 = normalny, 0.5+ = silny spike
    
    logger.debug(f"[VOLUME] {symbol} {timeframe}: current={current_vol:.0f}, avg={avg_vol:.0f}, ratio={ratio:.2f}x, spike={is_spike}")
    
    return {
        "current_volume": float(current_vol),
        "avg_volume": float(avg_vol),
        "volume_ratio": ratio,
        "is_spike": is_spike,
        "spike_strength": spike_strength,
        "valid": True,
    }


def breakout_detection(candles: List[Candle], lookback: int = 20, symbol: str = "", timeframe: str = "") -> Dict[str, Any]:
    """
    Wykrywa wybicie powyżej/poniżej zakresu high/low z ostatnich N świec.
    Zwraca informacje o breakout (kierunek, siła, cena).
    """
    if len(candles) < lookback + 1:
        return {
            "breakout_type": None,  # "bullish", "bearish", None
            "breakout_strength": 0.0,
            "range_high": None,
            "range_low": None,
            "current_close": None,
            "valid": False,
        }
    
    # Zakres z ostatnich N świec (bez bieżącej)
    range_candles = candles[-(lookback + 1):-1]
    range_high = max(c[2] for c in range_candles)  # highest high
    range_low = min(c[3] for c in range_candles)   # lowest low
    
    # Bieżąca świeca
    current = candles[-1]
    current_close = current[4]
    current_high = current[2]
    current_low = current[3]
    
    range_size = range_high - range_low
    if range_size == 0:
        return {
            "breakout_type": None,
            "breakout_strength": 0.0,
            "range_high": range_high,
            "range_low": range_low,
            "current_close": current_close,
            "valid": False,
        }
    
    breakout_type = None
    breakout_strength = 0.0
    
    # Bullish breakout: close powyżej range_high
    if current_close > range_high:
        breakout_type = "bullish"
        breakout_strength = (current_close - range_high) / range_size
    
    # Bearish breakout: close poniżej range_low
    elif current_close < range_low:
        breakout_type = "bearish"
        breakout_strength = (range_low - current_close) / range_size
    
    # Weak breakout: świeca wybiła ale close nie potwierdza
    elif current_high > range_high:
        breakout_type = "weak_bullish"
        breakout_strength = (current_high - range_high) / range_size * 0.5
    
    elif current_low < range_low:
        breakout_type = "weak_bearish"
        breakout_strength = (range_low - current_low) / range_size * 0.5
    
    logger.debug(f"[BREAKOUT] {symbol} {timeframe}: type={breakout_type}, strength={breakout_strength:.3f}, range=[{range_low:.2f}, {range_high:.2f}], close={current_close:.2f}")
    
    return {
        "breakout_type": breakout_type,
        "breakout_strength": float(breakout_strength),
        "range_high": float(range_high),
        "range_low": float(range_low),
        "current_close": float(current_close),
        "valid": True,
    }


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


def build_trend_context(closes_1h: List[float]) -> Dict[str, str]:
    """Trend context oparty tylko na 1h timeframe - ostatnie 2-8h"""
    return {
        "trend_1h_last_2h": _trend_direction_change(closes_1h, 2),
        "trend_1h_last_4h": _trend_direction_change(closes_1h, 4),
        "trend_1h_last_8h": _trend_direction_change(closes_1h, 8),
    }


# ===============================
# MARKET + INDYKATORY (dla AI)
# ===============================

def build_market_with_indicators(symbol: str, ignore_ttl: bool = False) -> Optional[Dict[str, Any]]:
    """
    Jednolity market, taki sam dla LIVE i BACKTEST.
    Używa tylko 1m, 5m, 15m, 1h (bez 4h) - opiera się na ostatnich 2h.
    """
    tfs = fetch_all_timeframes(symbol, ignore_ttl=ignore_ttl)
    if tfs is None:
        # stale market data when TTL respected
        logger.warning(f"Stale market data for {symbol} (one of timeframes missing/expired)")
        return None

    closes_1m = [c[4] for c in tfs["1m"]]
    closes_5m = [c[4] for c in tfs["5m"]]
    closes_15m = [c[4] for c in tfs["15m"]]
    closes_1h = [c[4] for c in tfs["1h"]]

    indicators = {
        "last_close_1m": closes_1m[-1] if closes_1m else None,
        "last_close_5m": closes_5m[-1] if closes_5m else None,
        "last_close_15m": closes_15m[-1] if closes_15m else None,
        "last_close_1h": closes_1h[-1] if closes_1h else None,
        "ema_20_1m": ema(closes_1m, 20, symbol, "1m"),
        "ema_50_1m": ema(closes_1m, 50, symbol, "1m"),
        "ema_20_5m": ema(closes_5m, 20, symbol, "5m"),
        "ema_50_5m": ema(closes_5m, 50, symbol, "5m"),
        "rsi_14_1m": rsi(closes_1m, 14, symbol, "1m"),
        "rsi_14_5m": rsi(closes_5m, 14, symbol, "5m"),
        "rsi_14_15m": rsi(closes_15m, 14, symbol, "15m"),
        "atr_14_15m": atr(tfs["15m"], 14),
        "atr_14_1h": atr(tfs["1h"], 14),
        "volume_avg_20_1m": volume_avg(tfs["1m"], 20),
        "volume_avg_20_5m": volume_avg(tfs["5m"], 20),
        
        # FILTRY WOLUMENU
        "volume_spike_1m": volume_spike_analysis(tfs["1m"], 20, symbol, "1m"),
        "volume_spike_5m": volume_spike_analysis(tfs["5m"], 20, symbol, "5m"),
        "volume_spike_15m": volume_spike_analysis(tfs["15m"], 20, symbol, "15m"),
        
        # FILTRY WYBIĆ
        "breakout_15m": breakout_detection(tfs["15m"], 20, symbol, "15m"),
        "breakout_1h": breakout_detection(tfs["1h"], 8, symbol, "1h"),
        "breakout_5m": breakout_detection(tfs["5m"], 30, symbol, "5m"),
    }

    trend_context = build_trend_context(closes_1h)

    # Optymalizacja payload'u: wysyłamy tylko ostatnie N świec z każdego TF
    # Zamiast wszystkich świec (18k+), wysyłamy tylko kontekst ostatnich 2h
    # 1m: 120 świec = 2h | 5m: 24 = 2h | 15m: 8 = 2h | 1h: 8 = 8h (dla trendu)
    limited_tfs = {
        "1m": tfs["1m"][-120:] if len(tfs["1m"]) >= 120 else tfs["1m"],
        "5m": tfs["5m"][-24:] if len(tfs["5m"]) >= 24 else tfs["5m"],
        "15m": tfs["15m"][-8:] if len(tfs["15m"]) >= 8 else tfs["15m"],
        "1h": tfs["1h"][-8:] if len(tfs["1h"]) >= 8 else tfs["1h"],
    }

    return {
        "symbol": symbol,
        "exchange": "Bybit",
        "timeframes": limited_tfs,
        "indicators": indicators,
        "trend_context": trend_context,
    }
