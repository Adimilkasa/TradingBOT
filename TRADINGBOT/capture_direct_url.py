"""One-off capture of a TradingView chart by full URL.
Set TV_DIRECT_URL to the chart URL; TV_DIRECT_OUT for output path; TV_HEADLESS=0 to see the window.
Optional: TV_USER_DATA_DIR + TV_PROFILE_DIR to reuse a logged-in Edge profile.
"""
import os
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

URL = os.getenv("TV_DIRECT_URL", "https://www.tradingview.com/chart/udYXz9DL/")
OUTPUT = Path(os.getenv("TV_DIRECT_OUT", "screenshots/BOBBOBUSDT_5m_from_url.png"))
HEADLESS = os.getenv("TV_HEADLESS", "1") != "0"
USER_DATA_DIR = os.getenv("TV_USER_DATA_DIR")
PROFILE_DIR = os.getenv("TV_PROFILE_DIR")
BROWSER = os.getenv("TV_BROWSER", "edge").lower()  # edge | chrome
DEBUG_ADDRESS = os.getenv("TV_DEBUG_ADDRESS")  # e.g. "127.0.0.1:9222" to attach to existing Chrome


def build_driver():
    if BROWSER == "chrome":
        opts = ChromeOptions()
    else:
        opts = EdgeOptions()

    # When attaching to an existing browser via debuggerAddress, skip headless/profile flags.
    attach_debug = bool(DEBUG_ADDRESS) and BROWSER == "chrome"

    if HEADLESS and not attach_debug:
        opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1600,900")
    opts.add_argument("--disable-notifications")
    opts.add_argument("--disable-infobars")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--remote-debugging-port=0")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--disable-features=IsolateOrigins,site-per-process")
    opts.add_argument("--disable-gpu")
    opts.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    if not attach_debug:
        if USER_DATA_DIR:
            opts.add_argument(f"--user-data-dir={USER_DATA_DIR}")
        if PROFILE_DIR:
            opts.add_argument(f"--profile-directory={PROFILE_DIR}")

    if attach_debug:
        opts.add_experimental_option("debuggerAddress", DEBUG_ADDRESS)

    if BROWSER == "chrome":
        return webdriver.Chrome(options=opts)
    return webdriver.Edge(options=opts)


def main():
    driver = build_driver()
    try:
        driver.get(URL)
        # Cookie consent
        for sel in [
            "button[data-name='accept-privacy-policy']",
            "button[data-name='agree']",
            "button[aria-label='Accept all']",
        ]:
            try:
                WebDriverWait(driver, 6).until(EC.element_to_be_clickable((By.CSS_SELECTOR, sel))).click()
                break
            except Exception:
                pass

        selectors = [
            "canvas.chart-markup-table",
            "table.chart-markup-table",
            "div[data-name='chart-area']",
            "div[data-name='pane'] canvas",
        ]
        start = time.time()
        for sel in selectors:
            try:
                WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.CSS_SELECTOR, sel)))
                break
            except Exception:
                if time.time() - start > 30:
                    break
                continue
        time.sleep(3)
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        driver.save_screenshot(str(OUTPUT))
        print(f"Saved {OUTPUT.resolve()}")
    finally:
        driver.quit()


if __name__ == "__main__":
    main()
