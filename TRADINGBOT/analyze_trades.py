import json

# XRP results
with open('backtest_kameleon_current_20251211_220139.json') as f:
    xrp = json.load(f)

wins = [t for t in xrp['trades'] if t['pnl_pct'] > 0]
losses = [t for t in xrp['trades'] if t['pnl_pct'] < 0]

print('=== XRP ANALIZA (Dynamic TP 0.8%) ===')
print(f'Total trades: {len(xrp["trades"])}')
print(f'Wins: {len(wins)} ({len(wins)/len(xrp["trades"])*100:.1f}%)')
print(f'Losses: {len(losses)} ({len(losses)/len(xrp["trades"])*100:.1f}%)')
print()
print(f'Avg win: +{sum(t["pnl_pct"] for t in wins)/len(wins):.2f}%')
print(f'Avg loss: {sum(t["pnl_pct"] for t in losses)/len(losses):.2f}%')
print()
print(f'Total profit from wins: +{sum(t["pnl_pct"] for t in wins):.2f}%')
print(f'Total loss from losses: {sum(t["pnl_pct"] for t in losses):.2f}%')
print(f'NET ROI: {sum(t["pnl_pct"] for t in xrp["trades"]):.2f}%')
print()

# Exit types
dynamic_exits = len([t for t in wins if 'DYNAMIC' in t['outcome']])
fixed_tp = len([t for t in wins if t['outcome'] == 'WIN'])
print(f'Exit types (wins only):')
print(f'  Fixed TP (6%): {fixed_tp}')
print(f'  Dynamic TP: {dynamic_exits}')
print()

# Biggest wins/losses
wins_sorted = sorted(wins, key=lambda x: x['pnl_pct'], reverse=True)
losses_sorted = sorted(losses, key=lambda x: x['pnl_pct'])

print(f'Top 3 wins:')
for i, t in enumerate(wins_sorted[:3], 1):
    print(f'  {i}. {t["pnl_pct"]:.2f}% ({t["outcome"]}, hold {t["hold_time"]})')

print()
print(f'Top 3 losses:')
for i, t in enumerate(losses_sorted[:3], 1):
    print(f'  {i}. {t["pnl_pct"]:.2f}% (hold {t["hold_time"]})')

print()
print('=== PROBLEM: XRP tylko 9.63% ROI ===')
print('Potrzebujemy >20% ROI. Rozwiązania:')
print()
print('1. WRÓCIĆ DO SOL (73.9% WR, +21.31% ROI) ✅ GOTOWE')
print('2. Zwiększyć TP z 6% do 8-10% (więcej na wygraną)')
print('3. Zmniejszyć confidence z 0.70 do 0.65 (więcej tradów)')
print('4. Testować BTC/ETH (większa zmienność)')
print('5. Zmienić timeframe 5m → 15m (większe ruchy)')
