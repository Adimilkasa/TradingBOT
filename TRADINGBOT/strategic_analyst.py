# -*- coding: utf-8 -*-
# strategic_analyst.py
"""
Moduł analizy strategicznej używający GPT-4 Vision API.
Analizuje screenshoty TradingView aby określić:
- Główny trend (daily perspective)
- Strukturę rynku (HH/LL, formacje)
- Bias na kolejne 30-60 minut
- Kluczowe poziomy S/R
"""

import os
import json
import base64
import time
import logging
from io import BytesIO
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple

from openai import OpenAI
import httpx

try:
    from dotenv import load_dotenv  # type: ignore
except Exception:
    load_dotenv = None

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("strategic_analyst")

# Ścieżki
BOT_DIR = Path(__file__).parent


def _symbol_cache_key(symbol: str) -> str:
    """Return a filesystem-safe symbol key for caches.

    Examples:
    - 'ENA/USDT:USDT' -> 'ENAUSDT'
    - 'BTC/USDT'      -> 'BTCUSDT'
    """
    s = str(symbol or "").strip().upper()
    s = s.split(":", 1)[0]
    s = s.replace("/", "")
    s = "".join(ch for ch in s if ch.isalnum())
    return s or "UNKNOWN"


def _resolve_bot_path(raw: str) -> Path:
    """Resolve a path relative to TRADINGBOT/ unless it's absolute."""
    p = Path(raw)
    if p.is_absolute():
        return p
    return (BOT_DIR / p).resolve()


# Keep screenshots out of the project root by default.
SCREENSHOTS_DIR = _resolve_bot_path(os.getenv("TV_SCREENSHOTS_DIR", ".runtime/screenshots"))
CACHE_DIR = BOT_DIR / "strategic_cache"
STATE_PATH = BOT_DIR / "ai_state.json"

SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(exist_ok=True)

# OpenAI client
def _load_env_file_fallback(env_path: str) -> None:
    """Load KEY=VALUE pairs into process env (minimal fallback for python-dotenv)."""
    try:
        p = Path(env_path)
        if not p.exists():
            return
        for raw_line in p.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and (key not in os.environ):
                os.environ[key] = value
    except Exception:
        # Best-effort; missing .env should not crash here.
        return


_ENV_PATH = os.getenv("OPENAI_ENV_PATH", r"C:\Users\mm\Documents\secret\.env")
if load_dotenv is not None:
    load_dotenv(_ENV_PATH)
else:
    _load_env_file_fallback(_ENV_PATH)

api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    raise RuntimeError("Brak OPENAI_API_KEY w .env")

_timeout_total_s = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "60"))
_timeout_connect_s = float(os.getenv("OPENAI_TIMEOUT_CONNECT_SECONDS", str(min(10.0, _timeout_total_s))))
_timeout_read_s = float(os.getenv("OPENAI_TIMEOUT_READ_SECONDS", str(_timeout_total_s)))
_timeout_write_s = float(os.getenv("OPENAI_TIMEOUT_WRITE_SECONDS", str(_timeout_total_s)))
_timeout_pool_s = float(os.getenv("OPENAI_TIMEOUT_POOL_SECONDS", str(_timeout_total_s)))

# NOTE: Using explicit httpx.Timeout prevents rare cases of "hang" during TLS/socket read.
client = OpenAI(
    api_key=api_key,
    timeout=httpx.Timeout(
        connect=_timeout_connect_s,
        read=_timeout_read_s,
        write=_timeout_write_s,
        pool=_timeout_pool_s,
    ),
)

# Vision cost controls (override via env)
VISION_MODEL = os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini")
VISION_DETAIL = os.getenv("OPENAI_VISION_DETAIL", "low")  # low|high
VISION_IMAGE_WIDTH = int(os.getenv("OPENAI_VISION_IMAGE_WIDTH", "1024"))
VISION_IMAGE_QUALITY = int(os.getenv("OPENAI_VISION_IMAGE_QUALITY", "80"))

