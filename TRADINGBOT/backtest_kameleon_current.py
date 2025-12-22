"""
Backtest aktualnej strategii Kameleon (KOMPROMIS)
Weryfikacja po czyszczeniu systemu - 11.12.2025
"""

import sys
from pathlib import Path
sys.path.append(str(Path(__file__).parent))

import pandas as pd
from datetime import datetime, timedelta
import logging
from strategies.kameleon import KameleonStrategy
from dynamic_tp_detector import check_dynamic_tp_conditions
from account_info import create_bybit_client
import json

logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

def fetch_candles(client, symbol, timeframe, days):
    """Pobranie świec z wymiany"""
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
    print(f" OK {len(df)} świec")
    return df

def simulate_trade(entry_price, direction, sl_price, tp_price, candles, max_hold_candles, trailing_trigger=0.5, use_dynamic_tp=False, partial_tp_enabled=False, partial_tp_level=3.0, partial_tp_percent=50.0):
    """
    Symulacja pojedynczego tradu
    
    Args:
        use_dynamic_tp: Jeśli True, używa dynamic TP zamiast fixed TP
        partial_tp_enabled: Jeśli True, zamyka część pozycji przy partial_tp_level
        partial_tp_level: % zysku przy którym zamykana jest część pozycji (domyślnie 3%)
        partial_tp_percent: % pozycji do zamknięcia przy partial TP (domyślnie 50%)
    """
    highest = entry_price if direction == "LONG" else None
    lowest = entry_price if direction == "SHORT" else None
    partial_tp_executed = False  # Flaga czy partial TP został wykonany
    partial_tp_profit = 0.0  # Zachowany zysk z partial TP
    
    for i, candle in enumerate(candles[:max_hold_candles]):
        low, high, close = candle['low'], candle['high'], candle['close']
        
        # PARTIAL TAKE PROFIT - zamknij część pozycji przy partial_tp_level% zysku
        if partial_tp_enabled and not partial_tp_executed:
            if direction == "LONG":
                current_profit_pct = (high - entry_price) / entry_price * 100
                if current_profit_pct >= partial_tp_level:
                    # Zamknij partial_tp_percent% pozycji z partial_tp_level zyskiem
                    partial_tp_profit = partial_tp_level * (partial_tp_percent / 100)
                    partial_tp_executed = True
            else:  # SHORT
                current_profit_pct = (entry_price - low) / entry_price * 100
                if current_profit_pct >= partial_tp_level:
                    # Zamknij partial_tp_percent% pozycji z partial_tp_level zyskiem
                    partial_tp_profit = partial_tp_level * (partial_tp_percent / 100)
                    partial_tp_executed = True
        
        # Sprawdź warunki dynamic TP (jeśli włączone)
        if use_dynamic_tp and i >= 5:  # Minimum 6 świec dla dynamic TP
            # Przygotuj window świec do analizy
            window_start = max(0, i - 10)
            candle_window = candles[window_start:i+1]
            
            should_exit, reason = check_dynamic_tp_conditions(
                candles=candle_window,
                direction=direction,
                entry_price=entry_price,
                current_price=close,
                rejection_wick_ratio=0.8,  # KONSERWATYWNE: większy wick (było 0.6)
                rejection_body_ratio=0.3,   # Mniejsze body (było 0.5)
                momentum_fade_ratio=0.3,    # KONSERWATYWNE: większy spadek momentum (było 0.5)
                momentum_body_ratio=0.4,    # Mniejsze body (było 0.6)
                mss_threshold=0.003,        # Większy threshold dla MSS (było 0.002)
                volatility_compression_ratio=0.3,  # Mniejsza zmienność (było 0.4)
                volatility_compression_candles=3   # Więcej świec (było 2)
            )
            
            if should_exit:
                # Oblicz aktualny PNL
                if direction == "LONG":
                    pnl = (close - entry_price) / entry_price * 100
                else:
                    pnl = (entry_price - close) / entry_price * 100
                
                # MINIMALNY ZYSK: Exit tylko jeśli zysk >= 0.8% (OPTIMIZED: było 1.0%)
                if pnl >= 0.8:
                    return f'DYNAMIC_TP_{reason.upper()}', pnl, i + 1
        
        if direction == "LONG":
            if high > highest:
                highest = high
            if low <= sl_price:
                remaining_pnl = (sl_price - entry_price) / entry_price * 100
                # Dodaj partial TP profit jeśli był wykonany
                total_pnl = partial_tp_profit + (remaining_pnl * ((100 - partial_tp_percent) / 100) if partial_tp_executed else remaining_pnl)
                return 'STOP_LOSS', total_pnl, i + 1
            if high >= tp_price:
                remaining_pnl = (tp_price - entry_price) / entry_price * 100
                # Dodaj partial TP profit jeśli był wykonany
                total_pnl = partial_tp_profit + (remaining_pnl * ((100 - partial_tp_percent) / 100) if partial_tp_executed else remaining_pnl)
                return 'TAKE_PROFIT', total_pnl, i + 1
            
            trigger_price = entry_price + (tp_price - entry_price) * trailing_trigger
            if highest >= trigger_price:
                trailing_sl = highest * 0.995
                if low <= trailing_sl:
                    remaining_pnl = (trailing_sl - entry_price) / entry_price * 100
                    # Dodaj partial TP profit jeśli był wykonany
                    total_pnl = partial_tp_profit + (remaining_pnl * ((100 - partial_tp_percent) / 100) if partial_tp_executed else remaining_pnl)
                    return 'TRAIL_WIN', total_pnl, i + 1
        else:
            if low < lowest:
                lowest = low
            if high >= sl_price:
                remaining_pnl = (entry_price - sl_price) / entry_price * 100
                # Dodaj partial TP profit jeśli był wykonany
                total_pnl = partial_tp_profit + (remaining_pnl * ((100 - partial_tp_percent) / 100) if partial_tp_executed else remaining_pnl)
                return 'STOP_LOSS', total_pnl, i + 1
            if low <= tp_price:
                remaining_pnl = (entry_price - tp_price) / entry_price * 100
                # Dodaj partial TP profit jeśli był wykonany
                total_pnl = partial_tp_profit + (remaining_pnl * ((100 - partial_tp_percent) / 100) if partial_tp_executed else remaining_pnl)
                return 'TAKE_PROFIT', total_pnl, i + 1
            
            trigger_price = entry_price - (entry_price - tp_price) * trailing_trigger
            if lowest <= trigger_price:
                trailing_sl = lowest * 1.005
                if high >= trailing_sl:
                    remaining_pnl = (entry_price - trailing_sl) / entry_price * 100
                    # Dodaj partial TP profit jeśli był wykonany
                    total_pnl = partial_tp_profit + (remaining_pnl * ((100 - partial_tp_percent) / 100) if partial_tp_executed else remaining_pnl)
                    return 'TRAIL_WIN', total_pnl, i + 1
    
    close_price = candles[min(max_hold_candles - 1, len(candles) - 1)]['close']
    if direction == "LONG":
        remaining_pnl = (close_price - entry_price) / entry_price * 100
    else:
        remaining_pnl = (entry_price - close_price) / entry_price * 100
    
    # Dodaj partial TP profit jeśli był wykonany
    total_pnl = partial_tp_profit + (remaining_pnl * ((100 - partial_tp_percent) / 100) if partial_tp_executed else remaining_pnl)
    return 'MAX_HOLD', total_pnl, max_hold_candles

