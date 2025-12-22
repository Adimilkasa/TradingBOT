"""
TradingView screenshot automation for Vision/AI pipeline.
- Logs in with TV credentials (env vars) or reuses saved cookies, loads chart per symbol/timeframe, saves PNGs to screenshots/.
- Supports manual login (e.g., Google SSO): run with TV_HEADLESS=0, log in once, cookies are persisted for next runs.
- Requires: selenium >= 4.6 (Selenium Manager auto-downloads ChromeDriver), Google Chrome installed.
- Env vars: TV_EMAIL, TV_PASSWORD (optional), TV_HEADLESS=1 (optional), TV_SCREENSHOTS_DIR (optional), TV_COOKIES_FILE (optional).
- Symbols/timeframes: adjust SYMBOLS and TIMEFRAMES lists below.
"""

import os
import time
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import List

from selenium import webdriver
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("tv_screenshot")

# === CONFIG ===
# Pełna lista 15 symboli
SYMBOLS: List[str] = [
    "DOGEUSDT",
    "BEATUSDT",
    "BTCUSDT",
]
# TradingView intervals: 1D, 15, 5, etc.
TIMEFRAMES: List[str] = [
    "1D",
    "15",
]
EXCHANGE = "BINANCE"  # Adjust if you want other venue tickers
OUTPUT_DIR = Path(os.getenv("TV_SCREENSHOTS_DIR", "screenshots"))
HEADLESS = os.getenv("TV_HEADLESS", "1") != "0"
PREFERRED_BROWSER = os.getenv("TV_BROWSER", "edge").strip().lower()  # edge|chrome
DRIVER_PER_SHOT = os.getenv("TV_DRIVER_PER_SHOT", "1") != "0"  # safer: new driver per screenshot
TV_EMAIL = os.getenv("TV_EMAIL")
TV_PASSWORD = os.getenv("TV_PASSWORD")
COOKIES_FILE = Path(os.getenv("TV_COOKIES_FILE", "tv_cookies.json"))
USER_DATA_DIR = os.getenv("TV_USER_DATA_DIR")  # e.g. C:\\Users\\mm\\AppData\\Local\\Google\\Chrome\\User Data
PROFILE_DIR = os.getenv("TV_PROFILE_DIR")  # e.g. "Default" or "Profile 1"

LOGIN_URLS = [
    "https://www.tradingview.com/#signin",
    "https://www.tradingview.com/accounts/signin/",
]


def _apply_common_options(opts) -> None:
    if HEADLESS:
        # "new" headless is preferred on modern Chromium.
        opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1600,900")
    opts.add_argument("--disable-notifications")
    opts.add_argument("--disable-infobars")
    opts.add_argument("--start-maximized")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--remote-debugging-port=0")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--disable-features=IsolateOrigins,site-per-process")
    # Pretend to be a regular browser
    opts.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    # Optional: reuse existing browser profile (works for Chromium-based browsers)
    if USER_DATA_DIR:
        opts.add_argument(f"--user-data-dir={USER_DATA_DIR}")
    if PROFILE_DIR:
        opts.add_argument(f"--profile-directory={PROFILE_DIR}")


def create_driver() -> webdriver.Remote:
    """Create a WebDriver.

    Default tries Edge first, then falls back to Chrome (helps when Edge WebDriver is unstable).
    Override with env var TV_BROWSER=chrome|edge.
    """
    errors = []

    def _try_edge():
        opts = EdgeOptions()
        _apply_common_options(opts)
        logger.info("Starting WebDriver: Edge")
        return webdriver.Edge(options=opts)

    def _try_chrome():
        opts = ChromeOptions()
        _apply_common_options(opts)
        logger.info("Starting WebDriver: Chrome")
        return webdriver.Chrome(options=opts)

    candidates = [_try_edge, _try_chrome]
    if PREFERRED_BROWSER == "chrome":
        candidates = [_try_chrome, _try_edge]

    for fn in candidates:
        try:
            return fn()
        except Exception as e:
            errors.append(str(e))
            logger.warning(f"WebDriver init failed: {e}")

    raise RuntimeError("Failed to start WebDriver. Errors: " + " | ".join(errors))

def try_click_cookies(driver):
    selectors = [
        "button[data-name='accept-privacy-policy']",
        "button[data-name='agree']",
        "button[aria-label='Accept all']",
    ]
    for sel in selectors:
        try:
            WebDriverWait(driver, 5).until(EC.element_to_be_clickable((By.CSS_SELECTOR, sel))).click()
            logger.info("Cookie banner dismissed")
            return
        except Exception:
            continue


