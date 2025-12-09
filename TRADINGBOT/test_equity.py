import logging
from logging_config import setup_logging
from account_info import fetch_total_equity_usdt

setup_logging()
logger = logging.getLogger(__name__)

if __name__ == "__main__":
    equity = fetch_total_equity_usdt()
    logger.info(f"Equity USDT: {equity}")
