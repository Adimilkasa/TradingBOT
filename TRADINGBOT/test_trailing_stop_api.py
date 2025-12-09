#!/usr/bin/env python3
"""
Test trailing stop update w Bybit API.
Sprawdza czy funkcja _update_bybit_stop_loss() działa poprawnie.
"""

import logging
from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("test_trailing")

from account_info import create_bybit_client
from position_monitor import _update_bybit_stop_loss


def test_trailing_stop_update():
    """
    Test update SL w Bybit (DRY RUN - wymaga otwartej pozycji).
    """
    
    print("\n" + "="*70)
    print("TEST: Bybit Trailing Stop API Update")
    print("="*70 + "\n")
    
    # 1. Połączenie z Bybit
    try:
        exchange = create_bybit_client()
        print("✅ Connected to Bybit API\n")
    except Exception as e:
        print(f"❌ Failed to connect to Bybit: {e}")
        return
    
    # 2. Test parametry (WYMAGA OTWARTEJ POZYCJI!)
    test_symbol = "BTC/USDT:USDT"  # Format CCXT
    test_sl_price = 95000.0  # Przykładowy nowy SL
    test_position_side = "LONG"
    
    print(f"Test parameters:")
    print(f"  Symbol: {test_symbol}")
    print(f"  New SL: ${test_sl_price:,.2f}")
    print(f"  Position: {test_position_side}")
    print()
    
    # 3. WAŻNE: Sprawdź czy jest otwarta pozycja
    print("⚠️  WARNING: This test requires an OPEN position on Bybit!")
    print("⚠️  If no position exists, the API call will fail.")
    print()
    
    confirmation = input("Do you have an OPEN BTC/USDT position? (yes/no): ").strip().lower()
    
    if confirmation != "yes":
        print("\n❌ Test cancelled. Open a position first or modify test_symbol.")
        return
    
    # 4. Wywołanie funkcji update SL
    print("\n🔄 Calling _update_bybit_stop_loss()...\n")
    
    try:
        success = _update_bybit_stop_loss(
            exchange=exchange,
            symbol=test_symbol,
            new_sl_price=test_sl_price,
            position_side=test_position_side
        )
        
        if success:
            print(f"\n✅ SUCCESS: SL updated to ${test_sl_price:,.2f}")
            print(f"   Check your Bybit position to verify!")
        else:
            print(f"\n❌ FAILED: SL update returned False")
            print(f"   Check logs for error details")
            
    except Exception as e:
        print(f"\n❌ EXCEPTION: {e}")
        logger.error(f"Test failed with exception: {e}", exc_info=True)
    
    print("\n" + "="*70)
    print("Test complete. Check logs for details.")
    print("="*70 + "\n")


def test_api_connection_only():
    """
    Prosty test połączenia z Bybit API (bez update SL).
    """
    
    print("\n" + "="*70)
    print("TEST: Bybit API Connection Only")
    print("="*70 + "\n")
    
    try:
        exchange = create_bybit_client()
        print("✅ Connected to Bybit API")
        
        # Fetch ticker
        ticker = exchange.fetch_ticker("BTC/USDT:USDT")
        last_price = ticker.get("last", 0)
        
        print(f"✅ Fetched BTC/USDT ticker: ${last_price:,.2f}")
        print("\n✅ API connection is working!")
        
    except Exception as e:
        print(f"❌ API connection failed: {e}")
        logger.error(f"Connection test failed: {e}", exc_info=True)
    
    print("\n" + "="*70 + "\n")


if __name__ == "__main__":
    print("\n🧪 TRAILING STOP API TESTS")
    print("\nChoose test:")
    print("1. Test API connection only (safe)")
    print("2. Test SL update (requires open position)")
    print()
    
    choice = input("Enter choice (1 or 2): ").strip()
    
    if choice == "1":
        test_api_connection_only()
    elif choice == "2":
        test_trailing_stop_update()
    else:
        print("Invalid choice. Exiting.")
