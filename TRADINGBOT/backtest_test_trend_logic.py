"""
BACKTEST - Test różnych wariantów logiki detekcji trendu
Cel: Znaleźć logikę która osiąga 69% WR i +25.85% ROI
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import logging
# Wyłącz logi strategii podczas backtestu
logging.getLogger('strategy.KAMELEON').setLevel(logging.ERROR)
logging.getLogger('kameleon').setLevel(logging.ERROR)

from strategies.kameleon import KameleonStrategy
import ccxt
import pandas as pd
from datetime import datetime, timedelta
import json

def fetch_candles(symbol="SOL/USDT:USDT", timeframe="5m", days=6):
    """Pobierz dane historyczne"""
    exchange = ccxt.bybit()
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

def simulate_trade(entry_price, direction, sl_price, tp_price, candles, max_hold_candles, trailing_trigger=0.5):
    """Symulacja pojedynczego tradu"""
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

def test_trend_logic(df, slope_threshold, neutral_zone=0.0, min_body=25.0, min_conf=0.70):
    """
    Test konkretnej konfiguracji parametrów
    
    Args:
        slope_threshold: Próg nachylenia EMA (np. 0.0005 = 0.05%)
        neutral_zone: Strefa neutralna wokół EMA
        min_body: Minimalny rozmiar korpusu świecy
        min_conf: Minimalna pewność sygnału
    """
    strategy = KameleonStrategy(
        timeframe="5m",
        trailing_stop_pct=0.5,
        risk_pct=1.0,
        min_confidence=min_conf,
        atr_filter=False
    )
    
    # Ustaw parametry
    strategy.ema_slope_threshold = slope_threshold
    # Use MIN_BODY_PCT (authoritative); skip legacy min_body_pct assignment
    strategy.neutral_zone_threshold = neutral_zone
    strategy.MIN_BODY_PCT = min_body
    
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
                    tp_price = entry_price * 1.06
                else:
                    sl_price = entry_price * 1.015
                    tp_price = entry_price * 0.94
                
                outcome, pnl, hold_time = simulate_trade(
                    entry_price=entry_price,
                    direction=direction,
                    sl_price=sl_price,
                    tp_price=tp_price,
                    candles=remaining,
                    max_hold_candles=60,
                    trailing_trigger=0.5
                )
                
                trades.append({
                    'direction': direction,
                    'entry_price': entry_price,
                    'outcome': outcome,
                    'pnl_pct': pnl,
                    'hold_time': hold_time
                })
                break
    
    if not trades:
        return None
    
    wins = [t for t in trades if t['outcome'] in ['WIN', 'TRAIL_WIN']]
    losses = [t for t in trades if t['outcome'] == 'LOSS']
    
    win_rate = len(wins) / len(trades) * 100
    total_roi = sum(t['pnl_pct'] for t in trades)
    avg_win = sum(t['pnl_pct'] for t in wins) / len(wins) if wins else 0
    avg_loss = sum(t['pnl_pct'] for t in losses) / len(losses) if losses else 0
    
    return {
        'slope_threshold': slope_threshold,
        'neutral_zone': neutral_zone,
        'min_body': min_body,
        'min_conf': min_conf,
        'total_trades': len(trades),
        'win_rate': win_rate,
        'roi': total_roi,
        'avg_win': avg_win,
        'avg_loss': avg_loss
    }

def main():
    print("Pobieranie danych...")
    df = fetch_candles(days=6)
    print(f"Pobrano {len(df)} swiec\n")
    
    print("="*80)
    print("TEST ROZNYCH LOGIK DETEKCJI TRENDU")
    print("="*80)
    print()
    
    variants = [
        # Oryginał KOMPROMIS
        {'slope': 0.0005, 'neutral': 0.0, 'body': 25.0, 'conf': 0.70, 'name': 'KOMPROMIS (OBECNY)'},
        
        # Bardziej liberalny slope (łatwiej wykryć trend)
        {'slope': 0.0003, 'neutral': 0.0, 'body': 25.0, 'conf': 0.70, 'name': 'Slope 0.03%'},
        {'slope': 0.0002, 'neutral': 0.0, 'body': 25.0, 'conf': 0.70, 'name': 'Slope 0.02%'},
        {'slope': 0.0001, 'neutral': 0.0, 'body': 25.0, 'conf': 0.70, 'name': 'Slope 0.01%'},
        {'slope': 0.00005, 'neutral': 0.0, 'body': 25.0, 'conf': 0.70, 'name': 'Slope 0.005%'},
        
        # Niższa confidence (więcej sygnałów)
        {'slope': 0.0005, 'neutral': 0.0, 'body': 25.0, 'conf': 0.65, 'name': 'Confidence 0.65'},
        {'slope': 0.0003, 'neutral': 0.0, 'body': 25.0, 'conf': 0.65, 'name': 'Slope 0.03% + Conf 0.65'},
        {'slope': 0.0002, 'neutral': 0.0, 'body': 25.0, 'conf': 0.65, 'name': 'Slope 0.02% + Conf 0.65'},
        
        # Mniejszy body requirement
        {'slope': 0.0005, 'neutral': 0.0, 'body': 20.0, 'conf': 0.70, 'name': 'Body 20%'},
        {'slope': 0.0003, 'neutral': 0.0, 'body': 20.0, 'conf': 0.70, 'name': 'Slope 0.03% + Body 20%'},
        
        # Kombinacje
        {'slope': 0.0002, 'neutral': 0.0, 'body': 20.0, 'conf': 0.65, 'name': 'Slope 0.02% + Body 20% + Conf 0.65'},
        {'slope': 0.0001, 'neutral': 0.0, 'body': 20.0, 'conf': 0.65, 'name': 'Slope 0.01% + Body 20% + Conf 0.65'},
    ]
    
    results = []
    
    for i, var in enumerate(variants, 1):
        print(f"[{i}/{len(variants)}] Testuje: {var['name']}...", end=' ', flush=True)
        
        result = test_trend_logic(
            df=df,
            slope_threshold=var['slope'],
            neutral_zone=var['neutral'],
            min_body=var['body'],
            min_conf=var['conf']
        )
        
        if result:
            results.append({**result, 'name': var['name']})
            print(f"Trades: {result['total_trades']:2d} | WR: {result['win_rate']:5.1f}% | ROI: {result['roi']:+6.2f}%")
        else:
            print("BRAK TRADOW")
    
    print()
    print("="*80)
    print("RANKING (sortowane po Win Rate)")
    print("="*80)
    print()
    
    results.sort(key=lambda x: x['win_rate'], reverse=True)
    
    print(f"{'#':<3} {'Nazwa':<35} {'Trades':<8} {'WR':<8} {'ROI':<10} {'Avg W':<8} {'Avg L':<8}")
    print("-"*80)
    
    for i, r in enumerate(results, 1):
        marker = " [TARGET]" if r['win_rate'] >= 69 and r['roi'] >= 25 else ""
        print(f"{i:<3} {r['name']:<35} {r['total_trades']:<8} {r['win_rate']:5.1f}%   {r['roi']:+6.2f}%   {r['avg_win']:+5.2f}%   {r['avg_loss']:+5.2f}%{marker}")
    
    print()
    print("="*80)
    print("CEL: WR >= 69%, ROI >= +25%")
    print("="*80)
    
    # Zapisz wyniki
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"backtest_trend_logic_test_{timestamp}.json"
    
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    
    print(f"\nWyniki zapisane do: {filename}")

if __name__ == "__main__":
    main()
