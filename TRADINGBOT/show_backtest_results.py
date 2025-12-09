import json
import os

file_path = r'c:\Users\mm\Downloads\TRADINGBOT_WITH_BACKTEST (1)\TRADINGBOT\backtest_fast_SOLUSDT_30d.json'

if os.path.exists(file_path):
    with open(file_path, 'r') as f:
        data = json.load(f)
    
    print('='*80)
    print('BACKTEST SOLUSDT - 30 DNI (1h) - AKTUALNA KONFIGURACJA')
    print('='*80)
    print(f'Capital Start:    ${data.get("starting_capital", 0):,.2f}')
    print(f'Final Equity:     ${data.get("final_equity", 0):,.2f}')
    print(f'Net P&L:          ${data.get("net_pnl", 0):,.2f} ({data.get("net_pnl_pct", 0):,.2f}%)')
    print(f'Total Trades:     {data.get("total_trades", 0)}')
    print(f'Win Rate:         {data.get("win_rate", 0):.1f}% ({data.get("winning_trades", 0)}/{data.get("total_trades", 0)})')
    print(f'Profit Factor:    {data.get("profit_factor", 0):.2f}')
    print(f'Max Drawdown:     ${data.get("max_drawdown", 0):,.2f} ({data.get("max_drawdown_pct", 0):.2f}%)')
    print(f'Avg Win:          ${data.get("avg_win", 0):,.2f}')
    print(f'Avg Loss:         ${data.get("avg_loss", 0):,.2f}')
    print('='*80)
    
    # Exit reasons
    if 'exit_reasons' in data:
        print('\nEXIT REASONS:')
        for reason, count in data['exit_reasons'].items():
            pct = (count / data['total_trades'] * 100) if data['total_trades'] > 0 else 0
            print(f'  {reason}: {count} ({pct:.1f}%)')
    
    print('='*80)
else:
    print('Backtest jeszcze sie nie wykonal lub plik nie zostal utworzony.')
    print(f'Szukany plik: {file_path}')
