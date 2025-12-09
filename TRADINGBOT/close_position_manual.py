"""
Zamknij istniejącą pozycję SOL
"""
import ccxt
import os
from dotenv import load_dotenv

load_dotenv(r"C:\Users\mm\Documents\secret\.env")

exchange = ccxt.bybit({
    'apiKey': os.getenv('BYBIT_API_KEY'),
    'secret': os.getenv('BYBIT_API_SECRET'),
    'enableRateLimit': True,
    'options': {'defaultType': 'linear'}
})
exchange.set_sandbox_mode(False)

symbol = "SOL/USDT:USDT"

# Sprawdź pozycję
positions = exchange.fetch_positions([symbol])
for pos in positions:
    if pos['symbol'] == symbol and float(pos['contracts']) > 0:
        qty = float(pos['contracts'])
        side = pos['side']
        pnl = float(pos.get('unrealizedPnl', 0))
        
        print(f"\n📊 Pozycja: {qty} SOL ({side})")
        print(f"💰 Niezrealizowany P&L: ${pnl:.2f}")
        print("\n🔴 Zamykam pozycję...")
        
        # Zamknij
        close_side = 'sell' if side == 'long' else 'buy'
        order = exchange.create_market_order(
            symbol=symbol,
            side=close_side,
            amount=qty,
            params={'reduceOnly': True}
        )
        
        print(f"✅ POZYCJA ZAMKNIĘTA!")
        print(f"Order ID: {order['id']}")
        break
else:
    print("Brak otwartej pozycji SOL")
