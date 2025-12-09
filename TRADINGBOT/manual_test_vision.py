# manual_test_vision.py
"""
Kompletny test systemu Vision + Tactical execution.

WORKFLOW:
1. Załaduj screenshoty (daily + 15m)
2. Przeanalizuj je przez Vision API → Strategic Brief
3. Zbuduj tactical payload
4. Wyślij do Tactical AI → decision
5. Wyświetl rezultaty

WYMAGANE PLIKI:
- screenshots/BTCUSDT_daily_YYYYMMDD_HHMMSS.png
- screenshots/BTCUSDT_15m_YYYYMMDD_HHMMSS.png
"""

import sys
import json
import logging
from pathlib import Path

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("test_vision")

from strategic_analyst import (
    get_daily_strategic_brief,
    get_tactical_strategic_brief,
    get_combined_strategic_context,
    force_refresh_all_briefs
)
from tactical_executor import build_tactical_payload
from ai_call_tactical import call_tactical_ai


def print_section(title):
    """Helper: pretty print section header"""
    print("\n" + "=" * 70)
    print(f" {title}")
    print("=" * 70)


def test_vision_system(symbol: str, signal_direction: str, signal_tf: str):
    """
    Pełny test systemu Vision-based trading.
    """
    
    print_section(f"TEST: Vision-Based Trading System")
    print(f"Symbol: {symbol}")
    print(f"Signal: {signal_direction} @ {signal_tf}")
    print(f"\nKrok 1/5: Sprawdzanie screensh otów...")
    
    # Check if screenshots exist using new flexible naming
    from strategic_analyst import find_latest_screenshot
    
    daily_screen = find_latest_screenshot(symbol, "daily")
    tactical_screen = find_latest_screenshot(symbol, "15m")
    
    if not daily_screen:
        print(f"\n❌ Brak daily screenshot dla {symbol}")
        print(f"   Wymagana nazwa zawierająca: 'btc' (lub xrp/sol) + 'daily' (lub 1d/4h)")
        print(f"   Przykłady OK: btc_daily.png, BTCUSDT_daily_20251206.png, screenshot_bitcoin_1d.png")
        return False
    
    if not tactical_screen:
        print(f"\n❌ Brak 15m screenshot dla {symbol}")
        print(f"   Wymagana nazwa zawierająca: 'btc' (lub xrp/sol) + '15m' (lub 15min)")
        print(f"   Przykłady OK: btc_15m.png, BTCUSDT_15m_20251206.png, xrp15min.png")
        return False
    
    print(f"✅ Daily screenshot: {daily_screen.name}")
    print(f"✅ 15m screenshot: {tactical_screen.name}")
    
    # Step 2: Analyze screenshots (Vision API)
    print_section("Krok 2/5: Analiza Daily Screenshot (Vision API)")
    
    try:
        daily_brief = get_daily_strategic_brief(symbol, force_refresh=True)
        if not daily_brief:
            print("❌ Daily analysis failed")
            return False
        
        print("✅ Daily Brief:")
        print(f"   Bias: {daily_brief['bias']} (confidence: {daily_brief['confidence']})")
        print(f"   Trend: {daily_brief['trend']}")
        print(f"   Structure: {daily_brief['structure']}")
        print(f"   Key Levels:")
        print(f"     Support: {daily_brief['key_levels']['support']}")
        print(f"     Resistance: {daily_brief['key_levels']['resistance']}")
        print(f"   Summary: {daily_brief['summary'][:100]}...")
        
    except Exception as e:
        print(f"❌ Daily analysis error: {e}")
        logger.error(f"Daily analysis failed: {e}", exc_info=True)
        return False
    
    # Step 3: Analyze 15m screenshot
    print_section("Krok 3/5: Analiza 15m Screenshot (Vision API)")
    
    try:
        tactical_brief = get_tactical_strategic_brief(symbol, force_refresh=True)
        if not tactical_brief:
            print("❌ Tactical analysis failed")
            return False
        
        print("✅ Tactical Brief:")
        print(f"   Bias: {tactical_brief['bias']} (confidence: {tactical_brief['confidence']})")
        print(f"   Alignment with daily: {tactical_brief['alignment_with_daily']}")
        print(f"   Local trend: {tactical_brief['local_trend']}")
        print(f"   Entry Setup:")
        setup = tactical_brief['entry_setup']
        print(f"     Type: {setup['type']}")
        print(f"     Direction: {setup.get('direction', 'N/A')}")
        print(f"     Trigger zone: {setup.get('trigger_zone', 'N/A')}")
        print(f"     Invalidation: {setup.get('invalidation', 'N/A')}")
        print(f"   Summary: {tactical_brief['summary'][:100]}...")
        
    except Exception as e:
        print(f"❌ Tactical analysis error: {e}")
        logger.error(f"Tactical analysis failed: {e}", exc_info=True)
        return False
    
    # Step 4: Build tactical payload
    print_section("Krok 4/5: Budowanie Tactical Payload")
    
    try:
        payload = build_tactical_payload(symbol, signal_direction, signal_tf)
        if not payload:
            print("❌ Tactical payload build failed (likely signal rejected by bias)")
            print(f"   Daily bias: {daily_brief['bias']}")
            print(f"   Tactical bias: {tactical_brief['bias']}")
            print(f"   Signal direction: {signal_direction}")
            print("\n⚠️ To nie jest błąd - to pre-filter w akcji!")
            return False
        
        print("✅ Payload built successfully")
        print(f"   Candles: {len(payload['candles']['1m'])} × 1m + {len(payload['candles']['5m'])} × 5m")
        print(f"   Indicators: {list(payload['indicators'].keys())}")
        print(f"   Last price: {payload['indicators']['last_close']}")
        
        # Estimate payload size
        payload_json = json.dumps(payload, ensure_ascii=False)
        payload_chars = len(payload_json)
        payload_tokens_est = payload_chars // 4  # rough estimate
        
        print(f"\n   Payload size estimate:")
        print(f"     Characters: {payload_chars:,}")
        print(f"     Tokens (est): ~{payload_tokens_est:,}")
        
    except Exception as e:
        print(f"❌ Payload build error: {e}")
        logger.error(f"Payload build failed: {e}", exc_info=True)
        return False
    
    # Step 5: Call Tactical AI
    print_section("Krok 5/5: Tactical AI Decision")
    
    try:
        decision = call_tactical_ai(payload)
        
        print("✅ AI Decision received:")
        print(json.dumps(decision, indent=2, ensure_ascii=False))
        
        # Summary
        print_section("PODSUMOWANIE")
        
        print(f"📊 Vision Analysis:")
        print(f"   Daily bias: {daily_brief['bias']} ({daily_brief['confidence']:.0%} confidence)")
        print(f"   Tactical bias: {tactical_brief['bias']} ({tactical_brief['confidence']:.0%} confidence)")
        print(f"   Entry setup: {tactical_brief['entry_setup']['type']} → {tactical_brief['entry_setup'].get('direction', 'WAIT')}")
        
        print(f"\n🎯 Tactical Decision:")
        print(f"   Decision: {decision['decision']}")
        print(f"   Reason: {decision['reason']}")
        print(f"   SL: {decision['sl_percent']:.2f}%")
        print(f"   TP: {decision['tp_percent']:.2f}%")
        print(f"   Entry type: {decision.get('entry_type', 'N/A')}")
        print(f"   Confidence: {decision.get('confidence_score', 0.0):.0%}")
        
        # R:R calculation
        if decision['sl_percent'] > 0 and decision['tp_percent'] > 0:
            rr_ratio = decision['tp_percent'] / decision['sl_percent']
            print(f"   Risk:Reward: 1:{rr_ratio:.2f}")
        
        return True
        
    except Exception as e:
        print(f"❌ Tactical AI error: {e}")
        logger.error(f"Tactical AI failed: {e}", exc_info=True)
        return False


