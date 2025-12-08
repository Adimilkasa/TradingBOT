"""Zamknij wszystkie otwarte pozycje"""
import ccxt, os
from dotenv import load_dotenv
load_dotenv(r'C:\Users\mm\Documents\secret\.env')

ex = ccxt.bybit({
    'apiKey': os.getenv('BYBIT_API_KEY'),
    'secret': os.getenv('BYBIT_API_SECRET'),
    'enableRateLimit': True,
    'options': {'defaultType': 'linear'}
})
ex.set_sandbox_mode(False)

symbols = ["SOL/USDT:USDT", "BOBBOB/USDT:USDT", "1000BONK/USDT:USDT"]

print("\n📊 Sprawdzam pozycje...")

for symbol in symbols:
    positions = ex.fetch_positions([symbol])
    
    for pos in positions:
        if float(pos['contracts']) > 0:
            symbol = pos['symbol']
            qty = float(pos['contracts'])
            side = pos['side']
            pnl = float(pos.get('unrealizedPnl', 0))
            
            print(f"\n📍 {symbol}: {qty} ({side})")
            print(f"💰 P&L: ${pnl:.2f}")
            print("🔴 Zamykam...")
            
            close_side = 'sell' if side == 'long' else 'buy'
            order = ex.create_market_order(
                symbol=symbol,
                side=close_side,
                amount=qty,
                params={'reduceOnly': True}
            )
            print(f"✅ Zamknięto! Order: {order['id']}")

print("\n✅ Wszystkie pozycje zamknięte")
