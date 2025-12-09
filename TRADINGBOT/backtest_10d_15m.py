#!/usr/bin/env python3
"""
Backtest BTC/USDT na ostatnie 10 dni z timeframe 15m.
Test nowych quality metrics dla wskaźników RSI/EMA.
"""
import os
import sys
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_10d")

from ai_payload import build_ai_payload
from ai_call import call_ai_module
import ccxt

# Struktury pomocnicze
@dataclass
class Trade:
    direction: str
    entry_price: float
    sl_price: float
    tp_price: float
    sl_percent: float
    tp_percent: float
    opened_ts: int
    opened_idx: int
    exit_price: Optional[float] = None
    exit_ts: Optional[int] = None
    exit_idx: Optional[int] = None
    outcome: Optional[str] = None  # "win" / "loss" / "timeout"
    pnl_usdt: float = 0.0
    pnl_percent: float = 0.0

@dataclass
class BacktestStats:
    timeframe: str
    symbol: str
    start_ts: int
    end_ts: int
    starting_equity: float
    final_equity: float
    trades: List[Trade] = field(default_factory=list)
    equity_curve: List[Tuple[int, float]] = field(default_factory=list)

    def add_equity_point(self, ts: int, equity: float):
        self.equity_curve.append((ts, equity))

    def summary_dict(self) -> Dict[str, Any]:
        n_trades = len(self.trades)
        wins = sum(1 for t in self.trades if t.outcome == "win")
        losses = sum(1 for t in self.trades if t.outcome == "loss")
        timeouts = sum(1 for t in self.trades if t.outcome == "timeout")

        gross_profit = sum(t.pnl_usdt for t in self.trades if t.pnl_usdt > 0)
        gross_loss = sum(t.pnl_usdt for t in self.trades if t.pnl_usdt < 0)
        net_pnl = gross_profit + gross_loss
        winrate = (wins / n_trades * 100.0) if n_trades > 0 else 0.0

        # Max drawdown
        max_dd = 0.0
        peak = self.starting_equity
        for ts, eq in self.equity_curve:
            if eq > peak:
                peak = eq
            dd = peak - eq
            if dd > max_dd:
                max_dd = dd
        max_dd_pct = (max_dd / peak * 100.0) if peak > 0 else 0.0

        return {
            "timeframe": self.timeframe,
            "symbol": self.symbol,
            "start": datetime.fromtimestamp(self.start_ts / 1000, tz=timezone.utc).isoformat(),
            "end": datetime.fromtimestamp(self.end_ts / 1000, tz=timezone.utc).isoformat(),
            "starting_equity": self.starting_equity,
            "final_equity": self.final_equity,
            "net_pnl": net_pnl,
            "net_pnl_pct": ((self.final_equity - self.starting_equity) / self.starting_equity * 100.0),
            "total_trades": n_trades,
            "wins": wins,
            "losses": losses,
            "timeouts": timeouts,
            "winrate": winrate,
            "gross_profit": gross_profit,
            "gross_loss": gross_loss,
            "profit_factor": (gross_profit / abs(gross_loss)) if gross_loss != 0 else 0.0,
            "max_drawdown_usdt": max_dd,
            "max_drawdown_pct": max_dd_pct,
        }


def fetch_historical_data(symbol: str, timeframe: str, days: int) -> List[List[float]]:
    """Pobiera dane historyczne z Bybit przez ccxt."""
    logger.info(f"Pobieram dane historyczne: {symbol} {timeframe} za ostatnie {days} dni...")
    
    exchange = ccxt.bybit({
        'enableRateLimit': True,
        'options': {'defaultType': 'linear'}
    })
    
    end_ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ts = end_ts - (days * 24 * 60 * 60 * 1000)
    
    all_candles = []
    since = start_ts
    
    while since < end_ts:
        try:
            candles = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
            if not candles:
                break
            all_candles.extend(candles)
            since = candles[-1][0] + 1
            logger.info(f"  Pobrano {len(candles)} świec, łącznie: {len(all_candles)}")
        except Exception as e:
            logger.error(f"Błąd pobierania danych: {e}")
            break
    
    logger.info(f"Pobrano łącznie {len(all_candles)} świec")
    return all_candles