# Vision screenshot validity gates (esp. 5m framing)
VISION_5M_STRICT_SCREENSHOT = os.getenv("VISION_5M_STRICT_SCREENSHOT", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
VISION_5M_RIGHT_ENERGY_MIN_RATIO = float(os.getenv("VISION_5M_RIGHT_ENERGY_MIN_RATIO", "0.25"))


def _is_valid_vision_5m_screenshot(path: Path) -> bool:
    """Reject 5m screenshots where older structure dominates the left side.

    Heuristic: measure where most horizontal edge energy sits in the central chart area
    (excluding the right price scale). If the last ~20% of columns has too little edge energy,
    price/action is likely not close to the right edge (too much history / empty space).

    If Pillow isn't available, return True (best-effort; don't block the pipeline).
    """
    try:
        from PIL import Image
    except Exception:
        return True

    try:
        with Image.open(path) as im:
            im = im.convert("L")
            w, h = im.size
            if w < 300 or h < 200:
                return True

            # Central chart area: skip top toolbars and bottom indicator panels; exclude right price axis.
            left = 0
            right = int(w * 0.93)
            top = int(h * 0.10)
            bottom = int(h * 0.78)
            if right <= left + 50 or bottom <= top + 50:
                roi = im
            else:
                roi = im.crop((left, top, right, bottom))

            roi.thumbnail((360, 220))
            rw, rh = roi.size
            if rw < 60 or rh < 40:
                return True

            data = roi.tobytes()  # grayscale: 1 byte per pixel
            if not data:
                return True

            energies = [0] * rw
            for y in range(rh):
                row_start = y * rw
                prev = data[row_start]
                for x in range(1, rw):
                    cur = data[row_start + x]
                    energies[x] += abs(int(cur) - int(prev))
                    prev = cur

            total = sum(energies)
            if total <= 0:
                return True

            right_start = int(rw * 0.80)
            right_energy = sum(energies[right_start:])
            ratio = right_energy / total
            return ratio >= max(0.0, min(1.0, VISION_5M_RIGHT_ENERGY_MIN_RATIO))
    except Exception:
        return True


# =============================================================================
# PROMPTS
# =============================================================================

DAILY_ANALYSIS_PROMPT = """
Jesteś ekspertem analizy technicznej. Analizujesz wykres wyłącznie w celach edukacyjnych.

SCREENSHOT: wykres {symbol} na wyższym interwale (15m/1h/Daily) z możliwie dużą historią.

ZADANIE:
Oceń strukturę rynku i wskaż kluczowe elementy analizy technicznej.

SZUKAJ:
1. **GŁÓWNY TREND**: trend wzrostowy/spadkowy/boczny (ostatnie 2-4 tygodnie)
2. **STRUKTURA**: HH+HL (wzrosty) / LH+LL (spadki) / konsolidacja
3. **KLUCZOWE POZIOMY**:
     - wsparcia (obrona kupujących)
     - opory (obrona sprzedających)
     - podawaj KONKRETNE CENY (np. 95200, 94500)
4. **FORMACJE** (jeśli widać):
     - podwójny szczyt/dołek
     - RGR
     - trójkąty/klin
     - kanały
5. **MOMENTUM**: czy trend się wzmacnia czy słabnie?

ODPOWIEDŹ (JSON, max 200 słów; język polski w polach tekstowych):
{{{{
    "timeframe": "daily",
    "bias": "BULLISH" | "BEARISH" | "NEUTRAL",
    "confidence": 0.0-1.0,
    "trend": "strong_uptrend" | "weak_uptrend" | "downtrend" | "sideways" | "ranging",
    "structure": "HH-HL forming" | "LH-LL confirmed" | "no clear structure",
    "key_levels": {{{{
        "resistance": [null, null],
        "support": [null, null]
    }}}},
    "patterns_detected": ["..."],
    "momentum": "strengthening" | "weakening" | "stable",
    "summary": "Krótki opis (2-3 zdania)"
}}}}

KRYTYCZNE:
- Podawaj KONKRETNE CENY, nie ogólniki typu „okolice oporu”.
- Jeśli NIE potrafisz odczytać ceny z obrazka (zbyt mała czcionka / nieczytelne), wpisz null dla tej ceny i obniż confidence.
- Nie kopiuj przykładowych liczb; wartości muszą pasować skalą do instrumentu na screenie.
UWAGA: to analiza edukacyjna, nie porada finansowa.
"""


TACTICAL_ANALYSIS_PROMPT_TEMPLATE = """
Jesteś ekspertem analizy technicznej. Analizujesz wykres {timeframe} wyłącznie w celach edukacyjnych.

SCREENSHOT: wykres {symbol} na interwale {timeframe} (ostatnie kilka godzin).

KONTEKST DZIENNY (z poprzedniej analizy):
{daily_brief}

ZADANIE:
Na podstawie struktury daily + obecnego {timeframe} określ BIAS na kolejne 30–60 minut.

SZUKAJ:
1. Czy {timeframe} potwierdza BIAS z daily?
2. Lokalne struktury ({timeframe}): mini-trend, swing high/low, świece odrzucenia (długie knoty)
3. Kluczowe momenty: test wsparcia/oporu, wybicie z range, pullback do EMA/linii trendu
4. Setup wejścia (jeśli widać): pullback / breakout / rejection / wait

ODPOWIEDŹ (JSON, max 150 słów; język polski w polach tekstowych):
{{{{
    "timeframe": "{timeframe}",
    "bias": "BULLISH" | "BEARISH" | "NEUTRAL",
    "confidence": 0.0-1.0,
    "alignment_with_daily": "aligned" | "diverging" | "neutral",
    "local_trend": "mini_uptrend" | "mini_downtrend" | "choppy",
    "price_action": "bullish_structure" | "bearish_pressure" | "ranging",
    "entry_setup": {{{{
        "type": "pullback" | "breakout" | "rejection" | "wait",
        "direction": "LONG" | "SHORT" | null,
        "trigger_zone": [null, null],
        "invalidation": null
    }}}},
    "immediate_levels": {{{{
        "resistance": null,
        "support": null
    }}}},
    "summary": "Krótki opis setupu (2-3 zdania)"
}}}}

KRYTYCZNE:
- jeśli brak czytelnego setupu → type="wait", direction=null
- jeśli NIE potrafisz odczytać ceny z obrazka, wpisz null i obniż confidence
- nie kopiuj przykładowych liczb; wartości muszą pasować skalą do instrumentu na screenie
UWAGA: to analiza edukacyjna, nie porada finansowa.
"""


def _tactical_prompt(timeframe: str) -> str:
    tf = (timeframe or "15m").strip()
    return TACTICAL_ANALYSIS_PROMPT_TEMPLATE.format(timeframe=tf, symbol="{symbol}", daily_brief="{daily_brief}")


def _tactical_cache_file(symbol: str, timeframe: str) -> Path:
    """Cache filename for tactical briefs.

    Backward-compatible:
    - 15m keeps legacy name: <SYM>_tactical_brief.json
    - other TFs: <SYM>_tactical_brief_<TF>.json (e.g., _5m)
    """
    sym_key = _symbol_cache_key(symbol)
    tf = (timeframe or "15m").strip().lower()
    if tf in {"15m", "15"}:
        return CACHE_DIR / f"{sym_key}_tactical_brief.json"
    tf_safe = "".join(ch for ch in tf if ch.isalnum())
    return CACHE_DIR / f"{sym_key}_tactical_brief_{tf_safe}.json"


def _get_live_price_from_state(symbol: str) -> Optional[float]:
    """Best-effort: read last price for a symbol from ai_state.json written by price_monitor."""
    try:
        if not STATE_PATH.exists():
            return None
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        pm = state.get("price_monitor")
        if not isinstance(pm, dict):
            return None
        syms = pm.get("symbols")
        if not isinstance(syms, dict):
            return None

        symbol_norm = symbol.split(":")[0]
        candidates = [
            symbol_norm,
            f"{symbol_norm}:USDT",
            symbol_norm.replace("/", "") + ":USDT",
        ]
        for k in candidates:
            if k not in syms:
                continue
            blob = syms.get(k)
            if isinstance(blob, dict):
                for key in ("last", "last_price", "price", "mark", "mark_price"):
                    if key in blob:
                        return float(blob[key])
            if isinstance(blob, (int, float)):
                return float(blob)
        return None
    except Exception:
        return None


def _extract_levels_for_validation(result: Dict[str, Any]) -> List[float]:
    levels: List[float] = []
    try:
        key_levels = result.get("key_levels")
        if isinstance(key_levels, dict):
            for k in ("resistance", "support"):
                v = key_levels.get(k)
                if isinstance(v, list):
                    for it in v:
                        if isinstance(it, (int, float)):
                            levels.append(float(it))

        imm = result.get("immediate_levels")
        if isinstance(imm, dict):
            for k in ("resistance", "support"):
                it = imm.get(k)
                if isinstance(it, (int, float)):
                    levels.append(float(it))

        entry = result.get("entry_setup")
        if isinstance(entry, dict):
            tz = entry.get("trigger_zone")
            if isinstance(tz, list):
                for it in tz:
                    if isinstance(it, (int, float)):
                        levels.append(float(it))
            inv = entry.get("invalidation")
            if isinstance(inv, (int, float)):
                levels.append(float(inv))
    except Exception:
        return levels
    return levels


def _is_result_scale_plausible(symbol: str, result: Dict[str, Any]) -> Tuple[bool, str]:
    """Detect obvious copy/paste levels (e.g., 95k for DOGE/SUI)."""
    levels = _extract_levels_for_validation(result)
    if not levels:
        return True, ""

    live_price = _get_live_price_from_state(symbol)
    if live_price and live_price > 0:
        # Allow wide range but catch absurd scaling.
        for lvl in levels:
            ratio = lvl / live_price
            if ratio > 10.0 or ratio < 0.1:
                return False, f"level {lvl} out of scale vs live_price {live_price} (ratio {ratio:.2f})"
        return True, ""

    # Fallback heuristics when live price is unavailable.
    sym = symbol.split("/")[0].upper()
    max_level = max(levels)
    if sym in {"DOGE", "SUI", "XRP"} and max_level > 1000:
        return False, f"levels too large for {sym} (max {max_level})"
    if sym in {"ETH", "SOL"} and max_level > 200000:
        return False, f"levels too large for {sym} (max {max_level})"
    return True, ""


def _sanitize_vision_result(symbol: str, result: Dict[str, Any]) -> Dict[str, Any]:
    ok, why = _is_result_scale_plausible(symbol, result)
    if ok:
        return result

    # Fail-safe: neutralize bias and reduce confidence so the trading loop skips.
    safe = dict(result)
    safe["bias"] = "NEUTRAL"
    try:
        safe["confidence"] = min(float(safe.get("confidence") or 0.0), 0.25)
    except Exception:
        safe["confidence"] = 0.25

    # Nuke obviously wrong numeric levels to avoid downstream use.
    if isinstance(safe.get("key_levels"), dict):
        safe["key_levels"] = {"resistance": [None, None], "support": [None, None]}
    if isinstance(safe.get("immediate_levels"), dict):
        safe["immediate_levels"] = {"resistance": None, "support": None}
    if isinstance(safe.get("entry_setup"), dict):
        es = dict(safe.get("entry_setup") or {})
        es["type"] = "wait"
        es["direction"] = None
        es["trigger_zone"] = [None, None]
        es["invalidation"] = None
        safe["entry_setup"] = es

    prev = str(safe.get("summary") or "").strip()
    warn = f"[AUTO] Odrzucono poziomy (niespójna skala): {why}.".strip()
    safe["summary"] = (prev + " " + warn).strip() if prev else warn
    safe["validation_warning"] = why
    logger.warning(f"[{symbol}] Vision result failed scale validation: {why}")
    return safe


def _rewrite_cache_with_sanitized_brief(cache_file: Path, data: Dict[str, Any], sanitized_brief: Dict[str, Any]) -> None:
    try:
        out = dict(data)
        out["timestamp"] = datetime.now(timezone.utc).isoformat()
        out["brief"] = sanitized_brief
        # Best-effort: keep cache internally consistent for troubleshooting.
        if isinstance(out.get("daily_brief_used"), dict):
            out["daily_brief_used"] = _sanitize_vision_result(symbol=str(out.get("symbol") or ""), result=out["daily_brief_used"])  # type: ignore[arg-type]
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
    except Exception:
        return


# =============================================================================
# CORE FUNCTIONS
# =============================================================================

def find_latest_screenshot(
    symbol: str,
    timeframe_type: str,
    *,
    warn_on_missing: bool = True,
    allow_5m_strict_fallback: bool = False,
) -> Optional[Path]:
    """Find the newest TradingView screenshot for a symbol + timeframe.

    This is intentionally permissive to survive filename convention changes.

    Matching rules:
    - Symbol: file name must contain the base symbol (e.g. 'sui' for 'SUI/USDT')
    - Timeframe:
      - daily: keywords include 'daily' or '1d' (optionally 'd1')
      - intraday: supports at least '15m'/'15min' and '5m'/'5min'
      - generic: if timeframe_type contains a digit+suffix (e.g. '30m', '2h'), it will be matched as-is
    """
    # Normalizuj symbol (BTC/USDT → btc)
    symbol_short = symbol.split('/')[0].lower()  # 'BTC/USDT' → 'btc'
    
    tf = (timeframe_type or "").strip().lower()

    # Keywords dla timeframe
    if tf in {"daily", "1d", "d", "d1"}:
        tf_keywords = ["daily", "1d", "d1"]
    elif tf in {"4h", "h4"}:
        tf_keywords = ["4h"]
    elif tf in {"15m", "15", "15min", "15minute"}:
        tf_keywords = ["15m", "15min", "15minute"]
    elif tf in {"5m", "5", "5min", "5minute"}:
        tf_keywords = ["5m", "5min", "5minute"]
    else:
        # Generic best-effort: match the raw tf token
        # (e.g. '30m' in filenames like BTCUSDT_30m_YYYYMMDD.png)
        tf_keywords = [tf] if tf else ["15m", "15min"]
    
    import re

    def _kw_matches_filename(name_lower: str, kw: str) -> bool:
        """Return True if kw matches name_lower.

        For numeric timeframes like '5m', avoid substring collisions (e.g. '5m' matching '15m').
        We treat a match as a token not immediately preceded by a digit and not immediately followed by an
        alphanumeric character.
        """
        if not kw:
            return False
        if kw[0].isdigit():
            # Example: match '_5m_' or '-5m.' but NOT '15m'
            pattern = rf"(?<!\d){re.escape(kw)}(?![a-z0-9])"
            return re.search(pattern, name_lower) is not None
        return kw in name_lower

    # Znajdź wszystkie PNG
    all_pngs = list(SCREENSHOTS_DIR.glob('*.png'))
    
    # Filtruj po symbolu i timeframe
    matching_files = []
    for f in all_pngs:
        name_lower = f.name.lower()
        
        # Sprawdź czy zawiera symbol
        if symbol_short not in name_lower:
            continue
        
        # Sprawdź czy zawiera timeframe keyword
        if not any(_kw_matches_filename(name_lower, kw) for kw in tf_keywords):
            continue
        
        matching_files.append(f)
    
    if not matching_files:
        if warn_on_missing:
            logger.warning(
                f"No screenshots found for {symbol} ({timeframe_type}). Searched for files containing '{symbol_short}' and {tf_keywords}"
            )
        return None
    
    # Sortuj po modification time (najnowszy = ostatnio zapisany)
    matching_files.sort(key=lambda x: x.stat().st_mtime, reverse=True)

    # Hard gate: for 5m Vision screenshots, require "current impulse + latest pullback" framing.
    # If none pass, return None (so caller can skip Vision rather than consume invalid context).
    is_5m = tf in {"5m", "5", "5min", "5minute"}
    if is_5m and VISION_5M_STRICT_SCREENSHOT:
        for f in matching_files:
            if _is_valid_vision_5m_screenshot(f):
                logger.info(f"Found {len(matching_files)} matching 5m screenshots, using VALID: {f.name}")
                return f
        if allow_5m_strict_fallback:
            # Best-effort fallback: keep the system running even if the screenshot framing validation fails.
            # Callers can record screenshot_valid=False and/or downgrade confidence.
            logger.warning(
                f"No VALID 5m screenshot found for {symbol} ({timeframe_type}). Using newest anyway (strict failed): {matching_files[0].name}"
            )
            return matching_files[0]

        logger.warning(
            f"No VALID 5m screenshot found for {symbol} ({timeframe_type}). All matches looked left-dominant."
        )
        return None

    logger.info(f"Found {len(matching_files)} matching screenshots, using: {matching_files[0].name}")
    return matching_files[0]


def analyze_screenshot_with_vision(
    screenshot_path: Path,
    prompt: str,
    symbol: str,
    max_tokens: int = 500,
    daily_brief: str = ""
) -> Dict[str, Any]:
    """
    Wysyła screenshot do GPT-4 Vision i zwraca parsed JSON.
    """
    logger.info(f"Analyzing screenshot: {screenshot_path.name}")

    # Load + downscale + encode (JPEG) to reduce token/image cost.
    # Fall back to raw file bytes if Pillow isn't available.
    base64_image = None
    mime = "image/jpeg"
    try:
        from PIL import Image

        with Image.open(screenshot_path) as im:
            im = im.convert("RGB")
            if VISION_IMAGE_WIDTH and im.width > VISION_IMAGE_WIDTH:
                new_h = int(im.height * (VISION_IMAGE_WIDTH / im.width))
                im = im.resize((VISION_IMAGE_WIDTH, max(1, new_h)))

            buf = BytesIO()
            q = min(95, max(30, VISION_IMAGE_QUALITY))
            im.save(buf, format="JPEG", quality=q, optimize=True)
            base64_image = base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception as e:
        logger.warning(f"Vision image optimization skipped (Pillow not available or failed): {e}")

    if base64_image is None:
        mime = "image/png"
        with open(screenshot_path, "rb") as img_file:
            base64_image = base64.b64encode(img_file.read()).decode("utf-8")
    
    # Format promptu (używamy f-string aby uniknąć konfliktów z JSON w promptach)
    if "{daily_brief}" in prompt:
        formatted_prompt = prompt.replace("{symbol}", symbol).replace("{daily_brief}", daily_brief)
    else:
        formatted_prompt = prompt.replace("{symbol}", symbol)
    
    last_err: Optional[Exception] = None
    for attempt in range(1, 4):
        try:
            # Pylance/OpenAI typing can be overly strict for multimodal content; runtime is OK.
            messages_any: Any = [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": formatted_prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime};base64,{base64_image}",
                                "detail": VISION_DETAIL,
                            },
                        },
                    ],
                }
            ]

            response = client.chat.completions.create(
                model=VISION_MODEL,
                messages=messages_any,
                max_tokens=max_tokens,
                temperature=0.2,  # Low temperature for consistency
                response_format={"type": "json_object"},
            )

            content = response.choices[0].message.content

            if not content:
                logger.error(f"Empty response from Vision API. Response: {response}")
                raise ValueError("Vision API returned empty content")

            result = json.loads(content)

            # Guard against model copying example numbers (common when image is unclear).
            result = _sanitize_vision_result(symbol, result)

            logger.info(
                f"Vision analysis completed: bias={result.get('bias')}, confidence={result.get('confidence')}"
            )
            return result

        except Exception as e:
            last_err = e
            logger.error(f"Vision API error (attempt {attempt}/3): {e}")
            if attempt < 3:
                time.sleep(2 * attempt)

    if last_err is not None:
        raise last_err
    raise RuntimeError("Vision API failed for unknown reason")


