"""
BACKTEST PORÓWNAWCZY - 3 OPCJE KONFIGURACJI
===========================================
Testuje 3 konfiguracje na 30-dniowych danych SOL/USDT:
1. AGRESYWNA - maksymalna ilość transakcji
2. ZBALANSOWANA - kompromis jakość/ilość  
3. KONSERWATYWNA - jakość > ilość

Cel: Znaleźć konfigurację dającą 40-60 T/M z min 55% WR
"""
import ccxt
import pandas as pd
from datetime import datetime, timedelta
import logging
from strategies.kameleon import KameleonStrategy
from account_info import create_bybit_client
import json

# Wyłącz verbose logi
logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

# Definicja 3 opcji
CONFIGS = [
    {
        "name": "AGRESYWNA",
        "description": "Maksymalna ilość transakcji - bez strefy neutralnej",
        "neutral_zone": 0.0,
        "slope": 0.00001,  # 0.001% - ULTRA NISKA!
        "body": 20,
        "confidence": 0.65,
        "atr_filter": False,
        "color": "🔴"
    },
    {
        "name": "ZBALANSOWANA", 
        "description": "Kompromis jakość/ilość - mała strefa neutralna",
        "neutral_zone": 0.001,  # 0.1%
        "slope": 0.001,  # 0.1%
        "body": 25,
        "confidence": 0.70,
        "atr_filter": False,
        "color": "🟡"
    },
    {
        "name": "KONSERWATYWNA",
        "description": "Jakość > ilość - zachowaj bezpieczeństwo",
        "neutral_zone": 0.002,  # 0.2%
        "slope": 0.0015,  # 0.15%
        "body": 30,
        "confidence": 0.75,
        "atr_filter": True,
        "color": "🟢"
    }
]

