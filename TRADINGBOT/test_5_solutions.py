"""
Test 5 różnych rozwiązań dla osiągnięcia >20% ROI
"""
import json
import sys
sys.path.append('.')

from account_info import create_bybit_client
from backtest_kameleon_current import run_backtest, fetch_candles
from strategies.kameleon import KameleonStrategy

DAYS = 7

configs = [
    {
        "name": "1. WRÓCIĆ DO SOL (SPRAWDZONE)",
        "symbol": "SOL/USDT:USDT",
        "tp_pct": 6.0,
        "min_confidence": 0.70,
        "timeframe": "5m",
        "use_dynamic_tp": False
    },
    {
        "name": "2. XRP + TP 8% (większy cel)",
        "symbol": "XRP/USDT:USDT",
        "tp_pct": 8.0,
        "min_confidence": 0.70,
        "timeframe": "5m",
        "use_dynamic_tp": True
    },
    {
        "name": "3. XRP + Confidence 0.65 (więcej tradów)",
        "symbol": "XRP/USDT:USDT",
        "tp_pct": 6.0,
        "min_confidence": 0.65,
        "timeframe": "5m",
        "use_dynamic_tp": True
    },
    {
        "name": "4. BTC (większa zmienność)",
        "symbol": "BTC/USDT:USDT",
        "tp_pct": 6.0,
        "min_confidence": 0.70,
        "timeframe": "5m",
        "use_dynamic_tp": True
    },
    {
        "name": "5. ETH (większa zmienność)",
        "symbol": "ETH/USDT:USDT",
        "tp_pct": 6.0,
        "min_confidence": 0.70,
        "timeframe": "5m",
        "use_dynamic_tp": True
    }
]

results = []
client = create_bybit_client()
cached_data = {}  # Cache świec per (symbol, timeframe)

print("="*80)
print("TESTOWANIE 5 RÓŻNYCH ROZWIĄZAŃ DLA >20% ROI")
print("="*80)
print()

for i, config in enumerate(configs, 1):
    print(f"[{i}/5] Testowanie: {config['name']}...")
    
    try:
        cache_key = (config['symbol'], config['timeframe'])
        if cache_key not in cached_data:
            df = fetch_candles(client, config['symbol'], config['timeframe'], DAYS)
            cached_data[cache_key] = df
        else:
            df = cached_data[cache_key]

        strategy = KameleonStrategy(
            timeframe=config['timeframe'],
            trailing_stop_pct=0.5,
            entry_threshold=0.1,
            atr_filter=False,
            min_sl_pct=1.5,
            max_sl_pct=1.5,
            take_profit_pct=config['tp_pct'],
            atr_multiplier=0.7,
            min_confidence=config['min_confidence'],
        )

        result = run_backtest(
            strategy=strategy,
            df=df,
            days=DAYS,
            symbol=config['symbol'],
            timeframe=config['timeframe'],
            tp_pct=config['tp_pct'],
            use_dynamic_tp=config['use_dynamic_tp'],
            partial_tp_enabled=False,
            max_hold_candles=60,
            trailing_trigger=0.5,
        )

        if result is None:
            raise ValueError("Brak tradów w backteście")

        stats = result['stats']

        results.append({
            "name": config['name'],
            "symbol": config['symbol'],
            "total_trades": stats['total_trades'],
            "win_rate": stats['win_rate'],
            "roi": stats['total_roi'],
            "profit_factor": stats['profit_factor'],
            "avg_win": stats['avg_win'],
            "avg_loss": stats['avg_loss']
        })

        print(f"   ✓ Trades: {stats['total_trades']} | WR: {stats['win_rate']:.1f}% | ROI: {stats['total_roi']:.2f}%")

    except Exception as e:
        print(f"   ✗ BŁĄD: {str(e)}")
        results.append({
            "name": config['name'],
            "symbol": config['symbol'],
            "error": str(e)
        })

print()
print("="*80)
print("WYNIKI PORÓWNAWCZE (sortowane po ROI)")
print("="*80)
print()

# Sortuj po ROI
valid_results = [r for r in results if 'roi' in r]
valid_results.sort(key=lambda x: x['roi'], reverse=True)

print(f"{'#':<3} {'Rozwiązanie':<40} {'Trades':<8} {'WR':<8} {'ROI':<10} {'PF':<6}")
print("-"*80)

for i, r in enumerate(valid_results, 1):
    roi_status = "✅" if r['roi'] >= 20 else "❌"
    print(f"{i:<3} {r['name']:<40} {r['total_trades']:<8} {r['win_rate']:.1f}%{'':<3} {roi_status} {r['roi']:>6.2f}%  {r['profit_factor']:.2f}")

print()
print("="*80)
print("REKOMENDACJA")
print("="*80)

if not valid_results:
    print("Brak poprawnych wyników (wszystkie testy zakończyły się błędem lub bez ROI).")
else:
    best = valid_results[0]
    print(f"\n🎯 NAJLEPSZE ROZWIĄZANIE: {best['name']}")
    print(f"   Symbol: {best['symbol']}")
    print(f"   ROI: +{best['roi']:.2f}%")
    print(f"   Win Rate: {best['win_rate']:.1f}%")
    print(f"   Profit Factor: {best['profit_factor']:.2f}")
    print(f"   Trades: {best['total_trades']}")
    print()

    if best['roi'] >= 20:
        print("✅ CEL OSIĄGNIĘTY: ROI >= 20%")
    else:
        print(f"⚠️ UWAGA: Najlepszy wynik to {best['roi']:.2f}%, potrzebujemy więcej optymalizacji")
        print()
        print("Dodatkowe opcje:")
        print("   6. Timeframe 15m (większe ruchy)")
        print("   7. TP 10% (jeszcze większy cel)")
        print("   8. Trailing stop agresywniejszy")
        print("   9. Połączenie najlepszych parametrów")

# Zapisz wyniki
with open('backtest_5_solutions_comparison.json', 'w') as f:
    json.dump(results, f, indent=2)

print()
print("Wyniki zapisane do: backtest_5_solutions_comparison.json")
