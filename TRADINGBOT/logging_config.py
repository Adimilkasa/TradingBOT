# logging_config.py
"""
Centralna konfiguracja logowania dla całego projektu TRADINGBOT.

Tworzy katalog logs/, ustawia handler plikowy z rotacją,
i zapewnia spójny format logów dla wszystkich modułów.
"""

import logging
import os
from logging.handlers import RotatingFileHandler
from datetime import datetime

LOG_DIR = "logs"
LOG_FILE = "tradingbot.log"


def _log_level_from_env(default: int = logging.INFO) -> int:
    """Return log level from TRADINGBOT_LOG_LEVEL env var.

    Examples: DEBUG, INFO, WARNING, ERROR, CRITICAL
    """
    raw = (os.getenv("TRADINGBOT_LOG_LEVEL") or "").strip().upper()
    if not raw:
        return int(default)
    level = logging.getLevelName(raw)
    if isinstance(level, int):
        return int(level)
    # Fallback for numeric values
    try:
        return int(raw)
    except Exception:
        return int(default)


def setup_logging():
    """
    Konfiguracja globalnego logowania dla całego projektu TRADINGBOT.
    - Tworzy katalog logs/ jeśli nie istnieje
    - Ustawia handler plikowy z rotacją
    - Dodaje prosty handler na konsolę
    """
    os.makedirs(LOG_DIR, exist_ok=True)
    log_path = os.path.join(LOG_DIR, LOG_FILE)

    # Useful for backtests/tools on Windows where another process may keep the
    # log file open (RotatingFileHandler rollover can fail with WinError 32).
    disable_file_logging = os.getenv("TRADINGBOT_DISABLE_FILE_LOGGING") == "1"

    # Jeśli logger root ma już handlery, nie konfiguruj drugi raz
    if logging.getLogger().handlers:
        return

    effective_level = _log_level_from_env(logging.INFO)

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = None
    if not disable_file_logging:
        # Plik z rotacją – żeby log nie urósł do 10 GB
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,   # 5 MB
            backupCount=5,              # trzymaj ostatnie 5 plików
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(effective_level)

    # Konsola – do dev/debug
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(effective_level)

    root_logger = logging.getLogger()
    root_logger.setLevel(effective_level)
    if file_handler is not None:
        root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)


def setup_market_commentary_logger():
    """
    Konfiguracja osobnego loggera dla human-readable market commentary.
    
    Tworzy osobny plik: logs/market_commentary_YYYYMMDD.log
    Format: Bez timestamp prefix - czytelniejszy dla człowieka
    Encoding: UTF-8 (emoji support)
    
    Użycie:
        from logging_config import setup_market_commentary_logger
        commentary_logger = setup_market_commentary_logger()
        commentary_logger.info("📊 [BTCUSDT] Market analysis...")
    
    Returns:
        logging.Logger: Logger z nazwą 'market_commentary'
    """
    os.makedirs(LOG_DIR, exist_ok=True)

    if os.getenv("TRADINGBOT_DISABLE_FILE_LOGGING") == "1":
        # Return a no-op logger (no handlers) in backtest/tool runs.
        commentary_logger = logging.getLogger("market_commentary")
        commentary_logger.handlers = []
        commentary_logger.propagate = False
        commentary_logger.disabled = True
        return commentary_logger
    
    # Nazwa pliku z datą: market_commentary_20251208.log
    date_str = datetime.now().strftime("%Y%m%d")
    commentary_log_path = os.path.join(LOG_DIR, f"market_commentary_{date_str}.log")
    
    # Pobierz lub stwórz logger
    commentary_logger = logging.getLogger("market_commentary")
    
    # Jeśli już skonfigurowany, nie dodawaj duplikatów
    if commentary_logger.handlers:
        return commentary_logger
    
    commentary_logger.setLevel(logging.INFO)
    commentary_logger.propagate = False  # Nie propaguj do root loggera
    
    # Formatter bez timestamp - czysty output dla człowieka
    clean_formatter = logging.Formatter(
        fmt="%(message)s",  # Tylko message, bez timestamp/level
    )
    
    # File handler
    commentary_file_handler = RotatingFileHandler(
        commentary_log_path,
        maxBytes=10 * 1024 * 1024,  # 10 MB (więcej miejsca na detailed commentary)
        backupCount=3,
        encoding="utf-8",  # UTF-8 dla emoji
    )
    commentary_file_handler.setFormatter(clean_formatter)
    commentary_file_handler.setLevel(logging.INFO)
    
    commentary_logger.addHandler(commentary_file_handler)
    
    # Log startup message
    commentary_logger.info("\n" + "="*70)
    commentary_logger.info("🚀 TRADINGBOT - MARKET COMMENTARY LOG")
    commentary_logger.info(f"📅 Session started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    commentary_logger.info("="*70 + "\n")
    
    return commentary_logger
