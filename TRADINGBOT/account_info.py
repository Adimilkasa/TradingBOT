import os
import time
import logging

import ccxt
from dotenv import load_dotenv
from logging_config import setup_logging

# ----------------------------------------------------
# Konfiguracja logowania
# ----------------------------------------------------
setup_logging()
logger = logging.getLogger(__name__)

# ----------------------------------------------------
# Wczytanie pliku .env z kluczami Bybit
# ----------------------------------------------------
# Uwaga: używamy dokładnie tej ścieżki, którą podałeś:
# C:\Users\mm\Documents\secret\.env
load_dotenv(r"C:\Users\mm\Documents\secret\.env")
# alternatywnie (to samo):
# load_dotenv("C:\\Users\\mm\\Documents\\secret\\.env")

BYBIT_API_KEY = os.getenv("BYBIT_API_KEY")
BYBIT_API_SECRET = os.getenv("BYBIT_API_SECRET")

if not BYBIT_API_KEY or not BYBIT_API_SECRET:
    raise RuntimeError(
        "Brak kluczy BYBIT_API_KEY / BYBIT_API_SECRET "
        "(ustaw je w pliku .env lub w zmiennych środowiskowych systemu)."
    )

# Jeśli chcesz, możesz sobie kontrolnie odkomentować:
# print("Klucz API wczytany OK (nie pokazuję całości):", BYBIT_API_KEY[:4] + "...")


# ----------------------------------------------------
# Tworzenie klienta Bybit (ccxt)
# ----------------------------------------------------
def create_bybit_client():
    """
    Tworzy i zwraca obiekt giełdy Bybit z kluczami z .env.
    """
    exchange = ccxt.bybit({
        "apiKey": BYBIT_API_KEY,
        "secret": BYBIT_API_SECRET,
        "enableRateLimit": True,
        "timeout": 5000,  # 5 second timeout for API calls
    })
    return exchange


# ----------------------------------------------------
# Pobieranie całkowitego equity w USDT
# ----------------------------------------------------
def fetch_total_equity_usdt() -> float:
    """
    Pobiera całkowity equity w USDT z Bybit (kontrakty USDT).
    Zwraca float (0.0 przy błędzie).
    """
    max_retries = 3
    backoff_base = 1.0

    try:
        # Sprawdź, czy klient się tworzy poprawnie
        create_bybit_client()
    except Exception as e:
        logger.error(f"[account_info] Błąd tworzenia klienta Bybit: {e}")
        return 0.0

    for attempt in range(1, max_retries + 1):
        try:
            exchange = create_bybit_client()
            balance = exchange.fetch_balance()

            # Struktura balansu w ccxt: balance["total"]["USDT"]
            total = 0.0
            try:
                total = balance.get("total", {}).get("USDT", 0.0)
            except Exception:
                total = 0.0

            return float(total or 0.0)

        except Exception as e:
            wait = backoff_base * (2 ** (attempt - 1))
            logger.warning(
                f"[account_info] fetch_balance attempt {attempt}/{max_retries} "
                f"failed: {e}. Retrying in {wait}s..."
            )
            if attempt < max_retries:
                time.sleep(wait)
            else:
                logger.error("[account_info] All attempts to fetch balance failed. Returning 0.0")
                return 0.0