def simulate_trade(trade: Trade, candles: List[List[float]], start_idx: int, max_bars: int = 200) -> Trade:
    """Symuluje wykonanie trade'u na świecach."""
    direction = trade.direction
    entry = trade.entry_price
    sl = trade.sl_price
    tp = trade.tp_price
    
    for offset in range(1, min(max_bars, len(candles) - start_idx)):
        idx = start_idx + offset
        ts, o, h, l, c, v = candles[idx]
        
        if direction == "LONG":
            # SL
            if l <= sl:
                trade.exit_price = sl
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "loss"
                trade.pnl_percent = -trade.sl_percent
                trade.pnl_usdt = trade.pnl_percent / 100.0 * 1000  # Zakładam risk 1000 USDT
                return trade
            # TP
            if h >= tp:
                trade.exit_price = tp
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "win"
                trade.pnl_percent = trade.tp_percent
                trade.pnl_usdt = trade.pnl_percent / 100.0 * 1000
                return trade
        else:  # SHORT
            # SL
            if h >= sl:
                trade.exit_price = sl
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "loss"
                trade.pnl_percent = -trade.sl_percent
                trade.pnl_usdt = trade.pnl_percent / 100.0 * 1000
                return trade
            # TP
            if l <= tp:
                trade.exit_price = tp
                trade.exit_ts = int(ts)
                trade.exit_idx = idx
                trade.outcome = "win"
                trade.pnl_percent = trade.tp_percent
                trade.pnl_usdt = trade.pnl_percent / 100.0 * 1000
                return trade
    
    # Timeout
    trade.exit_price = candles[min(start_idx + max_bars - 1, len(candles) - 1)][4]
    trade.exit_ts = int(candles[trade.exit_idx][0])
    trade.exit_idx = min(start_idx + max_bars - 1, len(candles) - 1)
    trade.outcome = "timeout"
    
    if direction == "LONG":
        trade.pnl_percent = ((trade.exit_price - entry) / entry) * 100
    else:
        trade.pnl_percent = ((entry - trade.exit_price) / entry) * 100
    
    trade.pnl_usdt = trade.pnl_percent / 100.0 * 1000
    return trade


def fetch_and_cache_all_timeframes(symbol: str, days: int):
    """Pobiera i cache'uje dane dla wszystkich timeframe'ów."""
    import os
    
    DATA_CACHE_DIR = os.path.join(os.path.dirname(__file__), "data_cache")
    os.makedirs(DATA_CACHE_DIR, exist_ok=True)
    
    timeframes = ["1m", "5m", "15m", "1h", "4h"]
    
    for tf in timeframes:
        logger.info(f"Pobieram i cache'uję {symbol} {tf}...")
        candles = fetch_historical_data(symbol, tf, days)
        
        # Zapisz do cache
        symbol_filename = symbol.replace("/", "").upper()
        cache_file = os.path.join(DATA_CACHE_DIR, f"{symbol_filename}_{tf}.json")
        
        import time
        cache_data = {
            "timestamp": int(time.time()),
            "candles": candles
        }
        
        with open(cache_file, 'w') as f:
            json.dump(cache_data, f)
        
        logger.info(f"  Zapisano {len(candles)} świec do {cache_file}")


