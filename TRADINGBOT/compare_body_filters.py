"""
Porównanie wyników z różnymi progami korpusu świecy
====================================================
Uruchamia 4 testy:
1. BEZ filtra korpusu (baseline)
2. Korpus >= 20%
3. Korpus >= 25%
4. Korpus >= 30%
"""

import subprocess
import json
import pandas as pd
from datetime import datetime

def run_backtest(script_name):
    """Uruchom backtest i zwróć wyniki"""
    print(f"\n{'='*80}")
    print(f"Running: {script_name}")
    print('='*80)
    
    # Uruchom backtest
    result = subprocess.run(
        ['python', script_name],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace'
    )
    
    print(result.stdout)
    if result.stderr:
        print("STDERR:", result.stderr)
    
    # Parsuj wyniki z outputu
    output = result.stdout
    
    # Szukaj kluczowych metryk
    trades = 0
    win_rate = 0
    profit_factor = 0
    final_equity = 1000
    net_pnl = 0
    
    for line in output.split('\n'):
        if 'Total Trades:' in line or 'Total trades:' in line:
            try:
                trades = int(line.split(':')[1].strip())
            except:
                pass
        elif 'Win Rate:' in line:
            try:
                win_rate = float(line.split(':')[1].strip().replace('%', ''))
            except:
                pass
        elif 'Profit Factor:' in line:
            try:
                profit_factor = float(line.split(':')[1].strip())
            except:
                pass
        elif 'Final Equity:' in line:
            try:
                final_equity = float(line.split('$')[1].strip())
            except:
                pass
        elif 'Net P&L:' in line:
            try:
                pnl_str = line.split('$')[1].split('(')[0].strip()
                net_pnl = float(pnl_str)
            except:
                pass
    
    # Policz sygnały które strategia zaakceptowała
    signal_count = output.count('signal: body=')
    
    return {
        'script': script_name,
        'trades': trades,
        'signals_accepted': signal_count,
        'win_rate': win_rate,
        'profit_factor': profit_factor,
        'final_equity': final_equity,
        'net_pnl': net_pnl,
        'net_pnl_pct': ((final_equity - 1000) / 1000) * 100
    }

def main():
    print("\n" + "="*80)
    print("SOL 1h - PORÓWNANIE FILTRÓW KORPUSU ŚWIECY")
    print("="*80)
    print("Timeframe: 1h")
    print("Symbol: SOLUSDT")
    print("Period: 30 dni")
    print("Capital: $1000")
    print("Leverage: 10x")
    print("="*80)
    
    # Uruchom wszystkie testy
    tests = [
        ('backtest_sol_no_filter.py', 'BEZ FILTRA (baseline)'),
        ('backtest_sol_body20.py', 'Korpus >= 20%'),
        ('backtest_sol_body25.py', 'Korpus >= 25%'),
        ('backtest_sol_body30.py', 'Korpus >= 30%'),
    ]
    
    results = []
    
    for script, description in tests:
        print(f"\n\n{'#'*80}")
        print(f"TEST: {description}")
        print('#'*80)
        
        try:
            result = run_backtest(script)
            result['description'] = description
            results.append(result)
        except Exception as e:
            print(f"ERROR in {script}: {e}")
    
    # Pokaż tabelę porównawczą
    print("\n\n" + "="*80)
    print("PODSUMOWANIE PORÓWNAWCZE")
    print("="*80)
    
    df = pd.DataFrame(results)
    
    # Formatuj tabelę
    pd.set_option('display.max_columns', None)
    pd.set_option('display.width', None)
    pd.set_option('display.max_colwidth', 30)
    
    print("\n" + df.to_string(index=False))
    
    # Oblicz różnice względem baseline
    if len(results) > 0:
        baseline = results[0]
        
        print("\n\n" + "="*80)
        print("WPŁYW FILTRA KORPUSU (vs BASELINE)")
        print("="*80)
        
        for i, result in enumerate(results[1:], 1):
            print(f"\n{result['description']}:")
            print(f"  Transakcje: {result['trades']} vs {baseline['trades']} ({result['trades'] - baseline['trades']:+d})")
            print(f"  Sygnały zaakceptowane przez strategię: {result['signals_accepted']}")
            print(f"  Win Rate: {result['win_rate']:.1f}% vs {baseline['win_rate']:.1f}% ({result['win_rate'] - baseline['win_rate']:+.1f}pp)")
            print(f"  Profit Factor: {result['profit_factor']:.2f} vs {baseline['profit_factor']:.2f} ({result['profit_factor'] - baseline['profit_factor']:+.2f})")
            print(f"  Net P&L: ${result['net_pnl']:.2f} vs ${baseline['net_pnl']:.2f} (${result['net_pnl'] - baseline['net_pnl']:+.2f})")
            print(f"  Return: {result['net_pnl_pct']:+.2f}% vs {baseline['net_pnl_pct']:+.2f}% ({result['net_pnl_pct'] - baseline['net_pnl_pct']:+.2f}pp)")
    
    # Zapisz wyniki
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"body_filter_comparison_{timestamp}.json"
    
    with open(filename, 'w') as f:
        json.dump(results, f, indent=2)
    
    print(f"\n\nWyniki zapisane do: {filename}")
    print("="*80)

if __name__ == "__main__":
    main()
