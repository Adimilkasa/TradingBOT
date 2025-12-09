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
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, Dict, Any

from dotenv import load_dotenv
from openai import OpenAI

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("strategic_analyst")

# Ścieżki
SCREENSHOTS_DIR = Path(__file__).parent / "screenshots"
CACHE_DIR = Path(__file__).parent / "strategic_cache"

SCREENSHOTS_DIR.mkdir(exist_ok=True)
CACHE_DIR.mkdir(exist_ok=True)

# OpenAI client
load_dotenv(r"C:\Users\mm\Documents\secret\.env")
api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    raise RuntimeError("Brak OPENAI_API_KEY w .env")

client = OpenAI(api_key=api_key)


# =============================================================================
# PROMPTS
# =============================================================================

DAILY_ANALYSIS_PROMPT = """
You are an expert technical analyst reviewing a price chart for EDUCATIONAL purposes only.

SCREENSHOT: {symbol} chart showing Daily/4h timeframe with several weeks of price history.

TASK:
Analyze the chart structure and identify key technical patterns for learning purposes.

LOOK FOR:
1. **MAIN TREND**: Is the market in uptrend/downtrend/sideways (last 2-4 weeks)?
2. **STRUCTURE**: Higher Highs + Higher Lows (uptrend)? Lower Highs + Lower Lows (downtrend)? Ranging?
3. **KEY LEVELS**: 
   - Support (where buyers defend)
   - Resistance (where sellers defend)
   - Provide SPECIFIC PRICES (e.g., 95200, 94500)
4. **PATTERNS** (if visible):
   - Double Top/Bottom
   - Head & Shoulders
   - Triangle/Wedge
   - Channels
5. **MOMENTUM**: Is the trend strengthening or weakening?

RESPONSE (JSON, max 200 words):
{{{{
  "timeframe": "daily",
  "bias": "BULLISH" | "BEARISH" | "NEUTRAL",
  "confidence": 0.0-1.0,
  "trend": "strong_uptrend" | "weak_uptrend" | "downtrend" | "sideways" | "ranging",
  "structure": "HH-HL forming" | "LH-LL confirmed" | "no clear structure",
  "key_levels": {{{{
    "resistance": [95500, 96200],
    "support": [94200, 93800]
  }}}},
  "patterns_detected": ["double_top at 95800", "descending triangle"],
  "momentum": "strengthening" | "weakening" | "stable",
  "summary": "Brief description (2-3 sentences)"
}}}}

CRITICAL: Provide SPECIFIC PRICES, not vague terms like "around resistance"!
NOTE: This is for educational technical analysis only, not financial advice.
"""


TACTICAL_ANALYSIS_PROMPT = """
You are an expert technical analyst reviewing a 15-minute price chart for EDUCATIONAL purposes.

SCREENSHOT: {symbol} chart - 15m timeframe (last few hours visible).

DAILY CONTEXT (from previous analysis):
{daily_brief}

TASK:
Based on the daily structure + current 15m chart, determine the technical BIAS for the next 30-60 minutes for learning purposes.

LOOK FOR:
1. **DOES DAILY BIAS CONFIRM?**
   - If daily = BULLISH, does 15m show a pullback setup for potential LONG?
   - If daily = BEARISH, does 15m show rejection for potential SHORT?
   
2. **LOCAL STRUCTURES** (15m):
   - Mini trend (last 2-4h)
   - Swing high/low
   - Rejection candles (pin bars, long wicks)
   
3. **KEY MOMENTS**:
   - Is price testing daily support/resistance?
   - Breakout from mini range?
   - Pullback to EMA/trend line?
   
4. **ENTRY SETUP** (if visible):
   - "Wait for pullback to 94800 then potential LONG"
   - "Potential SHORT on rejection at 95200"
   - "Breakout above 95000 = possible continuation"

RESPONSE (JSON, max 150 words):
{{{{
  "timeframe": "15m",
  "bias": "BULLISH" | "BEARISH" | "NEUTRAL",
  "confidence": 0.0-1.0,
  "alignment_with_daily": "aligned" | "diverging" | "neutral",
  "local_trend": "mini_uptrend" | "mini_downtrend" | "choppy",
  "price_action": "bullish_structure" | "bearish_pressure" | "ranging",
  "entry_setup": {{{{
    "type": "pullback" | "breakout" | "rejection" | "wait",
    "direction": "LONG" | "SHORT" | null,
    "trigger_zone": [94800, 95000],
    "invalidation": 94500
  }}}},
  "immediate_levels": {{{{
    "resistance": 95200,
    "support": 94800
  }}}},
  "summary": "Brief setup description (2-3 sentences)"
}}}}

CRITICAL: 
- If no clear setup → type: "wait", direction: null
- Provide SPECIFIC PRICES for entry zones!
NOTE: This is for educational technical analysis only, not financial advice.
"""


