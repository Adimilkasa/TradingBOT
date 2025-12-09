# position_monitor.py

"""
Monitorowanie otwartej pozycji.
W pełni zgodne z:
- trade_plan
- bybit_trade_executor
- live trading pipeline

Funkcja pilnuje:
- czy cena doszła do SL
- czy cena doszła do TP
- soft TP po osiągnięciu np. 70%
- max pullback (zabezpieczenie zysków)
- max_hold (czas trzymania)

Zwraca:
{
    "status": "hit_sl" | "hit_tp" | "soft_tp_exit" | "timeout" | "api_error_limit_exceeded",
    "last_price": ...
}
"""

import logging
import time

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("monitor")

from account_info import create_bybit_client

# Maksymalna liczba błędów API przed przerwaniem monitoringu
MAX_API_ERRORS = 5


def _fetch_last_price(exchange, symbol: str):
    """Pobiera aktualną cenę last."""
    try:
        ticker = exchange.fetch_ticker(symbol)
        return float(ticker["last"])
    except Exception as e:
        logger.error(f"fetch_ticker error for symbol={symbol}: {e}")
        return None


def _update_bybit_stop_loss(exchange, symbol: str, new_sl_price: float, position_side: str) -> bool:
    """
    Aktualizuje stop loss w Bybit przez API.
    
    Args:
        exchange: ccxt Bybit client
        symbol: Symbol w formacie CCXT (np. "BTC/USDT:USDT")
        new_sl_price: Nowy poziom stop loss
        position_side: "LONG" lub "SHORT"
    
    Returns:
        True jeśli sukces, False jeśli błąd
    
    Note:
        Używa Bybit V5 API: POST /v5/position/trading-stop
        Dokumentacja: https://bybit-exchange.github.io/docs/v5/position/trading-stop
    """
    try:
        # Konwersja symbolu CCXT -> Bybit format
        # "BTC/USDT:USDT" -> "BTCUSDT"
        bybit_symbol = symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        
        # Bybit wymaga stopLoss jako string
        params = {
            'category': 'linear',
            'symbol': bybit_symbol,
            'stopLoss': str(new_sl_price),
            'positionIdx': 0  # 0 = One-way mode (nie hedge mode)
        }
        
        logger.info(f"[bybit_api] Updating SL for {bybit_symbol} → {new_sl_price:.2f} ({position_side})")
        
        # Wywołanie Bybit V5 API
        response = exchange.private_post_v5_position_trading_stop(params)
        
        # Sprawdzenie odpowiedzi
        if response.get('retCode') == 0:
            logger.info(f"✅ [bybit_api] SL updated successfully: {bybit_symbol} → {new_sl_price:.2f}")
            # --- WERYFIKACJA STATUSU SL NA BYBIT ---
            try:
                # Import lokalny, by uniknąć cyklicznych zależności
                from bybit_trailing_stop import get_trailing_stop_status
                status = get_trailing_stop_status(exchange, symbol)
                actual_sl = status.get('trailing_stop_pct', None)
                if actual_sl is not None:
                    sl_diff = abs(float(actual_sl) - float(new_sl_price))
                    sl_diff_pct = (sl_diff / float(new_sl_price)) * 100 if new_sl_price != 0 else 0
                    if sl_diff_pct > 0.1:
                        logger.warning(f"⚠️ [bybit_api] SL verification mismatch! Expected: {new_sl_price:.2f}, Actual: {actual_sl:.2f} (diff: {sl_diff_pct:.3f}%)")
                else:
                    logger.warning(f"⚠️ [bybit_api] Unable to verify SL status for {symbol}")
            except Exception as e:
                logger.error(f"❌ [bybit_api] Exception during SL verification for {symbol}: {e}")
            return True
        else:
            error_msg = response.get('retMsg', 'Unknown error')
            logger.error(f"❌ [bybit_api] Failed to update SL: {error_msg}")
            return False
            
    except Exception as e:
        logger.error(f"❌ [bybit_api] Exception updating SL for {symbol}: {e}", exc_info=True)
        return False