def run_backtest(
    strategy,
    df,
    days,
    symbol,
    timeframe,
    tp_pct=6.0,
    use_dynamic_tp=False,
    partial_tp_enabled=True,
    partial_tp_level=3.0,
    partial_tp_percent=50.0,
    max_hold_candles=60,
    trailing_trigger=0.5,
):
    """Uruchomienie backtestingu z opcjonalnymi parametrami TP/SL."""
    trades = []
    window_size = max(strategy.ema50_period + 10, 140)  # zapewnij >=130 świec dla EMA120
    processed = 0
    total = max(len(df) - (window_size + 60), 1)
    
    print("  Analiza świec...", end='', flush=True)
    
    for i in range(window_size, len(df) - 60):
        processed += 1
        if processed % 200 == 0:
            progress = int((processed / total) * 100)
            print(f"\r  Analiza świec... {progress}%", end='', flush=True)
        
        window = df.iloc[i-window_size:i+1].to_dict('records')
        remaining = df.iloc[i+1:].to_dict('records')
        
        if not remaining:
            continue
        
        candles_dict = {timeframe: window}
        current_price = window[-1]['close']
        
        for direction in ["LONG", "SHORT"]:
            result = strategy.analyze(
                symbol=symbol,  # Używamy tej samej zmiennej co do pobierania danych
                direction=direction,
                candles=candles_dict,
                strategic_context={},
                consult_ai=False
            )
            
            if result.get('should_trade') and result.get('signal') == direction:
                entry_price = result.get('entry_price', current_price)
                
                if direction == "LONG":
                    sl_price = entry_price * 0.985
                    tp_price = entry_price * (1 + tp_pct / 100)
                else:
                    sl_price = entry_price * 1.015
                    tp_price = entry_price * (1 - tp_pct / 100)
                
                outcome, pnl, hold_time = simulate_trade(
                    entry_price=entry_price,
                    direction=direction,
                    sl_price=sl_price,
                    tp_price=tp_price,
                    candles=remaining,
                    max_hold_candles=max_hold_candles,
                    trailing_trigger=trailing_trigger,  # Trailing aktywuje się przy 50% drogi do TP
                    use_dynamic_tp=use_dynamic_tp,
                    partial_tp_enabled=partial_tp_enabled,
                    partial_tp_level=partial_tp_level,
                    partial_tp_percent=partial_tp_percent
                )
                
                trades.append({
                    'direction': direction,
                    'entry_price': entry_price,
                    'sl_price': sl_price,
                    'tp_price': tp_price,
                    'outcome': outcome,
                    'pnl_pct': pnl,
                    'hold_time': hold_time,
                    'timestamp': window[-1]['timestamp']
                })
                break
    
    print(f"\r  Analiza świec... 100% OK")
    
    # Obliczenia statystyk
    if not trades:
        return None
    
    # Kategoryzuj wyjścia na podstawie faktycznego PNL (POPRAWKA dla Partial TP)
    wins = [t for t in trades if t['pnl_pct'] > 0]
    losses = [t for t in trades if t['pnl_pct'] <= 0]
    
    # Policz typy wyjścia (niezależnie od win/loss)
    fixed_tp_wins = len([t for t in trades if t['outcome'] == 'TAKE_PROFIT'])
    trailing_wins = len([t for t in trades if t['outcome'] == 'TRAIL_WIN'])
    dynamic_tp_exits = len([t for t in trades if 'DYNAMIC_TP' in t['outcome']])
    
    win_rate = len(wins) / len(trades) * 100 if trades else 0
    total_roi = sum(t['pnl_pct'] for t in trades)
    
    avg_win = sum(t['pnl_pct'] for t in wins) / len(wins) if wins else 0
    avg_loss = sum(t['pnl_pct'] for t in losses) / len(losses) if losses else 0
    
    total_profit = sum(t['pnl_pct'] for t in wins)
    total_loss = abs(sum(t['pnl_pct'] for t in losses))
    profit_factor = total_profit / total_loss if total_loss > 0 else 0
    
    avg_rr = abs(avg_win / avg_loss) if avg_loss != 0 else 0
    
    trades_per_month = len(trades) / days * 30
    
    return {
        'trades': trades,
        'stats': {
            'total_trades': len(trades),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': win_rate,
            'total_roi': total_roi,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
            'profit_factor': profit_factor,
            'fixed_tp_wins': fixed_tp_wins,
            'trailing_wins': trailing_wins,
            'dynamic_tp_exits': dynamic_tp_exits,
            'avg_rr': avg_rr,
            'trades_per_month': trades_per_month
        }
    }

