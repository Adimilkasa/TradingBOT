# ai_payload.py

"""
Budowanie payloadu dla modułu AI.
Ujednolicona wersja: używa wyłącznie:
- utils.normalization
- utils.candles.build_market_with_indicators
"""

import time
from typing import Dict, Any, Optional

from utils.normalization import normalize_symbol, normalize_timeframe
from utils.candles import build_market_with_indicators

from account_info import fetch_total_equity_usdt, fetch_usdt_balance_snapshot


# =========================================================
#  KONTEKST POZYCJI (placeholder – rozbudujemy później)
# =========================================================

def build_position_context() -> dict:
    """
    Konstrukcja kontekstu pozycji.
    Na razie wersja minimalna – rozszerzymy później:
      - aktywne pozycje,
      - ostatnie trady,
      - licznik strat itp.
    """
    return {
        "has_open_position": False,
        "open_position": None,
        "trades_today": 0,
        "recent_losses": 0,
    }


# =========================================================
#  PROFIL KAPITAŁU
# =========================================================

def build_capital_profile() -> dict:
    """
    Podstawowy profil kapitału.
    - pobiera equity z Bybit
    - ustawia limity ryzyka
    """
    equity = 0.0
    available_usdt = 0.0
    try:
        snap = fetch_usdt_balance_snapshot()
        equity = float(snap.get("total") or 0.0)
        available_usdt = float(snap.get("free") or 0.0)
    except Exception:
        # Fallback: older behavior
        try:
            equity = fetch_total_equity_usdt()
        except Exception:
            equity = 1000.0
        available_usdt = float(equity)

    return {
        "balance_total": equity,
        "total_equity": equity,
        "available_usdt": available_usdt,
        "risk_mode": "normal",

        # Bucket – ważne dla trade_planner
        "max_risk_per_trade_pct": 0.02,  # 2% całego equity

        # Podział stylów:
        "scalping_bucket_pct": 0.30,   # TF 1m – 5m
        "intra_bucket_pct": 0.30,      # TF 15m – 30m
        "swing_bucket_pct": 0.40,      # TF 1h – 4h
    }


# =========================================================
#  GŁÓWNA FUNKCJA – PAYLOAD DLA AI
# =========================================================

def build_ai_payload(symbol: str,
                     direction: str = "LONG",
                     timeframe: str = "5m") -> Optional[Dict[str, Any]]:
    """
    Tworzy spójny payload dla modułu AI.
    - normalizuje symbol i TF
    - buduje market (świece, wskaźniki, trend_context)
    - buduje profil kapitału
    - buduje kontekst pozycji
    """

    # Normalizacja symboli
    symbol_ccxt = normalize_symbol(symbol)
    if not symbol_ccxt:
        return None
    timeframe_norm = normalize_timeframe(timeframe)
    direction = direction.upper()

    # Market (świece, wskaźniki, trend_context)
    market = build_market_with_indicators(symbol_ccxt)
    if market is None:
        # stale market data (TTL expired) — caller should handle ignored signal
        return None

    # Kapitał
    capital_profile = build_capital_profile()

    # Kontekst pozycji
    position_context = build_position_context()

    # Ostateczny payload
    payload = {
        "timestamp": int(time.time() * 1000),
        "symbol": symbol_ccxt,

        "signal": {
            "direction": direction,
            "timeframe": timeframe_norm,
        },

        "market": market,
        "capital_profile": capital_profile,
        "position_context": position_context,
    }

    return payload
