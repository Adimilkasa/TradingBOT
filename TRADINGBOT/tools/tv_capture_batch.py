r"""Batch TradingView screenshot capture by attaching to an existing Chrome instance.

Why:
- TradingView often breaks/stops WebDriver-managed headless sessions.
- Attaching to a user-run Chrome (remote debugging) is typically much more stable.

How to run (PowerShell):
1) Start Chrome with remote debugging + dedicated profile:
   `& "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="%CD%\.tv_profile" --new-window "https://www.tradingview.com/chart/?symbol=BINANCE:BTCUSDT&interval=15"`
   Log in once if needed, keep the window open.

2) Run this script:
   `python tools/tv_capture_batch.py`

Outputs:
- Saves PNGs to .runtime/screenshots/ (by default)
- Updates ai_tv_screen.json to the newest PNG

Config (env vars):
- TV_DEBUG_ADDRESS (default: 127.0.0.1:9222)
- TV_EXCHANGE (default: BINANCE)
- TV_SYMBOLS (default: DOGEUSDT,BEATUSDT,BTCUSDT)
- TV_INTERVALS (default: 1D,15)
- TV_SCREENSHOTS_DIR (default: .runtime/screenshots)
"""

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import List

from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


def _get_debug_address() -> str:
    addr = (os.getenv("TV_DEBUG_ADDRESS") or "").strip()
    if addr:
        return addr
    port = (os.getenv("TV_DEBUG_PORT") or "").strip()
    if port:
        return f"127.0.0.1:{port}"
    return "127.0.0.1:9222"


DEBUG_ADDRESS = _get_debug_address()
EXCHANGE = os.getenv("TV_EXCHANGE", "BINANCE")
SYMBOLS = [s.strip() for s in os.getenv("TV_SYMBOLS", "SUIUSDT").split(",") if s.strip()]
INTERVALS = [s.strip() for s in os.getenv("TV_INTERVALS", "1,5,15,60").split(",") if s.strip()]
OUTPUT_DIR = Path(os.getenv("TV_SCREENSHOTS_DIR", ".runtime/screenshots"))
AI_SCREEN_JSON = Path("ai_tv_screen.json")

