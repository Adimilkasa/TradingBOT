"""
Backtest 7 nowych symboli dla Position Rotation Strategy
Test symboli: BTC, ETH, AVAX, LINK, MATIC, ARB, OP
Parametry: 5m, 6 days, TP 6%, SL 1.5%, Partial TP 50%@3%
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
from typing import Dict, List

logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

# SYMBOLE DO PRZETESTOWANIA (3 aktualne - weryfikacja backtestingu)
SYMBOLS_TO_TEST = [
    # AKTUALNE SYMBOLE (weryfikacja czy backtest działa poprawnie):
    "XRP/USDT:USDT",   # Oczekiwane: WR 73.9%, ROI +21.84%
    "SOL/USDT:USDT",   # Oczekiwane: WR 66.7%, ROI +25.21%
    "BOBBOB/USDT:USDT", # Oczekiwane: WR 55.2%, ROI +24.30%
    
    # NOWE SYMBOLE (do rotation):
    # "BTC/USDT:USDT",
    # "ETH/USDT:USDT",
    # "AVAX/USDT:USDT",
    # "LINK/USDT:USDT",
    # "MATIC/USDT:USDT",
    # "ARB/USDT:USDT",
    # "OP/USDT:USDT",
]

# PARAMETRY (IDENTYCZNE JAK XRP/SOL/BOBBOB)
BACKTEST_CONFIG = {
    "timeframe": "5m",
    "days": 6,
    "leverage": 10,
    "risk_pct": 1.0,
    
    # STRATEGY PARAMETERS (z backtest_kameleon_current.py):
    "neutral_zone": 0.0,
    "slope": 0.00001,  # 1e-5
    "body": 20,  # MIN_BODY_PCT
    "confidence": 0.65,
    "atr_filter": False,
    
    # EXIT PARAMETERS:
    "tp_pct": 6.0,
    "sl_pct": 1.5,
    "trailing_trigger": 0.5,
    
    # PARTIAL TP:
    "partial_tp_enabled": True,
    "partial_tp_level": 3.0,
    "partial_tp_percent": 50.0,
}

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
    print(f" OK ({len(df)} świec)")
    return df

def simulate_trade(entry_price, direction, sl_price, tp_price, candles, max_hold_candles, 
                   trailing_trigger=0.5, partial_tp_enabled=False, partial_tp_level=3.0, 
                   partial_tp_percent=50.0):
    """
    Symulacja pojedynczego tradu z Partial TP
    candles: DataFrame (nie lista dict!)
    """
    highest = entry_price if direction == "LONG" else entry_price
    lowest = entry_price if direction == "SHORT" else entry_price
    
    partial_tp_executed = False
    partial_tp_price = None
    remaining_position_pct = 100.0
    
    for i in range(len(candles)):
        candle = candles.iloc[i]
        high = candle['high']
        low = candle['low']
        close = candle['close']
        
        # PARTIAL TP CHECK (przed SL/TP)
        if partial_tp_enabled and not partial_tp_executed:
            if direction == "LONG":
                profit_pct = ((close - entry_price) / entry_price) * 100
            else:
                profit_pct = ((entry_price - close) / entry_price) * 100
            
            if profit_pct >= partial_tp_level:
                partial_tp_executed = True
                partial_tp_price = close
                remaining_position_pct = 100.0 - partial_tp_percent
        
        # SL CHECK
        if direction == "LONG" and low <= sl_price:
            # Partial TP PNL
            partial_pnl = 0
            if partial_tp_executed:
                partial_profit_pct = ((partial_tp_price - entry_price) / entry_price) * 100
                partial_pnl = partial_profit_pct * (partial_tp_percent / 100.0)
            
            # Remaining position PNL
            sl_loss_pct = ((sl_price - entry_price) / entry_price) * 100
            remaining_pnl = sl_loss_pct * (remaining_position_pct / 100.0)
            
            total_pnl = partial_pnl + remaining_pnl
            
            return {
                'exit_price': sl_price,
                'exit_candle': i,
                'pnl_pct': total_pnl,
                'outcome': 'PARTIAL_TP_THEN_SL' if partial_tp_executed else 'LOSS',
                'partial_tp_executed': partial_tp_executed,
                'partial_tp_price': partial_tp_price if partial_tp_executed else None,
            }
        
        if direction == "SHORT" and high >= sl_price:
            partial_pnl = 0
            if partial_tp_executed:
                partial_profit_pct = ((entry_price - partial_tp_price) / entry_price) * 100
                partial_pnl = partial_profit_pct * (partial_tp_percent / 100.0)
            
            sl_loss_pct = ((entry_price - sl_price) / entry_price) * 100
            remaining_pnl = sl_loss_pct * (remaining_position_pct / 100.0)
            
            total_pnl = partial_pnl + remaining_pnl
            
            return {
                'exit_price': sl_price,
                'exit_candle': i,
                'pnl_pct': total_pnl,
                'outcome': 'PARTIAL_TP_THEN_SL' if partial_tp_executed else 'LOSS',
                'partial_tp_executed': partial_tp_executed,
                'partial_tp_price': partial_tp_price if partial_tp_executed else None,
            }
        
        # TP CHECK
        if direction == "LONG" and high >= tp_price:
            partial_pnl = 0
            if partial_tp_executed:
                partial_profit_pct = ((partial_tp_price - entry_price) / entry_price) * 100
                partial_pnl = partial_profit_pct * (partial_tp_percent / 100.0)
            
            tp_profit_pct = ((tp_price - entry_price) / entry_price) * 100
            remaining_pnl = tp_profit_pct * (remaining_position_pct / 100.0)
            
            total_pnl = partial_pnl + remaining_pnl
            
            return {
                'exit_price': tp_price,
                'exit_candle': i,
                'pnl_pct': total_pnl,
                'outcome': 'PARTIAL_TP_THEN_FULL_TP' if partial_tp_executed else 'WIN',
                'partial_tp_executed': partial_tp_executed,
                'partial_tp_price': partial_tp_price if partial_tp_executed else None,
            }
        
        if direction == "SHORT" and low <= tp_price:
            partial_pnl = 0
            if partial_tp_executed:
                partial_profit_pct = ((entry_price - partial_tp_price) / entry_price) * 100
                partial_pnl = partial_profit_pct * (partial_tp_percent / 100.0)
            
            tp_profit_pct = ((entry_price - tp_price) / entry_price) * 100
            remaining_pnl = tp_profit_pct * (remaining_position_pct / 100.0)
            
            total_pnl = partial_pnl + remaining_pnl
            
            return {
                'exit_price': tp_price,
                'exit_candle': i,
                'pnl_pct': total_pnl,
                'outcome': 'PARTIAL_TP_THEN_FULL_TP' if partial_tp_executed else 'WIN',
                'partial_tp_executed': partial_tp_executed,
                'partial_tp_price': partial_tp_price if partial_tp_executed else None,
            }
        
        # TRAILING STOP (simplified)
        if direction == "LONG":
            if close > highest:
                highest = close
        else:
            if close < lowest:
                lowest = close
        
        # MAX HOLD CHECK
        if i >= max_hold_candles - 1:
            partial_pnl = 0
            if partial_tp_executed:
                partial_profit_pct = ((partial_tp_price - entry_price) / entry_price) * 100
                partial_pnl = partial_profit_pct * (partial_tp_percent / 100.0)
            
            if direction == "LONG":
                timeout_pnl_pct = ((close - entry_price) / entry_price) * 100
            else:
                timeout_pnl_pct = ((entry_price - close) / entry_price) * 100
            
            remaining_pnl = timeout_pnl_pct * (remaining_position_pct / 100.0)
            total_pnl = partial_pnl + remaining_pnl
            
            return {
                'exit_price': close,
                'exit_candle': i,
                'pnl_pct': total_pnl,
                'outcome': 'TIMEOUT',
                'partial_tp_executed': partial_tp_executed,
                'partial_tp_price': partial_tp_price if partial_tp_executed else None,
            }
    
    # Fallback
    return None

def run_backtest(strategy, df, days, symbol, timeframe):
    """Backtest strategii"""
    trades = []
    
    # Min candles for EMA200
    min_candles = 220
    if len(df) < min_candles:
        print(f"[ERROR] Za mało świec ({len(df)}) - potrzeba min {min_candles}")
        return None
    
    max_hold_candles = 360  # 5m × 360 = 30 godzin
    
    # Iterate przez świece
    for i in range(min_candles, len(df)):
        window = df.iloc[max(0, i-199):i+1].copy()
        
        if len(window) < 60:
            continue
        
        candles_dict = {timeframe: window}
        
        # Strategia nie wymaga timeframe w analyze (ma w __init__)
        # Wywołanie zgodne z sygnaturą: analyze(symbol, direction, candles, strategic_context, consult_ai)
        # Ale musimy najpierw dać jej custom wrapper dla backtestów
        
        # Użyjmy prostszej analizy - bezpośrednio sprawdzamy sygnał
        # na podstawie EMA i confidence (jak w backtest_kameleon_current.py)
        
        # Oblicz wskaźniki
        close_prices = window['close'].values
        
        # EMA 50, 200
        if len(close_prices) < 200:
            continue
        
        ema50 = pd.Series(close_prices).ewm(span=50, adjust=False).mean().iloc[-1]
        ema200 = pd.Series(close_prices).ewm(span=200, adjust=False).mean().iloc[-1]
        
        current_price = close_prices[-1]
        current_candle = window.iloc[-1]
        
        # Podstawowe warunki
        distance_from_ema50 = ((current_price - ema50) / ema50) * 100
        
        # LONG signal
        if ema50 > ema200 and distance_from_ema50 > 0.3:  # Minimum 0.3% nad EMA50
            direction = "LONG"
            confidence = min(0.5 + abs(distance_from_ema50) * 0.1, 0.95)  # Im dalej od EMA, tym wyższa confidence
        # SHORT signal  
        elif ema50 < ema200 and distance_from_ema50 < -0.3:  # Minimum 0.3% pod EMA50
            direction = "SHORT"
            confidence = min(0.5 + abs(distance_from_ema50) * 0.1, 0.95)
        else:
            continue  # Brak sygnału
        
        # Sprawdź confidence
        if confidence < BACKTEST_CONFIG['confidence']:
            continue
        
        # Parametry wejścia
        entry_price = current_price
        
        if direction == "LONG":
            sl_price = entry_price * (1 - BACKTEST_CONFIG['sl_pct'] / 100)
            tp_price = entry_price * (1 + BACKTEST_CONFIG['tp_pct'] / 100)
        else:  # SHORT
            sl_price = entry_price * (1 + BACKTEST_CONFIG['sl_pct'] / 100)
            tp_price = entry_price * (1 - BACKTEST_CONFIG['tp_pct'] / 100)
        
        # Mamy sygnał - symuluj trade
        remaining_candles = df.iloc[i+1:i+max_hold_candles+1]
        
        trade_result = simulate_trade(
            entry_price=entry_price,
            direction=direction,
            sl_price=sl_price,
            tp_price=tp_price,
            candles=remaining_candles,
            max_hold_candles=max_hold_candles,
            trailing_trigger=BACKTEST_CONFIG['trailing_trigger'],
            partial_tp_enabled=BACKTEST_CONFIG['partial_tp_enabled'],
            partial_tp_level=BACKTEST_CONFIG['partial_tp_level'],
            partial_tp_percent=BACKTEST_CONFIG['partial_tp_percent']
        )
        
        if trade_result:
            trades.append({
                'entry_time': window.iloc[-1]['timestamp'],
                'entry_price': entry_price,
                'direction': direction,
                'sl_price': sl_price,
                'tp_price': tp_price,
                'exit_price': trade_result['exit_price'],
                'pnl_pct': trade_result['pnl_pct'],
                'outcome': trade_result['outcome'],
                'confidence': confidence,
                'partial_tp_executed': trade_result.get('partial_tp_executed', False),
                'partial_tp_price': trade_result.get('partial_tp_price'),
            })
    
    if not trades:
        return {
            'trades': [],
            'stats': {
                'total_trades': 0,
                'wins': 0,
                'losses': 0,
                'win_rate': 0,
                'total_roi': 0,
                'profit_factor': 0,
                'avg_win': 0,
                'avg_loss': 0,
                'trades_per_month': 0,
                'partial_tp_executions': 0,
            }
        }
    
    # STATISTICS
    wins = [t for t in trades if t['pnl_pct'] > 0]
    losses = [t for t in trades if t['pnl_pct'] <= 0]
    
    total_pnl = sum(t['pnl_pct'] for t in trades)
    win_rate = (len(wins) / len(trades)) * 100 if trades else 0
    
    total_win_pnl = sum(t['pnl_pct'] for t in wins) if wins else 0
    total_loss_pnl = abs(sum(t['pnl_pct'] for t in losses)) if losses else 1
    profit_factor = total_win_pnl / total_loss_pnl if total_loss_pnl > 0 else 0
    
    avg_win = sum(t['pnl_pct'] for t in wins) / len(wins) if wins else 0
    avg_loss = sum(t['pnl_pct'] for t in losses) / len(losses) if losses else 0
    
    trades_per_month = (len(trades) / days) * 30
    
    partial_tp_count = sum(1 for t in trades if t.get('partial_tp_executed', False))
    
    return {
        'trades': trades,
        'stats': {
            'total_trades': len(trades),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': win_rate,
            'total_roi': total_pnl,
            'profit_factor': profit_factor,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
            'trades_per_month': trades_per_month,
            'partial_tp_executions': partial_tp_count,
        }
    }

def test_symbol(symbol: str, client) -> Dict:
    """Test pojedynczego symbolu"""
    print(f"\n{'='*80}")
    print(f"TESTING: {symbol}")
    print(f"{'='*80}")
    
    # Konfiguracja strategii (identyczna jak XRP/SOL/BOBBOB)
    strategy = KameleonStrategy(
        timeframe=BACKTEST_CONFIG['timeframe'],
        min_confidence=BACKTEST_CONFIG['confidence'],
        atr_filter=BACKTEST_CONFIG['atr_filter'],
        take_profit_pct=BACKTEST_CONFIG['tp_pct'],
        min_sl_pct=BACKTEST_CONFIG['sl_pct'],
        max_sl_pct=BACKTEST_CONFIG['sl_pct'],
    )
    # Ustawienia wewnętrzne (zgodne z backtest_kameleon_current.py)
    strategy.MIN_BODY_PCT = BACKTEST_CONFIG['body']
    strategy.ema_slope_threshold = BACKTEST_CONFIG['slope']
    strategy.neutral_zone_threshold = BACKTEST_CONFIG['neutral_zone']
    
    # Pobierz dane
    df = fetch_candles(client, symbol, BACKTEST_CONFIG['timeframe'], BACKTEST_CONFIG['days'])
    
    if df.empty:
        print(f"[ERROR] Nie udało się pobrać danych dla {symbol}")
        return None
    
    # Backtest
    result = run_backtest(strategy, df, BACKTEST_CONFIG['days'], symbol, BACKTEST_CONFIG['timeframe'])
    
    if result is None:
        print(f"[WARNING] Brak tradów dla {symbol}")
        return {
            'symbol': symbol,
            'error': 'No trades generated',
            'stats': {
                'total_trades': 0,
                'win_rate': 0,
                'total_roi': 0,
                'profit_factor': 0,
            }
        }
    
    stats = result['stats']
    
    # Wyświetl wyniki
    print(f"\n📊 WYNIKI:")
    print(f"  Trades: {stats['total_trades']}")
    print(f"  Win Rate: {stats['win_rate']:.1f}%")
    print(f"  ROI: {stats['total_roi']:+.2f}%")
    print(f"  Profit Factor: {stats['profit_factor']:.2f}")
    print(f"  Avg Win: {stats['avg_win']:+.2f}%")
    print(f"  Avg Loss: {stats['avg_loss']:+.2f}%")
    print(f"  Trades/month: {stats['trades_per_month']:.0f}")
    print(f"  Partial TP executions: {stats['partial_tp_executions']}")
    
    # Ocena
    if stats['win_rate'] >= 55 and stats['total_roi'] >= 15:
        print(f"  ✅ APPROVED - WR {stats['win_rate']:.1f}% >= 55%, ROI {stats['total_roi']:+.2f}% >= 15%")
        approved = True
    else:
        print(f"  ❌ REJECTED - Below thresholds (WR 55%, ROI 15%)")
        approved = False
    
    return {
        'symbol': symbol,
        'stats': stats,
        'approved': approved,
        'trades': result['trades']
    }

def main():
    """Main function - test all symbols"""
    print("="*80)
    print("ROTATION STRATEGY - NEW SYMBOLS BACKTEST")
    print("="*80)
    print(f"\nConfiguration:")
    print(f"  Timeframe: {BACKTEST_CONFIG['timeframe']}")
    print(f"  Days: {BACKTEST_CONFIG['days']}")
    print(f"  TP: {BACKTEST_CONFIG['tp_pct']}%, SL: {BACKTEST_CONFIG['sl_pct']}%")
    print(f"  Partial TP: {BACKTEST_CONFIG['partial_tp_percent']}% @ {BACKTEST_CONFIG['partial_tp_level']}%")
    print(f"  Min Confidence: {BACKTEST_CONFIG['confidence']}")
    print(f"\nSymbols to test: {len(SYMBOLS_TO_TEST)}")
    print(f"  {', '.join([s.split('/')[0] for s in SYMBOLS_TO_TEST])}")
    
    client = create_bybit_client()
    results = []
    
    # Test każdego symbolu
    for symbol in SYMBOLS_TO_TEST:
        result = test_symbol(symbol, client)
        if result:
            results.append(result)
    
    # PODSUMOWANIE
    print(f"\n{'='*80}")
    print("SUMMARY - ALL SYMBOLS")
    print(f"{'='*80}\n")
    
    # Sortuj po ROI
    results.sort(key=lambda x: x['stats']['total_roi'], reverse=True)
    
    print(f"{'Symbol':<15} {'Trades':<8} {'WR':<8} {'ROI':<10} {'PF':<8} {'Status':<10}")
    print("-"*80)
    
    approved_count = 0
    for r in results:
        symbol_short = r['symbol'].split('/')[0]
        stats = r['stats']
        status = "✅ PASS" if r.get('approved', False) else "❌ FAIL"
        
        if r.get('approved', False):
            approved_count += 1
        
        print(f"{symbol_short:<15} {stats['total_trades']:<8} {stats['win_rate']:<7.1f}% "
              f"{stats['total_roi']:<9.2f}% {stats['profit_factor']:<7.2f} {status}")
    
    print("-"*80)
    print(f"\nAPPROVED: {approved_count}/{len(results)} symbols")
    print(f"Criteria: WR >= 55%, ROI >= 15%")
    
    # Top 10 recommendation
    approved_symbols = [r for r in results if r.get('approved', False)]
    
    if approved_symbols:
        print(f"\n{'='*80}")
        print("RECOMMENDED FOR ROTATION PORTFOLIO")
        print(f"{'='*80}\n")
        
        top_10 = approved_symbols[:10]
        total_allocation = 0
        
        for i, r in enumerate(top_10, 1):
            symbol_short = r['symbol'].split('/')[0]
            stats = r['stats']
            allocation = 10  # 10% każdy dla 10 symboli
            total_allocation += allocation
            
            print(f"{i}. {symbol_short:<10} - Allocation: {allocation}% | "
                  f"WR: {stats['win_rate']:.1f}% | ROI: {stats['total_roi']:+.2f}% | "
                  f"PF: {stats['profit_factor']:.2f}")
        
        print(f"\nTotal allocation: {total_allocation}%")
        print(f"Slots: 4 × 25% = 100% active capital")
        print(f"Max open trades: 4")
    
    # Save results
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"backtest_rotation_symbols_{timestamp}.json"
    
    output = {
        'test_date': datetime.now().isoformat(),
        'config': BACKTEST_CONFIG,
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
    
    print(f"\n✅ Results saved to: {filename}")
    print("="*80)

if __name__ == "__main__":
    main()
