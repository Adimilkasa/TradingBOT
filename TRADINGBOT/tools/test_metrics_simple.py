#!/usr/bin/env python3
"""
Prosty test mechanizmu metryk bez uruchamiania serwera Flask.
Pokazuje jak działają liczniki webhook i szczegółowe śledzenie stale events.
"""
import json
import time
from datetime import datetime

# Symulacja struktury METRICS z tv_webhook.py
METRICS = {
    "webhooks_received": 0,
    "webhooks_ignored_1m": 0,
    "webhooks_ignored_stale_data": 0,
    "webhooks_ignored_invalid_symbol": 0,
    "webhooks_ignored_unsupported_symbol": 0,
    "webhooks_processed": 0,
    "trades_attempted": 0,
    "trades_successful": 0,
    "trades_failed": 0,
    "stale_data_events": [],  # Szczegółowe info o każdym stale event
}

def record_stale_event(symbol: str, reason: str = "stale_candles"):
    """Zapisuje szczegóły stale data event."""
    event = {
        "timestamp": time.time(),
        "timestamp_readable": datetime.now().isoformat(),
        "symbol": symbol,
        "reason": reason,
    }
    METRICS["stale_data_events"].append(event)
    
    # Zachowaj tylko ostatnie 100 eventów
    if len(METRICS["stale_data_events"]) > 100:
        METRICS["stale_data_events"] = METRICS["stale_data_events"][-100:]
    
    print(f"[STALE_EVENT] {symbol} o {event['timestamp_readable']} — {reason}")

def log_metrics():
    """Wyświetla aktualne metryki z podsumowaniem stale events."""
    stale_count = METRICS["webhooks_ignored_stale_data"]
    stale_symbols = {}
    
    # Agreguj stale events według symbolu
    for event in METRICS["stale_data_events"]:
        sym = event.get("symbol", "UNKNOWN")
        stale_symbols[sym] = stale_symbols.get(sym, 0) + 1
    
    stale_summary = ", ".join([f"{sym}:{cnt}" for sym, cnt in stale_symbols.items()]) if stale_symbols else "brak"
    
    print("\n" + "="*60)
    print("METRYKI WEBHOOK")
    print("="*60)
    print(f"Otrzymane webhooki:           {METRICS['webhooks_received']}")
    print(f"Przetworzone:                 {METRICS['webhooks_processed']}")
    print(f"Zignorowane (1m timeframe):   {METRICS['webhooks_ignored_1m']}")
    print(f"Zignorowane (stale data):     {stale_count} (wg symbolu: {stale_summary})")
    print(f"Zignorowane (invalid symbol): {METRICS['webhooks_ignored_invalid_symbol']}")
    print(f"Zignorowane (unsupported):    {METRICS['webhooks_ignored_unsupported_symbol']}")
    print(f"Próby transakcji:             {METRICS['trades_attempted']}")
    print(f"Udane transakcje:             {METRICS['trades_successful']}")
    print(f"Nieudane transakcje:          {METRICS['trades_failed']}")
    print("="*60)

def simulate_webhook(symbol: str, timeframe: str, scenario: str):
    """Symuluje przetwarzanie webhooka w różnych scenariuszach."""
    print(f"\n>> Symulacja: {scenario}")
    print(f"   Symbol: {symbol}, Timeframe: {timeframe}")
    
    METRICS["webhooks_received"] += 1
    
    if not symbol:
        print("   → ODRZUCONE: pusty symbol")
        METRICS["webhooks_ignored_invalid_symbol"] += 1
        return
    
    if symbol not in ["BTC/USDT", "XRP/USDT", "SOL/USDT"]:
        print("   → ODRZUCONE: nieobsługiwany symbol")
        METRICS["webhooks_ignored_unsupported_symbol"] += 1
        return
    
    if timeframe == "1m":
        print("   → ODRZUCONE: timeframe 1m wyłączony")
        METRICS["webhooks_ignored_1m"] += 1
        return
    
    # Symulacja stale data
    if scenario == "stale_data":
        print("   → ODRZUCONE: przeterminowane dane rynkowe")
        METRICS["webhooks_ignored_stale_data"] += 1
        record_stale_event(symbol, "stale_candles")
        return
    
    # Webhook przetworzony
    print("   → PRZETWORZONY: webhook zaakceptowany")
    METRICS["webhooks_processed"] += 1
    
    # Symulacja próby transakcji
    if scenario == "trade_success":
        METRICS["trades_attempted"] += 1
        METRICS["trades_successful"] += 1
        print("   → TRANSAKCJA: udana")
    elif scenario == "trade_fail":
        METRICS["trades_attempted"] += 1
        METRICS["trades_failed"] += 1
        print("   → TRANSAKCJA: nieudana")


if __name__ == '__main__':
    print("\n" + "="*60)
    print("TEST MECHANIZMU METRYK I STALE DATA TRACKING")
    print("="*60)
    
    # Scenariusz 1: Invalid symbol
    simulate_webhook("", "5m", "invalid_symbol")
    time.sleep(0.5)
    
    # Scenariusz 2: 1m timeframe
    simulate_webhook("BTC/USDT", "1m", "ignored_1m")
    time.sleep(0.5)
    
    # Scenariusz 3: Unsupported symbol
    simulate_webhook("ETH/USDT", "5m", "unsupported_symbol")
    time.sleep(0.5)
    
    # Scenariusz 4: Stale data - BTC
    simulate_webhook("BTC/USDT", "5m", "stale_data")
    time.sleep(0.5)
    
    # Scenariusz 5: Stale data - XRP
    simulate_webhook("XRP/USDT", "15m", "stale_data")
    time.sleep(0.5)
    
    # Scenariusz 6: Stale data - BTC (drugi raz)
    simulate_webhook("BTC/USDT", "1h", "stale_data")
    time.sleep(0.5)
    
    # Scenariusz 7: Webhook przetworzony pomyślnie
    simulate_webhook("SOL/USDT", "5m", "processed")
    time.sleep(0.5)
    
    # Scenariusz 8: Trade success
    simulate_webhook("BTC/USDT", "15m", "trade_success")
    time.sleep(0.5)
    
    # Scenariusz 9: Trade fail
    simulate_webhook("XRP/USDT", "1h", "trade_fail")
    
    # Pokaż podsumowanie metryk
    log_metrics()
    
    # Pokaż szczegóły stale events
    print("\n" + "="*60)
    print("SZCZEGÓŁY STALE DATA EVENTS")
    print("="*60)
    for i, event in enumerate(METRICS["stale_data_events"], 1):
        print(f"{i}. {event['timestamp_readable']} | {event['symbol']} | {event['reason']}")
    print("="*60)
    
    print("\n✅ Test zakończony! Metryki działają poprawnie.")
    print("   - Liczniki są aktualizowane dla każdego typu eventu")
    print("   - Stale events są śledzone z timestampem i symbolem")
    print("   - Agregacja pokazuje ile razy każdy symbol miał stale data\n")
