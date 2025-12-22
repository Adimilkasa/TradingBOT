import os
import time
import logging
from typing import Any
from pathlib import Path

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

# Optional: load local workspace .env for runtime knobs (risk/margin sizing).
# This keeps secrets in the secret .env but allows easy tuning per workspace.
try:
    local_env_path = Path(__file__).resolve().parent / ".env"
    if local_env_path.exists():
        load_dotenv(dotenv_path=local_env_path, override=True)
except Exception:
    pass

BYBIT_API_KEY: str = os.getenv("BYBIT_API_KEY") or ""
BYBIT_API_SECRET: str = os.getenv("BYBIT_API_SECRET") or ""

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
        # Important: restrict markets to linear (USDT perpetual) to avoid
        # slow/fragile option market loading in ccxt.fetch_markets().
        "options": {
            "defaultType": "swap",
            "fetchMarkets": {"types": ["linear"]},
        },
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

            # ccxt balance shape differs by exchange/account type.
            # Common patterns:
            # - balance["total"]["USDT"]
            # - balance["USDT"]["total"]
            total = 0.0
            try:
                total = (
                    (balance.get("total", {}) or {}).get("USDT")
                    or (balance.get("USDT", {}) or {}).get("total")
                    or 0.0
                )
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

    return 0.0


def fetch_usdt_balance_snapshot() -> dict:
    """Return a compact USDT balance snapshot from Bybit via ccxt.

    This helps distinguish:
    - total equity (can include unrealized PnL)
    - free/available balance (usable margin)
    - used/reserved (margin locked)
    """

    exchange = create_bybit_client()
    balance = exchange.fetch_balance()

    def _pick(mapping: Any, key: str) -> float:
        try:
            if isinstance(mapping, dict) and key in mapping and mapping[key] is not None:
                return float(mapping[key])
        except Exception:
            return 0.0
        return 0.0

    total = _pick(balance.get("total", {}), "USDT")
    free = _pick(balance.get("free", {}), "USDT")
    used = _pick(balance.get("used", {}), "USDT")

    # Fallback to per-currency dict if available.
    if (total == 0.0 and free == 0.0 and used == 0.0) and isinstance(balance, dict):
        usdt = balance.get("USDT", {})
        total = float(_pick(usdt, "total") or 0.0)
        free = float(_pick(usdt, "free") or 0.0)
        used = float(_pick(usdt, "used") or 0.0)

    return {
        "currency": "USDT",
        "total": total,
        "free": free,
        "used": used,
    }