def get_daily_strategic_brief(symbol: str, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
    '''Zwraca daily strategic brief.

    - Cache: max 24h
    - Jesli brak lub za stary -> analizuje najnowszy daily screenshot
    '''
    cache_file = CACHE_DIR / f"{_symbol_cache_key(symbol)}_daily_brief.json"

    # Sprawdz cache (fail-safe: if cache exists and force_refresh is False, never block on Vision)
    if not force_refresh and cache_file.exists():
        with open(cache_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        cached_time = datetime.fromisoformat(data["timestamp"])
        age = datetime.now(timezone.utc) - cached_time
        cached_brief = data.get("brief")

        if isinstance(cached_brief, dict):
            ok, why = _is_result_scale_plausible(symbol, cached_brief)
            if ok:
                if age < timedelta(hours=24):
                    logger.info(f"Using cached daily brief (age: {age.total_seconds()/3600:.1f}h)")
                else:
                    logger.warning(
                        f"Using STALE daily brief (age: {age.total_seconds()/3600:.1f}h) to avoid Vision call"
                    )
                return cached_brief

            logger.warning(f"Cached daily brief failed validation; sanitizing (no Vision call): {why}")
            sanitized = _sanitize_vision_result(symbol, cached_brief)
            _rewrite_cache_with_sanitized_brief(cache_file, data, sanitized)
            return sanitized

        # Non-dict payloads: return as-is.
        if age < timedelta(hours=24):
            logger.info(f"Using cached daily brief (age: {age.total_seconds()/3600:.1f}h)")
        else:
            logger.warning(
                f"Using STALE daily brief (age: {age.total_seconds()/3600:.1f}h) to avoid Vision call"
            )
        return cached_brief

    # Brak cache lub za stary -> nowa analiza
    logger.info("Daily brief cache miss or expired, analyzing new screenshot...")

    # Prefer true daily screenshots if present, but support collage modes that only capture
    # intraday TFs by falling back to the freshest available "higher timeframe" screenshot.
    allow_true_daily = str(os.getenv("DAILY_ALLOW_TRUE_DAILY_SCREENSHOT", "1")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    # Avoid spamming logs during fallback probing; the function logs a single summary warning if nothing is found.
    screenshot_daily = (
        find_latest_screenshot(symbol, "daily", warn_on_missing=False) if allow_true_daily else None
    )

    # New: allow a list of fallbacks (e.g. "15m,1h"). Backward compatible with DAILY_FALLBACK_TIMEFRAME.
    fallbacks_raw = (os.getenv("DAILY_FALLBACK_TIMEFRAMES", "") or "").strip()
    if fallbacks_raw:
        fallback_tfs = [x.strip() for x in fallbacks_raw.split(",") if x.strip()]
    else:
        single_fallback = (os.getenv("DAILY_FALLBACK_TIMEFRAME", "") or "").strip()
        # Default: prefer higher TFs, but support collage modes that capture only 15m+5m.
        fallback_tfs = [single_fallback] if single_fallback else ["15m", "1h", "5m"]

    screenshot_fallback = None
    fallback_used = None
    for tf in fallback_tfs:
        s = find_latest_screenshot(symbol, tf, warn_on_missing=False)
        if s is None:
            continue
        if screenshot_fallback is None or s.stat().st_mtime > screenshot_fallback.stat().st_mtime:
            screenshot_fallback = s
            fallback_used = tf

    screenshot = screenshot_daily
    if screenshot is None and screenshot_fallback is not None:
        screenshot = screenshot_fallback
        logger.info(f"Daily screenshot missing; using fallback {fallback_used}: {screenshot.name}")
    elif screenshot is not None and screenshot_fallback is not None:
        # If daily is stale compared to the freshest fallback, use the fresher fallback.
        try:
            stale_minutes = float(os.getenv("DAILY_FALLBACK_STALE_MINUTES", "180"))
        except Exception:
            stale_minutes = 180.0
        stale_seconds = max(0.0, stale_minutes) * 60.0
        try:
            if screenshot.stat().st_mtime + stale_seconds < screenshot_fallback.stat().st_mtime:
                screenshot = screenshot_fallback
                logger.info(f"Daily screenshot stale; using fallback {fallback_used}: {screenshot.name}")
        except Exception:
            pass

    if not screenshot:
        logger.warning(f"No daily-or-fallback screenshot found for {symbol} (daily or {fallback_tfs})")
        return None

    brief = analyze_screenshot_with_vision(
        screenshot,
        DAILY_ANALYSIS_PROMPT,
        symbol,
        max_tokens=500,
    )

    cache_data = {
        "symbol": symbol,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "screenshot_file": screenshot.name,
        "brief": brief,
    }

    with open(cache_file, "w", encoding="utf-8") as f:
        json.dump(cache_data, f, indent=2, ensure_ascii=False)

    logger.info(f"Daily brief cached: {cache_file}")
    return brief


def get_tactical_strategic_brief(
    symbol: str,
    force_refresh: bool = False,
    max_age_minutes: int = 30,
    timeframe: str = "15m",
    daily_brief: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    '''Zwraca tactical strategic brief (np. 15m, 5m).

    - Szuka w cache (max 30 min)
    - Wymaga daily brief jako kontekstu
    - Jesli brak lub za stary -> analizuje najnowszy screenshot 15m
    '''
    cache_file = _tactical_cache_file(symbol, timeframe)
    
    # Sprawdź cache (fail-safe: if cache exists and force_refresh is False, never block on Vision)
    # Opcjonalnie: ustaw TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES, aby wymusić odświeżenie Vision po przekroczeniu wieku.
    hard_max_raw = (os.getenv("TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES", "") or "").strip()
    try:
        hard_max_age_minutes = int(hard_max_raw) if hard_max_raw else 0
    except Exception:
        hard_max_age_minutes = 0

    if not force_refresh and cache_file.exists():
        with open(cache_file, 'r', encoding='utf-8') as f:
            data = json.load(f)

        cached_time = datetime.fromisoformat(data["timestamp"])
        age = datetime.now(timezone.utc) - cached_time
        cached_brief = data.get("brief")

        # If the cache is older than the hard max age, force refresh (Vision) instead of returning stale.
        if hard_max_age_minutes > 0 and age > timedelta(minutes=hard_max_age_minutes):
            logger.warning(
                f"Tactical brief older than hard max ({hard_max_age_minutes} min) -> forcing refresh (age: {age.total_seconds()/60:.1f} min)"
            )
            force_refresh = True
        else:
            force_refresh = False

        if not force_refresh and isinstance(cached_brief, dict):
            ok, why = _is_result_scale_plausible(symbol, cached_brief)
            if ok:
                if age < timedelta(minutes=max_age_minutes):
                    logger.info(f"Using cached tactical brief (age: {age.total_seconds()/60:.1f} min)")
                else:
                    logger.warning(
                        f"Using STALE tactical brief (age: {age.total_seconds()/60:.1f} min) to avoid Vision call"
                    )
                return cached_brief

            logger.warning(f"Cached tactical brief failed validation; sanitizing (no Vision call): {why}")
            sanitized = _sanitize_vision_result(symbol, cached_brief)
            _rewrite_cache_with_sanitized_brief(cache_file, data, sanitized)
            return sanitized

        if not force_refresh and age < timedelta(minutes=max_age_minutes):
            logger.info(f"Using cached tactical brief (age: {age.total_seconds()/60:.1f} min)")
            return cached_brief

        if not force_refresh:
            logger.warning(
                f"Using STALE tactical brief (age: {age.total_seconds()/60:.1f} min) to avoid Vision call"
            )
            return cached_brief
    
    # Brak cache lub za stary → nowa analiza
    logger.info("Tactical brief cache miss or expired, analyzing new screenshot...")
    
    # Pobierz daily brief (jako kontekst)
    if daily_brief is None:
        daily_brief = get_daily_strategic_brief(symbol)
    if not daily_brief:
        logger.warning("Cannot create tactical brief without daily context")
        return None
    
    # Znajdź screenshot dla danego interwału
    tf_label = (timeframe or "15m").strip().lower()
    screenshot = find_latest_screenshot(
        symbol,
        tf_label,
        allow_5m_strict_fallback=(tf_label in {"5m", "5", "5min", "5minute"}),
    )
    if not screenshot:
        logger.warning(f"No {tf_label} screenshot found for {symbol}")
        return None

    screenshot_valid: Optional[bool] = None
    if tf_label in {"5m", "5", "5min", "5minute"} and VISION_5M_STRICT_SCREENSHOT:
        try:
            screenshot_valid = _is_valid_vision_5m_screenshot(screenshot)
        except Exception:
            screenshot_valid = None
    
    # Analizuj (przekazujemy daily_brief jako parametr)
    brief = analyze_screenshot_with_vision(
        screenshot,
        _tactical_prompt(tf_label),
        symbol,
        max_tokens=400,
        daily_brief=json.dumps(daily_brief, indent=2)
    )
    
    # Zapisz do cache
    cache_data = {
        "symbol": symbol,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "screenshot_file": screenshot.name,
        "screenshot_valid": screenshot_valid,
        "daily_brief_used": daily_brief,
        "brief": brief
    }
    
    with open(cache_file, 'w', encoding='utf-8') as f:
        json.dump(cache_data, f, indent=2, ensure_ascii=False)
    
    logger.info(f"Tactical brief cached: {cache_file}")
    return brief


# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

def get_combined_strategic_context(symbol: str, tactical_timeframe: str = "15m") -> Optional[Dict[str, Any]]:
    '''Zwraca polaczony kontekst: daily + tactical brief.

    To jest glowna funkcja uzywana przez tactical_executor.
    '''
    daily = get_daily_strategic_brief(symbol)
    tf = (tactical_timeframe or "15m").strip()
    tactical = get_tactical_strategic_brief(symbol, timeframe=tf, daily_brief=daily)
    
    if not daily or not tactical:
        return None

    # Best-effort: read cache metadata to expose which screenshots were used
    daily_cache_file = CACHE_DIR / f"{_symbol_cache_key(symbol)}_daily_brief.json"
    tactical_cache_file = _tactical_cache_file(symbol, tf)

    daily_meta = {}
    tactical_meta = {}
    try:
        if daily_cache_file.exists():
            with open(daily_cache_file, "r", encoding="utf-8") as f:
                daily_meta = json.load(f) or {}
    except Exception:
        daily_meta = {}

    try:
        if tactical_cache_file.exists():
            with open(tactical_cache_file, "r", encoding="utf-8") as f:
                tactical_meta = json.load(f) or {}
    except Exception:
        tactical_meta = {}
    
    return {
        "symbol": symbol,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tactical_timeframe": tf,
        "daily_screenshot_file": daily_meta.get("screenshot_file"),
        "daily_brief_timestamp": daily_meta.get("timestamp"),
        "daily_perspective": daily,
        "tactical_screenshot_file": tactical_meta.get("screenshot_file"),
        "tactical_screenshot_valid": tactical_meta.get("screenshot_valid"),
        "tactical_brief_timestamp": tactical_meta.get("timestamp"),
        "tactical_perspective": tactical,
    }


def force_refresh_all_briefs(symbol: str, tactical_timeframe: str = "15m") -> None:
    '''Wymusza odswiezenie obu briefow (daily + tactical).

    Uzyj gdy nowe screeny zostaly dodane.
    '''
    logger.info(f"Force refreshing all briefs for {symbol}...")
    get_daily_strategic_brief(symbol, force_refresh=True)
    get_tactical_strategic_brief(symbol, force_refresh=True, timeframe=tactical_timeframe)
    logger.info("All briefs refreshed")


# =============================================================================
# MAIN (for testing)
# =============================================================================

if __name__ == "__main__":
    import sys
    
    # Test: python strategic_analyst.py BTC/USDT
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTC/USDT"
    
    print("=" * 70)
    print(f"STRATEGIC ANALYST TEST - {symbol}")
    print("=" * 70)
    
    # Test daily brief
    print("\n[1/2] Analyzing Daily Screenshot...")
    daily = get_daily_strategic_brief(symbol, force_refresh=True)
    if daily:
        print(json.dumps(daily, indent=2, ensure_ascii=False))
    else:
        print("Brak daily screenshot. Dodaj: screenshots/BTCUSDT_daily_YYYYMMDD_HHMMSS.png")
    
    # Test tactical brief
    print("\n[2/2] Analyzing 15m Screenshot...")
    tactical = get_tactical_strategic_brief(symbol, force_refresh=True)
    if tactical:
        print(json.dumps(tactical, indent=2, ensure_ascii=False))
    else:
        print("Brak 15m screenshot. Dodaj: screenshots/BTCUSDT_15m_YYYYMMDD_HHMMSS.png")
    
    # Combined
    if daily and tactical:
        print("\n[COMBINED CONTEXT]")
        combined = get_combined_strategic_context(symbol)
        print(json.dumps(combined, indent=2, ensure_ascii=False))
