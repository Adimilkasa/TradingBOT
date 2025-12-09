#!/usr/bin/env python3
"""
Test nowego AI consultation flow z konkretnymi cenami.
"""

import json
import sys
from pathlib import Path

# Add parent dir to path
sys.path.insert(0, str(Path(__file__).parent))

from ai_call_tactical import call_tactical_ai
from trade_planner import build_trade_plan


def test_ai_with_prices():
    """Test AI decision z konkretnymi cenami."""
    
    print("=" * 80)
    print("🧪 TEST: AI Consultation Flow - Konkretne Ceny")
    print("=" * 80)
    
    # Mock payload
    payload = {
        "symbol": "BTC/USDT",
        "signal": {
            "direction": "LONG",
            "timeframe": "15m"
        },
        "strategic_context": {
            "daily_perspective": {
                "bias": "BULLISH",
                "confidence": 0.85,
                "trend": "uptrend",
                "key_levels": {
                    "support": [49500, 49000],
                    "resistance": [51000, 51500]
                },
                "summary": "Strong uptrend with higher highs"
            },
            "tactical_perspective": {
                "bias": "BULLISH",
                "confidence": 0.78,
                "entry_setup": {
                    "type": "pullback",
                    "direction": "LONG",
                    "trigger_zone": [50000, 50100],
                    "invalidation": 49700
                },
                "immediate_levels": {
                    "resistance": 50800,
                    "support": 49850
                }
            }
        },
        "candles": {
            "1m": [[1733443200000, 50050, 50080, 50040, 50060, 1.5]] * 30,
            "5m": [[1733443200000, 50000, 50100, 49950, 50060, 7.2]] * 12
        },
        "indicators": {
            "last_close": 50060,
            "ema20_5m": 50100,
            "ema50_5m": 50200,
            "rsi14_1m": 38.5
        },
        "capital_profile": {
            "total_equity": 1000.0,
            "risk_per_trade_pct": 2.0
        }
    }
    
    print("\n📊 PAYLOAD:")
    print(f"  Symbol: {payload['symbol']}")
    print(f"  Signal: {payload['signal']['direction']} @ {payload['indicators']['last_close']}")
    print(f"  Strategic Bias: {payload['strategic_context']['daily_perspective']['bias']}")
    print(f"  Tactical Bias: {payload['strategic_context']['tactical_perspective']['bias']}")
    print(f"  Setup Type: {payload['strategic_context']['tactical_perspective']['entry_setup']['type']}")
    print(f"  Trigger Zone: {payload['strategic_context']['tactical_perspective']['entry_setup']['trigger_zone']}")
    print(f"  Invalidation: {payload['strategic_context']['tactical_perspective']['entry_setup']['invalidation']}")
    print(f"  RSI 1m: {payload['indicators']['rsi14_1m']}")
    
    print("\n🤖 Calling AI...")
    try:
        decision = call_tactical_ai(payload)
        
        print("\n✅ AI DECISION:")
        print(json.dumps(decision, indent=2, ensure_ascii=False))
        
        # Sprawdź format odpowiedzi
        print("\n🔍 VALIDATING FORMAT:")
        dec_type = decision.get("decision")
        print(f"  Decision: {dec_type}")
        
        if dec_type == "GO":
            entry = decision.get("entry_price")
            sl = decision.get("sl_price")
            tp = decision.get("tp_price")
            
            print(f"  Entry Price: {entry}")
            print(f"  SL Price: {sl}")
            print(f"  TP Price: {tp}")
            
            if entry and sl and tp:
                risk = entry - sl
                reward = tp - entry
                rr = reward / risk if risk > 0 else 0
                print(f"  Risk: {risk:.2f} USDT")
                print(f"  Reward: {reward:.2f} USDT")
                print(f"  R:R Ratio: {rr:.2f}")
                
                if rr >= 1.5:
                    print("  ✅ R:R ratio OK (>= 1.5)")
                else:
                    print("  ⚠️  R:R ratio LOW (< 1.5)")
            else:
                print("  ❌ Missing prices in GO decision!")
                
        elif dec_type == "DELAY":
            wait_price = decision.get("wait_for_price")
            print(f"  Wait for price: {wait_price}")
            if wait_price:
                current = payload['indicators']['last_close']
                diff = ((wait_price - current) / current) * 100
                print(f"  Distance: {diff:.2f}% from current")
                print("  ✅ DELAY with target price specified")
            else:
                print("  ⚠️  DELAY without wait_for_price")
                
        elif dec_type == "NO":
            print("  ✅ Setup rejected")
        
        print(f"\n  Reason: {decision.get('reason')}")
        print(f"  Confidence: {decision.get('confidence_score', 0):.2f}")
        
        # Test trade_planner
        if dec_type == "GO":
            print("\n📋 Testing trade_planner...")
            try:
                trade_plan = build_trade_plan(payload, decision)
                
                print("\n✅ TRADE PLAN:")
                print(f"  Status: {trade_plan.get('status')}")
                
                if trade_plan.get('status') == 'ok':
                    print(f"  Side: {trade_plan.get('side')}")
                    print(f"  Entry: {trade_plan.get('entry_price')}")
                    print(f"  SL: {trade_plan.get('sl_price')}")
                    print(f"  TP: {trade_plan.get('tp_price')}")
                    print(f"  Qty: {trade_plan.get('qty'):.4f}")
                    print(f"  Risk: {trade_plan.get('risk_usdt'):.2f} USDT")
                    print(f"  Position Value: {trade_plan.get('position_value_usdt'):.2f} USDT")
                    print("  ✅ Trade plan built successfully!")
                else:
                    print(f"  ❌ Trade plan failed: {trade_plan.get('reason')}")
                    
            except Exception as e:
                print(f"  ❌ Trade planner error: {e}")
                import traceback
                traceback.print_exc()
        
    except Exception as e:
        print(f"\n❌ AI CALL FAILED: {e}")
        import traceback
        traceback.print_exc()
        return False
    
    print("\n" + "=" * 80)
    print("✅ TEST COMPLETED")
    print("=" * 80)
    return True


if __name__ == "__main__":
    success = test_ai_with_prices()
    sys.exit(0 if success else 1)
