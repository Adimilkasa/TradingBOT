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
import statistics
from strategies.kameleon import KameleonStrategy
from dynamic_tp_detector import check_dynamic_tp_conditions
from account_info import create_bybit_client
import json

logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

def fetch_candles(client, symbol, timeframe, days=None, start_date=None, end_date=None):
    """Pobranie świec z wymiany (opcjonalnie stały przedział czasowy)"""
    if start_date and end_date:
        since = int(start_date.timestamp() * 1000)
        end_ts = int(end_date.timestamp() * 1000)
        print(f"  Pobieranie danych: {start_date.date()} -> {end_date.date()}...", end='', flush=True)
    else:
        if days is None:
            raise ValueError("days is required when start_date/end_date are not provided")
        since = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
        end_ts = None
        print(f"  Pobieranie {days}-dniowych danych...", end='', flush=True)
    all_candles = []
    
    while True:
        try:
            candles = client.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
            if not candles:
                break
            all_candles.extend(candles)
            since = candles[-1][0] + 1
            if end_ts and candles[-1][0] >= end_ts:
                break
            if len(candles) < 1000:
                break
        except Exception as e:
            logger.error(f"Error: {e}")
            break
    
    df = pd.DataFrame(all_candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    if end_ts:
        df = df[df['timestamp'] < end_date]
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

def run_backtest(strategy, df, days, symbol, timeframe):
    """Uruchomienie backtestingu"""
    trades = []
    processed = 0
    total = len(df) - 160
    
    print("  Analiza świec...", end='', flush=True)
    
    for i in range(100, len(df) - 60):
        processed += 1
        if processed % 200 == 0:
            progress = int((processed / total) * 100)
            print(f"\r  Analiza świec... {progress}%", end='', flush=True)
        
        window = df.iloc[i-100:i+1].to_dict('records')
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
                    tp_price = entry_price * 1.06  # TP 6% - test XRP
                else:
                    sl_price = entry_price * 1.015
                    tp_price = entry_price * 0.94  # TP 6% - test XRP
                
                outcome, pnl, hold_time = simulate_trade(
                    entry_price=entry_price,
                    direction=direction,
                    sl_price=sl_price,
                    tp_price=tp_price,
                    candles=remaining,
                    max_hold_candles=60,
                    trailing_trigger=0.5,  # Trailing aktywuje się przy 50% drogi do TP
                    use_dynamic_tp=False,  # Test XRP bez Dynamic TP
                    partial_tp_enabled=True,  # TEST: Partial TP włączony
                    partial_tp_level=3.0,     # TEST: Zamknij 50% przy +3% zysku
                    partial_tp_percent=50.0   # TEST: Zamknij 50% pozycji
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
    
    # Parametry backtestingu
    symbol = "1000BONK/USDT:USDT"  # TEST: 1000BONK na 15m (słaby na 5m: 5 tradów)
    timeframe = "15m"               # 15m może dać lepsze wyniki dla nisko-zmiennego tokena
    days = 30                       # 30 dni jak XRP na 15m
    
    # Inicjalizacja strategii z domyślnymi parametrami (KOMPROMIS)
    strategy = KameleonStrategy(
        timeframe=timeframe
    )
    
    print(f"Symbol: {symbol}")
    print(f"Timeframe: {timeframe}")
    print(f"Okres: {days} dni")
    print()
    
    print("PARAMETRY STRATEGII (KOMPROMIS):")
    print(f"   - EMA Slope Threshold: {strategy.ema_slope_threshold} (0.05%)")
    print(f"   - Neutral Zone: {strategy.neutral_zone_threshold} (wyłączona)")
    print(f"   - Min Body PCT: {strategy.MIN_BODY_PCT}%")
    print(f"   - Min Confidence: {strategy.min_confidence}")
    print(f"   - Take Profit: {strategy.take_profit_pct}%")
    print(f"   - ATR Filter: {strategy.atr_filter}")
    print()
    
    print("[START] Rozpoczynam backtest...")
    print()
    
    # Pobieranie danych
    client = create_bybit_client()
    df = fetch_candles(client, symbol, timeframe, days)
    
    if df.empty:
        print("[ERROR] Błąd podczas pobierania danych!")
        return
    
    # Uruchomienie backtestingu
    result = run_backtest(strategy, df, days, symbol, timeframe)
    
    if result is None:
        print("[ERROR] Brak tradów w backteście!")
        return
    
    # Wyświetlenie wyników
    print()
    print("=" * 80)
    print("WYNIKI BACKTESTINGU")
    print("=" * 80)
    print()
    
    trades = result.get('trades', [])
    stats = result.get('stats', {})
    
    print(f"[TRADES] Liczba tradów: {len(trades)}")
    print(f"[STATS] Tradów/miesiąc: {stats.get('trades_per_month', 0):.0f}")
    print()
    
    print(f"[WIN] Win Rate: {stats.get('win_rate', 0):.1f}%")
    print(f"[ROI] Total ROI: {stats.get('total_roi', 0):+.2f}%")
    print(f"[PF] Profit Factor: {stats.get('profit_factor', 0):.2f}")
    print()
    
    # Statystyki typów wyjścia
    fixed_tp = stats.get('fixed_tp_wins', 0)
    trailing = stats.get('trailing_wins', 0)
    dynamic_tp = stats.get('dynamic_tp_exits', 0)
    
    print(f"[EXIT TYPES] Typy wyjść:")
    print(f"   - Fixed TP (6%): {fixed_tp}")
    print(f"   - Trailing Stop: {trailing}")
    print(f"   - Dynamic TP: {dynamic_tp}")
    print()
    
    print(f"[AVG WIN] Średni zysk: {stats.get('avg_win', 0):+.2f}%")
    print(f"[AVG LOSS] Średnia strata: {stats.get('avg_loss', 0):+.2f}%")
    print(f"[R/R] Risk/Reward Ratio: 1:{stats.get('avg_rr', 0):.2f}")
    print()
    
    # Obliczenie ROI z dźwignią
    leverage = 10
    roi_with_leverage = stats.get('total_roi', 0) * leverage
    monthly_roi = roi_with_leverage / days * 30
    
    print(f"[LEVERAGE] ROI z dźwignią {leverage}x:")
    print(f"   - {days} dni: {roi_with_leverage:+.2f}%")
    print(f"   - Miesięcznie (ekstrapolacja): {monthly_roi:+.1f}%")
    print()
    
    # Zapisanie wyników
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"backtest_kameleon_current_{timestamp}.json"
    
    with open(filename, 'w', encoding='utf-8') as f:
        # Konwersja timestamp do string dla JSON
        trades_serializable = []
        for t in trades:
            t_copy = t.copy()
            t_copy['timestamp'] = str(t_copy['timestamp'])
            trades_serializable.append(t_copy)
        
        json.dump({
            'trades': trades_serializable,
            'stats': stats
        }, f, indent=2, ensure_ascii=False)
    
    print(f"Wyniki zapisane do: {filename}")
    print()
    
    # Podsumowanie
    print("=" * 80)
    print("[VERIFICATION] WERYFIKACJA STRATEGII")
    print("=" * 80)
    print()
    
    # Sprawdzenie czy parametry są zgodne z KOMPROMIS
    if (strategy.ema_slope_threshold == 0.0005 and
        strategy.neutral_zone_threshold == 0.0 and
        strategy.MIN_BODY_PCT == 25.0 and
        strategy.min_confidence == 0.70 and
        strategy.take_profit_pct == 6.0 and
        strategy.atr_filter == False):
        print("[OK] Parametry KOMPROMIS poprawnie ustawione")
    else:
        print("[WARNING] UWAGA: Parametry różnią się od KOMPROMIS!")
        print(f"   Slope: {strategy.ema_slope_threshold} (oczekiwano 0.0005)")
        print(f"   Neutral: {strategy.neutral_zone_threshold} (oczekiwano 0.0)")
        print(f"   Body: {strategy.MIN_BODY_PCT} (oczekiwano 25.0)")
        print(f"   Confidence: {strategy.min_confidence} (oczekiwano 0.70)")
        print(f"   TP: {strategy.take_profit_pct} (oczekiwano 6.0)")
        print(f"   ATR: {strategy.atr_filter} (oczekiwano False)")
    
    print()
    
    # Ocena wyników
    if stats.get('win_rate', 0) >= 65 and stats.get('total_roi', 0) >= 20:
        print("[SUCCESS] Strategia działa poprawnie!")
        print(f"   WR {stats.get('win_rate', 0):.1f}% >= 65% OK")
        print(f"   ROI {stats.get('total_roi', 0):.2f}% >= 20% OK")
    else:
        print("UWAGA: Wyniki poniżej oczekiwanych")
        print(f"   WR {stats.get('win_rate', 0):.1f}% (cel: >= 65%)")
        print(f"   ROI {stats.get('total_roi', 0):.2f}% (cel: >= 20%)")
    
    print()
    print("=" * 80)

# SYMBOLE DO PRZETESTOWANIA
SYMBOLS_TO_TEST = [
    "XRP/USDT:USDT",
    "SOL/USDT:USDT",
    "BOBBOB/USDT:USDT",
    "NIGHT/USDT:USDT",
    "JELLYJELLY/USDT:USDT",
]

# Okna do testu wielookresowego (tygodniowe)
MULTI_PERIODS = [
    (datetime(2025, 11, 14), datetime(2025, 11, 21)),
    (datetime(2025, 11, 21), datetime(2025, 11, 28)),
    (datetime(2025, 11, 28), datetime(2025, 12, 5)),
    (datetime(2025, 12, 5), datetime(2025, 12, 12)),
]

def test_all_symbols():
    """Test wszystkich symboli"""
    # Stały okres testowy dla porównywalnych wyników
    start_date = datetime(2025, 12, 7)
    end_date = datetime(2025, 12, 12)
    days_span = (end_date - start_date).days
    strategy_params = {
        'timeframe': '5m',
        'min_confidence': 0.70,
        'atr_filter': False,
        'take_profit_pct': 6.0,
        'min_sl_pct': 1.5,
        'max_sl_pct': 1.5,
        'MIN_BODY_PCT': 25.0,
        'ema_slope_threshold': 0.0005,
        'neutral_zone_threshold': 0.0,
        'partial_tp': {'enabled': True, 'level_pct': 3.0, 'size_pct': 50.0},
    }

    print("="*80)
    print("MULTI-SYMBOL BACKTEST - ROTATION STRATEGY")
    print("="*80)
    print(f"\nSymbols to test: {len(SYMBOLS_TO_TEST)}")
    print(f"  {', '.join([s.split('/')[0] for s in SYMBOLS_TO_TEST])}")
    print(f"\nConfiguration:")
    print(f"  Timeframe: 5m")
    print(f"  Date range: {start_date.date()} -> {end_date.date()} ({days_span} days)")
    print(f"  TP: 6%, SL: 1.5%")
    print(f"  Partial TP: 50% @ 3%")
    print(f"  Confidence: 0.70")
    print()
    
    results = []
    client = create_bybit_client()
    
    for symbol in SYMBOLS_TO_TEST:
        print(f"\n{'='*80}")
        print(f"TESTING: {symbol}")
        print(f"{'='*80}")
        
        # Strategia (KOMPROMIS - jak w backtest_kameleon_current)
        strategy = KameleonStrategy(
            timeframe="5m",
            min_confidence=strategy_params['min_confidence'],
            atr_filter=strategy_params['atr_filter'],
            take_profit_pct=strategy_params['take_profit_pct'],
            min_sl_pct=strategy_params['min_sl_pct'],
            max_sl_pct=strategy_params['max_sl_pct'],
        )
        strategy.MIN_BODY_PCT = strategy_params['MIN_BODY_PCT']
        strategy.ema_slope_threshold = strategy_params['ema_slope_threshold']
        strategy.neutral_zone_threshold = strategy_params['neutral_zone_threshold']
        
        # Pobierz dane
        df = fetch_candles(
            client,
            symbol,
            "5m",
            start_date=start_date,
            end_date=end_date,
            days=days_span,
        )
        
        if df.empty:
            print(f"[ERROR] Nie udało się pobrać danych dla {symbol}")
            continue
        
        # Backtest
        result = run_backtest(strategy, df, days_span, symbol, "5m")
        
        if result is None:
            print(f"[WARNING] Brak tradów dla {symbol}")
            continue
        
        trades = result.get('trades', [])
        stats = result.get('stats', {})
        
        # Wyniki
        print(f"\n[WYNIKI]:")
        print(f"  Trades: {len(trades)}")
        print(f"  Win Rate: {stats.get('win_rate', 0):.1f}%")
        print(f"  ROI: {stats.get('total_roi', 0):+.2f}%")
        print(f"  Profit Factor: {stats.get('profit_factor', 0):.2f}")
        print(f"  Avg Win: {stats.get('avg_win', 0):+.2f}%")
        print(f"  Avg Loss: {stats.get('avg_loss', 0):+.2f}%")
        print(f"  Trades/month: {stats.get('trades_per_month', 0):.0f}")
        
        # Ocena
        if stats.get('win_rate', 0) >= 55 and stats.get('total_roi', 0) >= 15:
            print(f"  [OK] APPROVED")
            approved = True
        else:
            print(f"  [X] REJECTED")
            approved = False
        
        results.append({
            'symbol': symbol,
            'stats': stats,
            'approved': approved,
            'trades': len(trades)
        })
    
    # PODSUMOWANIE
    print(f"\n{'='*80}")
    print("SUMMARY - ALL SYMBOLS")
    print(f"{'='*80}\n")
    
    results.sort(key=lambda x: x['stats'].get('total_roi', 0), reverse=True)
    
    print(f"{'Symbol':<15} {'Trades':<8} {'WR':<8} {'ROI':<10} {'PF':<8} {'Status':<10}")
    print("-"*80)
    
    approved_count = 0
    for r in results:
        symbol_short = r['symbol'].split('/')[0]
        stats = r['stats']
        status = "[OK] PASS" if r.get('approved', False) else "[X] FAIL"
        
        if r.get('approved', False):
            approved_count += 1
        
        print(f"{symbol_short:<15} {r['trades']:<8} {stats.get('win_rate', 0):<7.1f}% "
              f"{stats.get('total_roi', 0):<9.2f}% {stats.get('profit_factor', 0):<7.2f} {status}")
    
    print("-"*80)
    print(f"\nAPPROVED: {approved_count}/{len(results)} symbols")
    print(f"Criteria: WR >= 55%, ROI >= 15%")
    print("="*80)
    
    # Save results
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"backtest_multi_symbols_{timestamp}.json"
    
    output = {
        'test_date': datetime.now().isoformat(),
        'date_range': {
            'start': start_date.isoformat(),
            'end': end_date.isoformat(),
            'days': days_span
        },
        'strategy_params': strategy_params,
        'symbols_tested': len(results),
        'symbols_approved': approved_count,
        'results': [{
            'symbol': r['symbol'],
            'stats': r['stats'],
            'approved': r.get('approved', False)
        } for r in results]
    }
    
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    
    print(f"\n[OK] Results saved to: {filename}")

def run_multi_period_tests():
    """Wielookresowy backtest (średnia i odchylenie)."""
    client = create_bybit_client()

    # Parametry strategii (używane w każdym oknie)
    strategy_params = {
        'timeframe': '5m',
        'min_confidence': 0.70,
        'atr_filter': False,
        'take_profit_pct': 6.0,
        'min_sl_pct': 1.5,
        'max_sl_pct': 1.5,
        'MIN_BODY_PCT': 25.0,
        'ema_slope_threshold': 0.0005,
        'neutral_zone_threshold': 0.0,
        'partial_tp': {'enabled': True, 'level_pct': 3.0, 'size_pct': 50.0},
    }

    all_results = {sym: [] for sym in SYMBOLS_TO_TEST}

    print("="*80)
    print("MULTI-PERIOD BACKTEST (WEEKLY WINDOWS)")
    print("="*80)
    print(f"Okna: {len(MULTI_PERIODS)} tygodnie")

    for (start_date, end_date) in MULTI_PERIODS:
        days_span = (end_date - start_date).days
        print(f"\n--- {start_date.date()} -> {end_date.date()} ({days_span} dni) ---")

        for symbol in SYMBOLS_TO_TEST:
            strategy = KameleonStrategy(
                timeframe=strategy_params['timeframe'],
                min_confidence=strategy_params['min_confidence'],
                atr_filter=strategy_params['atr_filter'],
                take_profit_pct=strategy_params['take_profit_pct'],
                min_sl_pct=strategy_params['min_sl_pct'],
                max_sl_pct=strategy_params['max_sl_pct'],
            )
            strategy.MIN_BODY_PCT = strategy_params['MIN_BODY_PCT']
            strategy.ema_slope_threshold = strategy_params['ema_slope_threshold']
            strategy.neutral_zone_threshold = strategy_params['neutral_zone_threshold']

            df = fetch_candles(
                client,
                symbol,
                strategy_params['timeframe'],
                start_date=start_date,
                end_date=end_date,
                days=days_span,
            )

            if df.empty:
                print(f"  {symbol}: brak danych")
                continue

            result = run_backtest(strategy, df, days_span, symbol, strategy_params['timeframe'])
            if result is None:
                print(f"  {symbol}: brak tradów")
                continue

            stats = result.get('stats', {})
            all_results[symbol].append(stats)
            print(f"  {symbol}: WR {stats.get('win_rate', 0):.1f}% | ROI {stats.get('total_roi', 0):+.2f}% | PF {stats.get('profit_factor', 0):.2f} | trades {stats.get('total_trades', 0)}")

    # Podsumowanie statystyk
    print("\n" + "="*80)
    print("SUMMARY (AVERAGES OVER PERIODS)")
    print("="*80)
    summary = {}
    for symbol, stats_list in all_results.items():
        if not stats_list:
            summary[symbol] = {}
            print(f"{symbol}: brak wyników")
            continue

        def agg(field):
            values = [s.get(field, 0) for s in stats_list]
            return {
                'avg': statistics.mean(values),
                'std': statistics.stdev(values) if len(values) > 1 else 0.0,
                'values': values,
            }

        summary[symbol] = {
            'win_rate': agg('win_rate'),
            'total_roi': agg('total_roi'),
            'profit_factor': agg('profit_factor'),
            'total_trades': agg('total_trades'),
        }

        wr = summary[symbol]['win_rate']
        roi = summary[symbol]['total_roi']
        pf = summary[symbol]['profit_factor']
        trades = summary[symbol]['total_trades']

        print(f"{symbol}:")
        print(f"  WR avg {wr['avg']:.1f}% ± {wr['std']:.1f}% ({wr['values']})")
        print(f"  ROI avg {roi['avg']:+.2f}% ± {roi['std']:.2f}% ({roi['values']})")
        print(f"  PF  avg {pf['avg']:.2f} ± {pf['std']:.2f} ({pf['values']})")
        print(f"  Trades avg {trades['avg']:.1f} ± {trades['std']:.1f} ({trades['values']})")

    # Zapis wyników
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"backtest_multi_periods_{timestamp}.json"
    output = {
        'test_date': datetime.now().isoformat(),
        'periods': [{
            'start': p[0].isoformat(),
            'end': p[1].isoformat(),
            'days': (p[1]-p[0]).days
        } for p in MULTI_PERIODS],
        'strategy_params': strategy_params,
        'symbols': SYMBOLS_TO_TEST,
        'raw_results': all_results,
        'summary': summary,
    }
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"\n[OK] Multi-period results saved to: {filename}")

if __name__ == "__main__":
    # Najpierw pojedynczy test na ostatnim oknie, potem multi-week
    test_all_symbols()
    run_multi_period_tests()
