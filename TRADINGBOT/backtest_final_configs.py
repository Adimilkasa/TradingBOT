"""
TEST FINALNYCH KONFIGURACJI - REDUKCJA DO TARGETU 40-60 T/M
"""

import pandas as pd
from datetime import datetime, timedelta
import logging
from strategies.kameleon import KameleonStrategy
from account_info import create_bybit_client
import json

logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

CONFIGS = [
    {
        "name": "WIĘKSZY_TP",
        "description": "Referencyjna - najlepszy ROI z poprzednich testów",
        "neutral_zone": 0.0,
        "slope": 0.00001,
        "body": 20,
        "confidence": 0.65,
        "atr_filter": False,
        "tp_pct": 6.0,
        "trailing_trigger": 0.5,
        "color": "💚"
    },
    {
        "name": "SUPER_SELEKTYWNA",
        "description": "Drastyczna redukcja T/M - slope 100x + wyższe wymagania",
        "neutral_zone": 0.0,
        "slope": 0.001,  # 0.1% - 100x więcej!
        "body": 30,
        "confidence": 0.75,
        "atr_filter": False,
        "tp_pct": 6.0,
        "trailing_trigger": 0.5,
        "color": "🔵"
    },
    {
        "name": "ULTRA_JAKOŚĆ",
        "description": "Maksymalna jakość - tylko najlepsze setupy + ATR filter",
        "neutral_zone": 0.0,
        "slope": 0.002,  # 0.2%
        "body": 35,
        "confidence": 0.80,
        "atr_filter": True,
        "tp_pct": 6.0,
        "trailing_trigger": 0.5,
        "color": "⭐"
    },
    {
        "name": "KOMPROMIS",
        "description": "Pośrednia - slope 0.05% + body 25%",
        "neutral_zone": 0.0,
        "slope": 0.0005,  # 0.05% - pomiędzy 0.001% a 0.1%
        "body": 25,
        "confidence": 0.70,
        "atr_filter": False,
        "tp_pct": 6.0,
        "trailing_trigger": 0.5,
        "color": "🟡"
    }
]

