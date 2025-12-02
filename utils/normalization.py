# utils/normalization.py

def normalize_symbol(symbol_raw: str) -> str:
    """
    Normalizuje symbole z TradingView / alertów.
    Przykłady:
    - BTCUSDT.P → BTC/USDT
    - XRPUSDT   → XRP/USDT
    """
    if not symbol_raw:
        return ""

    s = symbol_raw.upper().replace("PERP", "").replace(".P", "")

    mapping = {
        "BTCUSDT": "BTC/USDT",
        "XRPUSDT": "XRP/USDT",
        "SOLUSDT": "SOL/USDT",
    }

    if s in mapping:
        return mapping[s]

    if s.endswith("USDT"):
        return f"{s[:-4]}/USDT"

    return s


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
