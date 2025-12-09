"""
Test webhook integration with Vision system.
Simulates TradingView alert → Webhook → Vision → AI → Trade Plan
"""

import json
import requests
import time

WEBHOOK_URL = "http://127.0.0.1:8000/tv-webhook"

def send_test_alert(symbol, direction, timeframe):
    """Send test alert to webhook server."""
    
    payload = {
        "symbol": symbol,
        "direction": direction,
        "timeframe": timeframe,
        "label": "test_alert",
        "note": "Manual test via simulate_webhook_vision.py"
    }
    
    print("\n" + "="*70)
    print(f"🚀 SENDING TEST ALERT")
    print("="*70)
    print(f"Symbol: {symbol}")
    print(f"Direction: {direction}")
    print(f"Timeframe: {timeframe}")
    print(f"URL: {WEBHOOK_URL}")
    print()
    
    try:
        start_time = time.time()
        response = requests.post(WEBHOOK_URL, json=payload, timeout=60)
        elapsed = time.time() - start_time
        
        print(f"⏱️  Response time: {elapsed:.2f}s")
        print(f"📊 Status code: {response.status_code}")
        print()
        
        if response.status_code == 200:
            result = response.json()
            print("✅ WEBHOOK RESPONSE:")
            print("-" * 70)
            
            # Main status
            print(f"Status: {result.get('status')}")
            print(f"Symbol: {result.get('symbol')}")
            print(f"Direction: {result.get('direction')}")
            print(f"Timeframe: {result.get('timeframe')}")
            print()
            
            # AI Decision
            decision = result.get('decision', {})
            print("🤖 AI DECISION:")
            print(f"  Action: {decision.get('decision')}")
            print(f"  Strategy: {decision.get('chosen_strategy')}")
            print(f"  Reason: {decision.get('reason')}")
            print(f"  SL: {decision.get('sl_percent')}%")
            print(f"  TP: {decision.get('tp_percent')}%")
            print()
            
            # Trade Plan
            trade_plan = result.get('trade_plan', {})
            print("📋 TRADE PLAN:")
            print(f"  Status: {trade_plan.get('status')}")
            if trade_plan.get('status') == 'ok':
                entry = trade_plan.get('entry', {})
                print(f"  Entry Type: {entry.get('type')}")
                print(f"  Entry Price: {entry.get('price')}")
                print(f"  Position Size: {trade_plan.get('quantity')} contracts")
                print(f"  Stop Loss: {trade_plan.get('sl_price')}")
                print(f"  Take Profit: {trade_plan.get('tp_price')}")
            else:
                print(f"  Reason: {trade_plan.get('reason')}")
            print()
            
            # Bybit Execution
            bybit = result.get('bybit', {})
            print("🔄 BYBIT EXECUTION:")
            print(f"  Status: {bybit.get('status')}")
            if bybit.get('status') == 'ok':
                print(f"  Order ID: {bybit.get('order_id')}")
                print(f"  Filled: {bybit.get('filled_qty')}")
            else:
                print(f"  Reason: {bybit.get('reason')}")
            
            print()
            print("="*70)
            
            return result
            
        else:
            print(f"❌ ERROR: {response.status_code}")
            print(response.text)
            return None
            
    except requests.exceptions.ConnectionError:
        print("❌ CONNECTION ERROR")
        print("Is webhook server running? Start with: python tv_webhook.py")
        return None
    except Exception as e:
        print(f"❌ EXCEPTION: {e}")
        return None


def check_server():
    """Check if webhook server is running."""
    try:
        response = requests.get("http://127.0.0.1:8000/metrics", timeout=5)
        if response.status_code == 200:
            metrics = response.json()
            print("\n📊 SERVER METRICS:")
            print(f"  Webhooks received: {metrics.get('webhooks_received')}")
            print(f"  Webhooks processed: {metrics.get('webhooks_processed')}")
            print(f"  Trades attempted: {metrics.get('trades_attempted')}")
            print(f"  Trades successful: {metrics.get('trades_successful')}")
            return True
    except:
        pass
    return False


if __name__ == "__main__":
    import sys
    
    print("\n" + "="*70)
    print("🧪 VISION WEBHOOK INTEGRATION TEST")
    print("="*70)
    
    # Check if server is running
    if not check_server():
        print("\n⚠️  Webhook server not detected!")
        print("Start server with: python tv_webhook.py")
        print()
        sys.exit(1)
    
    # Parse arguments or use defaults
    if len(sys.argv) >= 4:
        symbol = sys.argv[1]
        direction = sys.argv[2].upper()
        timeframe = sys.argv[3]
    else:
        # Default test
        symbol = "BTC/USDT"
        direction = "SHORT"
        timeframe = "15m"
        print(f"\n💡 Using default test: {symbol} {direction} @ {timeframe}")
        print(f"Usage: python {sys.argv[0]} SYMBOL DIRECTION TIMEFRAME")
        print(f"Example: python {sys.argv[0]} BTC/USDT LONG 15m")
    
    # Send test alert
    result = send_test_alert(symbol, direction, timeframe)
    
    # Show final metrics
    if result:
        print("\n📈 UPDATED METRICS:")
        check_server()
    
    print()