# =============================================================================
# CORE FUNCTIONS
# =============================================================================

def find_latest_screenshot(symbol: str, timeframe_type: str) -> Optional[Path]:
    """
    Szuka najnowszego screenshota dla danego symbolu i typu TF.
    
    UPROSZCZONA KONWENCJA:
    - Akceptuje DOWOLNĄ nazwę PNG
    - Rozpoznaje symbol: musi zawierać 'btc' lub 'xrp' lub 'sol' (case-insensitive)
    - Rozpoznaje typ: 
      - 'daily' jeśli nazwa zawiera 'daily' lub '1d' lub '4h'
      - '15m' jeśli nazwa zawiera '15m' lub '15min'
    
    Przykłady:
    - btc_daily.png ✅
    - BTCUSDT_daily_20251206.png ✅
    - screenshot_btc_1d.png ✅
    - xrp15m.png ✅
    - bitcoin_chart_15min.png ✅
    """
    # Normalizuj symbol (BTC/USDT → btc)
    symbol_short = symbol.split('/')[0].lower()  # 'BTC/USDT' → 'btc'
    
    # Keywords dla timeframe
    if timeframe_type == 'daily':
        tf_keywords = ['daily', '1d', '4h']
    else:  # '15m'
        tf_keywords = ['15m', '15min']
    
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
        if not any(kw in name_lower for kw in tf_keywords):
            continue
        
        matching_files.append(f)
    
    if not matching_files:
        logger.warning(f"No screenshots found for {symbol} ({timeframe_type}). Searched for files containing '{symbol_short}' and {tf_keywords}")
        return None
    
    # Sortuj po modification time (najnowszy = ostatnio zapisany)
    matching_files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    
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
    
    # Wczytaj image jako base64
    with open(screenshot_path, "rb") as img_file:
        base64_image = base64.b64encode(img_file.read()).decode('utf-8')
    
    # Format promptu (używamy f-string aby uniknąć konfliktów z JSON w promptach)
    if "{daily_brief}" in prompt:
        formatted_prompt = prompt.replace("{symbol}", symbol).replace("{daily_brief}", daily_brief)
    else:
        formatted_prompt = prompt.replace("{symbol}", symbol)
    
    try:
        response = client.chat.completions.create(
            model="gpt-4o",  # GPT-4 with vision
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": formatted_prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{base64_image}",
                                "detail": "high"  # high quality analysis
                            }
                        }
                    ]
                }
            ],
            max_tokens=max_tokens,
            temperature=0.2,  # Low temperature for consistency
            response_format={"type": "json_object"}
        )
        
        content = response.choices[0].message.content
        
        if not content:
            logger.error(f"Empty response from Vision API. Response: {response}")
            raise ValueError("Vision API returned empty content")
        
        result = json.loads(content)
        
        logger.info(f"Vision analysis completed: bias={result.get('bias')}, confidence={result.get('confidence')}")
        return result
        
    except Exception as e:
        logger.error(f"Vision API error: {e}")
        raise


