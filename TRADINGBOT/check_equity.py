"""Sprawdź equity"""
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
bal = ex.fetch_balance()
print(f'\n💰 Total Equity: {bal["USDT"]["total"]:.2f} USDT')
print(f'📊 Kapitał początkowy: 27.54 USDT')
print(f'📈 Zmiana: {bal["USDT"]["total"] - 27.54:+.2f} USDT\n')
