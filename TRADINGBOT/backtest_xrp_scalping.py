"""
Backtest XRP Scalping Strategy - 5min timeframe
================================================
Test agresywnej strategii scalping na XRP z 1:2 R:R i trailing stop 0.3%
"""

import subprocess
import sys
import re
from datetime import datetime

def run_xrp_backtest(days=7):
    """
    Uruchom backtest XRP Scalping
    """
    print("="*80)
    print("XRP SCALPING BACKTEST - 5min Timeframe")
    print("="*80)
    print(f"Configuration:")
    print(f"  Symbol: XRPUSDT")
    print(f"  Timeframe: 5m")
    print(f"  Days: {days}")
    print(f"  Trailing Stop: 0.3%")
    print(f"  Take Profit: 2% (1:2 R:R)")
    print(f"  Risk per trade: 1%")
    print(f"  Leverage: 10x")
    print(f"  Strategy: Kameleon XRP Scalping")
    print("="*80)
    
    # Komenda backtestingu
    cmd = [
        sys.executable,
        "backtest_kameleon.py",
        "--symbol", "XRPUSDT",
        "--timeframe", "5m",
        "--days", str(days),
        "--trailing", "0.3",
        "--risk", "1.0",
        "--leverage", "10.0",
        "--maxbars", "12",  # Max 60min holding
        "--variant", "original"  # Użyje standardowej strategii
    ]
    
    print("\nRunning backtest...")
    print(f"Command: {' '.join(cmd)}\n")
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)

        output = (result.stdout or "") + "\n" + (result.stderr or "")

        # Wyciągnij kluczowe metryki ze stdout (raport z backtest_kameleon)
        metrics = {}
        for line in output.split('\n'):
            if 'Final Equity' in line:
                match = re.search(r'\$([0-9,.]+)', line)
                if match:
                    metrics['final_equity'] = match.group(1)
            elif 'Net P&L' in line:
                match = re.search(r'\+?\$([0-9,.+-]+)', line)
                if match:
                    metrics['net_pnl'] = match.group(1)
                pct = re.search(r'\(([0-9,.+-]+)%\)', line)
                if pct:
                    metrics['return_pct'] = pct.group(1)
            elif 'Return' in line and '%' in line and 'return_pct' not in metrics:
                match = re.search(r'\(([0-9,.+-]+)%\)', line)
                if match:
                    metrics['return_pct'] = match.group(1)
            elif 'Trades Executed' in line:
                match = re.search(r':.*?(\d+)', line)
                if match:
                    metrics['total_trades'] = match.group(1)
            elif 'Win Rate' in line:
                match = re.search(r'([0-9.]+)%', line)
                if match:
                    metrics['win_rate'] = match.group(1)
            elif 'Profit Factor' in line:
                match = re.search(r':.*?([0-9.]+)', line)
                if match:
                    metrics['profit_factor'] = match.group(1)
            elif 'Avg Bars Held' in line:
                match = re.search(r':.*?([0-9.]+)', line)
                if match:
                    metrics['avg_bars'] = match.group(1)

        success = result.returncode == 0 or bool(metrics)

        if not success:
            print("FAILED - Backtest error!\n")
            print(output[:2000])
            return None

        if result.returncode != 0:
            print("WARNING - Backtest returned non-zero exit code, but metrics were found. Showing results...\n")
        else:
            print("SUCCESS - Backtest completed!\n")

        print("="*80)
        print("BACKTEST RESULTS SUMMARY")
        print("="*80)
        print(f"Final Equity:    ${metrics.get('final_equity', 'N/A')}")
        print(f"Net P&L:         ${metrics.get('net_pnl', 'N/A')} ({metrics.get('return_pct', 'N/A')}%)")
        print(f"Total Trades:    {metrics.get('total_trades', 'N/A')}")
        print(f"Win Rate:        {metrics.get('win_rate', 'N/A')}%")
        print(f"Profit Factor:   {metrics.get('profit_factor', 'N/A')}")
        avg_bars = metrics.get('avg_bars', 'N/A')
        avg_minutes = float(avg_bars) * 5 if isinstance(avg_bars, str) and avg_bars.replace('.', '', 1).isdigit() else 'N/A'
        print(f"Avg Hold Time:   {avg_bars} bars (~{avg_minutes} min)")
        print("="*80)

        if result.returncode != 0:
            print("\nRaw output (truncated) for inspection:")
            print(output[:1500])

        return metrics

    except subprocess.TimeoutExpired:
        print("TIMEOUT - Backtest took too long!")
        return None
    except Exception as e:
        print(f"ERROR: {e}")
        return None

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="XRP Scalping Backtest")
    parser.add_argument("--days", type=int, default=7, help="Days to backtest (default: 7)")
    
    args = parser.parse_args()
    
    print("\n" + "="*80)
    print("XRP SCALPING STRATEGY BACKTEST")
    print("="*80)
    print(f"Testing XRP scalping on 5min timeframe")
    print(f"Period: Last {args.days} days")
    print(f"This will test aggressive scalping with 0.3% trailing and 2% TP")
    print("="*80 + "\n")
    
    results = run_xrp_backtest(days=args.days)
    
    if results:
        print("\nBacktest completed successfully!")
        print(f"Results saved to: trades_XRPUSDT_5m_{args.days}d_*.csv")
    else:
        print("\nBacktest failed! Check error messages above.")
