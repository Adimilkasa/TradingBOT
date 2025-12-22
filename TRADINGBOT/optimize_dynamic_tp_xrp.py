"""
Optymalizacja parametrów Dynamic TP dla XRP
"""

import sys
from pathlib import Path
sys.path.append(str(Path(__file__).parent))

import logging
logging.getLogger('strategy.KAMELEON').setLevel(logging.ERROR)
logging.getLogger('kameleon').setLevel(logging.ERROR)
logging.getLogger('dynamic_tp').setLevel(logging.ERROR)

import pandas as pd
from datetime import datetime, timedelta
from strategies.kameleon import KameleonStrategy
from dynamic_tp_detector import check_dynamic_tp_conditions
from account_info import create_bybit_client
import json

def fetch_candles(symbol="XRP/USDT:USDT", timeframe="5m", days=6):
    """Pobierz dane"""
    exchange = create_bybit_client()
    since = exchange.parse8601((datetime.now() - timedelta(days=days)).isoformat())
    
    all_candles = []
    while True:
        candles = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        if not candles:
            break
        all_candles.extend(candles)
        since = candles[-1][0] + 1
        if len(candles) < 1000:
            break
    
    df = pd.DataFrame(all_candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    return df

def simulate_trade_dynamic(entry_price, direction, sl_price, tp_price, candles, max_hold_candles, 
                           trailing_trigger, min_profit, rej_wick, rej_body, mom_fade, mom_body, 
                           mss_thresh, vol_comp, vol_candles):
    """Symulacja z konfigurowalnymi parametrami Dynamic TP"""
    highest = entry_price if direction == "LONG" else entry_price
    lowest = entry_price if direction == "SHORT" else entry_price
    
    for i, candle in enumerate(candles[:max_hold_candles]):
        low, high, close = candle['low'], candle['high'], candle['close']
        
        # Dynamic TP check
        if i >= 5:
            window_start = max(0, i - 10)
            candle_window = candles[window_start:i+1]
            
            should_exit, reason = check_dynamic_tp_conditions(
                candles=candle_window,
                direction=direction,
                entry_price=entry_price,
                current_price=close,
                rejection_wick_ratio=rej_wick,
                rejection_body_ratio=rej_body,
                momentum_fade_ratio=mom_fade,
                momentum_body_ratio=mom_body,
                mss_threshold=mss_thresh,
                volatility_compression_ratio=vol_comp,
                volatility_compression_candles=vol_candles
            )
            
            if should_exit:
                if direction == "LONG":
                    pnl = (close - entry_price) / entry_price * 100
                else:
                    pnl = (entry_price - close) / entry_price * 100
                
                if pnl >= min_profit:
                    return f'DYNAMIC_TP', pnl, i + 1
        
        # Standard checks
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

def test_config(df, config):
    """Test jednej konfiguracji"""
    strategy = KameleonStrategy(timeframe="5m", min_confidence=0.70, atr_filter=False)
    strategy.ema_slope_threshold = 0.0003
    # MIN_BODY_PCT remains authoritative; skip legacy min_body_pct assignment
    strategy.neutral_zone_threshold = 0.0
    strategy.MIN_BODY_PCT = 20.0
    
    trades = []
    
    for i in range(100, len(df) - 60):
        window = df.iloc[i-100:i+1].to_dict('records')
        remaining = df.iloc[i+1:].to_dict('records')
        
        if not remaining:
            continue
        
        candles_dict = {"5m": window}
        
        for direction in ["LONG", "SHORT"]:
            result = strategy.analyze(
                symbol="XRP/USDT:USDT",
                direction=direction,
                candles=candles_dict,
                strategic_context={},
                consult_ai=False
            )
            
            if result.get('should_trade') and result.get('signal') == direction:
                entry_price = result.get('entry_price', window[-1]['close'])
                
                if direction == "LONG":
                    sl_price = entry_price * 0.985
                    tp_price = entry_price * 1.06
                else:
                    sl_price = entry_price * 1.015
                    tp_price = entry_price * 0.94
                
                outcome, pnl, hold_time = simulate_trade_dynamic(
                    entry_price, direction, sl_price, tp_price, remaining, 60, 0.5,
                    config['min_profit'],
                    config['rej_wick'],
                    config['rej_body'],
                    config['mom_fade'],
                    config['mom_body'],
                    config['mss_thresh'],
                    config['vol_comp'],
                    config['vol_candles']
                )
                
                trades.append({'outcome': outcome, 'pnl_pct': pnl})
                break
    
    if not trades:
        return None
    
    wins = [t for t in trades if 'WIN' in t['outcome'] or 'DYNAMIC' in t['outcome']]
    losses = [t for t in trades if t['outcome'] == 'LOSS']
    
    win_rate = len(wins) / len(trades) * 100
    total_roi = sum(t['pnl_pct'] for t in trades)
    
    dynamic_exits = len([t for t in trades if 'DYNAMIC' in t['outcome']])
    
    return {
        'total_trades': len(trades),
        'win_rate': win_rate,
        'roi': total_roi,
        'dynamic_exits': dynamic_exits
    }

def main():
    print("Pobieranie danych XRP...")
    df = fetch_candles()
    print(f"Pobrano {len(df)} świec\n")
    
    print("="*80)
    print("OPTYMALIZACJA DYNAMIC TP DLA XRP")
    print("="*80)
    print()
    
    # Warianty do przetestowania
    configs = [
        # Baseline
        {'name': 'Baseline (current)', 'min_profit': 1.0, 'rej_wick': 0.8, 'rej_body': 0.3, 
         'mom_fade': 0.3, 'mom_body': 0.4, 'mss_thresh': 0.003, 'vol_comp': 0.3, 'vol_candles': 3},
        
        # Niższy minimalny zysk
        {'name': 'Min profit 0.8%', 'min_profit': 0.8, 'rej_wick': 0.8, 'rej_body': 0.3, 
         'mom_fade': 0.3, 'mom_body': 0.4, 'mss_thresh': 0.003, 'vol_comp': 0.3, 'vol_candles': 3},
        
        {'name': 'Min profit 0.6%', 'min_profit': 0.6, 'rej_wick': 0.8, 'rej_body': 0.3, 
         'mom_fade': 0.3, 'mom_body': 0.4, 'mss_thresh': 0.003, 'vol_comp': 0.3, 'vol_candles': 3},
        
        # Bardziej agresywny rejection wick
        {'name': 'Aggressive rejection', 'min_profit': 0.8, 'rej_wick': 0.7, 'rej_body': 0.3, 
         'mom_fade': 0.3, 'mom_body': 0.4, 'mss_thresh': 0.003, 'vol_comp': 0.3, 'vol_candles': 3},
        
        # Bardziej agresywny momentum
        {'name': 'Aggressive momentum', 'min_profit': 0.8, 'rej_wick': 0.8, 'rej_body': 0.3, 
         'mom_fade': 0.4, 'mom_body': 0.5, 'mss_thresh': 0.003, 'vol_comp': 0.3, 'vol_candles': 3},
        
        # Kombinacja agresywna
        {'name': 'Combo aggressive', 'min_profit': 0.7, 'rej_wick': 0.7, 'rej_body': 0.35, 
         'mom_fade': 0.35, 'mom_body': 0.45, 'mss_thresh': 0.0025, 'vol_comp': 0.35, 'vol_candles': 2},
        
        # Bardzo konserwatywny
        {'name': 'Very conservative', 'min_profit': 1.2, 'rej_wick': 0.85, 'rej_body': 0.25, 
         'mom_fade': 0.25, 'mom_body': 0.35, 'mss_thresh': 0.004, 'vol_comp': 0.25, 'vol_candles': 4},
        
        # Balanced
        {'name': 'Balanced optimal', 'min_profit': 0.85, 'rej_wick': 0.75, 'rej_body': 0.32, 
         'mom_fade': 0.35, 'mom_body': 0.42, 'mss_thresh': 0.0028, 'vol_comp': 0.32, 'vol_candles': 3},
    ]
    
    results = []
    
    for i, cfg in enumerate(configs, 1):
        print(f"[{i}/{len(configs)}] {cfg['name']}...", end=' ', flush=True)
        
        result = test_config(df, cfg)
        
        if result:
            results.append({**result, **cfg})
            print(f"Trades: {result['total_trades']:2d} | WR: {result['win_rate']:5.1f}% | ROI: {result['roi']:+6.2f}% | Dynamic: {result['dynamic_exits']:2d}")
        else:
            print("BRAK TRADÓW")
    
    print()
    print("="*80)
    print("RANKING (sortowane po ROI)")
    print("="*80)
    print()
    
    results.sort(key=lambda x: x['roi'], reverse=True)
    
    print(f"{'#':<3} {'Nazwa':<25} {'Trades':<8} {'WR':<8} {'ROI':<10} {'Dyn TP':<8}")
    print("-"*80)
    
    for i, r in enumerate(results, 1):
        print(f"{i:<3} {r['name']:<25} {r['total_trades']:<8} {r['win_rate']:5.1f}%   {r['roi']:+6.2f}%   {r['dynamic_exits']:<8}")
    
    print()
    print("="*80)
    
    # Najlepsza konfiguracja
    if results:
        best = results[0]
        print("NAJLEPSZA KONFIGURACJA:")
        print(f"  Nazwa: {best['name']}")
        print(f"  ROI: {best['roi']:+.2f}%")
        print(f"  WR: {best['win_rate']:.1f}%")
        print(f"  Trades: {best['total_trades']}")
        print(f"  Dynamic TP exits: {best['dynamic_exits']}")
        print()
        print("Parametry:")
        print(f"  min_profit={best['min_profit']}")
        print(f"  rejection_wick_ratio={best['rej_wick']}")
        print(f"  rejection_body_ratio={best['rej_body']}")
        print(f"  momentum_fade_ratio={best['mom_fade']}")
        print(f"  momentum_body_ratio={best['mom_body']}")
        print(f"  mss_threshold={best['mss_thresh']}")
        print(f"  volatility_compression_ratio={best['vol_comp']}")
        print(f"  volatility_compression_candles={best['vol_candles']}")
    
    # Zapisz wyniki
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"optimize_dynamic_tp_xrp_{timestamp}.json"
    
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    
    print(f"\nWyniki zapisane do: {filename}")

if __name__ == "__main__":
    main()
