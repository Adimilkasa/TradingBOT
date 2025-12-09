"""
Test rzeczywistego zlecenia na Bybit - kupno i zamknięcie po 30 sekundach
"""
import ccxt
import time
import os
import logging
from dotenv import load_dotenv

# Wczytaj klucze z C:\Users\mm\Documents\secret\.env
load_dotenv(r"C:\Users\mm\Documents\secret\.env")

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger(__name__)

def test_real_order():
    """Wykonaj test rzeczywistego zlecenia"""
    
    # Konfiguracja
    symbol = "SOL/USDT:USDT"
    bybit_symbol = "SOLUSDT"
    test_capital_usdt = 7.0  # ~30% z 27.54 USDT
    leverage = 10
    
    logger.info("=" * 60)
    logger.info("ROZPOCZYNAM TEST RZECZYWISTEGO ZLECENIA")
    logger.info("=" * 60)
    logger.info(f"Symbol: {symbol}")
    logger.info(f"Kapitał: {test_capital_usdt} USDT")
    logger.info(f"Dźwignia: {leverage}x")
    
    try:
        # Połączenie z Bybit
        exchange = ccxt.bybit({
            'apiKey': os.getenv('BYBIT_API_KEY'),
            'secret': os.getenv('BYBIT_API_SECRET'),
            'enableRateLimit': True,
            'options': {
                'defaultType': 'linear',
                'recvWindow': 10000,
            }
        })
        
        # Wymuszenie użycia testnet=False (produkcja)
        exchange.set_sandbox_mode(False)
        
        logger.info("✅ Połączono z Bybit")
        
        # Pobierz aktualną cenę
        ticker = exchange.fetch_ticker(symbol)
        current_price = ticker['last']
        logger.info(f"📊 Aktualna cena SOL: ${current_price:.2f}")
        
        # Oblicz wielkość pozycji
        position_value = test_capital_usdt * leverage
        amount = position_value / current_price
        amount = round(amount, 2)  # Zaokrąglij do 2 miejsc
        
        logger.info(f"💰 Wartość pozycji: ${position_value:.2f}")
        logger.info(f"📦 Wielkość: {amount} SOL")
        
        # Ustaw dźwignię (pomiń jeśli już ustawiona)
        try:
            logger.info(f"⚙️ Ustawiam dźwignię {leverage}x...")
            exchange.set_leverage(leverage, symbol)
            logger.info("✅ Dźwignia ustawiona")
        except Exception as e:
            if "leverage not modified" in str(e):
                logger.info("✅ Dźwignia już ustawiona na 5x")
            else:
                raise
        
        # OTWÓRZ POZYCJĘ LONG
        logger.info("🚀 OTWIERANIE POZYCJI LONG...")
        order = exchange.create_market_order(
            symbol=symbol,
            side='buy',
            amount=amount,
        )
        
        logger.info("=" * 60)
        logger.info("✅ POZYCJA OTWARTA!")
        logger.info("=" * 60)
        logger.info(f"Order ID: {order['id']}")
        avg_price = order.get('average') or order.get('price') or current_price
        logger.info(f"Cena wykonania: ${avg_price:.2f}")
        logger.info(f"Wielkość: {order['amount']} SOL")
        
        # Czekaj 30 sekund
        logger.info("\n⏳ Czekam 30 sekund przed zamknięciem...")
        for i in range(30, 0, -5):
            logger.info(f"   {i} sekund...")
            time.sleep(5)
        
        # Sprawdź pozycję przed zamknięciem
        positions = exchange.fetch_positions([symbol])
        open_position = None
        for pos in positions:
            if pos['symbol'] == symbol and float(pos['contracts']) > 0:
                open_position = pos
                break
        
        if open_position:
            current_qty = float(open_position['contracts'])
            unrealized_pnl = float(open_position.get('unrealizedPnl', 0))
            logger.info(f"\n📊 Status pozycji przed zamknięciem:")
            logger.info(f"   Wielkość: {current_qty} SOL")
            logger.info(f"   Niezrealizowany P&L: ${unrealized_pnl:.2f}")
        
        # ZAMKNIJ POZYCJĘ
        logger.info("\n🔴 ZAMYKANIE POZYCJI...")
        close_order = exchange.create_market_order(
            symbol=symbol,
            side='sell',
            amount=amount,
            params={'reduceOnly': True}
        )
        
        logger.info("=" * 60)
        logger.info("✅ POZYCJA ZAMKNIĘTA!")
        logger.info("=" * 60)
        logger.info(f"Close Order ID: {close_order['id']}")
        close_price = close_order.get('average') or close_order.get('price') or 0
        logger.info(f"Cena zamknięcia: ${close_price:.2f}")
        
        # Poczekaj chwilę i sprawdź equity
        time.sleep(2)
        balance = exchange.fetch_balance()
        total_equity = float(balance['USDT']['total'])
        
        logger.info("\n" + "=" * 60)
        logger.info("📊 WYNIK TESTU")
        logger.info("=" * 60)
        logger.info(f"Kapitał początkowy: ~27.54 USDT")
        logger.info(f"Kapitał końcowy: {total_equity:.2f} USDT")
        logger.info(f"Zmiana: {total_equity - 27.54:.2f} USDT")
        logger.info("\n✅ TEST ZAKOŃCZONY SUKCESEM!")
        logger.info("=" * 60)
        
        return True
        
    except Exception as e:
        logger.error(f"❌ BŁĄD: {e}")
        logger.exception("Szczegóły błędu:")
        return False

if __name__ == "__main__":
    test_real_order()
