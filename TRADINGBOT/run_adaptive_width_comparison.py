"""
🔬 ADAPTIVE WIDTH COMPARISON TEST
==================================

Porównuje różne szerokości trailing stop dla trybu ADAPTIVE:
- NARROW: 1.0% → 0.7% → 0.5% (obecne, baseline)
- MEDIUM: 1.5% → 1.0% → 0.7% (więcej przestrzeni)
- WIDE:   2.0% → 1.5% → 1.0% (maksymalna swoboda)

Cel: Znaleźć optymalną szerokość trailing dla timeframe 15m.
"""

import subprocess
import json
import re
from datetime import datetime
from typing import Dict, List, Optional

# Definicje testów
TESTS = [
    {
        "mode": "adaptive",
        "width": "1.0,0.7,0.5",
        "name": "NARROW (baseline)",
        "description": "1.0% → 0.7% → 0.5%"
    },
    {
        "mode": "adaptive", 
        "width": "1.5,1.0,0.7",
        "name": "MEDIUM",
        "description": "1.5% → 1.0% → 0.7%"
    },
    {
        "mode": "adaptive",
        "width": "2.0,1.5,1.0", 
        "name": "WIDE",
        "description": "2.0% → 1.5% → 1.0%"
    }
]


def run_single_test(test_config: Dict) -> Optional[Dict]:
    """Uruchamia pojedynczy test backtestowy"""
    mode = test_config["mode"]
    width = test_config["width"]
    name = test_config["name"]
    
    cmd = [
        "python", "backtest_kameleon.py",
        "--symbol", "BTCUSDT",
        "--timeframe", "15m",
        "--days", "30",
        "--mode", mode,
        "--adaptive-width", width
    ]
    
    print(f"\n{'='*70}")
    print(f"🧪 TEST: {name}")
    print(f"📝 Opis: {test_config['description']}")
    print(f"⏱️  Start: {datetime.now().strftime('%H:%M:%S')}")
    print(f"{'='*70}\n")
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            encoding='utf-8',
            errors='replace'
        )
        
        if result.returncode == 0:
            # Parse output
            output = result.stdout
            print(output)
            
            # Extract metrics
            metrics = parse_backtest_output(output)
            metrics['name'] = name
            metrics['width'] = width
            
            print(f"\n✅ Test zakończony w {datetime.now().strftime('%H:%M:%S')}")
            return metrics
        else:
            print(f"❌ Test failed with error:\n{result.stderr}")
            return None
            
    except subprocess.TimeoutExpired:
        print(f"⏰ Test timeout po 120s")
        return None
    except Exception as e:
        print(f"💥 Błąd: {e}")
        return None


def parse_backtest_output(output: str) -> Dict:
    """Wyciąga metryki z outputu backtestingu"""
    metrics = {}
    
    # P&L %
    match = re.search(r'Net P&L:.*?\(([+-]?\d+\.?\d*)%\)', output)
    if match:
        metrics['pnl_pct'] = float(match.group(1))
    
    # Win Rate
    match = re.search(r'Win Rate: (\d+\.?\d*)%', output)
    if match:
        metrics['win_rate'] = float(match.group(1))
    
    # Profit Factor
    match = re.search(r'Profit Factor: (\d+\.?\d*)', output)
    if match:
        metrics['profit_factor'] = float(match.group(1))
    
    # Total Trades
    match = re.search(r'Trades Executed: (\d+)', output)
    if match:
        metrics['total_trades'] = int(match.group(1))
    
    # Avg API Calls
    match = re.search(r'Avg API Calls: (\d+\.?\d*)', output)
    if match:
        metrics['avg_api_calls'] = float(match.group(1))
    
    # Avg Bars Held
    match = re.search(r'Avg Bars Held: (\d+\.?\d*)', output)
    if match:
        metrics['avg_bars_held'] = float(match.group(1))
    
    # Max Drawdown
    match = re.search(r'Max Drawdown:.*?\((\d+\.?\d*)%\)', output)
    if match:
        metrics['max_drawdown_pct'] = float(match.group(1))
    
    return metrics


