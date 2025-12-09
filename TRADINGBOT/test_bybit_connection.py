"""
Test połączenia z Bybit
"""
from account_info import create_bybit_client, fetch_total_equity_usdt

try:
    print("Testowanie połączenia z Bybit...")
    client = create_bybit_client()
    print("✅ Klient Bybit utworzony pomyślnie")
    
    # Sprawdź tryb
    testnet = client.options.get('testnet', False)
    print(f"📊 Tryb testnet: {testnet}")
    
    # Pobierz saldo
    print("\nPobieranie salda...")
    balance = fetch_total_equity_usdt()
    print(f"💰 Total Equity: {balance} USDT")
    
    # Sprawdź pozycje
    print("\nSprawdzanie otwartych pozycji...")
    positions = client.fetch_positions()
    open_positions = [p for p in positions if float(p.get('contracts', 0)) != 0]
    
    if open_positions:
        print(f"📈 Otwarte pozycje: {len(open_positions)}")
        for pos in open_positions:
            symbol = pos.get('symbol', 'N/A')
            side = pos.get('side', 'N/A')
            size = pos.get('contracts', 0)
            entry = pos.get('entryPrice', 0)
            pnl = pos.get('unrealizedPnl', 0)
            print(f"  - {symbol}: {side} {size} @ {entry} (PnL: {pnl} USDT)")
    else:
        print("📭 Brak otwartych pozycji")
    
    print("\n✅ Test zakończony pomyślnie!")
    
except Exception as e:
    print(f"\n❌ Błąd połączenia: {e}")
    import traceback
    traceback.print_exc()