def main():
    print()

    symbols = [
        "BOBBOB/USDT:USDT",
        "NIGHT/USDT:USDT",
        "JELLYJELLY/USDT:USDT",
    ]
    timeframe = "5m"
    days = 7

    client = create_bybit_client()

    for symbol in symbols:
        print("=" * 80)
        print(f"Symbol: {symbol} | TF: {timeframe} | Okres: {days} dni")

        strategy = KameleonStrategy(
            timeframe=timeframe,
            trailing_stop_pct=0.5,
            entry_threshold=0.1,
            atr_filter=False,
            min_sl_pct=1.5,
            max_sl_pct=1.5,
            take_profit_pct=6.0,
            atr_multiplier=0.7,
            min_confidence=0.6,
        )

        print("PARAMETRY STRATEGII (LIVE):")
        print(f"   - EMA Slope Threshold: {strategy.ema_slope_threshold}")
        print(f"   - Min Body PCT: {strategy.MIN_BODY_PCT}%")
        print(f"   - Min Confidence: {strategy.min_confidence}")
        print(f"   - Take Profit: {strategy.take_profit_pct}%")
        print(f"   - ATR Filter: {strategy.atr_filter}")
        print()

        print("[START] Pobieram dane...")
        df = fetch_candles(client, symbol, timeframe, days)
        if df.empty:
            print("[ERROR] Błąd podczas pobierania danych!")
            continue

        print("[START] Backtest...")
        result = run_backtest(strategy, df, days, symbol.replace("/USDT:USDT", "USDT"), timeframe)
        if result is None:
            print("[ERROR] Brak tradów w backteście!")
            continue

        trades = result.get('trades', [])
        stats = result.get('stats', {})

        print()
        print(f"[TRADES] Liczba tradów: {len(trades)} | Tradów/miesiąc: {stats.get('trades_per_month', 0):.1f}")
        print(f"[WIN] Win Rate: {stats.get('win_rate', 0):.1f}% | ROI: {stats.get('total_roi', 0):+.2f}% | PF: {stats.get('profit_factor', 0):.2f}")
        print(f"[AVG] Avg win: {stats.get('avg_win', 0):+.2f}% | Avg loss: {stats.get('avg_loss', 0):+.2f}% | R/R: 1:{stats.get('avg_rr', 0):.2f}")
        print(f"[EXIT] TP: {stats.get('fixed_tp_wins', 0)}, Trailing: {stats.get('trailing_wins', 0)}, Dynamic TP: {stats.get('dynamic_tp_exits', 0)}")

        leverage = 10
        roi_with_leverage = stats.get('total_roi', 0) * leverage
        monthly_roi = roi_with_leverage / days * 30
        print(f"[LEV] ROI {days}d z {leverage}x: {roi_with_leverage:+.2f}% | Miesięcznie (ekstrapolacja): {monthly_roi:+.1f}%")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"backtest_kameleon_current_{symbol.replace('/','_').replace(':','_')}_{timestamp}.json"
        with open(filename, 'w', encoding='utf-8') as f:
            trades_serializable = []
            for t in trades:
                t_copy = t.copy()
                t_copy['timestamp'] = str(t_copy['timestamp'])
                trades_serializable.append(t_copy)
            json.dump({'trades': trades_serializable, 'stats': stats}, f, indent=2, ensure_ascii=False)
        print(f"[SAVE] Wyniki zapisane do: {filename}\n")

    print("=" * 80)
    print("[DONE] Backtest 7d dla wszystkich symboli.")
    print("=" * 80)

if __name__ == "__main__":
    main()