def get_daily_strategic_brief(symbol: str, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
    """
    Zwraca Daily Strategic Brief.
    
    - Szuka w cache (max 24h stary)
    - Jeśli brak lub stary → analizuje najnowszy daily screenshot
    """
    cache_file = CACHE_DIR / f"{symbol.replace('/', '')}_daily_brief.json"
    
    # Sprawdź cache
    if not force_refresh and cache_file.exists():
        with open(cache_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        # Sprawdź wiek (max 24h)
        cached_time = datetime.fromisoformat(data["timestamp"])
        age = datetime.now(timezone.utc) - cached_time
        
        if age < timedelta(hours=24):
            logger.info(f"Using cached daily brief (age: {age.total_seconds()/3600:.1f}h)")
            return data["brief"]
    
    # Brak cache lub za stary → nowa analiza
    logger.info("Daily brief cache miss or expired, analyzing new screenshot...")
    
    screenshot = find_latest_screenshot(symbol, "daily")
    if not screenshot:
        logger.warning(f"No daily screenshot found for {symbol}")
        return None
    
    # Analizuj
    brief = analyze_screenshot_with_vision(
        screenshot,
        DAILY_ANALYSIS_PROMPT,
        symbol,
        max_tokens=500
    )
    
    # Zapisz do cache
    cache_data = {
        "symbol": symbol,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "screenshot_file": screenshot.name,
        "brief": brief
    }
    
    with open(cache_file, 'w', encoding='utf-8') as f:
        json.dump(cache_data, f, indent=2, ensure_ascii=False)
    
    logger.info(f"Daily brief cached: {cache_file}")
    return brief


def get_tactical_strategic_brief(
    symbol: str,
    force_refresh: bool = False,
    max_age_minutes: int = 30
) -> Optional[Dict[str, Any]]:
    """
    Zwraca Tactical Strategic Brief (15m timeframe).
    
    - Szuka w cache (max 30 min stary)
    - Wymaga daily brief jako kontekstu
    - Jeśli brak lub stary → analizuje najnowszy 15m screenshot
    """
    cache_file = CACHE_DIR / f"{symbol.replace('/', '')}_tactical_brief.json"
    
    # Sprawdź cache
    if not force_refresh and cache_file.exists():
        with open(cache_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        # Sprawdź wiek
        cached_time = datetime.fromisoformat(data["timestamp"])
        age = datetime.now(timezone.utc) - cached_time
        
        if age < timedelta(minutes=max_age_minutes):
            logger.info(f"Using cached tactical brief (age: {age.total_seconds()/60:.1f} min)")
            return data["brief"]
    
    # Brak cache lub za stary → nowa analiza
    logger.info("Tactical brief cache miss or expired, analyzing new screenshot...")
    
    # Pobierz daily brief (jako kontekst)
    daily_brief = get_daily_strategic_brief(symbol)
    if not daily_brief:
        logger.warning("Cannot create tactical brief without daily context")
        return None
    
    # Znajdź 15m screenshot
    screenshot = find_latest_screenshot(symbol, "15m")
    if not screenshot:
        logger.warning(f"No 15m screenshot found for {symbol}")
        return None
    
    # Analizuj (przekazujemy daily_brief jako parametr)
    brief = analyze_screenshot_with_vision(
        screenshot,
        TACTICAL_ANALYSIS_PROMPT,
        symbol,
        max_tokens=400,
        daily_brief=json.dumps(daily_brief, indent=2)
    )
    
    # Zapisz do cache
    cache_data = {
        "symbol": symbol,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "screenshot_file": screenshot.name,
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

def get_combined_strategic_context(symbol: str) -> Optional[Dict[str, Any]]:
    """
    Zwraca połączony kontekst: daily + tactical brief.
    To jest główna funkcja używana przez tactical_executor.
    """
    daily = get_daily_strategic_brief(symbol)
    tactical = get_tactical_strategic_brief(symbol)
    
    if not daily or not tactical:
        return None
    
    return {
        "symbol": symbol,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "daily_perspective": daily,
        "tactical_perspective": tactical,
    }


def force_refresh_all_briefs(symbol: str) -> None:
    """
    Wymusza odświeżenie obu briefów (daily + tactical).
    Użyj gdy nowe screeny zostały dodane.
    """
    logger.info(f"Force refreshing all briefs for {symbol}...")
    get_daily_strategic_brief(symbol, force_refresh=True)
    get_tactical_strategic_brief(symbol, force_refresh=True)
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
        print("❌ No daily screenshot found. Please add: screenshots/BTCUSDT_daily_YYYYMMDD_HHMMSS.png")
    
    # Test tactical brief
    print("\n[2/2] Analyzing 15m Screenshot...")
    tactical = get_tactical_strategic_brief(symbol, force_refresh=True)
    if tactical:
        print(json.dumps(tactical, indent=2, ensure_ascii=False))
    else:
        print("❌ No 15m screenshot found. Please add: screenshots/BTCUSDT_15m_YYYYMMDD_HHMMSS.png")
    
    # Combined
    if daily and tactical:
        print("\n[COMBINED CONTEXT]")
        combined = get_combined_strategic_context(symbol)
        print(json.dumps(combined, indent=2, ensure_ascii=False))