def print_comparison_table(results: List[Dict]):
    """Wyświetla tabelę porównawczą wyników"""
    print("\n" + "="*100)
    print("📊 PORÓWNANIE SZEROKOŚCI ADAPTIVE TRAILING STOP")
    print("="*100)
    print("Symbol: BTCUSDT | Timeframe: 15m | Period: 30 days")
    print("="*100)
    print()
    print(f"{'Width Config':<25} | {'P&L %':>8} | {'Win Rate':>9} | {'PF':>6} | {'Trades':>7} | {'Avg Bars':>9} | {'API Calls':>10} | Status")
    print("-" * 100)
    
    best_pnl = max(results, key=lambda x: x.get('pnl_pct', 0))
    best_pf = max(results, key=lambda x: x.get('profit_factor', 0))
    best_wr = max(results, key=lambda x: x.get('win_rate', 0))
    
    for r in results:
        name = r['name']
        pnl = r.get('pnl_pct', 0)
        wr = r.get('win_rate', 0)
        pf = r.get('profit_factor', 0)
        trades = r.get('total_trades', 0)
        bars = r.get('avg_bars_held', 0)
        api = r.get('avg_api_calls', 0)
        
        status = "✅"
        if r == best_pnl and pnl > 0:
            status = "🏆"
        
        print(f"{name:<25} | {pnl:>+7.2f}% | {wr:>8.1f}% | {pf:>6.2f} | {trades:>7} | {bars:>9.1f} | {api:>10.1f} | {status}")
    
    print("="*100)
    print()
    print("🏆 NAJLEPSZE WYNIKI:")
    print(f"  • Highest P&L: {best_pnl['name']} ({best_pnl.get('pnl_pct', 0):+.2f}%)")
    print(f"  • Best Profit Factor: {best_pf['name']} ({best_pf.get('profit_factor', 0):.2f})")
    print(f"  • Best Win Rate: {best_wr['name']} ({best_wr.get('win_rate', 0):.1f}%)")
    print()
    
    # Insights
    print("💡 WNIOSKI:")
    narrow = results[0]
    wide = results[-1]
    
    if wide.get('pnl_pct', 0) > narrow.get('pnl_pct', 0):
        diff = wide.get('pnl_pct', 0) - narrow.get('pnl_pct', 0)
        print(f"  • WIDE dał lepsze wyniki o {diff:+.2f}% - szersze stopy pozwalają trendom się rozwijać")
    elif narrow.get('pnl_pct', 0) > wide.get('pnl_pct', 0):
        diff = narrow.get('pnl_pct', 0) - wide.get('pnl_pct', 0)
        print(f"  • NARROW dał lepsze wyniki o {diff:+.2f}% - ciaśniejsze stopy chronią zyski")
    
    if wide.get('avg_bars_held', 0) > narrow.get('avg_bars_held', 0) * 1.2:
        print(f"  • WIDE trzyma pozycje {wide.get('avg_bars_held', 0):.1f} vs {narrow.get('avg_bars_held', 0):.1f} bars - więcej cierpliwości")
    
    print("="*100)


def main():
    """Main runner"""
    print("\n" + "🚀"*35)
    print("ADAPTIVE WIDTH COMPARISON - TRAILING STOP OPTIMIZATION")
    print("🚀"*35)
    print()
    print(f"📅 Data: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"🔢 Liczba testów: {len(TESTS)}")
    print(f"⏱️  Szacowany czas: ~{len(TESTS) * 5} sekund")
    print()
    
    # Auto-start (bez czekania na ENTER)
    print("▶️  Rozpoczynam testy automatycznie...\n")
    
    results = []
    
    for i, test_config in enumerate(TESTS, 1):
        print(f"\n{'#'*70}")
        print(f"# TEST {i}/{len(TESTS)}")
        print(f"{'#'*70}\n")
        
        metrics = run_single_test(test_config)
        
        if metrics:
            results.append(metrics)
        
        # Delay between tests
        if i < len(TESTS):
            import time
            print(f"\n⏳ Oczekiwanie 5 sekund przed następnym testem...\n")
            time.sleep(5)
    
    # Print comparison
    if results:
        print_comparison_table(results)
        
        # Save to JSON
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"adaptive_width_comparison_{timestamp}.json"
        
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        
        print(f"\n💾 Wyniki zapisane do: {filename}")
    
    print("\n✅ Wszystkie testy zakończone!")
    print("="*100)


if __name__ == "__main__":
    main()
