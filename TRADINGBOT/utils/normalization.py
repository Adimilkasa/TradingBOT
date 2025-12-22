# utils/normalization.py

import logging
import re

logger = logging.getLogger("normalization")

_CCXT_USDT_SUFFIX_RE = re.compile(r"^(?P<base>[A-Z0-9]+)/USDT(?::USDT)?$")


def is_valid_bybit_symbol(symbol: str) -> bool:
    """
    Sprawdza czy symbol istnieje na Bybit USDT perpetuals.
    
    Args:
        symbol: Symbol w formacie CCXT (np. BTC/USDT)
    
    Returns:
        True jeśli symbol jest dostępny, False w przeciwnym razie
    """
    if not symbol:
        return False
    
    # Gatekeeper universe comes from Bybit REST, so it may include many symbols.
    # Be permissive here: accept any BASE/USDT (and CCXT Bybit linear suffix BASE/USDT:USDT).
    # If you need strict validation, do it against Bybit REST tickers/markets, not a hardcoded list.
    symbol_upper = symbol.upper().strip()
    if _CCXT_USDT_SUFFIX_RE.match(symbol_upper):
        return True
    logger.debug(f"Symbol {symbol} failed basic Bybit USDT perp format validation")
    return False


def normalize_symbol(symbol_raw: str):
    """
    Normalizuje symbole z TradingView / alertów i waliduje vs Bybit.
    Przykłady:
    - BTCUSDT.P → BTC/USDT (jeśli valid)
    - XRPUSDT   → XRP/USDT (jeśli valid)
    - BTC/USDT  → BTC/USDT (already normalized)
    - INVALID   → None (nie znaleziony na Bybit)
    
    Returns:
        Znormalizowany symbol (BTC/USDT) lub None jeśli nie valid
    """
    if not symbol_raw:
        logger.debug("normalize_symbol: empty symbol")
        return None

    # Jeśli wygląda jak CCXT symbol: BASE/USDT albo BASE/USDT:USDT (Bybit linear)
    if "/" in symbol_raw:
        symbol_upper = symbol_raw.upper().strip()
        # Normalize Bybit CCXT linear suffix
        if symbol_upper.endswith(":USDT"):
            symbol_upper = symbol_upper.split(":", 1)[0]
        if is_valid_bybit_symbol(symbol_upper):
            logger.debug(f"normalize_symbol: {symbol_raw} already normalized")
            return symbol_upper
        logger.debug(f"normalize_symbol: {symbol_raw} invalid format")
        return None

    s = symbol_raw.upper().strip().replace("PERP", "").replace(".P", "")

    # Keep a small mapping for a few known legacy aliases, but default to BASE/USDT.
    mapping = {
        "BTCUSDT": "BTC/USDT",
        "ETHUSDT": "ETH/USDT",
    }

    if s in mapping:
        normalized = mapping[s]
    elif s.endswith("USDT"):
        normalized = f"{s[:-4]}/USDT"
    else:
        logger.debug(f"normalize_symbol: Could not parse {symbol_raw}")
        return None

    # Basic format validation only.
    if not is_valid_bybit_symbol(normalized):
        logger.debug(f"normalize_symbol: {normalized} invalid format")
        return None
    
    logger.debug(f"normalize_symbol: {symbol_raw} → {normalized} (valid on Bybit)")
    return normalized


def normalize_timeframe(tf_raw: str) -> str:
    """
    Normalizuje TF z TradingView do standardowego formatu:
    1 → 1m
    5 → 5m
    60 → 1h
    240 → 4h
    """
    s = str(tf_raw).strip()

    tf_map = {
        "1": "1m",
        "5": "5m",
        "15": "15m",
        "60": "1h",
        "240": "4h",
        "1m": "1m",
        "5m": "5m",
        "15m": "15m",
        "1h": "1h",
        "4h": "4h",
    }

    return tf_map.get(s, s)
