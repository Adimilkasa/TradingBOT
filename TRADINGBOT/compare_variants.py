"""
Backtest porównawczy: ORYGINAŁ vs WARIANT 1 vs WARIANT 2
"""

import subprocess
import json
import os
from datetime import datetime

def run_backtest_variant(variant_name, strategy_module, output_file):
    """Uruchom backtest dla danego wariantu strategii"""
    
    print(f"\n{'='*80}")
    print(f"🧪 Testing: {variant_name}")
    print(f"{'='*80}\n")
    
    # Przygotuj komendę backtestingu
    cmd = [
        "python",
        "backtest_kameleon.py",
        "--symbol", "SOLUSDT",
        "--days", "30",
        "--timeframe", "1h",
        "--leverage", "10.0",
        "--strategy-module", strategy_module,
        "--output", output_file
    ]
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        
        if result.returncode == 0:
            print(f"✅ {variant_name} backtest completed!")
            
            # Wczytaj wyniki
            if os.path.exists(output_file):
                with open(output_file, 'r') as f:
                    data = json.load(f)
                    return data
            else:
                print(f"⚠️ Output file not found: {output_file}")
                return None
        else:
            print(f"❌ {variant_name} backtest failed!")
            print(f"Error: {result.stderr}")
            return None
            
    except subprocess.TimeoutExpired:
        print(f"⏱️ {variant_name} backtest timeout!")
        return None
    except Exception as e:
        print(f"💥 {variant_name} backtest error: {e}")
        return None

def extract_key_metrics(data):
    """Wyciągnij kluczowe metryki z wyników"""
    if not data:
        return None
    
    summary = data.get('summary', {})
    
    return {
        'final_equity': summary.get('final_equity_usdt', 0),
        'net_pnl': summary.get('net_pnl_usdt', 0),
        'return_pct': summary.get('return_pct', 0),
        'total_trades': summary.get('total_trades', 0),
        'wins': summary.get('wins', 0),
        'losses': summary.get('losses', 0),
        'win_rate': summary.get('win_rate_pct', 0),
        'profit_factor': summary.get('profit_factor', 0),
        'max_drawdown': summary.get('max_drawdown_usdt', 0),
        'max_drawdown_pct': summary.get('max_drawdown_pct', 0),
        'avg_win': summary.get('avg_win_usdt', 0),
        'avg_loss': summary.get('avg_loss_usdt', 0),
        'best_trade': summary.get('best_trade_usdt', 0),
        'worst_trade': summary.get('worst_trade_usdt', 0),
    }