def run_backtest(symbol: str, timeframe: str, days: int, starting_equity: float = 10000.0) -> BacktestStats:
    """Uruchamia backtest."""
    candles = fetch_historical_data(symbol, timeframe, days)
    
    if len(candles) < 200:
        logger.error(f"Za mało świec: {len(candles)}")
        return None
    
    stats = BacktestStats(
        timeframe=timeframe,
        symbol=symbol,
        start_ts=int(candles[0][0]),
        end_ts=int(candles[-1][0]),
        starting_equity=starting_equity,
        final_equity=starting_equity,
    )
    
    current_equity = starting_equity
    stats.add_equity_point(stats.start_ts, current_equity)
    
    logger.info(f"Rozpoczynam backtest: {symbol} {timeframe}, {len(candles)} świec")
    
    i = 150  # Zaczynamy od świecy 150, żeby mieć historię
    open_trade = None
    signals_generated = 0
    signals_go = 0
    signals_delay = 0
    signals_no = 0
    
    while i < len(candles):
        # Jeśli mamy otwartą pozycję, sprawdź czy zamknięta
        if open_trade is not None:
            if open_trade.exit_idx is not None and i > open_trade.exit_idx:
                # Trade zamknięty
                current_equity += open_trade.pnl_usdt
                stats.add_equity_point(int(candles[i][0]), current_equity)
                logger.info(f"  [{i}] Trade {open_trade.outcome}: PnL={open_trade.pnl_usdt:.2f} USDT ({open_trade.pnl_percent:.2f}%), equity={current_equity:.2f}")
                open_trade = None
            else:
                i += 1
                continue
        
        # Generuj sygnał co 10 świec (symulacja alertów z TV)
        if i % 10 != 0:
            i += 1
            continue
        
        # TEST: Tylko SHORT (trend DOWN)
        direction = "SHORT"
        
        signals_generated += 1
        
        try:
            # Buduj payload dla AI (z nowymi quality metrics!)
            # Użyj ignore_ttl=True w backteście, żeby zawsze pobierać dane
            from utils.candles import build_market_with_indicators
            market = build_market_with_indicators(symbol, ignore_ttl=True)
            
            if market is None:
                logger.warning(f"  [{i}] Nie można zbudować market data")
                i += 1
                continue
            
            # Ręcznie zbuduj uproszczony payload
            payload = {
                "symbol": symbol,
                "signal": {"direction": direction, "timeframe": timeframe},
                "market": market,
                "capital_profile": {"starting_balance": 10000, "risk_per_trade_pct": 1.0},
                "position_context": {"has_open_position": False},
            }
            
            # Wywołaj AI
            decision = call_ai_module(payload)
            
            # Opóźnienie 1.5s między requestami aby uniknąć rate limit 429
            time.sleep(1.5)
            
            if decision.get("decision") == "GO":
                signals_go += 1
                ts, o, h, l, c, v = candles[i]
                entry_price = c
                sl_pct = decision.get("sl_percent", 1.0)
                tp_pct = decision.get("tp_percent", 2.0)
                
                if direction == "LONG":
                    sl_price = entry_price * (1 - sl_pct / 100)
                    tp_price = entry_price * (1 + tp_pct / 100)
                else:
                    sl_price = entry_price * (1 + sl_pct / 100)
                    tp_price = entry_price * (1 - tp_pct / 100)
                
                trade = Trade(
                    direction=direction,
                    entry_price=entry_price,
                    sl_price=sl_price,
                    tp_price=tp_price,
                    sl_percent=sl_pct,
                    tp_percent=tp_pct,
                    opened_ts=int(ts),
                    opened_idx=i,
                )
                
                # Symuluj trade
                trade = simulate_trade(trade, candles, i)
                stats.trades.append(trade)
                open_trade = trade
                
                logger.info(f"  [{i}] GO {direction}: entry={entry_price:.2f}, SL={sl_price:.2f}, TP={tp_price:.2f}")
            
            elif decision.get("decision") == "DELAY":
                signals_delay += 1
            else:
                signals_no += 1
        
        except Exception as e:
            logger.error(f"  [{i}] Błąd AI: {e}")
        
        i += 1
    
    stats.final_equity = current_equity
    
    logger.info(f"\nBacktest zakończony!")
    logger.info(f"  Sygnały wygenerowane: {signals_generated}")
    logger.info(f"  GO: {signals_go}, DELAY: {signals_delay}, NO: {signals_no}")
    logger.info(f"  Transakcje: {len(stats.trades)}")
    
    return stats


if __name__ == '__main__':
    print("\n" + "="*70)
    print("  BACKTEST BTC/USDT - Ostatnie 10 dni, TF 15m")
    print("  Test nowych quality metrics dla RSI/EMA")
    print("="*70 + "\n")
    
    # Najpierw pobierz i cache'uj wszystkie timeframe'y
    print("Krok 1: Pobieranie i cache'owanie danych dla wszystkich timeframe'ów...")
    fetch_and_cache_all_timeframes("BTC/USDT", days=10)
    
    print("\nKrok 2: Uruchamianie backtestu...")
    stats = run_backtest("BTC/USDT", "15m", days=10, starting_equity=10000.0)
    
    if stats:
        summary = stats.summary_dict()
        
        print("\n" + "="*70)
        print("  WYNIKI BACKTESTU")
        print("="*70)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        print("="*70 + "\n")
