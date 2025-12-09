"""
Test wszystkich symboli z różnymi dźwigniami
SOL: 10x, BOBBOB: 5x, 1000BONK: 8x
"""
import ccxt
import time
import os
import logging
from dotenv import load_dotenv

load_dotenv(r"C:\Users\mm\Documents\secret\.env")
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger(__name__)

# Konfiguracja testów
TEST_CONFIG = [
    {
        "symbol": "SOL/USDT:USDT",
        "name": "SOLUSDT",
        "leverage": 10,
        "capital": 7.0
    },
    {
        "symbol": "BOBBOB/USDT:USDT",
        "name": "BOBBOBUSDT",
        "leverage": 5,
        "capital": 7.0
    },
    {
        "symbol": "1000BONK/USDT:USDT",
        "name": "1000BONKUSDT",
        "leverage": 8,
        "capital": 7.0
    }
]

def test_symbol(exchange, config):
    """Test pojedynczego symbolu"""
    symbol = config["symbol"]
    leverage = config["leverage"]
    capital = config["capital"]
    name = config["name"]
    
    logger.info("\n" + "=" * 70)
    logger.info(f"TEST: {name}")
    logger.info("=" * 70)
    logger.info(f"Symbol: {symbol}")
    logger.info(f"Kapitał: {capital} USDT")
    logger.info(f"Dźwignia: {leverage}x")
    
    try:
        # Pobierz cenę
        ticker = exchange.fetch_ticker(symbol)
        current_price = ticker['last']
        logger.info(f"📊 Aktualna cena: ${current_price:.4f}")
        
        # Oblicz wielkość pozycji
        position_value = capital * leverage
        amount = position_value / current_price
        
        # Zaokrąglij do odpowiedniej precyzji
        if "BONK" in symbol:
            amount = round(amount, 0)  # Całkowite dla BONK
        elif "BOBBOB" in symbol:
            amount = round(amount, 1)  # 1 miejsce dla BOBBOB
        else:
            amount = round(amount, 2)  # 2 miejsca dla SOL
        
        logger.info(f"💰 Wartość pozycji: ${position_value:.2f}")
        logger.info(f"📦 Wielkość: {amount}")
        
        # Ustaw dźwignię
        try:
            logger.info(f"⚙️ Ustawiam dźwignię {leverage}x...")
            exchange.set_leverage(leverage, symbol)
            logger.info("✅ Dźwignia ustawiona")
        except Exception as e:
            if "leverage not modified" in str(e):
                logger.info("✅ Dźwignia już ustawiona")
            else:
                raise
        
        # OTWÓRZ POZYCJĘ
        logger.info("🚀 OTWIERANIE POZYCJI LONG...")
        order = exchange.create_market_order(
            symbol=symbol,
            side='buy',
            amount=amount,
        )
        
        logger.info("✅ POZYCJA OTWARTA!")
        logger.info(f"Order ID: {order['id']}")
        avg_price = order.get('average') or order.get('price') or current_price
        logger.info(f"Cena wykonania: ${avg_price:.4f}")
        
        # Czekaj 30 sekund
        logger.info("\n⏳ Czekam 30 sekund...")
        time.sleep(30)
        logger.info("✅ 30 sekund minęło")
        
        # Sprawdź pozycję
        positions = exchange.fetch_positions([symbol])
        for pos in positions:
            if pos['symbol'] == symbol and float(pos['contracts']) > 0:
                unrealized_pnl = float(pos.get('unrealizedPnl', 0))
                logger.info(f"💰 P&L: ${unrealized_pnl:.2f}")
                break
        
        # ZAMKNIJ POZYCJĘ
        logger.info("🔴 ZAMYKANIE POZYCJI...")
        close_order = exchange.create_market_order(
            symbol=symbol,
            side='sell',
            amount=amount,
            params={'reduceOnly': True}
        )
        
        logger.info("✅ POZYCJA ZAMKNIĘTA!")
        logger.info(f"Close Order ID: {close_order['id']}")
        
        return True
        
    except Exception as e:
        logger.error(f"❌ BŁĄD: {e}")
        logger.exception("Szczegóły:")
        return False

def main():
    """Główna funkcja testowa"""
    logger.info("=" * 70)
    logger.info("ROZPOCZYNAM TESTY WSZYSTKICH SYMBOLI")
    logger.info("=" * 70)
    
    # Połącz z Bybit
    exchange = ccxt.bybit({
        'apiKey': os.getenv('BYBIT_API_KEY'),
        'secret': os.getenv('BYBIT_API_SECRET'),
        'enableRateLimit': True,
        'options': {
            'defaultType': 'linear',
            'recvWindow': 10000,
        }
    })
    exchange.set_sandbox_mode(False)
    logger.info("✅ Połączono z Bybit\n")
    
    # Sprawdź equity początkowe
    balance = exchange.fetch_balance()
    equity_start = float(balance['USDT']['total'])
    logger.info(f"💰 Kapitał początkowy: {equity_start:.2f} USDT\n")
    
    # Wykonaj testy
    results = []
    for config in TEST_CONFIG:
        success = test_symbol(exchange, config)
        results.append({
            'symbol': config['name'],
            'leverage': config['leverage'],
            'success': success
        })
        
        # Krótka przerwa między testami
        if config != TEST_CONFIG[-1]:
            logger.info("\n⏸ Przerwa 5 sekund przed kolejnym testem...\n")
            time.sleep(5)
    
    # Sprawdź equity końcowe
    time.sleep(2)
    balance = exchange.fetch_balance()
    equity_end = float(balance['USDT']['total'])
    
    # Podsumowanie
    logger.info("\n" + "=" * 70)
    logger.info("📊 PODSUMOWANIE TESTÓW")
    logger.info("=" * 70)
    for r in results:
        status = "✅" if r['success'] else "❌"
        logger.info(f"{status} {r['symbol']}: Dźwignia {r['leverage']}x")
    
    logger.info(f"\n💰 Kapitał początkowy: {equity_start:.2f} USDT")
    logger.info(f"💰 Kapitał końcowy: {equity_end:.2f} USDT")
    logger.info(f"📈 Zmiana: {equity_end - equity_start:+.2f} USDT")
    logger.info("=" * 70)

if __name__ == "__main__":
    main()