MAKE_COLLAGE = os.getenv("TV_MAKE_COLLAGE", "1").strip().lower() not in ("0", "false", "no", "off")
COLLAGE_FROM_EXISTING = os.getenv("TV_COLLAGE_FROM_EXISTING", "0").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
COLLAGE_STRICT = os.getenv("TV_COLLAGE_STRICT", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
COLLAGE_VALIDATE_NONBLANK = os.getenv("TV_COLLAGE_VALIDATE_NONBLANK", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
COLLAGE_REQUIRE_FRESH = os.getenv("TV_COLLAGE_REQUIRE_FRESH", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
try:
    MAX_SCREENSHOT_AGE_SECONDS = float(os.getenv("TV_MAX_SCREENSHOT_AGE_SECONDS", "900"))
except Exception:
    MAX_SCREENSHOT_AGE_SECONDS = 900.0
MAX_SCREENSHOT_AGE_SECONDS = max(0.0, MAX_SCREENSHOT_AGE_SECONDS)
COLLAGE_FORMAT = os.getenv("TV_COLLAGE_FORMAT", "jpg").strip().lower()  # jpg|png
COLLAGE_WIDTH = int(os.getenv("TV_COLLAGE_WIDTH", "1024"))
COLLAGE_QUALITY = int(os.getenv("TV_COLLAGE_QUALITY", "85"))

# If enabled, try to screenshot just the chart element (can be flaky on TradingView; default OFF).
CHART_ELEMENT_SCREENSHOT = os.getenv("TV_CHART_ELEMENT_SCREENSHOT", "0").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

CAPTURE_RETRIES = max(1, int(os.getenv("TV_CAPTURE_RETRIES", "2")))
POST_LOAD_SLEEP_SECONDS = float(os.getenv("TV_POST_LOAD_SLEEP_SECONDS", "5"))
BLANK_DETECT = os.getenv("TV_BLANK_DETECT", "1").strip().lower() not in ("0", "false", "no", "off")
BLANK_DARK_RATIO = float(os.getenv("TV_BLANK_DARK_RATIO", "0.985"))
BLANK_LUMA_THRESHOLD = int(os.getenv("TV_BLANK_LUMA_THRESHOLD", "18"))
BLANK_STDDEV_MAX = float(os.getenv("TV_BLANK_STDDEV_MAX", "10"))
BLANK_RANGE_MAX = int(os.getenv("TV_BLANK_RANGE_MAX", "22"))

TV_BLANK_RECHECKS = max(0, int(os.getenv("TV_BLANK_RECHECKS", "3")))
try:
    TV_BLANK_RECHECK_SLEEP_SECONDS = float(os.getenv("TV_BLANK_RECHECK_SLEEP_SECONDS", "2.5"))
except Exception:
    TV_BLANK_RECHECK_SLEEP_SECONDS = 2.5
TV_BLANK_RECHECK_CLICK = os.getenv("TV_BLANK_RECHECK_CLICK", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

TV_BLANK_RECHECK_REFRESH = os.getenv("TV_BLANK_RECHECK_REFRESH", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

"""NOTE: 5m framing/cropping heuristics were intentionally removed.

This project previously used optional heuristics to crop/reject 5m screenshots based
on "right-edge energy" metrics. That approach caused operational issues and is no
longer supported. Framing is expected to be configured directly in TradingView.
"""



def _tv_symbol(symbol: str) -> str:
    s = (symbol or "").strip()
    if not s:
        return s
    # Allow passing fully-qualified TV symbols like "BINANCE:BTCUSDT.P".
    if ":" in s:
        return s
    return f"{EXCHANGE}:{s}"


def _safe_symbol_for_filename(symbol: str) -> str:
    # Windows filenames cannot contain ':'; also avoid '/' just in case.
    return (symbol or "").strip().replace(":", "_").replace("/", "_")


def _find_latest_screenshot(symbol: str, interval: str) -> Path | None:
    """Find the newest previously saved screenshot for (symbol, interval).

    This enables generating a collage without re-capturing from TradingView.
    """
    try:
        safe_sym = _safe_symbol_for_filename(symbol)
        tf = _tf_label(interval)
        if not safe_sym or not tf:
            return None
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        candidates = list(OUTPUT_DIR.glob(f"{safe_sym}_{tf}_*.png"))
        if not candidates:
            return None
        now = time.time()
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for p in candidates:
            if not p.exists():
                continue
            if COLLAGE_REQUIRE_FRESH and MAX_SCREENSHOT_AGE_SECONDS > 0:
                try:
                    age = now - p.stat().st_mtime
                except Exception:
                    age = None
                if age is None or age > MAX_SCREENSHOT_AGE_SECONDS:
                    continue
            if COLLAGE_VALIDATE_NONBLANK and _looks_blank_png(p):
                continue
            return p
        return None
    except Exception:
        return None


def _looks_blank_png(path: Path) -> bool:
    """Heuristic: treat screenshot as blank if it's almost entirely very dark.

    This catches cases where TradingView hasn't rendered the chart yet (black/empty tile).
    """
    try:
        from PIL import Image
    except Exception:
        return False

    try:
        with Image.open(path) as im:
            im = im.convert("RGB")

            # Focus on the central chart area to avoid UI toolbars skewing the score.
            w, h = im.size
            if w <= 0 or h <= 0:
                return True

            left = int(w * 0.08)
            right = int(w * 0.92)
            top = int(h * 0.10)
            bottom = int(h * 0.78)
            if right <= left + 10 or bottom <= top + 10:
                crop = im
            else:
                crop = im.crop((left, top, right, bottom))

            crop.thumbnail((320, 320))

            # Quick blank test: majority very dark pixels.
            data = crop.tobytes()  # RGB bytes
            if not data:
                return True
            thr = max(0, min(255, BLANK_LUMA_THRESHOLD))
            dark = 0
            lum = []
            for i in range(0, len(data) - 2, 3):
                r = data[i]
                g = data[i + 1]
                b = data[i + 2]
                l = (r * 2126 + g * 7152 + b * 722) // 10000
                lum.append(l)
                if l <= thr:
                    dark += 1
            dark_ratio = dark / max(1, (len(data) // 3))
            if dark_ratio >= BLANK_DARK_RATIO:
                return True

            # Tertiary check: very low dynamic range (often placeholder / unloaded canvas).
            # This catches near-uniform frames that aren't necessarily fully black.
            try:
                if lum and (max(lum) - min(lum)) <= max(0, BLANK_RANGE_MAX):
                    return True
            except Exception:
                pass

            # Secondary check: very low contrast/variance (often indicates blank/placeholder).
            # (We compute stddev on luma; if it's almost flat, it's probably not a real chart.)
            try:
                import statistics

                if len(lum) >= 20:
                    if statistics.pstdev(lum) <= BLANK_STDDEV_MAX:
                        return True
            except Exception:
                pass

            return False
    except Exception:
        return False


def _is_connection_lost(exc: Exception) -> bool:
    msg = (repr(exc) + " " + str(exc)).lower()
    return any(
        s in msg
        for s in (
            "winerror 10054",
            "connectionreseterror",
            "disconnected",
            "chrome not reachable",
            "invalid session id",
            "cannot connect",
            "failed to establish a new connection",
        )
    )


def _tf_label(interval: str) -> str:
    iu = interval.upper()
    if iu in ("1D", "D"):
        return "daily"
    if iu in ("4H", "240"):
        return "4h"
    if iu in ("1H", "60"):
        return "1h"
    if iu in ("15", "15M"):
        return "15m"
    if iu in ("5", "5M"):
        return "5m"
    if iu in ("1", "1M"):
        return "1m"
    return interval.lower()


def _dismiss_cookie_banner(driver) -> None:
    # Best-effort only: never block capture if the banner isn't present.
    # Avoid WebDriverWait polling here; TradingView UI variants can cause intermittent hangs.
    selectors = [
        "button[data-name='accept-privacy-policy']",
        "button[data-name='agree']",
        "button[aria-label='Accept all']",
        "button[title='Accept all']",
        "#onetrust-accept-btn-handler",
        "button#onetrust-accept-btn-handler",
    ]

    for sel in selectors:
        try:
            els = driver.find_elements(By.CSS_SELECTOR, sel)
            for el in els:
                try:
                    if not el.is_displayed():
                        continue
                    # Use JS click to avoid interception/overlay issues.
                    driver.execute_script("arguments[0].click();", el)
                    return
                except Exception:
                    continue
        except Exception:
            continue


def _bring_to_front(driver) -> None:
    """Best-effort: ask Chrome to focus the current tab/window.

    When attaching to an existing Chrome via DevTools, TradingView sometimes renders a black
    frame if the tab is backgrounded or not focused. This nudges it to the foreground.
    """
    try:
        driver.execute_cdp_cmd("Page.bringToFront", {})
    except Exception:
        pass
    try:
        driver.execute_script("window.focus && window.focus();")
    except Exception:
        pass


def _save_best_screenshot(driver, out: Path, selectors: list[str]) -> bool:
    """Save a readable screenshot.

    Prefer a large chart-related element to avoid capturing a single (often blank) canvas layer.
    Returns True if saved.
    """
    saved = False
    if CHART_ELEMENT_SCREENSHOT:
        try:
            best = None
            best_area = 0
            best_is_canvas = True
            for sel in selectors:
                try:
                    els = driver.find_elements(By.CSS_SELECTOR, sel)
                except Exception:
                    els = []
                for el in els:
                    try:
                        size = el.size or {}
                        area = int(size.get("width", 0)) * int(size.get("height", 0))
                        is_canvas = (getattr(el, "tag_name", "") or "").lower() == "canvas"

                        better = False
                        if area > best_area:
                            better = True
                        elif area == best_area and best is not None:
                            if best_is_canvas and not is_canvas:
                                better = True

                        if better:
                            best_area = area
                            best = el
                            best_is_canvas = is_canvas
                    except Exception:
                        continue

            min_w = int(os.getenv("TV_MIN_ELEMENT_SCREENSHOT_W", "800"))
            min_h = int(os.getenv("TV_MIN_ELEMENT_SCREENSHOT_H", "450"))
            if best is not None and best_area > 0:
                try:
                    size = best.size or {}
                    bw = int(size.get("width", 0))
                    bh = int(size.get("height", 0))
                except Exception:
                    bw, bh = 0, 0

                if bw >= min_w and bh >= min_h:
                    try:
                        driver.execute_script(
                            "arguments[0].scrollIntoView({block: 'center', inline: 'center'});", best
                        )
                        time.sleep(0.5)
                    except Exception:
                        pass
                    best.screenshot(str(out))
                    saved = True
        except Exception:
            saved = False

    if not saved:
        try:
            driver.save_screenshot(str(out))
            saved = True
        except Exception:
            saved = False
    return saved


def attach_driver(retries: int = 10, sleep_seconds: float = 1.0) -> webdriver.Chrome:
    """Attach to an already-running Chrome with --remote-debugging-port.

    Chrome may need a moment to fully start and expose a window; retry until it's ready.
    """
    last_err: Exception | None = None
    for _ in range(retries):
        try:
            opts = ChromeOptions()
            opts.add_experimental_option("debuggerAddress", DEBUG_ADDRESS)
            driver = webdriver.Chrome(options=opts)

            # Enforce hard timeouts to avoid rare hangs on driver.get() / script execution.
            try:
                page_timeout = float(os.getenv("TV_PAGELOAD_TIMEOUT_SECONDS", "25"))
            except Exception:
                page_timeout = 25.0
            try:
                script_timeout = float(os.getenv("TV_SCRIPT_TIMEOUT_SECONDS", "25"))
            except Exception:
                script_timeout = 25.0
            try:
                driver.set_page_load_timeout(max(5.0, page_timeout))
                driver.set_script_timeout(max(5.0, script_timeout))
            except Exception:
                pass

            # Ensure at least one window is available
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


def capture(driver: webdriver.Chrome, symbol: str, interval: str) -> Path:
    tv_sym = _tv_symbol(symbol)
    url = f"https://www.tradingview.com/chart/?symbol={tv_sym}&interval={interval}"
    try:
        driver.get(url)
    except TimeoutException:
        # Best effort: continue even if the page load timed out.
        pass
    except WebDriverException as e:
        # DevTools/socket can get reset; let caller re-attach and retry.
        if _is_connection_lost(e):
            raise ConnectionError("Chrome connection lost") from e
        raise
    _bring_to_front(driver)
    _dismiss_cookie_banner(driver)

    # Fast fail on invalid symbols so upstream can rotate slots.
    try:
        html = (driver.page_source or "").lower()
        if "invalid symbol" in html or "this symbol doesn't exist" in html or "this symbol doesn\u2019t exist" in html:
            raise ValueError(f"Invalid symbol on TradingView: {tv_sym}")
    except ValueError:
        raise
    except Exception:
        pass

    # Wait for a chart-like element (best effort, short total timeout).
    # NOTE: TradingView draws the chart using multiple stacked canvases.
    # If we screenshot a single canvas, we may capture only a background/overlay layer (blank chart).
    # Prefer screenshotting the pane container so the render is composited.
    selectors = [
        "div[data-name='pane']",
        "div[data-name='chart-area']",
        "div[data-name='pane'] canvas",
        "canvas.chart-markup-table",
        "table.chart-markup-table",
    ]

    # IMPORTANT: avoid long WebDriverWait chains here.
    # On some systems/users this gets interrupted (Ctrl+C) because it appears to "hang".
    # We'll poll quickly using find_elements for a bounded total duration.
    try:
        chart_wait_total = float(os.getenv("TV_CHART_WAIT_TOTAL_SECONDS", "6"))
    except Exception:
        chart_wait_total = 6.0
    chart_wait_total = max(0.0, min(60.0, chart_wait_total))

    chart_ready = False
    if chart_wait_total > 0:
        deadline = time.time() + chart_wait_total
        while time.time() < deadline:
            for sel in selectors:
                try:
                    if driver.find_elements(By.CSS_SELECTOR, sel):
                        chart_ready = True
                        break
                except Exception:
                    continue
            if chart_ready:
                break
            time.sleep(0.25)

    time.sleep(max(0.0, POST_LOAD_SLEEP_SECONDS))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_sym = _safe_symbol_for_filename(symbol)
    out = OUTPUT_DIR / f"{safe_sym}_{_tf_label(interval)}_{ts}.png"

    # Prefer a chart-element screenshot for legibility; fall back to full page.
    _save_best_screenshot(driver, out, selectors)

    # If the screenshot is blank/too dark, force retry via the caller.
    # Important: run this on the original frame (pre-crop). Aggressive 5m cropping can reduce
    # contrast and make a real chart look "blank" to the heuristic.
    if BLANK_DETECT and out.exists() and _looks_blank_png(out):
        # TradingView sometimes renders a black/blank frame briefly right after navigation
        # (or when the tab isn't focused). Try a few small nudges before failing.
        for _ in range(TV_BLANK_RECHECKS):
            try:
                time.sleep(max(0.0, TV_BLANK_RECHECK_SLEEP_SECONDS))
            except Exception:
                pass

            _bring_to_front(driver)

            if TV_BLANK_RECHECK_CLICK:
                try:
                    panes = driver.find_elements(By.CSS_SELECTOR, "div[data-name='pane']")
                    if panes:
                        driver.execute_script(
                            "arguments[0].scrollIntoView({block: 'center', inline: 'center'});",
                            panes[0],
                        )
                        time.sleep(0.25)
                        driver.execute_script("arguments[0].click();", panes[0])
                except Exception:
                    pass

            if TV_BLANK_RECHECK_REFRESH:
                try:
                    driver.refresh()
                except Exception:
                    pass

            # Re-screenshot using the same method as the initial capture (element-first).
            try:
                _save_best_screenshot(driver, out, selectors)
            except Exception:
                pass

            if out.exists() and not _looks_blank_png(out):
                break

    if BLANK_DETECT and out.exists() and _looks_blank_png(out):
        try:
            out.unlink(missing_ok=True)
        except Exception:
            pass
        raise ValueError(f"Blank screenshot detected for {symbol} {interval}")
    return out


def write_ai_tv_screen(latest: Path, note: str = "auto-captured via Chrome debugger attach") -> None:
    mtime = datetime.fromtimestamp(latest.stat().st_mtime).isoformat()
    payload = {
        "timestamp": mtime,
        "path": latest.as_posix(),
        "note": note,
    }
    AI_SCREEN_JSON.write_text(json.dumps(payload, indent=2))


def make_collage(captured: dict[tuple[str, str], Path]) -> Path | None:
    """Create a single collage image from the captured screenshots.

    Layout:
    - Rows: symbols (SYMBOLS order)
    - Cols: intervals (INTERVALS order)

    Returns the collage path or None if collage could not be created.
    """

    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as e:
        print(f"Warn: Pillow not available, skipping collage: {e}")
        return None

    if not captured:
        return None

    # In strict mode, do not produce/publish a collage with any missing/blank/stale tiles.
    expected_keys: list[tuple[str, str]] = [(sym, iv) for sym in SYMBOLS for iv in INTERVALS]
    missing_keys: list[tuple[str, str]] = []
    blank_keys: list[tuple[str, str]] = []
    stale_keys: list[tuple[str, str]] = []
    now = time.time()
    for sym, iv in expected_keys:
        p = captured.get((sym, iv))
        if not p or not p.exists():
            missing_keys.append((sym, iv))
            continue
        if COLLAGE_REQUIRE_FRESH and MAX_SCREENSHOT_AGE_SECONDS > 0:
            try:
                age = now - p.stat().st_mtime
            except Exception:
                age = None
            if age is None or age > MAX_SCREENSHOT_AGE_SECONDS:
                stale_keys.append((sym, iv))
                continue
        if COLLAGE_VALIDATE_NONBLANK and _looks_blank_png(p):
            blank_keys.append((sym, iv))
            continue

    if COLLAGE_STRICT and (missing_keys or blank_keys or stale_keys):
        parts: list[str] = []
        if missing_keys:
            parts.append("missing=" + ",".join([f"{s}:{i}" for (s, i) in missing_keys]))
        if blank_keys:
            parts.append("blank=" + ",".join([f"{s}:{i}" for (s, i) in blank_keys]))
        if stale_keys:
            parts.append(
                "stale=" + ",".join([f"{s}:{i}" for (s, i) in stale_keys])
                + f" (max_age={int(MAX_SCREENSHOT_AGE_SECONDS)}s)"
            )
        print("ERROR: Collage aborted (strict mode): " + " | ".join(parts))
        return None

    # Use the first available image as a reference for sizing
    ref_path = next(iter(captured.values()))
    try:
        with Image.open(ref_path) as ref_img:
            ref_w, ref_h = ref_img.size
    except Exception as e:
        print(f"Warn: cannot open reference image {ref_path}: {e}")
        return None

    # Default layout: rows=symbols, cols=intervals.
    # Special case for readability: 1 symbol + 4 intervals -> 2x2 grid.
    single_symbol = len(SYMBOLS) == 1
    four_intervals = len(INTERVALS) == 4
    if single_symbol and four_intervals:
        cols = 2
        rows = 2
    else:
        cols = max(1, len(INTERVALS))
        rows = max(1, len(SYMBOLS))

    target_w = max(320, COLLAGE_WIDTH)
    tile_w = max(1, target_w // cols)
    tile_h = max(1, int(tile_w * (ref_h / max(1, ref_w))))

    mode = "RGB"
    canvas = Image.new(mode, (tile_w * cols, tile_h * rows), (0, 0, 0))

    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None

    if single_symbol and four_intervals:
        sym = SYMBOLS[0]
        # Keep a stable, intuitive order in the grid.
        # Top row: first two intervals; Bottom row: last two intervals.
        positions = [
            (0, 0, INTERVALS[0]),
            (0, 1, INTERVALS[1]),
            (1, 0, INTERVALS[2]),
            (1, 1, INTERVALS[3]),
        ]
        for r, c, iv in positions:
            p = captured.get((sym, iv))
            if not p or not p.exists():
                if COLLAGE_STRICT:
                    print(f"ERROR: Missing tile for collage: {sym} {iv}")
                    return None
                continue
            try:
                with Image.open(p) as im:
                    im = im.convert(mode)
                    im.thumbnail((tile_w, tile_h))
                    x = c * tile_w
                    y = r * tile_h
                    # Center within tile
                    ox = x + (tile_w - im.size[0]) // 2
                    oy = y + (tile_h - im.size[1]) // 2
                    canvas.paste(im, (ox, oy))

                # Overlay label (top-left of each tile)
                label = f"{sym} {_tf_label(iv)}"
                if font is not None:
                    pad = 6
                    tx = x + pad
                    ty = y + pad
                    # Draw a small dark background for readability
                    bbox = draw.textbbox((tx, ty), label, font=font)
                    bg = (bbox[0] - 3, bbox[1] - 2, bbox[2] + 3, bbox[3] + 2)
                    draw.rectangle(bg, fill=(0, 0, 0))
                    draw.text((tx, ty), label, fill=(255, 255, 255), font=font)
            except Exception as e:
                print(f"Warn: failed to place {p}: {e}")
                if COLLAGE_STRICT:
                    return None
                continue
    else:
        for r, sym in enumerate(SYMBOLS):
            for c, iv in enumerate(INTERVALS):
                p = captured.get((sym, iv))
                if not p or not p.exists():
                    if COLLAGE_STRICT:
                        print(f"ERROR: Missing tile for collage: {sym} {iv}")
                        return None
                    continue
                try:
                    with Image.open(p) as im:
                        im = im.convert(mode)
                        im.thumbnail((tile_w, tile_h))
                        x = c * tile_w
                        y = r * tile_h
                        # Center within tile
                        ox = x + (tile_w - im.size[0]) // 2
                        oy = y + (tile_h - im.size[1]) // 2
                        canvas.paste(im, (ox, oy))

                    # Overlay label (top-left of each tile)
                    label = f"{sym} {_tf_label(iv)}"
                    if font is not None:
                        pad = 6
                        tx = x + pad
                        ty = y + pad
                        # Draw a small dark background for readability
                        bbox = draw.textbbox((tx, ty), label, font=font)
                        bg = (bbox[0] - 3, bbox[1] - 2, bbox[2] + 3, bbox[3] + 2)
                        draw.rectangle(bg, fill=(0, 0, 0))
                        draw.text((tx, ty), label, fill=(255, 255, 255), font=font)
                except Exception as e:
                    print(f"Warn: failed to place {p}: {e}")
                    if COLLAGE_STRICT:
                        return None
                    continue

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    ext = "png" if COLLAGE_FORMAT == "png" else "jpg"
    out = OUTPUT_DIR / f"TV_COLLAGE_{ts}.{ext}"

    try:
        if ext == "jpg":
            q = min(95, max(30, COLLAGE_QUALITY))
            canvas.save(out, format="JPEG", quality=q, optimize=True)
        else:
            canvas.save(out, format="PNG", optimize=True)
        return out
    except Exception as e:
        print(f"Warn: failed to save collage {out}: {e}")
        return None


def main():
    print(f"Attaching to Chrome at {DEBUG_ADDRESS}")
    print(f"Symbols: {SYMBOLS} | Intervals: {INTERVALS}")

    # Reliable collage mode: build collage from existing screenshots on disk.
    # This avoids flaky TradingView automation when you already have the 4 frames.
    if MAKE_COLLAGE and COLLAGE_FROM_EXISTING:
        captured: dict[tuple[str, str], Path] = {}
        expected: list[tuple[str, str]] = [(sym, iv) for sym in SYMBOLS for iv in INTERVALS]
        missing: list[tuple[str, str]] = []
        for sym, iv in expected:
            p = _find_latest_screenshot(sym, iv)
            if p and p.exists():
                captured[(sym, iv)] = p
            else:
                missing.append((sym, iv))

        if missing:
            missing_str = ", ".join([f"{s}:{i}" for (s, i) in missing])
            print(f"ERROR: Cannot build collage from existing files; missing: {missing_str}")
            if COLLAGE_VALIDATE_NONBLANK:
                print(
                    "Hint: Missing may mean the latest screenshots are blank/black and were skipped. "
                    "If TradingView chart area is black in screenshots, restart Chrome with GPU off "
                    "(disable hardware acceleration / use --disable-gpu --use-gl=swiftshader)."
                )
            raise SystemExit(2)

        collage = make_collage(captured)
        if collage and collage.exists():
            write_ai_tv_screen(collage, note="collage built from existing screenshots")
            print(f"Saved collage {collage}")
            print(f"Updated {AI_SCREEN_JSON} -> {collage}")
            return
        print("ERROR: Failed to build collage from existing screenshots")
        raise SystemExit(2)

    driver = attach_driver()
    try:
        driver.set_page_load_timeout(45)
    except Exception:
        pass
    latest: Path | None = None
    captured: dict[tuple[str, str], Path] = {}
    missing: list[tuple[str, str]] = []
    expected: list[tuple[str, str]] = [(sym, iv) for sym in SYMBOLS for iv in INTERVALS]
    try:
        for sym in SYMBOLS:
            for iv in INTERVALS:
                out: Path | None = None
                last_err: Exception | None = None
                for attempt in range(1, CAPTURE_RETRIES + 1):
                    try:
                        print(f"Capturing {sym} {iv}... (attempt {attempt}/{CAPTURE_RETRIES})")
                        out = capture(driver, sym, iv)
                        break
                    except ConnectionError as e:
                        last_err = e
                        print("Warn: lost Chrome connection; re-attaching...")
                        try:
                            driver = attach_driver()
                            try:
                                driver.set_page_load_timeout(45)
                            except Exception:
                                pass
                        except Exception as reattach_err:
                            last_err = reattach_err
                        time.sleep(1.5)
                        continue
                    except Exception as e:
                        last_err = e
                        time.sleep(1.5)
                        continue

                if out is None:
                    print(f"Skip {sym} {iv}: {last_err}")
                    continue

                latest = out
                captured[(sym, iv)] = out
                print(f"Saved {out}")
                # In collage mode, update ai_tv_screen.json only at the end to point to the collage.
                if not MAKE_COLLAGE:
                    try:
                        write_ai_tv_screen(out)
                    except Exception as e:
                        print(f"Warn: failed to update ai_tv_screen.json: {e}")
    finally:
        # Resolve missing keys (used to decide whether a collage is safe to publish to AI).
        missing = []
        for key in expected:
            p = captured.get(key)
            if not p or not p.exists():
                missing.append(key)

        if MAKE_COLLAGE:
            if captured and not missing:
                collage = make_collage(captured)
                if collage and collage.exists():
                    latest = collage
                    try:
                        write_ai_tv_screen(collage, note="auto-captured collage via Chrome debugger attach")
                        print(f"Saved collage {collage}")
                        print(f"Updated {AI_SCREEN_JSON} -> {collage}")
                    except Exception as e:
                        print(f"Warn: failed to update ai_tv_screen.json to collage: {e}")
                else:
                    if COLLAGE_STRICT:
                        print("ERROR: Collage generation failed (strict mode)")
                        raise SystemExit(2)
            else:
                if missing:
                    missing_str = ", ".join([f"{s}:{i}" for (s, i) in missing])
                    print(f"ERROR: Incomplete capture; missing: {missing_str}")
                    print("ERROR: Collage will not be generated/published to ai_tv_screen.json.")
                if COLLAGE_STRICT:
                    raise SystemExit(2)
        else:
            # Non-collage mode: publish last captured frame.
            if latest and latest.exists():
                try:
                    write_ai_tv_screen(latest)
                    print(f"Updated {AI_SCREEN_JSON} -> {latest}")
                except Exception as e:
                    print(f"Warn: failed to update ai_tv_screen.json in finally: {e}")

    if MAKE_COLLAGE and missing:
        raise SystemExit(2)

    if not (latest and latest.exists()):
        print("No screenshots captured.")


if __name__ == "__main__":
    main()
