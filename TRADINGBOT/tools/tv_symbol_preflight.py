r"""TradingView symbol preflight (Chrome debugger attach).

Goal:
- Validate that TradingView accepts a list of symbols BEFORE capture/collage.
- If TradingView shows 'Invalid symbol', return a machine-readable list.

Hard rule (system): for Bybit USDT perpetuals, use:
  TV_EXCHANGE=BYBIT
  TV_SYMBOLS=BTCUSDT.P,SUIUSDT.P,...

Env:
- TV_DEBUG_ADDRESS (default: 127.0.0.1:9222)
- TV_EXCHANGE (default: BYBIT)
- TV_SYMBOLS (required)
- TV_PREFLIGHT_INTERVAL (default: 15)
- TV_PREFLIGHT_POST_LOAD_SLEEP_SECONDS (default: 3)

Exit codes:
- 0: all symbols valid
- 3: at least one invalid symbol
- 2: other failure (cannot attach to chrome etc)

"""

from __future__ import annotations

import json
import os
import time
from typing import List

from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


DEBUG_ADDRESS = os.getenv("TV_DEBUG_ADDRESS", "127.0.0.1:9222")
EXCHANGE = os.getenv("TV_EXCHANGE", "BYBIT").strip() or "BYBIT"
SYMBOLS = [s.strip() for s in os.getenv("TV_SYMBOLS", "").split(",") if s.strip()]
INTERVAL = os.getenv("TV_PREFLIGHT_INTERVAL", "15").strip() or "15"
POST_LOAD_SLEEP_SECONDS = float(os.getenv("TV_PREFLIGHT_POST_LOAD_SLEEP_SECONDS", "3"))


def _dismiss_cookie_banner(driver) -> None:
    for sel in [
        "button[data-name='accept-privacy-policy']",
        "button[data-name='agree']",
        "button[aria-label='Accept all']",
    ]:
        try:
            WebDriverWait(driver, 2).until(EC.element_to_be_clickable((By.CSS_SELECTOR, sel))).click()
            return
        except Exception:
            continue


def _attach_driver(retries: int = 10, sleep_seconds: float = 1.0) -> webdriver.Chrome:
    last_err: Exception | None = None
    for _ in range(retries):
        try:
            opts = ChromeOptions()
            opts.add_experimental_option("debuggerAddress", DEBUG_ADDRESS)
            driver = webdriver.Chrome(options=opts)
            if not driver.window_handles:
                try:
                    driver.quit()
                except Exception:
                    pass
                time.sleep(sleep_seconds)
                continue
            return driver
        except Exception as e:
            last_err = e
            time.sleep(sleep_seconds)
            continue
    raise RuntimeError(f"Cannot attach to Chrome at {DEBUG_ADDRESS}: {last_err}")


def _is_invalid_symbol_page(driver) -> bool:
    try:
        needles = [
            "invalid symbol",
            "this symbol doesn\u2019t exist",
            "this symbol doesn't exist",
        ]

        html = (driver.page_source or "").lower()
        if any(n in html for n in needles):
            return True

        # TradingView is highly dynamic; sometimes the error is present in rendered DOM text
        # but not easily detectable via page_source. Use XPath text search as a fallback.
        for n in needles:
            try:
                expr = (
                    "//*[contains(translate(normalize-space(string(.)), "
                    "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), "
                    f"'{n}') ]"
                )
                els = driver.find_elements(By.XPATH, expr)
                if els:
                    return True
            except Exception:
                continue

        return False
    except Exception:
        return False


def main() -> int:
    if not SYMBOLS:
        print(json.dumps({"error": "TV_SYMBOLS missing", "invalid_symbols": []}))
        return 2

    driver = _attach_driver()
    try:
        try:
            driver.set_page_load_timeout(30)
        except Exception:
            pass

        invalid: List[str] = []
        for sym in SYMBOLS:
            url = f"https://www.tradingview.com/chart/?symbol={EXCHANGE}:{sym}&interval={INTERVAL}"
            driver.get(url)
            _dismiss_cookie_banner(driver)

            # Wait briefly for either a chart container or an invalid symbol message.
            # (We do not try to be perfect here—just to catch obvious invalids early.)
            deadline = time.time() + max(1.0, POST_LOAD_SLEEP_SECONDS)
            while time.time() < deadline:
                if _is_invalid_symbol_page(driver):
                    break
                time.sleep(0.25)

            if _is_invalid_symbol_page(driver):
                invalid.append(sym)

        if invalid:
            print(json.dumps({"invalid_symbols": invalid}))
            return 3

        print(json.dumps({"invalid_symbols": []}))
        return 0
    finally:
        # Do not quit the attached Chrome (it's the user's session).
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
