import os
import ccxt


def create_bybit_client():
    """
    Tworzy klienta Bybit.
    Klucze pobierane z:
      - BYBIT_API_KEY
      - BYBIT_API_SECRET
    w zmiennych środowiskowych / .env.
    """

    api_key = os.getenv("BYBIT_API_KEY")
    secret = os.getenv("BYBIT_API_SECRET")

    if not api_key or not secret:
        raise RuntimeError(
            "Brak kluczy BYBIT_API_KEY / BYBIT_API_SECRET "
            "(ustaw je w pliku .env lub w zmiennych środowiskowych systemu)."
        )

    exchange = ccxt.bybit({
        "apiKey": api_key,
        "secret": secret,
        "enableRateLimit": True,
        "options": {
            "defaultType": "swap",  # kontrakty perpetual USDT
        },
    })
    return exchange


def fetch_total_equity_usdt() -> float:
    """
    Pobiera całkowity equity w USDT z Bybit (kontrakty USDT).
    Zwraca float (0.0 przy błędzie).
    """
    try:
        exchange = create_bybit_client()
    except Exception as e:
        print(f"[account_info] Błąd tworzenia klienta Bybit: {e}")
        return 0.0

    try:
        balance = exchange.fetch_balance()
    except Exception as e:
        print(f"[account_info] Błąd fetch_balance(): {e}")
        return 0.0

    total = 0.0
    try:
        total = balance.get("total", {}).get("USDT", 0.0)
    except Exception:
        total = 0.0

    try:
        return float(total or 0.0)
    except Exception:
        return 0.0
