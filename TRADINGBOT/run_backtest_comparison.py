#!/usr/bin/env python3
"""
Batch test porównawczy: Wszystkie warianty trailing stop
Uruchamia 4 backtesty równolegle i porównuje wyniki.
"""

import subprocess
import json
import time
from datetime import datetime

# Konfiguracja testów
TESTS = [
    {
        "name": "CURRENT (3-fazowy)",
        "mode": "current",
        "description": "40% TP→BE, 70% TP→Profit+Trailing"
    },
    {
        "name": "IMMEDIATE (Twoja wersja)",
        "mode": "immediate",
        "description": "Trailing od entry (0.5%)"
    },
    {
        "name": "ADAPTIVE (Rekomendowany)",
        "mode": "adaptive",
        "description": "1.0% → 0.7% → 0.5% (adaptacyjny)"
    },
    {
        "name": "IMMEDIATE_BE",
        "mode": "immediate_be",
        "description": "Szybkie BE (+0.3%), potem trailing"
    }
]

SYMBOL = "BTCUSDT"
TIMEFRAME = "15m"
DAYS = 30
TRAILING_PCT = 0.5
RISK_PCT = 1.0


def run_single_test(test_config):
    """Uruchamia pojedynczy backtest"""
    print(f"\n{'='*70}")
    print(f"🧪 TEST: {test_config['name']}")
    print(f"📝 Opis: {test_config['description']}")
    print(f"⏱️  Start: {datetime.now().strftime('%H:%M:%S')}")
    print(f"{'='*70}\n")
    
    cmd = [
        "python",
        "backtest_kameleon.py",
        "--symbol", SYMBOL,
        "--timeframe", TIMEFRAME,
        "--days", str(DAYS),
        "--trailing", str(TRAILING_PCT),
        "--risk", str(RISK_PCT),
        "--mode", test_config["mode"]
    ]
    
    start_time = time.time()
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True
        )
        
        elapsed = time.time() - start_time
        
        print(result.stdout)
        print(f"\n✅ Test zakończony w {elapsed:.1f}s")
        
        # Parse wyników (prosty parsing z output)
        lines = result.stdout.split('\n')
        parsed_results = {
            "mode": test_config["mode"],
            "name": test_config["name"],
            "elapsed": elapsed,
            "output": result.stdout
        }
        
        for line in lines:
            if "Net P&L:" in line:
                parts = line.split("(")
                if len(parts) > 1:
                    pnl_pct = parts[1].replace("%)", "").replace("+", "").strip()
                    parsed_results["pnl_pct"] = float(pnl_pct)
            elif "Win Rate:" in line:
                wr = line.split(":")[1].replace("%", "").strip()
                parsed_results["win_rate"] = float(wr)
            elif "Profit Factor:" in line:
                pf = line.split(":")[1].strip()
                parsed_results["profit_factor"] = float(pf)
            elif "Trades Executed:" in line:
                parts = line.split(":")
                if len(parts) > 1:
                    trades = parts[1].split("(")[0].strip()
                    parsed_results["total_trades"] = int(trades)
            elif "Avg API Calls:" in line:
                api = line.split(":")[1].replace("per trade", "").strip()
                parsed_results["avg_api_calls"] = float(api)
        
        return parsed_results
        
    except subprocess.CalledProcessError as e:
        print(f"\n❌ Test failed: {e}")
        print(f"STDERR: {e.stderr}")
        return {
            "mode": test_config["mode"],
            "name": test_config["name"],
            "error": str(e)
        }


def print_comparison_table(results):
    """Wyświetla tabelę porównawczą wyników"""
    print("\n" + "="*100)
    print("📊 PORÓWNANIE WYNIKÓW - WSZYSTKIE WARIANTY TRAILING STOP")
    print("="*100)
    print(f"Symbol: {SYMBOL} | Timeframe: {TIMEFRAME} | Period: {DAYS} days | Trailing: {TRAILING_PCT}%")
    print("="*100)
    print()
    
    # Header
    print(f"{'Mode':<20} | {'P&L %':>8} | {'Win Rate':>8} | {'PF':>6} | {'Trades':>7} | {'API Calls':>10} | Status")
    print("-" * 100)
    
    # Rows
    for r in results:
        if "error" in r:
            print(f"{r['name']:<20} | {'ERROR':<50}")
            continue
        
        pnl = r.get("pnl_pct", 0)
        wr = r.get("win_rate", 0)
        pf = r.get("profit_factor", 0)
        trades = r.get("total_trades", 0)
        api = r.get("avg_api_calls", 0)
        
        emoji = "🏆" if pnl == max(res.get("pnl_pct", 0) for res in results if "error" not in res) else "✅"
        
        print(f"{r['name']:<20} | {pnl:>+7.2f}% | {wr:>7.1f}% | {pf:>6.2f} | {trades:>7} | {api:>10.1f} | {emoji}")
    
    print("="*100)
    print()
    
    # Best performance
    valid_results = [r for r in results if "error" not in r and "pnl_pct" in r]
    if valid_results:
        best_pnl = max(valid_results, key=lambda x: x.get("pnl_pct", 0))
        best_pf = max(valid_results, key=lambda x: x.get("profit_factor", 0))
        best_wr = max(valid_results, key=lambda x: x.get("win_rate", 0))
        
        print("🏆 NAJLEPSZE WYNIKI:")
        print(f"  • Highest P&L: {best_pnl['name']} ({best_pnl['pnl_pct']:+.2f}%)")
        print(f"  • Best Profit Factor: {best_pf['name']} ({best_pf['profit_factor']:.2f})")
        print(f"  • Best Win Rate: {best_wr['name']} ({best_wr['win_rate']:.1f}%)")
        print()


def main():
    """Main batch test runner"""
    print("\n" + "🚀" * 35)
    print("KAMELEON TRAILING STOP - BATCH TEST PORÓWNAWCZY")
    print("🚀" * 35)
    print(f"\n📅 Data: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"🔢 Liczba testów: {len(TESTS)}")
    print(f"⏱️  Szacowany czas: ~{len(TESTS) * 3} minut\n")
    
    input("Naciśnij ENTER aby rozpocząć testy...")
    
    results = []
    
    for i, test in enumerate(TESTS, 1):
        print(f"\n\n{'#'*70}")
        print(f"# TEST {i}/{len(TESTS)}")
        print(f"{'#'*70}")
        
        result = run_single_test(test)
        results.append(result)
        
        if i < len(TESTS):
            print("\n⏳ Oczekiwanie 5 sekund przed następnym testem...\n")
            time.sleep(5)
    
    # Podsumowanie
    print_comparison_table(results)
    
    # Save results to JSON
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"backtest_comparison_{timestamp}.json"
    
    with open(filename, "w") as f:
        json.dump({
            "timestamp": timestamp,
            "config": {
                "symbol": SYMBOL,
                "timeframe": TIMEFRAME,
                "days": DAYS,
                "trailing_pct": TRAILING_PCT,
                "risk_pct": RISK_PCT
            },
            "results": results
        }, f, indent=2)
    
    print(f"💾 Wyniki zapisane do: {filename}")
    print(f"\n✅ Wszystkie testy zakończone!")
    print("="*100 + "\n")


if __name__ == "__main__":
    main()