def fetch_candles(client, symbol, timeframe, days):
    """Pobierz świece z Bybit"""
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
            logger.error(f"Error fetching candles: {e}")
            break
    
    df = pd.DataFrame(all_candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    print(f" ✓ {len(df)} świec")
    return df

def simulate_trade(entry_price, direction, sl_price, tp_price, candles, max_hold_candles=60):
    """
    Symuluje transakcję ze SL/TP
    - SL: 1.5% (fixed)
    - TP: 4.5% (3:1 RRR)
    - Max hold: 60 świec (5h na 5m)
    - Trailing stop po osiągnięciu 50% do TP
    """
    highest = entry_price if direction == "LONG" else entry_price
    lowest = entry_price if direction == "SHORT" else entry_price
    
    for i, candle in enumerate(candles[:max_hold_candles]):
        low, high, close = candle['low'], candle['high'], candle['close']
        
        if direction == "LONG":
            # Update highest
            if high > highest:
                highest = high
            
            # Check SL
            if low <= sl_price:
                return 'LOSS', -1.5, i + 1
            
            # Check TP
            if high >= tp_price:
                return 'WIN', 4.5, i + 1
            
            # Trailing stop po 50% do TP
            halfway_to_tp = entry_price + (tp_price - entry_price) * 0.5
            if highest >= halfway_to_tp:
                trailing_sl = highest * 0.995  # 0.5% trailing
                if low <= trailing_sl:
                    profit_pct = (trailing_sl - entry_price) / entry_price * 100
                    return 'TRAIL_WIN', profit_pct, i + 1
        
        else:  # SHORT
            # Update lowest
            if low < lowest:
                lowest = low
            
            # Check SL
            if high >= sl_price:
                return 'LOSS', -1.5, i + 1
            
            # Check TP
            if low <= tp_price:
                return 'WIN', 4.5, i + 1
            
            # Trailing stop po 50% do TP
            halfway_to_tp = entry_price - (entry_price - tp_price) * 0.5
            if lowest <= halfway_to_tp:
                trailing_sl = lowest * 1.005  # 0.5% trailing
                if high >= trailing_sl:
                    profit_pct = (entry_price - trailing_sl) / entry_price * 100
                    return 'TRAIL_WIN', profit_pct, i + 1
    
    # Timeout - zamknij po cenie obecnej
    close_price = candles[min(max_hold_candles - 1, len(candles) - 1)]['close']
    if direction == "LONG":
        pnl_pct = (close_price - entry_price) / entry_price * 100
    else:
        pnl_pct = (entry_price - close_price) / entry_price * 100
    
    result = 'WIN' if pnl_pct > 0 else 'LOSS'
    return result, pnl_pct, min(max_hold_candles, len(candles))

def backtest_config(config, df):
    """Backtest single configuration"""
    print(f"\n  {config['color']} Testing {config['name']}...", end='', flush=True)
    
    # Initialize strategy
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
    
    # Apply config
    strategy.ema_slope_threshold = config['slope']
    # Use MIN_BODY_PCT (authoritative); skip legacy min_body_pct assignment
    strategy.neutral_zone_threshold = config['neutral_zone']
    strategy.MIN_BODY_PCT = config['body']  # Update class constant too
    
    trades = []
    total_candles = len(df) - 160
    
    # Test wszystkie świece
    for idx, i in enumerate(range(100, len(df) - 60)):
        # Progress bar co 100 świec
        if idx % 100 == 0:
            progress = (idx / total_candles) * 100
            print(f"\r  {config['color']} Testing {config['name']}... {progress:.0f}%", end='', flush=True)
        
        window = df.iloc[i-100:i+1].to_dict('records')
        remaining = df.iloc[i+1:].to_dict('records')
        
        if not remaining:
            continue
        
        candles_dict = {"5m": window}
        current_price = window[-1]['close']
        
        # Test LONG
        result = strategy.analyze(
            symbol="SOL/USDT:USDT",
            direction="LONG",
            candles=candles_dict,
            strategic_context={},
            consult_ai=False
        )
        
        if result.get('should_trade') and result.get('signal') == 'LONG':
            entry_price = result.get('entry_price', current_price)
            sl_price = entry_price * 0.985  # 1.5% SL
            tp_price = entry_price * 1.045  # 4.5% TP
            
            outcome, pnl, hold_time = simulate_trade(
                entry_price=entry_price,
                direction="LONG",
                sl_price=sl_price,
                tp_price=tp_price,
                candles=remaining
            )
            
            trades.append({
                'timestamp': window[-1]['timestamp'],
                'direction': 'LONG',
                'entry': entry_price,
                'sl': sl_price,
                'tp': tp_price,
                'outcome': outcome,
                'pnl_pct': pnl,
                'hold_candles': hold_time
            })
            continue
        
        # Test SHORT
        result = strategy.analyze(
            symbol="SOL/USDT:USDT",
            direction="SHORT",
            candles=candles_dict,
            strategic_context={},
            consult_ai=False
        )
        
        if result.get('should_trade') and result.get('signal') == 'SHORT':
            entry_price = result.get('entry_price', current_price)
            sl_price = entry_price * 1.015  # 1.5% SL
            tp_price = entry_price * 0.955  # 4.5% TP
            
            outcome, pnl, hold_time = simulate_trade(
                entry_price=entry_price,
                direction="SHORT",
                sl_price=sl_price,
                tp_price=tp_price,
                candles=remaining
            )
            
            trades.append({
                'timestamp': window[-1]['timestamp'],
                'direction': 'SHORT',
                'entry': entry_price,
                'sl': sl_price,
                'tp': tp_price,
                'outcome': outcome,
                'pnl_pct': pnl,
                'hold_candles': hold_time
            })
    
    # Calculate metrics
    total_trades = len(trades)
    wins = sum(1 for t in trades if t['outcome'] in ['WIN', 'TRAIL_WIN'])
    losses = total_trades - wins
    win_rate = (wins / total_trades * 100) if total_trades > 0 else 0
    
    # Calculate PnL
    total_pnl = sum(t['pnl_pct'] for t in trades)
    avg_win = sum(t['pnl_pct'] for t in trades if t['outcome'] in ['WIN', 'TRAIL_WIN']) / wins if wins > 0 else 0
    avg_loss = sum(t['pnl_pct'] for t in trades if t['outcome'] == 'LOSS') / losses if losses > 0 else 0
    
    # Calculate trades per month
    days_tested = (df.iloc[-1]['timestamp'] - df.iloc[100]['timestamp']).days
    trades_per_month = (total_trades / days_tested * 30) if days_tested > 0 else 0
    
    # Calculate ROI assuming 1% risk per trade
    roi_pct = total_pnl  # Simplified: each trade is 1% risk, PnL is % of entry
    
    # Long/Short breakdown
    longs = [t for t in trades if t['direction'] == 'LONG']
    shorts = [t for t in trades if t['direction'] == 'SHORT']
    long_wr = (sum(1 for t in longs if t['outcome'] in ['WIN', 'TRAIL_WIN']) / len(longs) * 100) if longs else 0
    short_wr = (sum(1 for t in shorts if t['outcome'] in ['WIN', 'TRAIL_WIN']) / len(shorts) * 100) if shorts else 0
    
    # Average hold time
    avg_hold = sum(t['hold_candles'] for t in trades) / total_trades if total_trades > 0 else 0
    
    print(f" ✓ {total_trades} transakcji")
    
    return {
        'config_name': config['name'],
        'config': config,
        'total_trades': total_trades,
        'wins': wins,
        'losses': losses,
        'win_rate': round(win_rate, 1),
        'trades_per_month': round(trades_per_month, 1),
        'roi_pct': round(roi_pct, 2),
        'avg_win': round(avg_win, 2),
        'avg_loss': round(avg_loss, 2),
        'profit_factor': round(abs(avg_win * wins / (avg_loss * losses)) if losses > 0 and avg_loss != 0 else 0, 2),
        'longs': len(longs),
        'shorts': len(shorts),
        'long_wr': round(long_wr, 1),
        'short_wr': round(short_wr, 1),
        'avg_hold_candles': round(avg_hold, 1),
        'avg_hold_minutes': round(avg_hold * 5, 1),
        'meets_target': trades_per_month >= 40 and trades_per_month <= 60 and win_rate >= 55,
        'trades': trades  # Keep trade details for analysis
    }

def main():
    print("\n" + "="*100)
    print("BACKTEST PORÓWNAWCZY - 3 OPCJE KONFIGURACJI STRATEGII KAMELEON")
    print("="*100)
    print(f"Symbol: SOL/USDT | Timeframe: 5m | Okres: 7 dni")
    print(f"SL: 1.5% | TP: 4.5% (RRR 3:1) | Trailing: 0.5% po 50% do TP | Max hold: 5h")
    print(f"Target: 40-60 transakcji/miesiąc, minimum 55% win rate")
    print("="*100)
    
    # Fetch data
    client = create_bybit_client()
    df = fetch_candles(client, "SOL/USDT:USDT", "5m", days=7)
    
    print(f"\n  Okres testowy: {df.iloc[0]['timestamp']} → {df.iloc[-1]['timestamp']}")
    print(f"  Dni: {(df.iloc[-1]['timestamp'] - df.iloc[0]['timestamp']).days}")
    
    # Test all configs
    results = []
    for config in CONFIGS:
        result = backtest_config(config, df)
        results.append(result)
    
    # Print comparison table
    print("\n" + "="*100)
    print("WYNIKI PORÓWNAWCZE:")
    print("="*100)
    print(f"{'Config':<18} {'Trades':<8} {'T/M':<8} {'WR%':<8} {'L/S':<12} {'LWR%':<8} {'SWR%':<8} {'ROI%':<10} {'AvgW':<8} {'AvgL':<8} {'PF':<6} {'Target':<8}")
    print("-"*100)
    
    for r in results:
        target_mark = "✓ TAK" if r['meets_target'] else "✗ NIE"
        l_s_ratio = f"{r['longs']}/{r['shorts']}"
        
        print(f"{r['config_name']:<18} {r['total_trades']:<8} {r['trades_per_month']:<8.1f} {r['win_rate']:<8.1f} "
              f"{l_s_ratio:<12} {r['long_wr']:<8.1f} {r['short_wr']:<8.1f} {r['roi_pct']:<10.2f} "
              f"{r['avg_win']:<8.2f} {r['avg_loss']:<8.2f} {r['profit_factor']:<6.2f} {target_mark:<8}")
    
    # Show detailed stats
    print("\n" + "="*100)
    print("SZCZEGÓŁOWE STATYSTYKI:")
    print("="*100)
    
    for r in results:
        print(f"\n{r['config']['color']} {r['config_name']} - {r['config']['description']}")
        print("-"*100)
        print(f"  Parametry:")
        print(f"    • Neutral zone: {r['config']['neutral_zone']*100:.2f}%")
        print(f"    • EMA slope: {r['config']['slope']*100:.2f}%")
        print(f"    • Min body: {r['config']['body']}%")
        print(f"    • Min confidence: {r['config']['confidence']}")
        print(f"    • ATR filter: {'TAK' if r['config']['atr_filter'] else 'NIE'}")
        
        print(f"\n  Wyniki:")
        print(f"    • Transakcje: {r['total_trades']} ({r['wins']}W / {r['losses']}L)")
        print(f"    • Win rate: {r['win_rate']}%")
        print(f"    • Transakcje/miesiąc: {r['trades_per_month']}")
        print(f"    • ROI: {r['roi_pct']}%")
        print(f"    • Profit factor: {r['profit_factor']}")
        print(f"    • Średni czas trzymania: {r['avg_hold_minutes']} min ({r['avg_hold_candles']} świec)")
        
        print(f"\n  Breakdown:")
        print(f"    • LONG: {r['longs']} transakcji, {r['long_wr']}% WR")
        print(f"    • SHORT: {r['shorts']} transakcji, {r['short_wr']}% WR")
        print(f"    • Średnia wygrana: +{r['avg_win']}%")
        print(f"    • Średnia strata: {r['avg_loss']}%")
        
        status = "✓ SPEŁNIA TARGET" if r['meets_target'] else "✗ NIE SPEŁNIA TARGET"
        print(f"\n  Status: {status}")
    
    # Recommendation
    print("\n" + "="*100)
    print("REKOMENDACJE:")
    print("="*100)
    
    best_target = [r for r in results if r['meets_target']]
    if best_target:
        best = max(best_target, key=lambda x: x['profit_factor'])
        print(f"\n✓ ZALECANA KONFIGURACJA: {best['config_name']}")
        print(f"  Powód: Spełnia target ({best['trades_per_month']} T/M, {best['win_rate']}% WR)")
        print(f"  Profit factor: {best['profit_factor']}")
        print(f"  ROI: {best['roi_pct']}%")
    else:
        print("\n⚠ ŻADNA KONFIGURACJA NIE SPEŁNIA TARGETU (40-60 T/M + 55% WR)")
        
        # Show best by trades/month
        best_tm = max(results, key=lambda x: x['trades_per_month'])
        print(f"\n  Najbliższa (najwięcej transakcji): {best_tm['config_name']}")
        print(f"    • {best_tm['trades_per_month']} T/M (target: 40-60)")
        print(f"    • {best_tm['win_rate']}% WR (target: 55%)")
        
        # Show best by WR
        best_wr = max([r for r in results if r['total_trades'] >= 10], key=lambda x: x['win_rate'], default=None)
        if best_wr:
            print(f"\n  Najwyższy win rate: {best_wr['config_name']}")
            print(f"    • {best_wr['win_rate']}% WR")
            print(f"    • {best_wr['trades_per_month']} T/M")
        
        print(f"\n  SUGESTIE:")
        print(f"    1. Jeśli chcesz więcej transakcji → użyj {results[0]['config_name']}")
        print(f"    2. Jeśli priorytet to jakość → użyj {results[2]['config_name']}")
        print(f"    3. Rozważ dalszą optymalizację parametrów lub zmianę timeframe na 15m")
    
    # Save results to JSON
    output_file = f"backtest_3options_comparison_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    
    # Remove trade details for cleaner JSON (keep only summary)
    results_summary = []
    for r in results.copy():
        r_copy = r.copy()
        r_copy['sample_trades'] = r_copy['trades'][:5] if r_copy['trades'] else []  # Keep only 5 sample trades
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