def load_cookies(driver):
    if not COOKIES_FILE.exists():
        return False
    try:
        driver.get("https://www.tradingview.com")
        cookies = json.loads(COOKIES_FILE.read_text())
        for c in cookies:
            driver.add_cookie(c)
        driver.refresh()
        logger.info(f"Loaded cookies from {COOKIES_FILE}")
        return True
    except Exception as e:
        logger.warning(f"Failed to load cookies: {e}")
        return False


def save_cookies(driver):
    try:
        cookies = driver.get_cookies()
        COOKIES_FILE.write_text(json.dumps(cookies))
        logger.info(f"Saved cookies to {COOKIES_FILE}")
    except Exception as e:
        logger.warning(f"Failed to save cookies: {e}")


def login(driver):
    # 1) Try cookies first
    if load_cookies(driver):
        return

    # 2) Try email/password if provided
    if TV_EMAIL and TV_PASSWORD:
        for url in LOGIN_URLS:
            driver.get(url)
            try_click_cookies(driver)
            try:
                email_input = WebDriverWait(driver, 15).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "input[type='email']"))
                )
                password_input = driver.find_element(By.CSS_SELECTOR, "input[type='password']")
                email_input.clear()
                email_input.send_keys(TV_EMAIL)
                password_input.clear()
                password_input.send_keys(TV_PASSWORD)
                submit_btn = driver.find_element(By.CSS_SELECTOR, "button[type='submit']")
                submit_btn.click()
                WebDriverWait(driver, 20).until(lambda d: "signin" not in d.current_url)
                logger.info("Logged in to TradingView (email/password)")
                save_cookies(driver)
                return
            except Exception as e:
                logger.warning(f"Login attempt failed on {url}: {e}")
                continue

    # 3) Manual login path (for Google SSO or 2FA)
    logger.info("Manual login required (e.g., Google SSO). Opened TradingView login page.")
    if HEADLESS:
        raise RuntimeError("Manual login needs TV_HEADLESS=0. Set TV_HEADLESS=0 and rerun.")
    driver.get(LOGIN_URLS[0])
    try_click_cookies(driver)
    input("Complete login in the browser window, then press Enter here...")
    save_cookies(driver)
    logger.info("Manual login completed; cookies saved.")


def capture_chart(driver, symbol: str, interval: str):
    # Build TradingView chart URL (using EXCHANGE prefix)
    chart_symbol = f"{EXCHANGE}:{symbol}"
    url = f"https://www.tradingview.com/chart/?symbol={chart_symbol}&interval={interval}"
    logger.info(f"Loading chart {chart_symbol} @ {interval}")
    driver.get(url)
    try_click_cookies(driver)

    # Wait for the main chart area to load (multiple selectors to avoid layout changes)
    selectors = [
        "canvas.chart-markup-table",
        "table.chart-markup-table",
        "div[data-name='chart-area']",
        "div[data-name='pane'] canvas",
    ]
    found = False
    start_ts = time.time()
    for sel in selectors:
        try:
            WebDriverWait(driver, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, sel))
            )
            found = True
            break
        except Exception:
            # jeśli przekroczymy 30s, przerwij i idź dalej
            if time.time() - start_ts > 30:
                break
            continue
    if not found:
        logger.warning(f"Chart selector not found for {symbol} {interval}, taking fallback screenshot after wait")
        time.sleep(5)

    time.sleep(2)  # extra settle time for indicators/labels

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    # Map interval to filename-friendly tf label for Vision search
    interval_upper = interval.upper()
    if interval_upper in ("1D", "D"):
        tf_label = "daily"
    elif interval_upper in ("4H", "240"):
        tf_label = "4h"
    elif interval_upper in ("15", "15M"):
        tf_label = "15m"
    elif interval_upper in ("5", "5M"):
        tf_label = "5m"
    else:
        tf_label = interval.lower()

    filename = OUTPUT_DIR / f"{symbol}_{tf_label}_{ts}.png"
    driver.save_screenshot(str(filename))
    logger.info(f"Saved screenshot: {filename}")


def main():
    if DRIVER_PER_SHOT:
        logger.info("TV_DRIVER_PER_SHOT=1 -> using fresh WebDriver per screenshot")
        for symbol in SYMBOLS:
            for tf in TIMEFRAMES:
                driver = None
                try:
                    driver = create_driver()
                    login(driver)
                    capture_chart(driver, symbol, tf)
                except Exception as e:
                    logger.warning(f"Skipping {symbol} {tf} due to error: {e}")
                finally:
                    try:
                        if driver:
                            driver.quit()
                    except Exception:
                        pass
                time.sleep(1.0)
        return

    driver = create_driver()
    try:
        login(driver)
        for symbol in SYMBOLS:
            for tf in TIMEFRAMES:
                try:
                    capture_chart(driver, symbol, tf)
                except Exception as e:
                    logger.warning(f"Skipping {symbol} {tf} due to error: {e}")
                time.sleep(1.0)  # small gap between captures
    finally:
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
