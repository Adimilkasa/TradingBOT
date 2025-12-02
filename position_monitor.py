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
    "status": "hit_sl" | "hit_tp" | "soft_tp_exit" | "timeout",
    "last_price": ...
}
"""

import time
from account_info import create_bybit_client


def _fetch_last_price(exchange, symbol: str):
    """Pobiera aktualną cenę last."""
    try:
        ticker = exchange.fetch_ticker(symbol)
        return float(ticker["last"])
    except Exception as e:
        print(f"[MONITOR] fetch_ticker error: {e}")
        return None


def start_position_monitor(
    symbol: str,
    direction: str,
    entry_price: float,
    sl_price: float,
    tp_price: float,
    timeframe: str,
    max_hold_minutes: int = 60,
    soft_tp_trigger_ratio: float = 0.7,         # 70%
    max_pullback_pct_after_soft_tp: float = 0.5 # 0.5%
):
    """
    Główna pętla monitorująca.
    """

    direction = direction.upper()
    poll_seconds = {
        "1m": 10,
        "3m": 10,
        "5m": 15,
        "15m": 20,
        "1h": 30,
        "4h": 60,
    }.get(timeframe, 20)

    print("\n================= POSITION MONITOR =================")
    print(f"Symbol:         {symbol}")
    print(f"Kierunek:       {direction}")
    print(f"Entry:          {entry_price}")
    print(f"SL:             {sl_price}")
    print(f"TP:             {tp_price}")
    print(f"Timeframe:      {timeframe}")
    print(f"Poll co:        {poll_seconds}s")
    print(f"Max hold:       {max_hold_minutes} min")
    print(f"Soft TP ratio:  {soft_tp_trigger_ratio*100:.1f}%")
    print(f"Pullback max:   {max_pullback_pct_after_soft_tp}%")
    print("=====================================================\n")

    exchange = create_bybit_client()

    max_hold_seconds = max_hold_minutes * 60
    start_ts = time.time()

    # progres od entry → TP
    total_to_tp = abs(tp_price - entry_price)
    if total_to_tp <= 0:
        print("[MONITOR] Błędne TP – przerwanie monitoringu.")
        return {"status": "invalid_tp"}

    max_favorable_price = entry_price
    soft_tp_armed = False

    while True:
        if time.time() - start_ts >= max_hold_seconds:
            print("[MONITOR] Minął max_hold — timeout.")
            return {"status": "timeout"}

        time.sleep(poll_seconds)

        last = _fetch_last_price(exchange, symbol)
        if last is None:
            continue

        # --- DETEKCJA HARD SL ---------------------------------------------------
        if direction == "LONG" and last <= sl_price:
            print(f"[MONITOR] SL hit LONG — last={last}")
            return {"status": "hit_sl", "last_price": last}

        if direction == "SHORT" and last >= sl_price:
            print(f"[MONITOR] SL hit SHORT — last={last}")
            return {"status": "hit_sl", "last_price": last}

        # --- DETEKCJA TP --------------------------------------------------------
        if direction == "LONG" and last >= tp_price:
            print(f"[MONITOR] TP hit LONG — last={last}")
            return {"status": "hit_tp", "last_price": last}

        if direction == "SHORT" and last <= tp_price:
            print(f"[MONITOR] TP hit SHORT — last={last}")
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

        print(f"[MONITOR] last={last:.4f} | progress_to_tp={progress_to_tp*100:.1f}%")

        # --- UZBROJENIE SOFT TP -------------------------------------------------
        if not soft_tp_armed and progress_to_tp >= soft_tp_trigger_ratio:
            soft_tp_armed = True
            print(f"[MONITOR] SOFT TP ARMED at {progress_to_tp*100:.1f}%")

        if not soft_tp_armed:
            continue

        # --- LICZENIE COFNIĘCIA (pullback) -------------------------------------
        if direction == "LONG":
            pullback = max_favorable_price - last
        else:
            pullback = last - max_favorable_price

        pullback_pct = (pullback / max_favorable_price * 100) if max_favorable_price > 0 else 0

        print(
            f"[MONITOR] SoftTP ON | max_fav={max_favorable_price:.4f} | "
            f"pullback={pullback_pct:.3f}%"
        )

        if pullback_pct >= max_pullback_pct_after_soft_tp:
            print("[MONITOR] Soft TP exit triggered.")
            return {
                "status": "soft_tp_exit",
                "last_price": last,
                "max_favorable_price": max_favorable_price,
                "pullback_pct": pullback_pct
            }