def fetch_candles(client, symbol, timeframe, days):
    since = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
    all_candles = []
    print(f"  Pobieranie {days}-dniowych danych...", end='', flush=True)
    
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
            logger.error(f"Error: {e}")
            break
    
    df = pd.DataFrame(all_candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    print(f" ✓ {len(df)} świec")
    return df

def simulate_trade(entry_price, direction, sl_price, tp_price, candles, max_hold_candles, trailing_trigger):
    highest = entry_price if direction == "LONG" else entry_price
    lowest = entry_price if direction == "SHORT" else entry_price
    
    for i, candle in enumerate(candles[:max_hold_candles]):
        low, high, close = candle['low'], candle['high'], candle['close']
        
        if direction == "LONG":
            if high > highest:
                highest = high
            if low <= sl_price:
                return 'LOSS', -1.5, i + 1
            if high >= tp_price:
                pnl = (tp_price - entry_price) / entry_price * 100
                return 'WIN', pnl, i + 1
            
            trigger_price = entry_price + (tp_price - entry_price) * trailing_trigger
            if highest >= trigger_price:
                trailing_sl = highest * 0.995
                if low <= trailing_sl:
                    profit_pct = (trailing_sl - entry_price) / entry_price * 100
                    return 'TRAIL_WIN', profit_pct, i + 1
        else:
            if low < lowest:
                lowest = low
            if high >= sl_price:
                return 'LOSS', -1.5, i + 1
            if low <= tp_price:
                pnl = (entry_price - tp_price) / entry_price * 100
                return 'WIN', pnl, i + 1
            
            trigger_price = entry_price - (entry_price - tp_price) * trailing_trigger
            if lowest <= trigger_price:
                trailing_sl = lowest * 1.005
                if high >= trailing_sl:
                    profit_pct = (entry_price - trailing_sl) / entry_price * 100
                    return 'TRAIL_WIN', profit_pct, i + 1
    
    close_price = candles[min(max_hold_candles - 1, len(candles) - 1)]['close']
    if direction == "LONG":
        pnl_pct = (close_price - entry_price) / entry_price * 100
    else:
        pnl_pct = (entry_price - close_price) / entry_price * 100
    
    result = 'WIN' if pnl_pct > 0 else 'LOSS'
    return result, pnl_pct, min(max_hold_candles, len(candles))

def backtest_config(config, df):
    print(f"\n  {config['color']} Testing {config['name']}...", end='', flush=True)
    
    strategy = KameleonStrategy(
        timeframe="5m",
        trailing_stop_pct=0.5,
        risk_pct=1.0,
        min_confidence=config['confidence'],
        atr_filter=config['atr_filter'],
        entry_threshold=0.3,
        max_sl_pct=3.0,
        min_sl_pct=1.0,
        take_profit_pct=None,
        atr_multiplier=1.5
    )
    
    strategy.ema_slope_threshold = config['slope']
    # Use MIN_BODY_PCT (authoritative); skip legacy min_body_pct assignment
    strategy.neutral_zone_threshold = config['neutral_zone']
    strategy.MIN_BODY_PCT = config['body']
    
    trades = []
    processed = 0
    total = len(df) - 160
    
    for i in range(100, len(df) - 60):
        processed += 1
        if processed % 200 == 0:
            progress = int((processed / total) * 100)
            print(f"\r  {config['color']} Testing {config['name']}... {progress}%", end='', flush=True)
        
        window = df.iloc[i-100:i+1].to_dict('records')
        remaining = df.iloc[i+1:].to_dict('records')
        
        if not remaining:
            continue
        
        candles_dict = {"5m": window}
        current_price = window[-1]['close']
        
        for direction in ["LONG", "SHORT"]:
            result = strategy.analyze(
                symbol="SOL/USDT:USDT",
                direction=direction,
                candles=candles_dict,
                strategic_context={},
                consult_ai=False
            )
            
            if result.get('should_trade') and result.get('signal') == direction:
                entry_price = result.get('entry_price', current_price)
                
                if direction == "LONG":
                    sl_price = entry_price * 0.985
                    tp_price = entry_price * (1 + config['tp_pct'] / 100)
                else:
                    sl_price = entry_price * 1.015
                    tp_price = entry_price * (1 - config['tp_pct'] / 100)
                
                outcome, pnl, hold_time = simulate_trade(
                    entry_price=entry_price,
                    direction=direction,
                    sl_price=sl_price,
                    tp_price=tp_price,
                    candles=remaining,
                    max_hold_candles=60,
                    trailing_trigger=config['trailing_trigger']
                )
                
                trades.append({
                    'timestamp': window[-1]['timestamp'],
                    'direction': direction,
                    'entry': entry_price,
                    'sl': sl_price,
                    'tp': tp_price,
                    'outcome': outcome,
                    'pnl_pct': pnl,
                    'hold_candles': hold_time
                })
                break
    
    print(f"\r  {config['color']} Testing {config['name']}... 98% ✓ {len(trades)} transakcji")
    
    total_trades = len(trades)
    if total_trades == 0:
        return {
            'config_name': config['name'],
            'config': config,
            'total_trades': 0, 'wins': 0, 'losses': 0, 'win_rate': 0,
            'trades_per_month': 0, 'roi_pct': 0, 'avg_win': 0, 'avg_loss': 0,
            'profit_factor': 0, 'longs': 0, 'shorts': 0, 'long_wr': 0, 'short_wr': 0,
            'avg_hold_candles': 0, 'avg_hold_minutes': 0, 'meets_target': False, 'trades': []
        }
    
    wins = [t for t in trades if t['outcome'] in ['WIN', 'TRAIL_WIN']]
    losses = [t for t in trades if t['outcome'] == 'LOSS']
    longs = [t for t in trades if t['direction'] == 'LONG']
    shorts = [t for t in trades if t['direction'] == 'SHORT']
    long_wins = [t for t in longs if t['outcome'] in ['WIN', 'TRAIL_WIN']]
    short_wins = [t for t in shorts if t['outcome'] in ['WIN', 'TRAIL_WIN']]
    
    win_rate = (len(wins) / total_trades * 100) if total_trades > 0 else 0
    roi = sum(t['pnl_pct'] for t in trades)
    avg_win = sum(t['pnl_pct'] for t in wins) / len(wins) if wins else 0
    avg_loss = sum(t['pnl_pct'] for t in losses) / len(losses) if losses else 0
    
    total_profit = sum(t['pnl_pct'] for t in wins) if wins else 0
    total_loss = abs(sum(t['pnl_pct'] for t in losses)) if losses else 0
    profit_factor = (total_profit / total_loss) if total_loss > 0 else 0
    
    days_tested = (df.iloc[-1]['timestamp'] - df.iloc[0]['timestamp']).days
    trades_per_month = (total_trades / days_tested * 30) if days_tested > 0 else 0
    
    avg_hold_candles = sum(t['hold_candles'] for t in trades) / len(trades) if trades else 0
    avg_hold_minutes = avg_hold_candles * 5
    
    meets_target = (40 <= trades_per_month <= 60) and (win_rate >= 55)
    
    return {
        'config_name': config['name'],
        'config': config,
        'total_trades': total_trades,
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': round(win_rate, 1),
        'trades_per_month': round(trades_per_month, 1),
        'roi_pct': round(roi, 2),
        'avg_win': round(avg_win, 2),
        'avg_loss': round(avg_loss, 2),
        'profit_factor': round(profit_factor, 2),
        'longs': len(longs),
        'shorts': len(shorts),
        'long_wr': round(len(long_wins) / len(longs) * 100, 1) if longs else 0,
        'short_wr': round(len(short_wins) / len(shorts) * 100, 1) if shorts else 0,
        'avg_hold_candles': round(avg_hold_candles, 1),
        'avg_hold_minutes': round(avg_hold_minutes, 1),
        'meets_target': meets_target,
        'trades': trades
    }

def main():
    print("\n" + "="*100)
    print("TEST FINALNYCH KONFIGURACJI - REDUKCJA DO TARGETU")
    print("="*100)
    print(f"Symbol: SOL/USDT | Timeframe: 5m | Okres: 7 dni")
    print(f"SL: 1.5% | TP: 6% (RRR 4:1) | Trailing: 0.5% po 50% do TP | Max hold: 5h")
    print(f"Target: 40-60 transakcji/miesiąc, minimum 55% win rate")
    print("="*100)
    
    client = create_bybit_client()
    df = fetch_candles(client, "SOL/USDT:USDT", "5m", days=7)
    
    print(f"\n  Okres testowy: {df.iloc[0]['timestamp']} → {df.iloc[-1]['timestamp']}")
    print(f"  Dni: {(df.iloc[-1]['timestamp'] - df.iloc[0]['timestamp']).days}")
    
    results = []
    for config in CONFIGS:
        result = backtest_config(config, df)
        results.append(result)
    
    print("\n" + "="*100)
    print("WYNIKI PORÓWNAWCZE:")
    print("="*100)
    print(f"{'Config':<25} {'Trades':<8} {'T/M':<8} {'WR%':<8} {'ROI%':<10} {'AvgW':<8} {'AvgL':<8} {'PF':<8} {'Target':<10}")
    print("-"*100)
    
    for r in results:
        target_mark = "✓ TAK" if r['meets_target'] else "✗ NIE"
        print(f"{r['config_name']:<25} {r['total_trades']:<8} {r['trades_per_month']:<8.1f} {r['win_rate']:<8.1f} {r['roi_pct']:<10.2f} {r['avg_win']:<8.2f} {r['avg_loss']:<8.2f} {r['profit_factor']:<8.2f} {target_mark:<10}")
    
    best_target = [r for r in results if r['meets_target']]
    best_wr = max(results, key=lambda x: x['win_rate']) if results else None
    best_roi = max(results, key=lambda x: x['roi_pct']) if results else None
    
    print("\n" + "="*100)
    print("REKOMENDACJE:")
    print("="*100)
    
    if best_target:
        print(f"\n✅ KONFIGURACJE SPEŁNIAJĄCE TARGET ({len(best_target)}):")
        for r in best_target:
            print(f"\n  {r['config']['color']} {r['config_name']}")
            print(f"    • Transakcje/miesiąc: {r['trades_per_month']} (target: 40-60)")
            print(f"    • Win rate: {r['win_rate']}% (target: 55%)")
            print(f"    • ROI: {r['roi_pct']}%")
            print(f"    • Profit Factor: {r['profit_factor']}")
            print(f"    • Parametry: slope={r['config']['slope']*100:.3f}%, body={r['config']['body']}%, conf={r['config']['confidence']}")
    else:
        print(f"\n⚠️ ŻADNA KONFIGURACJA NIE SPEŁNIA TARGETU IDEALNIE")
        
        closest = min(results, key=lambda x: abs(x['trades_per_month'] - 50))
        print(f"\n  Najbliższa targetowi (40-60 T/M): {closest['config_name']}")
        print(f"    • {closest['trades_per_month']} T/M")
        print(f"    • {closest['win_rate']}% WR")
        print(f"    • ROI: {closest['roi_pct']}%")
        
        if best_wr:
            print(f"\n  Najlepszy Win Rate: {best_wr['config_name']}")
            print(f"    • {best_wr['win_rate']}% WR")
            print(f"    • {best_wr['trades_per_month']} T/M")
            print(f"    • ROI: {best_wr['roi_pct']}%")
        
        if best_roi:
            print(f"\n  Najlepszy ROI: {best_roi['config_name']}")
            print(f"    • ROI: {best_roi['roi_pct']}%")
            print(f"    • {best_roi['win_rate']}% WR")
            print(f"    • {best_roi['trades_per_month']} T/M")
    
    output_file = f"backtest_final_configs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    
    results_summary = []
    for r in results.copy():
        r_copy = r.copy()
        r_copy['sample_trades'] = r_copy['trades'][:10] if r_copy['trades'] else []
        del r_copy['trades']
        results_summary.append(r_copy)
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump({
            'test_date': datetime.now().isoformat(),
            'symbol': 'SOL/USDT:USDT',
            'timeframe': '5m',
            'days_tested': (df.iloc[-1]['timestamp'] - df.iloc[0]['timestamp']).days,
            'period_start': df.iloc[0]['timestamp'].isoformat(),
            'period_end': df.iloc[-1]['timestamp'].isoformat(),
            'total_candles': len(df),
            'target_trades_per_month': '40-60',
            'target_win_rate': '55%',
            'configs_tested': len(CONFIGS),
            'configs_meeting_target': len(best_target) if best_target else 0,
            'results': results_summary
        }, f, indent=2, ensure_ascii=False)
    
    print(f"\n  Wyniki zapisane do: {output_file}")
    print("="*100 + "\n")

if __name__ == "__main__":
    main()
