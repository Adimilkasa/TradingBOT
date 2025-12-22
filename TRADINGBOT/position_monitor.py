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
import os
import time
from typing import Optional

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("monitor")

from trade_journal import append_event as _append_trade_journal

from account_info import create_bybit_client

# Maksymalna liczba błędów API przed przerwaniem monitoringu
MAX_API_ERRORS = 5

# Progi dla logiki świec przeciwnych HA
DOJI_PCT = 0.20     # <20% body = doji (ignorujemy)
STRONG_PCT = 0.30   # >=30% body = silna świeca → natychmiastowy exit
EARLY_TP_LIMIT = 0.40  # Reguła działa tylko do 40% drogi do TP


def _append_trade_journal_exit(row: dict) -> None:
    """Append an exit event row to the unified trade journal CSV (best-effort)."""
    try:
        if not row.get("event"):
            row["event"] = "exit"
        _append_trade_journal(row)
    except Exception as e:
        logger.warning(f"trade journal exit append failed: {e}")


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
        ret_code = response.get('retCode')
        if ret_code == 0:
            logger.info(f"✅ [bybit_api] SL updated successfully: {bybit_symbol} → {new_sl_price:.2f}")
            # --- WERYFIKACJA STATUSU SL NA BYBIT ---
            try:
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

        if ret_code == 34040:  # "not modified" → traktujemy jako success, bez eskalacji
            logger.info(f"ℹ️ [bybit_api] SL not modified (likely same price): {bybit_symbol} → {new_sl_price:.2f}")
            return True

        error_msg = response.get('retMsg', 'Unknown error')
        logger.error(f"❌ [bybit_api] Failed to update SL: {error_msg}")
        return False
            
    except Exception as e:
        # Bybit zwraca czasem retMsg "not modified" jako wyjątek w ccxt – też traktujemy jako OK
        if "not modified" in str(e).lower():
            logger.info(f"ℹ️ [bybit_api] SL not modified (exception path): {symbol} → {new_sl_price:.2f}")
            return True
        logger.error(f"❌ [bybit_api] Exception updating SL for {symbol}: {e}", exc_info=True)
        return False


def _close_partial_position(exchange, symbol: str, close_percent: float, position_side: str) -> bool:
    """
    Zamyka częściową pozycję w Bybit (Partial TP).
    
    Args:
        exchange: ccxt Bybit client
        symbol: Symbol w formacie CCXT (np. "XRP/USDT:USDT")
        close_percent: Procent pozycji do zamknięcia (np. 50.0 dla 50%)
        position_side: "LONG" lub "SHORT"
    
    Returns:
        True jeśli sukces, False jeśli błąd
    """
    try:
        # Pobierz aktualną pozycję
        bybit_symbol = symbol.replace("/USDT:USDT", "USDT").replace("/", "")
        
        positions = exchange.fetch_positions([symbol])
        current_position = None
        
        for pos in positions:
            if pos['symbol'] == symbol and abs(float(pos.get('contracts', 0))) > 0:
                current_position = pos
                break
        
        if not current_position:
            logger.error(f"❌ [partial_tp] No open position found for {symbol}")
            return False
        
        # Oblicz ilość do zamknięcia
        total_contracts = abs(float(current_position.get('contracts', 0)))
        close_qty = total_contracts * (close_percent / 100.0)
        
        # Zaokrąglij do 2 miejsc po przecinku (większość symboli: 0.01)
        close_qty = round(close_qty, 2)
        
        # Sprawdź minimum quantity (zazwyczaj 0.1 dla większości symboli)
        MIN_QUANTITY = 0.1
        if close_qty < MIN_QUANTITY:
            logger.error(f"❌ [partial_tp] Close quantity {close_qty} < minimum {MIN_QUANTITY}")
            return False
        
        if close_qty <= 0:
            logger.error(f"❌ [partial_tp] Invalid close quantity: {close_qty}")
            return False
        
        # Określ stronę zamknięcia (przeciwną do pozycji)
        close_side = 'Sell' if position_side == 'LONG' else 'Buy'
        
        logger.info(f"[partial_tp] Closing {close_percent}% of {symbol} ({close_qty:.4f} contracts) via {close_side}")
        
        # Wykonaj market order do zamknięcia części pozycji
        order = exchange.create_order(
            symbol=symbol,
            type='market',
            side=close_side.lower(),
            amount=close_qty,
            params={
                'reduceOnly': True,  # Ważne: tylko redukcja pozycji
                'positionIdx': 0
            }
        )
        
        logger.info(f"✅ [partial_tp] Partial close successful: {symbol} | {close_percent}% | Order ID: {order.get('id')}")
        return True
        
    except Exception as e:
        logger.error(f"❌ [partial_tp] Exception closing partial position for {symbol}: {e}", exc_info=True)
        return False