def print_comparison_table(metrics_dict):
    """Wyświetl tabelę porównawczą"""
    
    print("\n" + "="*120)
    print("📊 PORÓWNANIE WYNIKÓW BACKTESTÓW (SOLUSDT 30 DNI, 1H, 10x LEVERAGE)")
    print("="*120)
    
    # Nagłówki
    print(f"\n{'Metryka':<25} | {'ORYGINAŁ':<25} | {'V1: CONFIRMATION':<25} | {'V2: RELAXED':<25}")
    print("-" * 120)
    
    # Przygotuj dane
    orig = metrics_dict.get('ORIGINAL', {})
    v1 = metrics_dict.get('V1_CONFIRMATION', {})
    v2 = metrics_dict.get('V2_RELAXED', {})
    
    # Wyświetl metryki
    metrics = [
        ('Final Equity', 'final_equity', '${:,.2f}'),
        ('Net P&L', 'net_pnl', '${:,.2f}'),
        ('Return %', 'return_pct', '{:,.2f}%'),
        ('Total Trades', 'total_trades', '{:,.0f}'),
        ('Wins', 'wins', '{:,.0f}'),
        ('Losses', 'losses', '{:,.0f}'),
        ('Win Rate %', 'win_rate', '{:,.2f}%'),
        ('Profit Factor', 'profit_factor', '{:,.2f}'),
        ('Max Drawdown', 'max_drawdown', '${:,.2f}'),
        ('Max Drawdown %', 'max_drawdown_pct', '{:,.2f}%'),
        ('Avg Win', 'avg_win', '${:,.2f}'),
        ('Avg Loss', 'avg_loss', '${:,.2f}'),
        ('Best Trade', 'best_trade', '${:,.2f}'),
        ('Worst Trade', 'worst_trade', '${:,.2f}'),
    ]
    
    for label, key, fmt in metrics:
        orig_val = fmt.format(orig.get(key, 0)) if orig else 'N/A'
        v1_val = fmt.format(v1.get(key, 0)) if v1 else 'N/A'
        v2_val = fmt.format(v2.get(key, 0)) if v2 else 'N/A'
        
        print(f"{label:<25} | {orig_val:<25} | {v1_val:<25} | {v2_val:<25}")
    
    print("=" * 120)
    
    # Podsumowanie - który najlepszy?
    print("\n🏆 RANKING:")
    
    if orig and v1 and v2:
        variants = [
            ('ORYGINAŁ', orig['return_pct'], orig['win_rate'], orig['profit_factor']),
            ('V1: CONFIRMATION', v1['return_pct'], v1['win_rate'], v1['profit_factor']),
            ('V2: RELAXED', v2['return_pct'], v2['win_rate'], v2['profit_factor'])
        ]
        
        # Sortuj po return %
        variants.sort(key=lambda x: x[1], reverse=True)
        
        for i, (name, ret, wr, pf) in enumerate(variants, 1):
            medal = ['🥇', '🥈', '🥉'][i-1] if i <= 3 else '  '
            print(f"{medal} #{i} {name}: {ret:.2f}% return, {wr:.2f}% win rate, {pf:.2f} profit factor")
    
    print("\n")

def main():
    """Główna funkcja porównująca wszystkie warianty"""
    
    print("="*80)
    print("🚀 COMPREHENSIVE BACKTEST COMPARISON")
    print("="*80)
    print("Testing 3 variants:")
    print("  1. ORIGINAL - Current strategy (first candle ≥30% only)")
    print("  2. V1_CONFIRMATION - Accepts 2nd candle confirmation")
    print("  3. V2_RELAXED - Looks back 2-3 candles for any strong signal")
    print("="*80)
    
    results = {}
    
    # Test 1: ORYGINALNA strategia
    print("\n[1/3] Testing ORIGINAL strategy...")
    orig_data = run_backtest_variant(
        "ORIGINAL",
        "strategies.kameleon",
        "backtest_ORIGINAL_30d.json"
    )
    if orig_data:
        results['ORIGINAL'] = extract_key_metrics(orig_data)
    
    # Test 2: WARIANT 1 - Confirmation
    print("\n[2/3] Testing V1: CONFIRMATION strategy...")
    v1_data = run_backtest_variant(
        "V1_CONFIRMATION",
        "strategies.kameleon_v1_confirmation",
        "backtest_V1_CONFIRMATION_30d.json"
    )
    if v1_data:
        results['V1_CONFIRMATION'] = extract_key_metrics(v1_data)
    
    # Test 3: WARIANT 2 - Relaxed
    print("\n[3/3] Testing V2: RELAXED strategy...")
    v2_data = run_backtest_variant(
        "V2_RELAXED",
        "strategies.kameleon_v2_relaxed",
        "backtest_V2_RELAXED_30d.json"
    )
    if v2_data:
        results['V2_RELAXED'] = extract_key_metrics(v2_data)
    
    # Wyświetl porównanie
    if results:
        print_comparison_table(results)
        
        # Zapisz porównanie do pliku
        comparison_file = f"backtest_COMPARISON_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(comparison_file, 'w') as f:
            json.dump(results, f, indent=2)
        print(f"📁 Comparison saved to: {comparison_file}")
    else:
        print("\n❌ No results to compare!")

if __name__ == "__main__":
    main()
