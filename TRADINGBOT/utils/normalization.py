# utils/normalization.py

import logging

logger = logging.getLogger("normalization")

# Znane symbole USDT perpetual na Bybit
VALID_BYBIT_SYMBOLS = {
    "BTC/USDT",
    "XRP/USDT",
    "SOL/USDT",
    "ETH/USDT",
    "BNB/USDT",
    "ADA/USDT",
    "DOGE/USDT",
    "DOT/USDT",
    "LINK/USDT",
    "XLM/USDT",
    "LTC/USDT",
    "BCH/USDT",
    "AVAX/USDT",
    "MATIC/USDT",
    "ARB/USDT",
    "OP/USDT",
    "NEAR/USDT",
    "APT/USDT",
    "FTM/USDT",
    "ATOM/USDT",
}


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
    
    symbol_upper = symbol.upper()
    is_valid = symbol_upper in VALID_BYBIT_SYMBOLS
    
    if not is_valid:
        logger.debug(f"Symbol {symbol} not in Bybit USDT perpetuals whitelist")
    
    return is_valid


def normalize_symbol(symbol_raw: str) -> str:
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

    # Jeśli już znormalizowany (contains "/"), tylko waliduj
    if "/" in symbol_raw:
        symbol_upper = symbol_raw.upper()
        if is_valid_bybit_symbol(symbol_upper):
            logger.debug(f"normalize_symbol: {symbol_raw} already normalized and valid")
            return symbol_upper
        else:
            logger.debug(f"normalize_symbol: {symbol_raw} invalid on Bybit")
            return None

    s = symbol_raw.upper().replace("PERP", "").replace(".P", "")

    mapping = {
        "BTCUSDT": "BTC/USDT",
        "XRPUSDT": "XRP/USDT",
        "SOLUSDT": "SOL/USDT",
        "ETHUSDT": "ETH/USDT",
        "BNBUSDT": "BNB/USDT",
        "ADAUSDT": "ADA/USDT",
        "DOGEUSDT": "DOGE/USDT",
        "DOTUSDT": "DOT/USDT",
        "LINKUSDT": "LINK/USDT",
        "XLMUSDT": "XLM/USDT",
        "LTCUSDT": "LTC/USDT",
        "BCHUSDT": "BCH/USDT",
        "AVAXUSDT": "AVAX/USDT",
        "MATICUSDT": "MATIC/USDT",
        "ARBUSDT": "ARB/USDT",
        "OPUSDT": "OP/USDT",
        "NEARUSDT": "NEAR/USDT",
        "APTUSDT": "APT/USDT",
        "FTMUSDT": "FTM/USDT",
        "ATOMUSDT": "ATOM/USDT",
    }

    if s in mapping:
        normalized = mapping[s]
    elif s.endswith("USDT"):
        normalized = f"{s[:-4]}/USDT"
    else:
        logger.debug(f"normalize_symbol: Could not parse {symbol_raw}")
        return None

    # Waliduj czy symbol istnieje na Bybit
    if not is_valid_bybit_symbol(normalized):
        logger.debug(f"normalize_symbol: {normalized} not available on Bybit")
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
