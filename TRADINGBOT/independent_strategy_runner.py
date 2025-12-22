r"""
Niezalezny runner dla strategii TREND_BREAKER.
- Brak zaleznosci od Kameleon (osobny plik, logger, config).
- Tylko loguje sygnaly (brak egzekucji zlecen) – bezpieczny start w nowym terminalu.
- Mozesz uruchomic:  .venv\Scripts\python.exe independent_strategy_runner.py
"""
import logging
import time
from datetime import datetime
from typing import Dict, List

from account_info import create_bybit_client
from strategies.independent_trend import TrendBreakerStrategy

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("trend_runner")

# Konfiguracja symboli dla TREND_BREAKER (mozna zmienic wg potrzeb)
CONFIG = {
    "timeframe": "5m",
    "symbols": [
        "BOBBOBUSDT",
        "NIGHTUSDT",
        "JELLYJELLYUSDT",
        "BEATUSDT",
        "CYSUSDT",
        "USUSDT",
        "LIGHTUSDT",
        "ALLOUSDT",
    ],
    "fetch_limit": 300,
    "sleep_sec": 60,  # sprawdzaj co minute, niezaleznie od 5m – dopasuj wg potrzeby
}


def fetch_candles(exchange, symbol: str, timeframe: str, limit: int) -> List[Dict]:
    raw = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    candles: List[Dict] = []
    for ts, o, h, l, c, v in raw:
        candles.append({"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": v})
    return candles


def main():
    exchange = create_bybit_client()
    strategy = TrendBreakerStrategy(timeframe=CONFIG["timeframe"])

    logger.info("TREND_BREAKER runner startuje (sygnaly only, bez zlecen)")
    while True:
        for sym in CONFIG["symbols"]:
            try:
                candles = fetch_candles(exchange, sym, CONFIG["timeframe"], CONFIG["fetch_limit"])
                data = {CONFIG["timeframe"]: candles}
                context: Dict = {}

                for direction in ("LONG", "SHORT"):
                    analysis = strategy.analyze(sym, direction, data, context)
                    if analysis.get("should_trade"):
                        logger.info(
                            f"[{sym}][{direction}] ✅ sygnal | entry={analysis['entry_price']:.6f} "
                            f"SL={analysis['stop_loss']:.6f} tp={analysis['tp_params']['price']:.6f} "
                            f"conf={analysis['confidence']:.2f}"
                        )
                    else:
                        logger.debug(f"[{sym}][{direction}] brak sygnalu: {analysis.get('reasoning')}")
            except Exception as e:
                logger.error(f"[{sym}] Blad pobierania/analizy: {e}")

        # dopasuj do rytmu 5m; obecnie co minute
        time.sleep(CONFIG["sleep_sec"])


if __name__ == "__main__":
    main()
