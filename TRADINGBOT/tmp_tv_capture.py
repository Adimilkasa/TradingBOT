import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.edge.options import Options

url = "https://www.tradingview.com/chart/udYXz9DL/"
outfile = "screenshots/BOBBOBUSDT_5m_from_url.png"

opts = Options()
opts.add_argument("--headless=new")
opts.add_argument("--window-size=1600,900")
opts.add_argument("--disable-notifications")
opts.add_argument("--disable-infobars")
opts.add_argument("--start-maximized")
opts.add_argument("--disable-blink-features=AutomationControlled")
opts.add_argument("--disable-features=IsolateOrigins,site-per-process")
opts.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

Path("screenshots").mkdir(exist_ok=True)

with webdriver.Edge(options=opts) as driver:
    driver.get(url)
    time.sleep(8)
    driver.save_screenshot(outfile)
    print("saved", outfile)