def start_position_monitor(
    symbol: str,
    direction: str,
    entry_price: float,
    sl_price: float,
    tp_price: float,
    timeframe: str,
    max_hold_minutes: int = 60,
    soft_tp_trigger_ratio: float = 0.7,
    max_pullback_after_soft_tp: float = 0.5,
    trailing_stop_pct: float = 0.5
):
    """
    Główna pętla monitorująca pozycję.

    Logika:
    1. Hard SL / TP detection (wejścia i wyjścia)
    2. Przesuwanie SL na BE przy 40% drogi do TP
    3. Przesuwanie SL w zysk (30% drogi) przy 70% drogi do TP
    4. CONTINUOUS TRAILING STOP po osiągnięciu 70% TP (update w Bybit!)
    5. Soft TP z pullback detection
    6. Timeout po max_hold_minutes
    
    Args:
        trailing_stop_pct: Procent trailing stop (domyślnie 0.5% jak w Kameleon)
    """

    direction = direction.upper()

    # --- WALIDACJA SL / TP / ENTRY ----------------------------------------
    if sl_price == tp_price:
        logger.error(f"[symbol={symbol}] Invalid params: SL equals TP")
        return {"status": "invalid", "reason": "sl_equals_tp"}

    if direction == "LONG":
        if sl_price >= entry_price:
            logger.error(f"[symbol={symbol}] LONG: SL must be < entry")
            return {"status": "invalid", "reason": "long_sl>=entry"}
        if tp_price <= entry_price:
            logger.error(f"[symbol={symbol}] LONG: TP must be > entry")
            return {"status": "invalid", "reason": "long_tp<=entry"}
    elif direction == "SHORT":
        if sl_price <= entry_price:
            logger.error(f"[symbol={symbol}] SHORT: SL must be > entry")
            return {"status": "invalid", "reason": "short_sl<=entry"}
        if tp_price >= entry_price:
            logger.error(f"[symbol={symbol}] SHORT: TP must be < entry")
            return {"status": "invalid", "reason": "short_tp>=entry"}

    # Ustawienie poll_seconds dla 5m i 15m na 60s (najważniejsze TF)
    poll_seconds = {
        "1m": 60,
        "3m": 60,
        "5m": 60,
        "15m": 60,
        "1h": 60,
        "4h": 60,
    }.get(timeframe, 60)

    logger.info(
        f"[monitor_start] symbol={symbol}, direction={direction}, "
        f"entry={entry_price}, sl={sl_price}, tp={tp_price}, tf={timeframe}, "
        f"poll_seconds={poll_seconds}, max_hold_minutes={max_hold_minutes}, "
        f"soft_tp_ratio={soft_tp_trigger_ratio}, max_pullback={max_pullback_after_soft_tp}%"
    )

    exchange = create_bybit_client()

    max_hold_seconds = max_hold_minutes * 60
    start_ts = time.time()

    total_to_tp = abs(tp_price - entry_price)
    if total_to_tp <= 0:
        logger.error(f"[symbol={symbol}] Invalid TP – stopping monitor")
        return {"status": "invalid_tp"}

    max_favorable_price = entry_price
    soft_tp_armed = False

    # --- FLAGI PRZESUWANIA SL -----------------------------------------------
    moved_to_be = False
    moved_to_profit = False
    
    # --- TRAILING STOP TRACKING ---------------------------------------------
    highest_price_ever = entry_price  # Dla LONG
    lowest_price_ever = entry_price   # Dla SHORT
    last_updated_sl = sl_price        # Ostatnio zaktualizowany SL w Bybit
    # trailing_stop_pct z parametru funkcji (domyślnie 0.5% jak w Kameleon)
    
    # --- LICZNIK BŁĘDÓW API ------------------------------------------------
    api_error_count = 0
    # --- DANE DO KOLORU ŚWIECY ---
    from strategies.kameleon import KameleonStrategy
    try:
        from multi_symbol_manager import TRADING_SYMBOLS
        config = TRADING_SYMBOLS.get(symbol, {})
    except Exception:
        config = {}
    close_on_opposite_candle = config.get('close_on_opposite_candle', False)

    while True:
        if time.time() - start_ts >= max_hold_seconds:
            logger.warning(f"[symbol={symbol}] Monitor timeout – max_hold_minutes exceeded")
            return {"status": "timeout"}

        time.sleep(poll_seconds)

        last = _fetch_last_price(exchange, symbol)
        if last is None:
            api_error_count += 1
            logger.warning(f"[symbol={symbol}] API error #{api_error_count}/{MAX_API_ERRORS}")
            if api_error_count >= MAX_API_ERRORS:
                logger.error(
                    f"[symbol={symbol}] Max API errors ({MAX_API_ERRORS}) reached – stopping monitor"
                )
                return {"status": "api_error_limit_exceeded", "error_count": api_error_count}
            continue
        
        # Zresetuj licznik na sukces
        api_error_count = 0

        # --- DETEKCJA HARD SL ---------------------------------------------------
        if direction == "LONG" and last <= sl_price:
            logger.info(
                f"[exit_sl] symbol={symbol}, direction={direction}, "
                f"last={last:.4f}, sl_price={sl_price:.4f}"
            )
            return {"status": "hit_sl", "last_price": last}

        if direction == "SHORT" and last >= sl_price:
            logger.info(
                f"[exit_sl] symbol={symbol}, direction={direction}, "
                f"last={last:.4f}, sl_price={sl_price:.4f}"
            )
            return {"status": "hit_sl", "last_price": last}

        # --- DETEKCJA TP --------------------------------------------------------
        if direction == "LONG" and last >= tp_price:
            logger.info(
                f"[exit_tp] symbol={symbol}, direction={direction}, last={last:.4f}"
            )
            return {"status": "hit_tp", "last_price": last}

        if direction == "SHORT" and last <= tp_price:
            logger.info(
                f"[exit_tp] symbol={symbol}, direction={direction}, last={last:.4f}"
            )
            return {"status": "hit_tp", "last_price": last}

        # --- AKTUALIZACJA MAX FAVORABLE -----------------------------------------
        if direction == "LONG" and last > max_favorable_price:
            max_favorable_price = last

        if direction == "SHORT" and last < max_favorable_price:
            max_favorable_price = last

        # --- LICZENIE PROGRESU % DO TP -----------------------------------------
        if direction == "LONG":
            progress_to_tp = max(0.0, (last - entry_price) / total_to_tp)
        else:
            progress_to_tp = max(0.0, (entry_price - last) / total_to_tp)

        progress_to_tp = min(progress_to_tp, 2.0)

        logger.debug(f"[symbol={symbol}] last={last:.4f}, progress={progress_to_tp*100:.1f}%")

        # --- REGUŁA 1: PRZESUNIĘCIE SL NA BE (40% TP) -------------------------
        if progress_to_tp >= 0.4 and not moved_to_be:
            if direction == "LONG":
                sl_price = entry_price
            else:
                sl_price = entry_price

            moved_to_be = True
            logger.info(
                f"[move_sl_be] symbol={symbol}, direction={direction}, "
                f"new_sl={sl_price}, progress={progress_to_tp*100:.1f}%"
            )
            
            # Aktualizuj SL w Bybit (przesunięcie na breakeven)
            _update_bybit_stop_loss(exchange, symbol, sl_price, direction)
            last_updated_sl = sl_price

        # --- REGUŁA 2: PRZESUNIĘCIE SL W ZYSK (70% TP) -------------------------
        if progress_to_tp >= 0.7 and not moved_to_profit:
            # Oblicz 30% drogi do TP jako target profit level
            if direction == "LONG":
                target_profit_price = entry_price + 0.3 * (tp_price - entry_price)
                if sl_price < target_profit_price:
                    sl_price = target_profit_price
            else:
                target_profit_price = entry_price - 0.3 * (entry_price - tp_price)
                if sl_price > target_profit_price:
                    sl_price = target_profit_price

            moved_to_profit = True
            soft_tp_armed = True  # Włączamy soft TP w tym momencie
            logger.info(
                f"[move_sl_profit] symbol={symbol}, direction={direction}, "
                f"new_sl={sl_price}, target_profit=30%, progress={progress_to_tp*100:.1f}%"
            )
            
            # Aktualizuj SL w Bybit
            _update_bybit_stop_loss(exchange, symbol, sl_price, direction)
            last_updated_sl = sl_price

        # --- REGUŁA 2b: CONTINUOUS TRAILING STOP (po 70% TP) -------------------
        # Aktywne trailing stop - przesuwa SL za ceną co iterację (jak w Kameleon)
        if moved_to_profit:  # Tylko po osiągnięciu 70% TP
            # Track najlepszą cenę
            if direction == "LONG":
                if last > highest_price_ever:
                    highest_price_ever = last
                    # Oblicz nowy trailing SL
                    new_trailing_sl = highest_price_ever * (1 - trailing_stop_pct / 100)
                    # SL nigdy się nie cofa (tylko w górę dla LONG)
                    new_trailing_sl = max(sl_price, new_trailing_sl)
                    
                    # Update tylko jeśli znacząca zmiana (min 0.1% różnicy)
                    sl_diff_pct = abs(new_trailing_sl - last_updated_sl) / last_updated_sl * 100
                    if sl_diff_pct >= 0.1:
                        logger.info(
                            f"[trailing_sl] LONG: highest={highest_price_ever:.2f}, "
                            f"new_sl={new_trailing_sl:.2f} (was {sl_price:.2f})"
                        )
                        sl_price = new_trailing_sl
                        if _update_bybit_stop_loss(exchange, symbol, sl_price, direction):
                            last_updated_sl = sl_price
            
            elif direction == "SHORT":
                if last < lowest_price_ever:
                    lowest_price_ever = last
                    # Oblicz nowy trailing SL
                    new_trailing_sl = lowest_price_ever * (1 + trailing_stop_pct / 100)
                    # SL nigdy się nie cofa (tylko w dół dla SHORT)
                    new_trailing_sl = min(sl_price, new_trailing_sl)
                    
                    # Update tylko jeśli znacząca zmiana (min 0.1% różnicy)
                    sl_diff_pct = abs(new_trailing_sl - last_updated_sl) / last_updated_sl * 100
                    if sl_diff_pct >= 0.1:
                        logger.info(
                            f"[trailing_sl] SHORT: lowest={lowest_price_ever:.2f}, "
                            f"new_sl={new_trailing_sl:.2f} (was {sl_price:.2f})"
                        )
                        sl_price = new_trailing_sl
                        if _update_bybit_stop_loss(exchange, symbol, sl_price, direction):
                            last_updated_sl = sl_price
        
        # --- REGUŁA 3: SOFT TP Z PULLBACK ----------------------------------------
        if progress_to_tp >= soft_tp_trigger_ratio and not soft_tp_armed:
            soft_tp_armed = True
            logger.info(
                f"[soft_tp_armed] symbol={symbol}, direction={direction}, "
                f"progress={progress_to_tp*100:.1f}%"
            )

        if not soft_tp_armed:
            continue

        # --- LICZENIE COFNIĘCIA (pullback) -------------------------------------
        if direction == "LONG":
            pullback = max_favorable_price - last
        else:
            pullback = last - max_favorable_price

        pullback_pct = (pullback / max_favorable_price * 100) if max_favorable_price > 0 else 0

        logger.debug(
            f"[symbol={symbol}] SoftTP active | max_fav={max_favorable_price:.4f} | "
            f"pullback={pullback_pct:.3f}%"
        )

        if pullback_pct >= max_pullback_after_soft_tp:
            logger.info(
                f"[exit_soft_tp] symbol={symbol}, direction={direction}, "
                f"last={last}, max_favorable={max_favorable_price}, "
                f"pullback_pct={pullback_pct:.3f}"
            )
            return {
                "status": "soft_tp_exit",
                "last_price": last,
                "max_favorable_price": max_favorable_price,
                "pullback_pct": pullback_pct
            }

        # --- REGUŁA: ZAMKNIĘCIE NA PRZECIWNYM KOLORZE ŚWIECY ---
        if close_on_opposite_candle:
            try:
                candles = exchange.fetch_ohlcv(symbol, timeframe, limit=2)
                candle_dicts = [
                    {
                        "timestamp": c[0],
                        "open": c[1],
                        "high": c[2],
                        "low": c[3],
                        "close": c[4],
                        "volume": c[5],
                    }
                    for c in candles
                ]
                kameleon = KameleonStrategy(timeframe=timeframe)
                ha_candles = kameleon._convert_to_heikin_ashi(candle_dicts)
                if len(ha_candles) >= 2:
                    prev = ha_candles[-2]
                    curr = ha_candles[-1]
                    prev_color = "green" if prev["is_green"] else "red"
                    curr_color = "green" if curr["is_green"] else "red"
                    if direction == "LONG" and curr_color == "red":
                        logger.info(f"[exit_opposite_candle] symbol={symbol}, direction=LONG, prev={prev_color}, curr={curr_color}")
                        return {"status": "opposite_candle_exit", "last_price": last, "prev_candle": prev_color, "curr_candle": curr_color}
                    if direction == "SHORT" and curr_color == "green":
                        logger.info(f"[exit_opposite_candle] symbol={symbol}, direction=SHORT, prev={prev_color}, curr={curr_color}")
                        return {"status": "opposite_candle_exit", "last_price": last, "prev_candle": prev_color, "curr_candle": curr_color}
            except Exception as e:
                logger.error(f"[symbol={symbol}] Error checking candle color for exit: {e}")
