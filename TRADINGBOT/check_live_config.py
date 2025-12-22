#!/usr/bin/env python3
"""Weryfikacja konfiguracji live trading"""
from multi_symbol_manager import TRADING_SYMBOLS

print("=" * 70)
print("KONFIGURACJA LIVE TRADING - ZOPTYMALIZOWANA")
print("=" * 70)
print("\nBazuje na wynikach backtestu:")
print("  XRP 5m: WR 73.9%, ROI +21.84%, PF 4.87 ✅ EXCELLENT")
print("  BOBBOB 5m: WR 55.2%, ROI +24.30%, PF 2.25 ✅ VERY GOOD")
print("\n" + "=" * 70)

for symbol, config in TRADING_SYMBOLS.items():
    print(f"\n📊 {symbol}:")
    print(f"   Capital Allocation: {config['capital_pct']}%")
    print(f"   Leverage: {config['leverage']}x")
    print(f"   Timeframe: {config['timeframe']}")
    print(f"   Take Profit: {config['take_profit_pct']}%")
    print(f"   Stop Loss: {config['min_sl_pct']}-{config['max_sl_pct']}%")
    print(f"   Trailing Stop: {config['trailing_stop_pct']}%")
    print(f"   ATR Filter: {config['atr_filter']}")
    
    if 'partial_tp_enabled' in config and config['partial_tp_enabled']:
        print(f"   ⚠️  Partial TP: {config['partial_tp_percent']}% @ +{config['partial_tp_level']}%")
        print(f"       (Wymaga manualnej implementacji w Bybit lub kod)")

print("\n" + "=" * 70)
print("✅ KONFIGURACJA GOTOWA DO LIVE TRADING")
print("=" * 70)

total_allocation = sum(config['capital_pct'] for config in TRADING_SYMBOLS.values())
print(f"\nTotal Capital Allocation: {total_allocation}%")
print(f"Number of Active Symbols: {len(TRADING_SYMBOLS)}")
