"""
Test nowych filtrów wolumenu i wybić
"""

import json
from utils.candles import build_market_with_indicators

def test_filters():
    """Test czy nowe filtry są dodawane do market data"""
    
    print("🔍 Testing volume and breakout filters...")
    print("=" * 60)
    
    symbol = "BTC/USDT"
    
    # Build market with indicators
    market = build_market_with_indicators(symbol, ignore_ttl=True)
    
    if not market:
        print("❌ Failed to build market data")
        return
    
    indicators = market.get("indicators", {})
    
    # Check volume spike filters
    print("\n📊 VOLUME SPIKE FILTERS:")
    print("-" * 60)
    
    for tf in ["1m", "5m", "15m"]:
        key = f"volume_spike_{tf}"
        if key in indicators:
            vol_data = indicators[key]
            print(f"\n{tf} timeframe:")
            print(f"  Current volume: {vol_data.get('current_volume')}")
            print(f"  Avg volume: {vol_data.get('avg_volume')}")
            print(f"  Ratio: {vol_data.get('volume_ratio'):.2f}x" if vol_data.get('volume_ratio') else "  Ratio: N/A")
            print(f"  Is spike: {vol_data.get('is_spike')}")
            print(f"  Spike strength: {vol_data.get('spike_strength'):.2f}" if vol_data.get('spike_strength') else "  Spike strength: N/A")
            print(f"  Valid: {vol_data.get('valid')}")
        else:
            print(f"\n❌ {tf}: NOT FOUND")
    
    # Check breakout filters
    print("\n\n🚀 BREAKOUT DETECTION FILTERS:")
    print("-" * 60)
    
    breakout_configs = [
        ("5m", 30),
        ("15m", 20),
        ("1h", 12),
    ]
    
    for tf, lookback in breakout_configs:
        key = f"breakout_{tf}"
        if key in indicators:
            br_data = indicators[key]
            print(f"\n{tf} timeframe (lookback={lookback}):")
            print(f"  Breakout type: {br_data.get('breakout_type')}")
            print(f"  Breakout strength: {br_data.get('breakout_strength'):.3f}" if br_data.get('breakout_strength') else "  Breakout strength: N/A")
            print(f"  Range: [{br_data.get('range_low'):.2f}, {br_data.get('range_high'):.2f}]" if br_data.get('range_low') else "  Range: N/A")
            print(f"  Current close: {br_data.get('current_close'):.2f}" if br_data.get('current_close') else "  Current close: N/A")
            print(f"  Valid: {br_data.get('valid')}")
        else:
            print(f"\n❌ {tf}: NOT FOUND")
    
    # Summary
    print("\n\n" + "=" * 60)
    print("✅ Filter test completed!")
    
    # Count filters
    vol_filters = sum(1 for k in indicators if k.startswith("volume_spike_"))
    br_filters = sum(1 for k in indicators if k.startswith("breakout_"))
    
    print(f"📈 Volume filters added: {vol_filters}/3")
    print(f"🎯 Breakout filters added: {br_filters}/3")
    
    if vol_filters == 3 and br_filters == 3:
        print("\n🎉 All filters working correctly!")
    else:
        print("\n⚠️ Some filters missing!")
    
    return market


if __name__ == "__main__":
    test_filters()