def main():
    """
    Main test runner.
    """
    # Parse args
    if len(sys.argv) < 2:
        print("Usage: python manual_test_vision.py <symbol> [direction] [timeframe]")
        print("Example: python manual_test_vision.py BTC/USDT SHORT 15m")
        sys.exit(1)
    
    symbol = sys.argv[1]
    direction = sys.argv[2] if len(sys.argv) > 2 else "SHORT"
    timeframe = sys.argv[3] if len(sys.argv) > 3 else "15m"
    
    success = test_vision_system(symbol, direction, timeframe)
    
    if success:
        print("\n✅ Test completed successfully!")
        print("\n💡 Next steps:")
        print("   1. Zapisz nowe screeny (inne godziny) i przetestuj ponownie")
        print("   2. Testuj różne sygnały (LONG vs SHORT, 5m vs 15m)")
        print("   3. Sprawdź czy AI decisions są sensowne")
        print("   4. Gdy gotowy → integruj z webhook (tv_webhook.py)")
    else:
        print("\n❌ Test failed - sprawdź logi powyżej")
        print("\n💡 Troubleshooting:")
        print("   1. Czy screenshoty są w katalogu screenshots/?")
        print("   2. Czy naming convention poprawny? (BTCUSDT_daily_*, BTCUSDT_15m_*)")
        print("   3. Czy OPENAI_API_KEY jest ustawiony w .env?")
        print("   4. Czy masz kredyty na koncie OpenAI?")


if __name__ == "__main__":
    main()