def start_position_monitor(
    symbol: str,
    direction: str,
    entry_price: float,
    sl_price: float,
    tp_price: float,
    timeframe: str,
    qty: Optional[float] = None,
    max_hold_minutes: int = 60,
    min_hold_minutes_opposite: float = 5.0,
    soft_tp_trigger_ratio: float = 0.7,
    max_pullback_after_soft_tp: float = 0.5,
    trailing_stop_pct: float = 0.5,
    trailing_start_ratio: float = 0.7,
    enable_progress_sl_moves: bool = True,
    partial_tp_enabled: bool = False,
    partial_tp_level: float = 3.0,
    partial_tp_percent: float = 50.0,
    dynamic_tp_enabled: bool = True,
    ladder_mode: bool = True,
    sl_after_partial_tp_price: Optional[float] = None,
    tp2_price: Optional[float] = None,
    tp2_close_percent: Optional[float] = None,
    sl_after_tp2_price: Optional[float] = None,
    sl_move_confirmations: int = 2,
    sl_noise_buffer_r: float = 0.25,
    trade_id: str = "",
    order_id: str = "",
    leverage: float = 0,
    margin_usdt: float = 0,
    strategy: str = "",
):
    """
    Główna pętla monitorująca pozycję.

    Logika:
    1. Hard SL / TP detection (wejścia i wyjścia)
    2. PARTIAL TP - zamknięcie części pozycji po osiągnięciu partial_tp_level%
    3. Przesuwanie SL na BE przy 40% drogi do TP
    4. Przesuwanie SL w zysk (30% drogi) przy 70% drogi do TP
    5. CONTINUOUS TRAILING STOP po osiągnięciu 70% TP (update w Bybit!)
    6. Soft TP z pullback detection
    7. Timeout po max_hold_minutes
    8. Ochrona przed zbyt wczesnym opposite-exit: minimalny czas hold
    
    Args:
        trailing_stop_pct: Procent trailing stop (domyślnie 0.5% jak w Kameleon)
        partial_tp_enabled: Czy włączyć Partial TP (domyślnie False)
        partial_tp_level: Poziom zysku % do wykonania Partial TP (domyślnie 3.0%)
        partial_tp_percent: Procent pozycji do zamknięcia przy Partial TP (domyślnie 50%)
        min_hold_minutes_opposite: Minimalny czas (min) przed akceptacją opposite-candle exit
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

    # Ustawienie poll_seconds (default 60s); allow override via env
    env_poll = None
    try:
        env_poll = float(os.getenv("POSITION_MONITOR_POLL_SECONDS", ""))
    except Exception:
        env_poll = None

    poll_seconds = {
        "1m": 60,
        "3m": 60,
        "5m": 60,
        "15m": 60,
        "1h": 60,
        "4h": 60,
    }.get(timeframe, 60)

    if env_poll is not None and env_poll >= 1:
        poll_seconds = int(env_poll)

    logger.info(
        f"[monitor_start] symbol={symbol}, direction={direction}, "
        f"entry={entry_price}, sl={sl_price}, tp={tp_price}, tf={timeframe}, "
        f"poll_seconds={poll_seconds}, max_hold_minutes={max_hold_minutes}, "
        f"soft_tp_ratio={soft_tp_trigger_ratio}, max_pullback={max_pullback_after_soft_tp}%, "
        f"trailing_pct={trailing_stop_pct}%, trailing_start_ratio={trailing_start_ratio}, "
        f"progress_sl_moves={'ENABLED' if enable_progress_sl_moves else 'DISABLED'}, "
        f"partial_tp={'ENABLED' if partial_tp_enabled else 'DISABLED'} "
        f"({partial_tp_percent}% @ +{partial_tp_level}%), "
        f"min_hold_opposite={min_hold_minutes_opposite}m | sl_move_conf={sl_move_confirmations} | sl_noise_buf_r={sl_noise_buffer_r}"
    )

    exchange = create_bybit_client()

    max_hold_seconds = max_hold_minutes * 60
    start_ts = time.time()

    mode = (
        "live"
        if str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip() in {"1", "true", "True", "YES", "yes"}
        else "dry_run"
    )

    total_to_tp = abs(tp_price - entry_price)
    if total_to_tp <= 0:
        logger.error(f"[symbol={symbol}] Invalid TP – stopping monitor")
        return {"status": "invalid_tp"}

    max_favorable_price = entry_price
    soft_tp_armed = False

    # Stan dla logiki przeciwnej świecy (dwustopniowe potwierdzenie)
    reversal_pending = False

    journal_ctx = {
        "strategy": strategy,
        "trade_id": trade_id,
        "order_id": order_id,
        "leverage": leverage,
        "margin_usdt": margin_usdt,
    }

    # --- FLAGI PRZESUWANIA SL -----------------------------------------------
    moved_to_be = False
    moved_to_profit = False
    trailing_active = False
    ladder_mode = bool(ladder_mode)  # weekendowy tryb drabinkowy (configurable)
    ladder_thresholds = [1, 2, 3, 4, 5, 6]
    ladder_locked_pct = -1.0  # zabezpieczony zysk w % od entry
    
    # --- PARTIAL TP TRACKING ------------------------------------------------
    partial_tp_executed = False  # TP1 executed
    partial_tp2_executed = False  # TP2 executed
    tp1_sl_pending = False
    tp2_sl_pending = False
    tp1_confirm_count = 0
    tp2_confirm_count = 0
    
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
    # Lokalny override minimalnego hold dla opposite-exit
    min_hold_opposite = config.get('min_hold_minutes_opposite', min_hold_minutes_opposite)

    # Normalize optional TP2 params
    try:
        tp2_price = float(tp2_price) if tp2_price is not None else None
    except Exception:
        tp2_price = None
    try:
        tp2_close_percent = float(tp2_close_percent) if tp2_close_percent is not None else None
    except Exception:
        tp2_close_percent = None
    if tp2_close_percent is not None:
        tp2_close_percent = max(1.0, min(99.0, tp2_close_percent))

    sl_move_confirmations = max(1, int(sl_move_confirmations or 1))
    try:
        sl_noise_buffer_r = float(sl_noise_buffer_r)
    except Exception:
        sl_noise_buffer_r = 0.25
    sl_noise_buffer_r = max(0.0, min(2.0, sl_noise_buffer_r))

    # Derived TP1 price from partial level (if enabled)
    if direction == "LONG":
        tp1_price = entry_price * (1 + (partial_tp_level / 100.0))
    else:
        tp1_price = entry_price * (1 - (partial_tp_level / 100.0))

    risk_r = abs(entry_price - float(last_updated_sl))
    if risk_r <= 0:
        risk_r = abs(entry_price - float(sl_price))
    if risk_r <= 0:
        risk_r = abs(entry_price) * 0.001

    def _apply_noise_buffer(desired_sl: float, side_dir: str) -> float:
        buf = sl_noise_buffer_r * risk_r
        if side_dir == "LONG":
            return desired_sl - buf
        return desired_sl + buf

    # Okno timeframe w sekundach do oceny, czy świeca jest zamknięta
    timeframe_seconds = {
        "1m": 60,
        "3m": 180,
        "5m": 300,
        "15m": 900,
        "30m": 1800,
        "1h": 3600,
        "4h": 14400,
    }.get(timeframe, 300)

    iteration = 0
    while True:
        iteration += 1
        elapsed_minutes = (time.time() - start_ts) / 60
        
        if time.time() - start_ts >= max_hold_seconds:
            logger.warning(f"[symbol={symbol}] Monitor timeout – max_hold_minutes exceeded")
            _append_trade_journal_exit(
                {
                    **journal_ctx,
                    "mode": mode,
                    "symbol": symbol,
                    "direction": direction,
                    "qty": qty,
                    "entry_price": entry_price,
                    "exit_price": None,
                    "sl_price": sl_price,
                    "tp_price": tp_price,
                    "timeframe": timeframe,
                    "duration_sec": int(time.time() - start_ts),
                    "pnl_pct": None,
                    "exit_status": "timeout",
                    "exit_reason": "max_hold_minutes",
                }
            )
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
                _append_trade_journal_exit(
                    {
                        **journal_ctx,
                        "mode": mode,
                        "symbol": symbol,
                        "direction": direction,
                        "qty": qty,
                        "entry_price": entry_price,
                        "exit_price": None,
                        "sl_price": sl_price,
                        "tp_price": tp_price,
                        "timeframe": timeframe,
                        "duration_sec": int(time.time() - start_ts),
                        "pnl_pct": None,
                        "exit_status": "api_error_limit_exceeded",
                        "exit_reason": f"api_error_count={api_error_count}",
                    }
                )
                return {"status": "api_error_limit_exceeded", "error_count": api_error_count}
            continue
        
        # Zresetuj licznik na sukces
        api_error_count = 0
        
        # HEARTBEAT: Log co 5 minut (każde 5 iteracji przy 60s poll)
        if iteration % 5 == 0:
            logger.info(
                f"[monitor_heartbeat] {symbol} | {direction} | Price: {last:.4f} | "
                f"Entry: {entry_price:.4f} | SL: {sl_price:.4f} | TP: {tp_price:.4f} | "
                f"Elapsed: {elapsed_minutes:.1f}m | Iteration: {iteration}"
            )

        # --- DETEKCJA HARD SL ---------------------------------------------------
        if direction == "LONG" and last <= sl_price:
            logger.info(
                f"[exit_sl] symbol={symbol}, direction={direction}, "
                f"last={last:.4f}, sl_price={sl_price:.4f}"
            )
            pnl_pct = ((float(last) - float(entry_price)) / float(entry_price)) * 100.0 if entry_price else None
            _append_trade_journal_exit(
                {
                    **journal_ctx,
                    "mode": mode,
                    "symbol": symbol,
                    "direction": direction,
                    "qty": qty,
                    "entry_price": entry_price,
                    "exit_price": float(last),
                    "sl_price": sl_price,
                    "tp_price": tp_price,
                    "timeframe": timeframe,
                    "duration_sec": int(time.time() - start_ts),
                    "pnl_pct": pnl_pct,
                    "exit_status": "hit_sl",
                    "exit_reason": "price<=sl",
                }
            )
            return {"status": "hit_sl", "last_price": last}

        if direction == "SHORT" and last >= sl_price:
            logger.info(
                f"[exit_sl] symbol={symbol}, direction={direction}, "
                f"last={last:.4f}, sl_price={sl_price:.4f}"
            )
            pnl_pct = ((float(entry_price) - float(last)) / float(entry_price)) * 100.0 if entry_price else None
            _append_trade_journal_exit(
                {
                    **journal_ctx,
                    "mode": mode,
                    "symbol": symbol,
                    "direction": direction,
                    "qty": qty,
                    "entry_price": entry_price,
                    "exit_price": float(last),
                    "sl_price": sl_price,
                    "tp_price": tp_price,
                    "timeframe": timeframe,
                    "duration_sec": int(time.time() - start_ts),
                    "pnl_pct": pnl_pct,
                    "exit_status": "hit_sl",
                    "exit_reason": "price>=sl",
                }
            )
            return {"status": "hit_sl", "last_price": last}

        # --- DETEKCJA TP --------------------------------------------------------
        if direction == "LONG" and last >= tp_price:
            logger.info(
                f"[exit_tp] symbol={symbol}, direction={direction}, last={last:.4f}"
            )
            pnl_pct = ((float(last) - float(entry_price)) / float(entry_price)) * 100.0 if entry_price else None
            _append_trade_journal_exit(
                {
                    **journal_ctx,
                    "mode": mode,
                    "symbol": symbol,
                    "direction": direction,
                    "qty": qty,
                    "entry_price": entry_price,
                    "exit_price": float(last),
                    "sl_price": sl_price,
                    "tp_price": tp_price,
                    "timeframe": timeframe,
                    "duration_sec": int(time.time() - start_ts),
                    "pnl_pct": pnl_pct,
                    "exit_status": "hit_tp",
                    "exit_reason": "price>=tp",
                }
            )
            return {"status": "hit_tp", "last_price": last}

        if direction == "SHORT" and last <= tp_price:
            logger.info(
                f"[exit_tp] symbol={symbol}, direction={direction}, last={last:.4f}"
            )
            pnl_pct = ((float(entry_price) - float(last)) / float(entry_price)) * 100.0 if entry_price else None
            _append_trade_journal_exit(
                {
                    **journal_ctx,
                    "mode": mode,
                    "symbol": symbol,
                    "direction": direction,
                    "qty": qty,
                    "entry_price": entry_price,
                    "exit_price": float(last),
                    "sl_price": sl_price,
                    "tp_price": tp_price,
                    "timeframe": timeframe,
                    "duration_sec": int(time.time() - start_ts),
                    "pnl_pct": pnl_pct,
                    "exit_status": "hit_tp",
                    "exit_reason": "price<=tp",
                }
            )
            return {"status": "hit_tp", "last_price": last}

        # --- PARTIAL TP LOGIC ---------------------------------------------------
        # Wykonaj Partial TP jeśli:
        # 1. Partial TP jest włączony
        # 2. Nie został jeszcze wykonany
        # 3. Profit osiągnął poziom partial_tp_level%
        if partial_tp_enabled and not partial_tp_executed:
            if direction == "LONG":
                profit_pct = ((last - entry_price) / entry_price) * 100
            else:  # SHORT
                profit_pct = ((entry_price - last) / entry_price) * 100
            
            if profit_pct >= partial_tp_level:
                logger.info(
                    f"🎯 [partial_tp_trigger] {symbol} | Profit: +{profit_pct:.2f}% (trigger: {partial_tp_level}%) | "
                    f"Closing {partial_tp_percent}% of position"
                )
                
                # Wykonaj zamknięcie częściowej pozycji
                if _close_partial_position(exchange, symbol, partial_tp_percent, direction):
                    partial_tp_executed = True
                    logger.info(
                        f"✅ [partial_tp_success] {symbol} | {partial_tp_percent}% closed at +{profit_pct:.2f}% | "
                        f"Remaining {100 - partial_tp_percent}% continues to TP {tp_price:.4f}"
                    )
                    
                    # Profesjonalna logika: nie przesuwaj SL natychmiast na pierwszy spike.
                    # Ustawiamy SL dopiero po potwierdzeniu (N kolejnych odczytów powyżej TP1), z buforem noise.
                    tp1_sl_pending = True
                    tp1_confirm_count = 0
                else:
                    logger.warning(
                        f"⚠️ [partial_tp_failed] {symbol} | Failed to close {partial_tp_percent}% | Continuing monitoring"
                    )

        # --- TP1 SL MOVE CONFIRMATION -------------------------------------------
        if partial_tp_executed and tp1_sl_pending:
            tp1_reached = (last >= tp1_price) if direction == "LONG" else (last <= tp1_price)
            if tp1_reached:
                tp1_confirm_count += 1
            else:
                tp1_confirm_count = 0

            if tp1_confirm_count >= sl_move_confirmations:
                if sl_after_partial_tp_price is not None:
                    try:
                        desired = float(sl_after_partial_tp_price)
                    except Exception:
                        desired = entry_price
                else:
                    # Default: move to breakeven (not tighter) after TP1 confirmation
                    desired = entry_price

                desired = _apply_noise_buffer(desired, direction)

                if direction == "LONG":
                    new_sl = max(sl_price, desired)
                else:
                    new_sl = min(sl_price, desired)

                logger.info(
                    f"📌 [tp1_sl_update] Confirmed TP1 (x{sl_move_confirmations}) → moving SL {sl_price:.4f} → {new_sl:.4f} (buffered)"
                )

                if _update_bybit_stop_loss(exchange, symbol, new_sl, direction):
                    sl_price = new_sl
                    last_updated_sl = sl_price
                    tp1_sl_pending = False
                    logger.info(f"✅ [tp1_sl_success] SL updated after TP1: {sl_price:.4f}")
                else:
                    logger.warning("⚠️ [tp1_sl_failed] Could not update SL after TP1; will retry")

        # --- TP2 PARTIAL + SL MOVE (optional) -----------------------------------
        if tp2_price is not None and (not partial_tp2_executed):
            tp2_hit = (last >= tp2_price) if direction == "LONG" else (last <= tp2_price)
            if tp2_hit:
                close_pct = tp2_close_percent if tp2_close_percent is not None else 30.0
                logger.info(
                    f"🎯 [tp2_trigger] {symbol} | TP2 hit at {last:.4f} (target {tp2_price:.4f}) | closing {close_pct}%"
                )
                if _close_partial_position(exchange, symbol, close_pct, direction):
                    partial_tp2_executed = True
                    tp2_sl_pending = True
                    tp2_confirm_count = 0
                    logger.info(f"✅ [tp2_success] {symbol} | closed {close_pct}% at TP2")
                else:
                    logger.warning(f"⚠️ [tp2_failed] {symbol} | partial close failed; will retry")

        # --- TP2 SL MOVE CONFIRMATION -------------------------------------------
        if partial_tp2_executed and tp2_sl_pending and tp2_price is not None:
            tp2_reached = (last >= tp2_price) if direction == "LONG" else (last <= tp2_price)
            if tp2_reached:
                tp2_confirm_count += 1
            else:
                tp2_confirm_count = 0

            if tp2_confirm_count >= sl_move_confirmations:
                if sl_after_tp2_price is not None:
                    try:
                        desired = float(sl_after_tp2_price)
                    except Exception:
                        desired = tp1_price
                else:
                    # Default after TP2: lock around TP1 (buffered)
                    desired = tp1_price

                desired = _apply_noise_buffer(desired, direction)

                if direction == "LONG":
                    new_sl = max(sl_price, desired)
                else:
                    new_sl = min(sl_price, desired)

                logger.info(
                    f"📌 [tp2_sl_update] Confirmed TP2 (x{sl_move_confirmations}) → moving SL {sl_price:.4f} → {new_sl:.4f} (buffered)"
                )

                if _update_bybit_stop_loss(exchange, symbol, new_sl, direction):
                    sl_price = new_sl
                    last_updated_sl = sl_price
                    tp2_sl_pending = False
                    logger.info(f"✅ [tp2_sl_success] SL updated after TP2: {sl_price:.4f}")
                else:
                    logger.warning("⚠️ [tp2_sl_failed] Could not update SL after TP2; will retry")

        # --- PROFIT PCT & DRABINKA TP1-TP6 --------------------------------------
        if direction == "LONG":
            profit_pct = ((last - entry_price) / entry_price) * 100
        else:
            profit_pct = ((entry_price - last) / entry_price) * 100

        if ladder_mode:
            for thresh in ladder_thresholds:
                if profit_pct >= thresh:
                    target_lock = 0.5 if thresh == 1 else (thresh - 1)
                    if target_lock > ladder_locked_pct:
                        if direction == "LONG":
                            proposed_sl = entry_price * (1 + target_lock / 100)
                            if proposed_sl > sl_price:
                                if _update_bybit_stop_loss(exchange, symbol, proposed_sl, direction):
                                    sl_price = proposed_sl
                                    last_updated_sl = sl_price
                                    ladder_locked_pct = target_lock
                                    logger.info(
                                        f"[ladder] LONG lock +{target_lock:.1f}% -> SL {sl_price:.6f} (profit {profit_pct:.2f}%)"
                                    )
                        else:  # SHORT
                            proposed_sl = entry_price * (1 - target_lock / 100)
                            if proposed_sl < sl_price:
                                if _update_bybit_stop_loss(exchange, symbol, proposed_sl, direction):
                                    sl_price = proposed_sl
                                    last_updated_sl = sl_price
                                    ladder_locked_pct = target_lock
                                    logger.info(
                                        f"[ladder] SHORT lock +{target_lock:.1f}% -> SL {sl_price:.6f} (profit {profit_pct:.2f}%)"
                                    )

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
        
        # ============================================================
        # DYNAMIC TP DETECTION (co 60s sprawdzamy warunki wyjścia)
        # ============================================================
        # Pobierz świece tylko gdy jesteśmy w zysku (oszczędność API calls)
        if dynamic_tp_enabled and progress_to_tp > 0.3:  # Tylko gdy >30% drogi do TP i dynamic włączony
            try:
                from dynamic_tp_detector import check_dynamic_tp_conditions
                try:
                    from multi_symbol_manager import (
                        REJECTION_WICK_RATIO, REJECTION_BODY_RATIO,
                        MOMENTUM_FADE_RATIO, MOMENTUM_BODY_RATIO,
                        MSS_THRESHOLD, VOLATILITY_COMPRESSION_RATIO,
                        VOLATILITY_COMPRESSION_CANDLES
                    )
                except ImportError:
                    # Fallback defaults jeśli import nie działa
                    REJECTION_WICK_RATIO = 0.6
                    REJECTION_BODY_RATIO = 0.5
                    MOMENTUM_FADE_RATIO = 0.5
                    MOMENTUM_BODY_RATIO = 0.6
                    MSS_THRESHOLD = 0.002
                    VOLATILITY_COMPRESSION_RATIO = 0.4
                    VOLATILITY_COMPRESSION_CANDLES = 2
                
                # Pobierz ostatnie 20 świec dla analizy
                candles_raw = exchange.fetch_ohlcv(symbol, timeframe, limit=20)
                candles_data = [
                    {
                        'timestamp': c[0],
                        'open': c[1],
                        'high': c[2],
                        'low': c[3],
                        'close': c[4],
                        'volume': c[5]
                    }
                    for c in candles_raw
                ]
                
                # Sprawdź warunki dynamic TP
                should_exit, exit_reason = check_dynamic_tp_conditions(
                    candles=candles_data,
                    direction=direction,
                    entry_price=entry_price,
                    current_price=last,
                    rejection_wick_ratio=REJECTION_WICK_RATIO,
                    rejection_body_ratio=REJECTION_BODY_RATIO,
                    momentum_fade_ratio=MOMENTUM_FADE_RATIO,
                    momentum_body_ratio=MOMENTUM_BODY_RATIO,
                    mss_threshold=MSS_THRESHOLD,
                    volatility_compression_ratio=VOLATILITY_COMPRESSION_RATIO,
                    volatility_compression_candles=VOLATILITY_COMPRESSION_CANDLES
                )
                
                if should_exit:
                    logger.info(
                        f"[exit_dynamic_tp] symbol={symbol}, direction={direction}, "
                        f"reason={exit_reason}, last={last:.4f}, "
                        f"progress={progress_to_tp*100:.1f}%"
                    )
                    return {"status": "dynamic_tp_exit", "reason": exit_reason, "last_price": last}
                
            except Exception as e:
                logger.error(f"[symbol={symbol}] Dynamic TP check failed: {e}", exc_info=True)
        
        # ============================================================
        # Kontynuuj z fixed TP/trailing logic (jeśli dynamic nie zadziałał)
        # ============================================================

        logger.debug(f"[symbol={symbol}] last={last:.4f}, progress={progress_to_tp*100:.1f}%")

        if not ladder_mode:
            # --- REGUŁA 1: PRZESUNIĘCIE SL NA BE (40% TP) ---------------------
            if enable_progress_sl_moves and progress_to_tp >= 0.4 and not moved_to_be:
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

            # --- REGUŁA 2: PRZESUNIĘCIE SL W ZYSK (70% TP) ---------------------
            if enable_progress_sl_moves and progress_to_tp >= 0.7 and not moved_to_profit:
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

            # --- TRAILING ACTIVATION (configurable) ---------------------------
            if (not trailing_active) and progress_to_tp >= float(trailing_start_ratio or 0.0):
                trailing_active = True

            # --- REGUŁA 2b: CONTINUOUS TRAILING STOP (configurable start) -----
            if trailing_active:
                if direction == "LONG":
                    if last > highest_price_ever:
                        highest_price_ever = last
                        new_trailing_sl = highest_price_ever * (1 - trailing_stop_pct / 100)
                        new_trailing_sl = max(sl_price, new_trailing_sl)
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
                        new_trailing_sl = lowest_price_ever * (1 + trailing_stop_pct / 100)
                        new_trailing_sl = min(sl_price, new_trailing_sl)
                        sl_diff_pct = abs(new_trailing_sl - last_updated_sl) / last_updated_sl * 100
                        if sl_diff_pct >= 0.1:
                            logger.info(
                                f"[trailing_sl] SHORT: lowest={lowest_price_ever:.2f}, "
                                f"new_sl={new_trailing_sl:.2f} (was {sl_price:.2f})"
                            )
                            sl_price = new_trailing_sl
                            if _update_bybit_stop_loss(exchange, symbol, sl_price, direction):
                                last_updated_sl = sl_price
        
        # --- REGUŁA: ZAMKNIĘCIE NA PRZECIWNYM KOLORZE ŚWIECY (tylko zamknięte HA, dwustopniowe) ---
        if close_on_opposite_candle:
            try:
                # Reguła działa tylko do 40% drogi do TP – później oddajemy ster soft TP / trailing.
                progress_gate = max(0.0, (last - entry_price) / total_to_tp) if direction == "LONG" else max(0.0, (entry_price - last) / total_to_tp)
                if progress_gate > EARLY_TP_LIMIT:
                    reversal_pending = False
                else:
                    tf_ms = {
                        "1m": 60_000,
                        "3m": 180_000,
                        "5m": 300_000,
                        "15m": 900_000,
                        "1h": 3_600_000,
                        "4h": 14_400_000,
                    }.get(timeframe, 300_000)

                    candles = exchange.fetch_ohlcv(symbol, timeframe, limit=5)
                    now_ms = int(time.time() * 1000)
                    if candles and (now_ms - candles[-1][0] < tf_ms):
                        candles = candles[:-1]

                    if len(candles) >= 1:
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

                        if ha_candles:
                            c = ha_candles[-1]
                            # Chroń przed intrabar: jeśli świeca wciąż się formuje, nie zamykaj na jej bazie
                            now_ms = time.time() * 1000
                            last_ts = c.get("timestamp", 0)
                            if now_ms - last_ts < timeframe_seconds * 1000:
                                continue

                            ha_open, ha_high, ha_low, ha_close = c["open"], c["high"], c["low"], c["close"]
                            ha_range = max(ha_high - ha_low, 0)
                            body_pct = abs(ha_close - ha_open) / ha_range if ha_range > 0 else 0.0
                            is_green = ha_close > ha_open
                            is_red = ha_close < ha_open

                            # Określ przeciwność względem kierunku pozycji
                            is_opposite = (direction == "LONG" and is_red) or (direction == "SHORT" and is_green)

                            if not is_opposite:
                                if reversal_pending:
                                    logger.info(f"[exit_opposite_candle] reset pending (same dir) symbol={symbol}, body_pct={body_pct:.3f}")
                                reversal_pending = False
                            else:
                                # Klasyfikacja świecy
                                # Minimalny czas hold zanim zadziała opposite exit
                                if elapsed_minutes < min_hold_opposite:
                                    continue

                                if body_pct < DOJI_PCT:
                                    # Doji ignorujemy i resetujemy pending
                                    if reversal_pending:
                                        logger.info(f"[exit_opposite_candle] doji reset pending symbol={symbol}, body_pct={body_pct:.3f}")
                                    reversal_pending = False
                                elif body_pct >= STRONG_PCT:
                                    reversal_pending = False
                                    logger.info(
                                        f"[exit_opposite_candle] STRONG → exit symbol={symbol}, direction={direction}, body_pct={body_pct:.3f}, progress={progress_gate*100:.1f}%"
                                    )
                                    return {
                                        "status": "opposite_candle_exit",
                                        "last_price": last,
                                        "classification": "strong",
                                        "body_pct": body_pct,
                                        "progress": progress_gate,
                                    }
                                else:
                                    # Średnia świeca (warning)
                                    if not reversal_pending:
                                        reversal_pending = True
                                        logger.info(
                                            f"[exit_opposite_candle] MEDIUM set pending symbol={symbol}, direction={direction}, body_pct={body_pct:.3f}, progress={progress_gate*100:.1f}%"
                                        )
                                    else:
                                        reversal_pending = False
                                        logger.info(
                                            f"[exit_opposite_candle] MEDIUM confirm → exit symbol={symbol}, direction={direction}, body_pct={body_pct:.3f}, progress={progress_gate*100:.1f}%"
                                        )
                                        return {
                                            "status": "opposite_candle_exit",
                                            "last_price": last,
                                            "classification": "medium_confirmed",
                                            "body_pct": body_pct,
                                            "progress": progress_gate,
                                        }
            except Exception as e:
                logger.error(f"[symbol={symbol}] Error checking candle color for exit: {e}")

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
