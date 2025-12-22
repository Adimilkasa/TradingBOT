"""
SZYBKI TEST 5 ROZWIĄZAŃ - prostsza wersja bez modyfikacji backtestuj
"""
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).parent))

import pandas as pd
from datetime import datetime, timedelta
from account_info import create_bybit_client
from strategies.kameleon import KameleonStrategy
import json

def fetch_candles(client, symbol, timeframe, days):
    """Pobranie świec"""
    since = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
    all_candles = []
    
    while True:
        try:
            candles = client.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
            if not candles:
                break
            all_candles.extend(candles)
            since = candles[-1][0] + 1
            if len(candles) < 1000:
                break
        except Exception as e:
            break
    
    df = pd.DataFrame(all_candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    return df

def quick_backtest(df, symbol, tp_pct, min_conf):
    """Uproszczony backtest"""
    from strategies.kameleon import KameleonStrategy
    
    strategy = KameleonStrategy(timeframe="5m")
    strategy.take_profit_pct = tp_pct
    strategy.min_confidence = min_conf
    
    trades = []
    
    for i in range(100, len(df) - 60):
        window = df.iloc[i-100:i+1].to_dict('records')
        remaining = df.iloc[i+1:].to_dict('records')
        
        if not remaining:
            continue
        
        candles_dict = {"5m": window}
        current_price = window[-1]['close']
        
        for direction in ["LONG", "SHORT"]:
            result = strategy.analyze(
                symbol=symbol,
                direction=direction,
                candles=candles_dict,
                strategic_context={},
                consult_ai=False
            )
            
            if result.get('should_trade') and result.get('signal') == direction:
                entry_price = result.get('entry_price', current_price)
                
                # Oblicz TP/SL
                if direction == "LONG":
                    tp_price = entry_price * (1 + tp_pct/100)
                    sl_price = entry_price * 0.985
                else:
                    tp_price = entry_price * (1 - tp_pct/100)
                    sl_price = entry_price * 1.015
                
                # Symuluj trade
                pnl = 0
                outcome = "MAX_HOLD"
                
                for j, candle in enumerate(remaining[:60]):
                    if direction == "LONG":
                        if candle['low'] <= sl_price:
                            pnl = -1.5
                            outcome = "LOSS"
                            break
                        elif candle['high'] >= tp_price:
                            pnl = tp_pct
                            outcome = "WIN"
                            break
                    else:
                        if candle['high'] >= sl_price:
                            pnl = -1.5
                            outcome = "LOSS"
                            break
                        elif candle['low'] <= tp_price:
                            pnl = tp_pct
                            outcome = "WIN"
                            break
                
                trades.append({
                    'direction': direction,
                    'entry': entry_price,
                    'outcome': outcome,
                    'pnl': pnl
                })
                break
    
    if not trades:
        return None
    
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] < 0]
    
    win_rate = len(wins) / len(trades) * 100
    roi = sum(t['pnl'] for t in trades)
    
    avg_win = sum(t['pnl'] for t in wins) / len(wins) if wins else 0
    avg_loss = sum(t['pnl'] for t in losses) / len(losses) if losses else 0
    
    total_profit = sum(t['pnl'] for t in wins)
    total_loss = abs(sum(t['pnl'] for t in losses))
    pf = total_profit / total_loss if total_loss > 0 else 0
    
    return {
        'total_trades': len(trades),
        'win_rate': win_rate,
        'roi': roi,
        'profit_factor': pf,
        'avg_win': avg_win,
        'avg_loss': avg_loss
    }

# === MAIN ===
print("="*80)
print("TEST 5 RÓŻNYCH ROZWIĄZAŃ DLA >20% ROI")
print("="*80)
print()

client = create_bybit_client()

configs = [
    {"name": "1. SOL + TP 6%", "symbol": "SOL/USDT:USDT", "tp": 6.0, "conf": 0.70},
    {"name": "2. XRP + TP 8%", "symbol": "XRP/USDT:USDT", "tp": 8.0, "conf": 0.70},
    {"name": "3. XRP + Conf 0.65", "symbol": "XRP/USDT:USDT", "tp": 6.0, "conf": 0.65},
    {"name": "4. BTC + TP 6%", "symbol": "BTC/USDT:USDT", "tp": 6.0, "conf": 0.70},
    {"name": "5. ETH + TP 6%", "symbol": "ETH/USDT:USDT", "tp": 6.0, "conf": 0.70},
]

results = []

for i, cfg in enumerate(configs, 1):
    print(f"[{i}/5] {cfg['name']}...")
    print(f"       Pobieranie danych {cfg['symbol']}...", end='', flush=True)
    
    try:
        df = fetch_candles(client, cfg['symbol'], "5m", 6)
        print(f" {len(df)} świec")
        
        print(f"       Backtest (TP={cfg['tp']}%, Conf={cfg['conf']})...", end='', flush=True)
        stats = quick_backtest(df, cfg['symbol'], cfg['tp'], cfg['conf'])
        
        if stats:
            print(" OK")
            results.append({
                'name': cfg['name'],
                'symbol': cfg['symbol'],
                **stats
            })
            print(f"       ✓ Trades: {stats['total_trades']} | WR: {stats['win_rate']:.1f}% | ROI: {stats['roi']:.2f}%")
        else:
            print(" BRAK TRADÓW")
            
    except Exception as e:
        print(f" BŁĄD: {e}")
    
    print()

print("="*80)
print("WYNIKI PORÓWNAWCZE (sortowane po ROI)")
print("="*80)
print()

results.sort(key=lambda x: x['roi'], reverse=True)

print(f"{'#':<3} {'Rozwiązanie':<25} {'Trades':<8} {'WR':<8} {'ROI':<12} {'PF':<6}")
print("-"*80)

for i, r in enumerate(results, 1):
    roi_status = "✅" if r['roi'] >= 20 else "❌"
    print(f"{i:<3} {r['name']:<25} {r['total_trades']:<8} {r['win_rate']:.1f}%{'':<3} {roi_status} {r['roi']:>7.2f}%  {r['profit_factor']:.2f}")

print()
print("="*80)
print("REKOMENDACJA")
print("="*80)
print()

if results:
    best = results[0]
    print(f"🎯 NAJLEPSZE: {best['name']}")
    print(f"   ROI: +{best['roi']:.2f}%")
    print(f"   Win Rate: {best['win_rate']:.1f}%")
    print(f"   Profit Factor: {best['profit_factor']:.2f}")
    print()
    
    if best['roi'] >= 20:
        print("✅ CEL OSIĄGNIĘTY!")
    else:
        print(f"⚠️ Potrzeba więcej: {20 - best['roi']:.2f}%")
        print()
        print("Dalsze opcje:")
        print("   - Zwiększyć TP do 10-12%")
        print("   - Timeframe 15m")
        print("   - Trailing stop agresywniejszy")

# Zapisz
with open('backtest_5_solutions_quick.json', 'w') as f:
    json.dump(results, f, indent=2)

print()
print("Wyniki: backtest_5_solutions_quick.json")
