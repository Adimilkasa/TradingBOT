"""
Bybit Native Trailing Stop Integration
Funkcje do ustawiania natywnego trailing stop w Bybit API.
Działa niezależnie od bota - nawet przy utracie połączenia!
"""
import logging
from typing import Optional

logger = logging.getLogger("bybit_trailing")

def set_bybit_trailing_stop(
    exchange,
    symbol: str,
    position_side: str,
    trailing_stop_pct: float,
    activate_price: Optional[float] = None
) -> bool:
    """
    Ustawia natywny Bybit trailing stop dla otwartej pozycji.
    
    ✅ DZIAŁA BEZ BOTA - trailing stop zarządzany przez Bybit server!
    
    Args:
        exchange: ccxt Bybit client
        symbol: Symbol w formacie CCXT (np. "SOL/USDT:USDT")
        position_side: "LONG" lub "SHORT"
        trailing_stop_pct: Procent trailing stop (np. 0.5 = 0.5%)
        activate_price: Opcjonalnie - cena aktywacji trailing stop
    
    Returns:
        True jeśli sukces, False jeśli błąd
    
    Dokumentacja Bybit:
        https://bybit-exchange.github.io/docs/v5/position/trading-stop
        
    Przykład:
        LONG @ 100 USDT z trailing_stop_pct=0.5
        - Cena rośnie do 110 → trailing stop @ 109.45 (110 - 0.5%)
        - Cena rośnie do 120 → trailing stop @ 119.40 (120 - 0.5%)
        - Cena spada do 119.40 → EXIT (trailing stop hit)
    """
    try:
        # Konwersja CCXT symbol → Bybit format
        # "SOL/USDT:USDT" → "SOLUSDT"
        bybit_symbol = symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        
        # Bybit API wymaga trailing stop jako string (w jednostkach ceny lub procent)
        # Format: "0.5" = 0.5% trailing stop
        trailing_stop_value = str(trailing_stop_pct)
        
        params = {
            'category': 'linear',
            'symbol': bybit_symbol,
            'trailingStop': trailing_stop_value,  # Procent trailing stop
            'positionIdx': 0,  # 0 = One-way mode
        }
        
        # Jeśli określono cenę aktywacji
        if activate_price:
            params['activePrice'] = str(activate_price)
        
        logger.info(
            f"[bybit_trailing] Setting trailing stop for {bybit_symbol} "
            f"({position_side}): {trailing_stop_pct}%"
        )
        
        # Wywołanie Bybit V5 API
        response = exchange.private_post_v5_position_trading_stop(params)
        
        # Sprawdzenie odpowiedzi
        # retCode = 0 lub retMsg = "OK" = sukces
        ret_code = response.get('retCode')
        ret_msg = response.get('retMsg', '')
        
        if ret_code == 0 or ret_msg.upper() == 'OK':
            logger.info(
                f"✅ [bybit_trailing] Trailing stop set successfully: "
                f"{bybit_symbol} → {trailing_stop_pct}% trailing"
            )
            logger.info(
                f"   ℹ️  Trailing stop will follow price automatically on Bybit server"
            )
            logger.info(
                f"   ℹ️  Works even if bot loses connection!"
            )
            return True
        else:
            logger.error(
                f"❌ [bybit_trailing] Failed to set trailing stop: "
                f"[{ret_code}] {ret_msg}"
            )
            return False
            
    except Exception as e:
        logger.error(
            f"❌ [bybit_trailing] Exception setting trailing stop for {symbol}: {e}",
            exc_info=True
        )
        return False


def get_trailing_stop_status(exchange, symbol: str) -> dict:
    """
    Pobiera status trailing stop dla pozycji.
    
    Returns:
        {
            'has_trailing_stop': bool,
            'trailing_stop_pct': float,
            'current_trigger_price': float,
            ...
        }
    """
    try:
        bybit_symbol = symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        
        positions = exchange.fetch_positions([bybit_symbol])
        
        if not positions:
            return {'has_trailing_stop': False}
        
        pos = positions[0]
        
        # Bybit zwraca trailing stop info w position data
        trailing_stop = pos.get('info', {}).get('trailingStop', '0')
        
        return {
            'has_trailing_stop': float(trailing_stop) > 0,
            'trailing_stop_pct': float(trailing_stop) if trailing_stop else 0.0,
            'symbol': bybit_symbol,
        }
        
    except Exception as e:
        logger.error(f"Failed to get trailing stop status for {symbol}: {e}")
        return {'has_trailing_stop': False, 'error': str(e)}


def cancel_trailing_stop(exchange, symbol: str) -> bool:
    """
    Anuluje trailing stop (ustawia na 0).
    Użyteczne jeśli chcemy ręcznie zarządzać exit.
    """
    try:
        bybit_symbol = symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        
        params = {
            'category': 'linear',
            'symbol': bybit_symbol,
            'trailingStop': '0',  # 0 = disable trailing stop
            'positionIdx': 0,
        }
        
        logger.info(f"[bybit_trailing] Canceling trailing stop for {bybit_symbol}")
        
        response = exchange.private_post_v5_position_trading_stop(params)
        
        if response.get('retCode') == 0:
            logger.info(f"✅ [bybit_trailing] Trailing stop canceled: {bybit_symbol}")
            return True
        else:
            error_msg = response.get('retMsg', 'Unknown error')
            logger.error(f"❌ [bybit_trailing] Failed to cancel: {error_msg}")
            return False
            
    except Exception as e:
        logger.error(f"❌ [bybit_trailing] Exception: {e}", exc_info=True)
        return False


# =========================================================
# PRZYKŁAD UŻYCIA
# =========================================================

def example_usage():
    """
    Przykład: Jak używać natywnego Bybit trailing stop
    """
    from account_info import create_bybit_client
    
    exchange = create_bybit_client()
    
    # Scenariusz: Masz otwartą pozycję LONG na SOLUSDT
    # Chcesz ustawić 0.5% trailing stop
    
    success = set_bybit_trailing_stop(
        exchange=exchange,
        symbol="SOL/USDT:USDT",
        position_side="LONG",
        trailing_stop_pct=0.5  # 0.5% trailing
    )
    
    if success:
        print("✅ Trailing stop ustawiony!")
        print("   Teraz Bybit automatycznie będzie przesuwał stop loss")
        print("   nawet jeśli bot straci połączenie na 1 godzinę!")
    
    # Sprawdzenie statusu
    status = get_trailing_stop_status(exchange, "SOL/USDT:USDT")
    print(f"\nStatus: {status}")
    
    # Anulowanie (opcjonalnie)
    # cancel_trailing_stop(exchange, "SOL/USDT:USDT")


if __name__ == "__main__":
    example_usage()
