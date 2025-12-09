"""
Backtest dla Strategii KAMELEON
================================

Testuje strategię Kameleon (Heikin-Ashi + EMA50 + Breakout + Trailing Stop 0.5%)
na historycznych danych.

UWAGI:
- Buy Stop / Sell Stop: Wejście następuje TYLKO po wybiciu korpusu świecy
- Trailing Stop: Dynamiczny stop-loss przesuwający się za ceną
- Brak sztywnego TP: Pozycja zamykana tylko przez SL/Trailing/Timeout
"""

import argparse
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Dict, Optional
import time

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_kameleon")

import ccxt
from strategies.kameleon import KameleonStrategy

# Import wariantów strategii (do porównań)
try:
    from strategies.kameleon_v1_confirmation import KameleonV1Confirmation
    from strategies.kameleon_v2_relaxed import KameleonV2Relaxed
except ImportError:
    KameleonV1Confirmation = None
    KameleonV2Relaxed = None


# Initialize exchange
exchange = ccxt.bybit({
    'enableRateLimit': True,
    'options': {'defaultType': 'linear'}
})


@dataclass
class Trade:
    """Reprezentuje pojedynczą transakcję"""
    entry_time: int
    entry_price: float
    direction: str  # LONG lub SHORT
    sl_price: float
    trailing_stop_pct: float  # Procent trailing stopu (np. 1.5% dla MEDIUM)
    trailing_mode: str = "current"  # "current", "immediate", "adaptive", "immediate_be"
    tp_price: float = 0.0  # TP dla adaptive mode (obliczanie progress)
    adaptive_width: Optional[str] = None  # Format: "1.5,1.0,0.7" (wide,medium,narrow) - MEDIUM default
    
    # ATR EXIT tracking
    enable_atr_exit: bool = True  # Czy używać ATR EXIT jako priorytetowego exitu
    
    # Tracking dla trailing stop
    highest_price: float = 0.0  # Dla LONG
    lowest_price: float = 0.0   # Dla SHORT
    current_trailing_sl: float = 0.0
    
    # Flags dla różnych trybów
    moved_to_be: bool = False  # Czy SL przesunięty na BE
    moved_to_profit: bool = False  # Czy SL przesunięty w zysk (70% TP)
    
    # Exit data
    exit_time: int = 0
    exit_price: float = 0.0
    exit_reason: str = ""  # sl_hit, trailing_stop, timeout
    pnl_pct: float = 0.0
    bars_held: int = 0
    api_calls: int = 0  # Licznik API calls (symulacja)
    
    # Metadata
    strategy: str = "KAMELEON"
    timeframe: str = "15m"
    trend: str = ""
    
    def update_trailing_stop(self, current_price: float, tp_price: float = None):
        """
        Aktualizuje trailing stop w zależności od kierunku i trybu.
        
        MODES:
        - current: 3-fazowy (BE @ 40% TP, Profit @ 70% TP, trailing po 70%)
        - immediate: Trailing od razu (Twoja wersja)
        - adaptive: Szeroki → wąski trailing (1.0% → 0.7% → 0.5%)
        - immediate_be: Szybkie BE (+0.3%), potem trailing
        
        LONG:
        - highest_price = max(highest_price, current_price)
        - trailing_sl = highest_price * (1 - trailing_stop_pct/100)
        - active_sl = max(initial_sl, trailing_sl)
        
        SHORT:
        - lowest_price = min(lowest_price, current_price)
        - trailing_sl = lowest_price * (1 + trailing_stop_pct/100)
        - active_sl = min(initial_sl, trailing_sl)
        """
        
        # === MODE: IMMEDIATE (Twoja wersja - trailing od razu) ===
        if self.trailing_mode == "immediate":
            if self.direction == "LONG":
                # Track highest
                self.highest_price = max(self.highest_price, current_price)
                # Calculate trailing SL
                trailing_sl = self.highest_price * (1 - self.trailing_stop_pct / 100)
                # Nigdy w dół
                new_sl = max(self.sl_price, trailing_sl)
                if new_sl > self.current_trailing_sl:
                    self.current_trailing_sl = new_sl
                    self.api_calls += 1  # Symulacja API call
            
            elif self.direction == "SHORT":
                if self.lowest_price == 0:
                    self.lowest_price = current_price
                else:
                    self.lowest_price = min(self.lowest_price, current_price)
                trailing_sl = self.lowest_price * (1 + self.trailing_stop_pct / 100)
                new_sl = min(self.sl_price, trailing_sl)
                if new_sl < self.current_trailing_sl or self.current_trailing_sl == 0:
                    self.current_trailing_sl = new_sl
                    self.api_calls += 1
        
        # === MODE: ADAPTIVE (1.0% → 0.7% → 0.5%) ===
        elif self.trailing_mode == "adaptive":
            # Calculate progress to TP
            if tp_price and self.entry_price:
                if self.direction == "LONG":
                    total_to_tp = tp_price - self.entry_price
                    progress = (current_price - self.entry_price) / total_to_tp if total_to_tp > 0 else 0
                else:
                    total_to_tp = self.entry_price - tp_price
                    progress = (self.entry_price - current_price) / total_to_tp if total_to_tp > 0 else 0
                
                # Adaptive trailing % (z konfigurowalnymi wartościami)
                # Format adaptive_width: "1.0,0.7,0.5" = wide → medium → narrow
                if hasattr(self, 'adaptive_width') and self.adaptive_width:
                    parts = self.adaptive_width.split(',')
                    wide_pct = float(parts[0])
                    medium_pct = float(parts[1])
                    narrow_pct = float(parts[2])
                else:
                    # MEDIUM jako default (optymalne dla 15m - +10.16%, PF 2.62)
                    wide_pct, medium_pct, narrow_pct = 1.5, 1.0, 0.7
                
                if progress < 0.4:
                    trailing_pct = wide_pct  # Szeroki trailing na start
                elif progress < 0.7:
                    trailing_pct = medium_pct  # Średni trailing
                else:
                    trailing_pct = narrow_pct  # Wąski trailing przy zyskach
            else:
                trailing_pct = self.trailing_stop_pct  # Fallback
            
            if self.direction == "LONG":
                self.highest_price = max(self.highest_price, current_price)
                trailing_sl = self.highest_price * (1 - trailing_pct / 100)
                new_sl = max(self.sl_price, trailing_sl)
                if new_sl > self.current_trailing_sl:
                    self.current_trailing_sl = new_sl
                    self.api_calls += 1
            
            elif self.direction == "SHORT":
                if self.lowest_price == 0:
                    self.lowest_price = current_price
                else:
                    self.lowest_price = min(self.lowest_price, current_price)
                trailing_sl = self.lowest_price * (1 + trailing_pct / 100)
                new_sl = min(self.sl_price, trailing_sl)
                if new_sl < self.current_trailing_sl or self.current_trailing_sl == 0:
                    self.current_trailing_sl = new_sl
                    self.api_calls += 1
        
        # === MODE: IMMEDIATE_BE (Szybkie BE, potem trailing) ===
        elif self.trailing_mode == "immediate_be":
            # Check if BE achieved
            if self.direction == "LONG":
                profit_pct = ((current_price - self.entry_price) / self.entry_price) * 100
                if profit_pct >= 0.3 and not self.moved_to_be:
                    self.current_trailing_sl = self.entry_price
                    self.moved_to_be = True
                    self.api_calls += 1
                
                # Trailing po BE
                if self.moved_to_be:
                    self.highest_price = max(self.highest_price, current_price)
                    trailing_sl = self.highest_price * (1 - self.trailing_stop_pct / 100)
                    new_sl = max(self.current_trailing_sl, trailing_sl)
                    if new_sl > self.current_trailing_sl:
                        self.current_trailing_sl = new_sl
                        self.api_calls += 1
            
            elif self.direction == "SHORT":
                profit_pct = ((self.entry_price - current_price) / self.entry_price) * 100
                if profit_pct >= 0.3 and not self.moved_to_be:
                    self.current_trailing_sl = self.entry_price
                    self.moved_to_be = True
                    self.api_calls += 1
                
                if self.moved_to_be:
                    if self.lowest_price == 0:
                        self.lowest_price = current_price
                    else:
                        self.lowest_price = min(self.lowest_price, current_price)
                    trailing_sl = self.lowest_price * (1 + self.trailing_stop_pct / 100)
                    new_sl = min(self.current_trailing_sl, trailing_sl)
                    if new_sl < self.current_trailing_sl:
                        self.current_trailing_sl = new_sl
                        self.api_calls += 1
        
        # === MODE: CURRENT (obecna wersja - 3-fazowa) ===
        else:  # "current" mode
            if self.direction == "LONG":
                # Update highest price
                self.highest_price = max(self.highest_price, current_price)
                
                # Calculate trailing SL
                trailing_sl = self.highest_price * (1 - self.trailing_stop_pct / 100)
                
                # Active SL = max(initial, trailing) - nigdy nie cofa się w dół
                self.current_trailing_sl = max(self.sl_price, trailing_sl)
            
            elif self.direction == "SHORT":
                # Update lowest price
                if self.lowest_price == 0:
                    self.lowest_price = current_price
                else:
                    self.lowest_price = min(self.lowest_price, current_price)
                
                # Calculate trailing SL
                trailing_sl = self.lowest_price * (1 + self.trailing_stop_pct / 100)
                
                # Active SL = min(initial, trailing) - nigdy nie cofa się w górę
                self.current_trailing_sl = min(self.sl_price, trailing_sl)
    
    def check_exit(self, candle: Dict, max_bars: int = 1000, atr: float = None, ema_atr: float = None) -> Optional[Dict]:
        """
        Sprawdza czy pozycja powinna zostać zamknięta.
        
        EXIT PRIORITY:
        1. ATR EXIT: ATR < EMA(ATR10) → natychmiastowe wyjście (trend wygasa)
        2. Trailing Stop: Cofnięcie o X% → trailing_stop
        3. Stop Loss: Osiągnięcie SL → sl_hit
        
        Returns:
            None jeśli pozycja pozostaje otwarta
            Dict z danymi exit jeśli pozycja zamknięta
        """
        current_price = candle["close"]
        current_high = candle["high"]
        current_low = candle["low"]
        
        self.bars_held += 1
        
        # === 🔥 PRIORYTET 1: ATR EXIT (najwyższy priorytet) ===
        # Jeśli ATR < EMA(ATR10) → trend wygasa → natychmiastowe wyjście
        # WARUNEK: tylko dla pozycji z profitem > +0.5% (chronimy zyski, nie wycinamy wcześnie)
        if self.enable_atr_exit and atr is not None and ema_atr is not None:
            # Calculate current P&L %
            if self.direction == "LONG":
                profit_pct = ((current_price - self.entry_price) / self.entry_price) * 100
            else:  # SHORT
                profit_pct = ((self.entry_price - current_price) / self.entry_price) * 100
            
            # ATR EXIT only if profitable (P&L > +0.5%)
            if profit_pct > 0.5 and atr < ema_atr:
                # ATR spadło poniżej EMA + pozycja zyskowna → wyjście
                return {
                    "exit_price": current_price,
                    "exit_reason": "atr_exit",
                    "exit_time": candle["timestamp"]
                }
        
        # Update trailing stop (przekaż tp_price dla adaptive mode)
        self.update_trailing_stop(current_price, tp_price=self.tp_price)
        
        # Check LONG exit
        if self.direction == "LONG":
            # Trailing stop hit (cena dotknęła trailing SL w dół)
            if current_low <= self.current_trailing_sl:
                return {
                    "exit_price": self.current_trailing_sl,
                    "exit_reason": "trailing_stop" if self.current_trailing_sl > self.sl_price else "sl_hit",
                    "exit_time": candle["timestamp"]
                }
        
        # Check SHORT exit
        elif self.direction == "SHORT":
            # Trailing stop hit (cena dotknęła trailing SL w górę)
            if current_high >= self.current_trailing_sl:
                return {
                    "exit_price": self.current_trailing_sl,
                    "exit_reason": "trailing_stop" if self.current_trailing_sl < self.sl_price else "sl_hit",
                    "exit_time": candle["timestamp"]
                }
        
        # Timeout (max bars held)
        if self.bars_held >= max_bars:
            return {
                "exit_price": current_price,
                "exit_reason": "timeout",
                "exit_time": candle["timestamp"]
            }
        
        return None  # Pozycja pozostaje otwarta
    
    def calculate_pnl(self):
        """Oblicza PnL procentowy"""
        if self.direction == "LONG":
            self.pnl_pct = ((self.exit_price - self.entry_price) / self.entry_price) * 100
        elif self.direction == "SHORT":
            self.pnl_pct = ((self.entry_price - self.exit_price) / self.entry_price) * 100


@dataclass
class BacktestStats:
    """Statystyki backtestingu"""
    total_candles: int = 0
    total_signals: int = 0  # Ile sygnałów wygenerowała strategia
    total_trades: int = 0   # Ile transakcji faktycznie zostało otwartych (po breakout)
    wins: int = 0
    losses: int = 0
    timeouts: int = 0
    
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    max_drawdown: float = 0.0
    
    # Breakdowns
    trends: Dict[str, int] = field(default_factory=dict)
    exit_reasons: Dict[str, int] = field(default_factory=dict)
    
    # ATR EXIT stats (dodane)
    atr_exits: int = 0  # Ile pozycji zamknięto przez ATR EXIT


def fetch_historical_data(symbol: str, timeframe: str, days: int) -> Dict[str, List[Dict]]:
    """
    Pobiera dane historyczne dla strategii Kameleon.
    
    Args:
        symbol: Para walutowa (np. BTCUSDT)
        timeframe: Timeframe strategii (np. 15m, 30m, 1h)
        days: Liczba dni historii
    
    Returns:
        Dict z kluczem timeframe i listą świec
    """
    logger.info(f"Fetching {days} days of {timeframe} data for {symbol}...")
    
    end_time = int(time.time())
    start_time = end_time - (days * 24 * 60 * 60)
    
    start_date = datetime.fromtimestamp(start_time).strftime("%Y-%m-%d")
    end_date = datetime.fromtimestamp(end_time).strftime("%Y-%m-%d")
    
    logger.info(f"Period: {start_date} to {end_date}")
    
    try:
        exchange_symbol = symbol.replace("USDT", "/USDT:USDT")
        since_ms = start_time * 1000
        end_ms = end_time * 1000
        
        # Fetch candles
        logger.info(f"Fetching {timeframe} candles since {since_ms}...")
        raw_candles = exchange.fetch_ohlcv(
            symbol=exchange_symbol,
            timeframe=timeframe,
            since=since_ms,
            limit=5000
        )
        
        # Filter by end time
        filtered_candles = [c for c in raw_candles if c[0] <= end_ms]
        
        # Convert to dict format
        candles = [
            {
                "timestamp": c[0],
                "open": c[1],
                "high": c[2],
                "low": c[3],
                "close": c[4],
                "volume": c[5]
            }
            for c in filtered_candles
        ]
        
        logger.info(f"Fetched {len(candles)} {timeframe} candles")
        
        return {timeframe: candles}
    
    except Exception as e:
        logger.error(f"Failed to fetch data: {e}")
        raise


def run_backtest_kameleon(
    symbol: str = "BTCUSDT",
    timeframe: str = "15m",
    days: int = 7,
    trailing_stop_pct: float = 0.5,
    risk_pct: float = 1.0,
    max_bars_hold: int = 1000,
    trailing_mode: str = "current",
    adaptive_width: Optional[str] = None,
    leverage: float = 5.0,
    strategy_variant: str = "original",
    entry_threshold: float = 0.1,
    max_sl_pct: Optional[float] = None,
) -> Dict:
    """
    Uruchamia backtest strategii Kameleon.
    
    Args:
        symbol: Para walutowa
        timeframe: Timeframe strategii (15m, 30m, 1h)
        days: Liczba dni do przetestowania
        trailing_stop_pct: Procent trailing stopu (domyślnie 0.5%)
        risk_pct: Procent ryzyka na transakcję (domyślnie 1%)
        max_bars_hold: Max liczba świec w pozycji przed timeout (domyślnie 1000)
        trailing_mode: Tryb trailing ("current", "immediate", "adaptive", "immediate_be")
        leverage: Dźwignia finansowa (domyślnie 5.0x dla Bybit)
        strategy_variant: Wariant strategii ("original", "v1_confirmation", "v2_relaxed")
        entry_threshold: Procent korpusu dla wejścia (np. 0.1 = 10%)
    """
    
    logger.info(f"[KAMELEON BACKTEST] Starting: {symbol} {timeframe}, {days} days")
    logger.info(f"Trailing Stop: {trailing_stop_pct}%, Mode: {trailing_mode}, Risk: {risk_pct}%, Max Bars: {max_bars_hold}")
    logger.info(f"Leverage: {leverage}x, Initial Equity: $1000")
    logger.info(f"Strategy Variant: {strategy_variant.upper()}")
    logger.info(f"Entry Threshold: {entry_threshold * 100:.0f}% body")
    if max_sl_pct is not None:
        logger.info(f"Max SL distance capped at {max_sl_pct}% of entry price")
    
    # Initialize strategy based on variant
    if strategy_variant == "v1_confirmation":
        if KameleonV1Confirmation is None:
            logger.error("V1_CONFIRMATION variant not available!")
            return {"error": "v1_confirmation_not_found"}
        strategy = KameleonV1Confirmation(
            timeframe=timeframe,
            trailing_stop_pct=trailing_stop_pct,
            risk_pct=risk_pct
        )
        logger.info("Using V1_CONFIRMATION strategy variant")
    elif strategy_variant == "v2_relaxed":
        if KameleonV2Relaxed is None:
            logger.error("V2_RELAXED variant not available!")
            return {"error": "v2_relaxed_not_found"}
        strategy = KameleonV2Relaxed(
            timeframe=timeframe,
            trailing_stop_pct=trailing_stop_pct,
            risk_pct=risk_pct
        )
        logger.info("Using V2_RELAXED strategy variant")
    else:
        strategy = KameleonStrategy(
            timeframe=timeframe,
            trailing_stop_pct=trailing_stop_pct,
            risk_pct=risk_pct,
            entry_threshold=entry_threshold,
            max_sl_pct=max_sl_pct,
        )
        logger.info("Using ORIGINAL strategy variant")
    
    # Fetch data
    try:
        candles_dict = fetch_historical_data(symbol, timeframe, days)
    except Exception as e:
        logger.error(f"Failed to fetch data: {e}")
        return {"error": str(e)}
    
    candles = candles_dict[timeframe]
    
    if len(candles) < 60:
        logger.error(f"Insufficient data: {len(candles)} candles")
        return {"error": "insufficient_data"}
    
    logger.info(f"Processing {len(candles)} {timeframe} candles...")
    logger.info(f"First candle: {datetime.fromtimestamp(candles[0]['timestamp']/1000)}")
    logger.info(f"Last candle: {datetime.fromtimestamp(candles[-1]['timestamp']/1000)}")
    
    # Backtest state
    equity = 1000.0
    peak_equity = equity
    trades: List[Trade] = []
    active_trade: Optional[Trade] = None
    pending_entry: Optional[Dict] = None  # Zlecenie Buy Stop / Sell Stop czekające na wypełnienie
    
    stats = BacktestStats()
    stats.total_candles = len(candles)
    
    # Prepare ATR data for ATR EXIT
    # ATR(14) and EMA(ATR, 10) for momentum detection
    atr_period = 14
    ema_atr_period = 10
    atr_values = []
    ema_atr_values = []
    
    # Calculate ATR for all candles
    for idx in range(1, len(candles)):
        high = candles[idx]["high"]
        low = candles[idx]["low"]
        prev_close = candles[idx-1]["close"]
        
        # True Range
        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close)
        )
        
        # ATR(14) - simple average for first 14, then EMA
        if idx < atr_period:
            atr_values.append(tr)  # Collecting TRs
        elif idx == atr_period:
            atr = sum(atr_values) / atr_period
            atr_values = [atr]  # Reset to single ATR value
        else:
            # ATR = (prev_ATR * 13 + TR) / 14
            atr = (atr_values[-1] * (atr_period - 1) + tr) / atr_period
            atr_values.append(atr)
        
        # EMA(ATR, 10)
        if len(atr_values) > 0:
            current_atr = atr_values[-1] if len(atr_values) > 0 else 0
            if len(ema_atr_values) == 0:
                ema_atr_values.append(current_atr)  # First value
            else:
                # EMA = (current * multiplier) + (previous * (1 - multiplier))
                multiplier = 2 / (ema_atr_period + 1)
                ema_atr = (current_atr * multiplier) + (ema_atr_values[-1] * (1 - multiplier))
                ema_atr_values.append(ema_atr)
    
    # Walk through candles (start after enough data for EMA50)
    start_idx = 60  # Min dla EMA50 + historia
    
    for idx in range(start_idx, len(candles)):
        current_candle = candles[idx]
        current_price = current_candle["close"]
        current_high = current_candle["high"]
        current_low = current_candle["low"]
        
        # Get current ATR and EMA_ATR for ATR EXIT check
        current_atr = atr_values[idx] if idx < len(atr_values) else None
        current_ema_atr = ema_atr_values[idx] if idx < len(ema_atr_values) else None
        
        # 1. Check active trade exit (with ATR EXIT)
        if active_trade:
            exit_info = active_trade.check_exit(current_candle, max_bars_hold, atr=current_atr, ema_atr=current_ema_atr)
            
            if exit_info:
                # Close position
                active_trade.exit_time = exit_info["exit_time"]
                active_trade.exit_price = exit_info["exit_price"]
                active_trade.exit_reason = exit_info["exit_reason"]
                active_trade.calculate_pnl()
                
                # Update equity with leverage multiplier
                # Base change = (pnl_pct / 100) * equity * (risk_pct / 100) * 100
                # With leverage: multiply by leverage factor
                equity_change = (active_trade.pnl_pct / 100) * equity * (risk_pct / 100) * 100 * leverage
                equity += equity_change        # Track stats
                if active_trade.pnl_pct > 0:
                    stats.wins += 1
                    stats.gross_profit += abs(equity_change)
                else:
                    stats.losses += 1
                    stats.gross_loss += abs(equity_change)
                
                if active_trade.exit_reason == "timeout":
                    stats.timeouts += 1
                
                stats.exit_reasons[active_trade.exit_reason] = stats.exit_reasons.get(active_trade.exit_reason, 0) + 1
                
                # Drawdown
                if equity < peak_equity:
                    drawdown = peak_equity - equity
                    stats.max_drawdown = max(stats.max_drawdown, drawdown)
                else:
                    peak_equity = equity
                
                logger.info(
                    f"Trade #{len(trades)+1} | {active_trade.direction} @ {active_trade.entry_price:.2f} | "
                    f"Exit: {active_trade.exit_reason} @ {active_trade.exit_price:.2f} | "
                    f"PnL: {active_trade.pnl_pct:+.2f}% | Bars: {active_trade.bars_held} | "
                    f"Equity: ${equity:.2f}"
                )
                
                trades.append(active_trade)
                active_trade = None
                pending_entry = None
                continue
        
        # 2. Check pending entry activation (MARKET ORDER - immediate entry)
        if pending_entry and not active_trade:
            # ZMIANA: Market order - natychmiastowe wejście bez czekania na breakout
            direction = pending_entry["direction"]
            entry_price = pending_entry["entry_price"]
            
            # Market order: wchodzimy natychmiast (current candle open)
            if direction == "LONG":
                # Entry activated immediately!
                # Calculate TP (dla adaptive mode - 2% target domyślnie)
                tp_price = entry_price * 1.02  # +2% TP
                
                active_trade = Trade(
                    entry_time=current_candle["timestamp"],
                    entry_price=entry_price,
                    direction="LONG",
                    sl_price=pending_entry["sl_price"],
                    trailing_stop_pct=trailing_stop_pct,
                    trailing_mode=trailing_mode,  # Tryb trailing
                    tp_price=tp_price,  # Dla adaptive mode
                    adaptive_width=adaptive_width,  # Szerokości dla adaptive
                    highest_price=entry_price,
                    current_trailing_sl=pending_entry["sl_price"],
                    trend=pending_entry.get("trend", "UNKNOWN")
                )
                
                logger.info(
                    f"[MARKET ORDER] LONG @ {entry_price:.2f} | "
                    f"SL: {pending_entry['sl_price']:.2f} | Trailing: {trailing_stop_pct}%"
                )
                
                pending_entry = None
                stats.total_trades += 1
                continue
            
            # Market order for SHORT
            elif direction == "SHORT":
                # Entry activated immediately!
                # Calculate TP (dla adaptive mode - 2% target domyślnie)
                tp_price = entry_price * 0.98  # -2% TP
                
                active_trade = Trade(
                    entry_time=current_candle["timestamp"],
                    entry_price=entry_price,
                    direction="SHORT",
                    sl_price=pending_entry["sl_price"],
                    trailing_stop_pct=trailing_stop_pct,
                    trailing_mode=trailing_mode,  # Tryb trailing
                    tp_price=tp_price,  # Dla adaptive mode
                    adaptive_width=adaptive_width,  # Szerokości dla adaptive
                    lowest_price=entry_price,
                    current_trailing_sl=pending_entry["sl_price"],
                    trend=pending_entry.get("trend", "UNKNOWN")
                )
                
                logger.info(
                    f"[MARKET ORDER] SHORT @ {entry_price:.2f} | "
                    f"SL: {pending_entry['sl_price']:.2f} | Trailing: {trailing_stop_pct}%"
                )
                
                pending_entry = None
                stats.total_trades += 1
                continue
        
        # 3. Look for new signals (only if no active trade or pending entry)
        if not active_trade and not pending_entry:
            # Get candle window for analysis
            candle_window = {timeframe: candles[:idx+1]}
            
            # Try LONG
            analysis_long = strategy.analyze(
                symbol=symbol,
                direction="LONG",
                candles=candle_window,
                strategic_context={},
                consult_ai=False  # W backteście nie używamy AI
            )
            
            if analysis_long.get("should_trade"):
                stats.total_signals += 1
                
                # Ustaw pending Buy Stop order
                pending_entry = {
                    "direction": "LONG",
                    "entry_price": analysis_long["entry_conditions"]["price"],
                    "sl_price": analysis_long["sl_params"]["price"],
                    "trend": analysis_long["metadata"].get("trend", "UNKNOWN"),
                    "confidence": analysis_long["confidence"]
                }
                
                stats.trends[pending_entry["trend"]] = stats.trends.get(pending_entry["trend"], 0) + 1
                
                logger.info(
                    f"[SIGNAL] LONG setup detected | "
                    f"Buy Stop: {pending_entry['entry_price']:.2f} | "
                    f"SL: {pending_entry['sl_price']:.2f} | "
                    f"Confidence: {pending_entry['confidence']:.2f}"
                )
                continue
            
            # Try SHORT
            analysis_short = strategy.analyze(
                symbol=symbol,
                direction="SHORT",
                candles=candle_window,
                strategic_context={},
                consult_ai=False
            )
            
            if analysis_short.get("should_trade"):
                stats.total_signals += 1
                
                # Ustaw pending Sell Stop order
                pending_entry = {
                    "direction": "SHORT",
                    "entry_price": analysis_short["entry_conditions"]["price"],
                    "sl_price": analysis_short["sl_params"]["price"],
                    "trend": analysis_short["metadata"].get("trend", "UNKNOWN"),
                    "confidence": analysis_short["confidence"]
                }
                
                stats.trends[pending_entry["trend"]] = stats.trends.get(pending_entry["trend"], 0) + 1
                
                logger.info(
                    f"[SIGNAL] SHORT setup detected | "
                    f"Sell Stop: {pending_entry['entry_price']:.2f} | "
                    f"SL: {pending_entry['sl_price']:.2f} | "
                    f"Confidence: {pending_entry['confidence']:.2f}"
                )
                continue
    
    # Close any remaining active trade at end
    if active_trade:
        last_candle = candles[-1]
        active_trade.exit_time = last_candle["timestamp"]
        active_trade.exit_price = last_candle["close"]
        active_trade.exit_reason = "backtest_end"
        active_trade.calculate_pnl()
        
        equity_change = (active_trade.pnl_pct / 100) * equity * (risk_pct / 100) * 100
        equity += equity_change
        
        if active_trade.pnl_pct > 0:
            stats.wins += 1
            stats.gross_profit += abs(equity_change)
        else:
            stats.losses += 1
            stats.gross_loss += abs(equity_change)
        
        trades.append(active_trade)
    
    # Calculate final stats
    stats.total_trades = len(trades)
    
    logger.info("[BACKTEST] Calculating statistics...")
    
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "days": days,
        "trailing_mode": trailing_mode,  # Dodane
        "leverage": leverage,
        "start_equity": 1000.0,
        "final_equity": equity,
        "trades": trades,
        "stats": stats
    }


def print_backtest_results(results: Dict):
    """Wyświetla wyniki backtestingu"""
    
    if "error" in results:
        print(f"\n❌ Backtest failed: {results['error']}\n")
        return
    
    symbol = results["symbol"]
    timeframe = results["timeframe"]
    days = results["days"]
    start_equity = results["start_equity"]
    final_equity = results["final_equity"]
    trades = results["trades"]
    stats: BacktestStats = results["stats"]
    
    net_pnl = final_equity - start_equity
    net_pnl_pct = (net_pnl / start_equity) * 100
    
    win_rate = (stats.wins / stats.total_trades * 100) if stats.total_trades > 0 else 0
    profit_factor = (stats.gross_profit / stats.gross_loss) if stats.gross_loss > 0 else 0
    
    avg_win = (stats.gross_profit / stats.wins) if stats.wins > 0 else 0
    avg_loss = (stats.gross_loss / stats.losses) if stats.losses > 0 else 0
    
    avg_bars_held = sum(t.bars_held for t in trades) / len(trades) if trades else 0
    avg_api_calls = sum(t.api_calls for t in trades) / len(trades) if trades else 0
    trailing_mode = results.get("trailing_mode", "current")
    leverage = results.get("leverage", 1.0)
    
    print("="*70)
    print("STRATEGIA KAMELEON - WYNIKI BACKTESTINGU")
    print("="*70)
    print(f"Symbol: {symbol}")
    print(f"Timeframe: {timeframe}")
    print(f"Period: {days} days")
    print(f"Strategy: Heikin-Ashi + EMA50 + Breakout + Trailing Stop")
    print(f"Leverage: {leverage}x")
    print(f"Trailing Mode: {trailing_mode.upper()}")
    print()
    print(f"Starting Equity: ${start_equity:.2f}")
    print(f"Final Equity: ${final_equity:.2f}")
    print(f"Net P&L: ${net_pnl:+.2f} ({net_pnl_pct:+.2f}%)")
    print()
    print(f"Total Candles: {stats.total_candles} ({timeframe})")
    print(f"Signals Generated: {stats.total_signals}")
    print(f"Trades Executed: {stats.total_trades} (after breakout activation)")
    print(f"Signal to Trade Ratio: {(stats.total_trades/stats.total_signals*100) if stats.total_signals > 0 else 0:.1f}%")
    print(f"Wins: {stats.wins} | Losses: {stats.losses} | Timeouts: {stats.timeouts}")
    print(f"Win Rate: {win_rate:.1f}%")
    print(f"Profit Factor: {profit_factor:.2f}")
    print()
    print(f"Gross Profit: ${stats.gross_profit:.2f}")
    print(f"Gross Loss: ${stats.gross_loss:.2f}")
    print(f"Avg Win: ${avg_win:.2f}")
    print(f"Avg Loss: ${avg_loss:.2f}")
    print(f"Avg Bars Held: {avg_bars_held:.1f} ({timeframe} candles)")
    print(f"Avg API Calls: {avg_api_calls:.1f} per trade")
    print()
    print(f"Max Drawdown: ${stats.max_drawdown:.2f} ({(stats.max_drawdown/start_equity*100):.2f}%)")
    print()
    
    if stats.trends:
        print("Trend Distribution:")
        for trend, count in sorted(stats.trends.items()):
            print(f"  {trend}: {count}")
        print()
    
    if stats.exit_reasons:
        print("Exit Reasons:")
        for reason, count in sorted(stats.exit_reasons.items()):
            pct = (count / stats.total_trades * 100) if stats.total_trades > 0 else 0
            reason_display = reason
            if reason == "atr_exit":
                reason_display = "atr_exit (ATR < EMA_ATR)"
            print(f"  {reason_display}: {count} ({pct:.0f}%)")
            print(f"  {reason}: {count}")
        print()
    
    print("="*70 + "\n")
    
    # Export detailed trades to file for TradingView analysis
    export_trades_to_file(trades, symbol, timeframe, days)


def export_trades_to_file(trades: List[Trade], symbol: str, timeframe: str, days: int):
    """
    Eksportuje szczegółowe informacje o wszystkich transakcjach do plików CSV i JSON
    dla analizy wizualnej w TradingView.
    """
    import json
    import csv
    from datetime import datetime
    
    if not trades:
        logger.warning("No trades to export")
        return
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename_base = f"trades_{symbol}_{timeframe}_{days}d_{timestamp}"
    
    # === CSV Export (łatwy import do Excel/TradingView) ===
    csv_filename = f"{filename_base}.csv"
    with open(csv_filename, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        # Header
        writer.writerow([
            "Trade#", "Direction", "Result",
            "Entry Time", "Entry Price",
            "Exit Time", "Exit Price", "Exit Reason",
            "PnL %", "PnL $", "Bars Held",
            "SL Price", "Trend", "Confidence"
        ])
        
        # Separate counters for winning/losing trades by direction
        long_wins = 0
        long_losses = 0
        short_wins = 0
        short_losses = 0
        
        for i, trade in enumerate(trades, 1):
            entry_time = datetime.fromtimestamp(trade.entry_time / 1000).strftime("%Y-%m-%d %H:%M")
            exit_time = datetime.fromtimestamp(trade.exit_time / 1000).strftime("%Y-%m-%d %H:%M") if trade.exit_time else "N/A"
            
            result = "WIN" if trade.pnl_pct > 0 else "LOSS"
            pnl_dollar = (trade.pnl_pct / 100) * 1000  # Assuming $1000 starting equity per trade
            
            # Count wins/losses by direction
            if trade.direction == "LONG":
                if trade.pnl_pct > 0:
                    long_wins += 1
                else:
                    long_losses += 1
            else:  # SHORT
                if trade.pnl_pct > 0:
                    short_wins += 1
                else:
                    short_losses += 1
            
            writer.writerow([
                i,
                trade.direction,
                result,
                entry_time,
                f"{trade.entry_price:.2f}",
                exit_time,
                f"{trade.exit_price:.2f}" if trade.exit_price else "N/A",
                trade.exit_reason or "N/A",
                f"{trade.pnl_pct:+.2f}",
                f"{pnl_dollar:+.2f}",
                trade.bars_held,
                f"{trade.sl_price:.2f}",
                trade.trend or "N/A",
                f"{getattr(trade, 'confidence', 0.0):.2f}"
            ])
    
    # === JSON Export (pełne dane dla programistów) ===
    json_filename = f"{filename_base}.json"
    trades_data = []
    for i, trade in enumerate(trades, 1):
        trades_data.append({
            "trade_number": i,
            "direction": trade.direction,
            "result": "WIN" if trade.pnl_pct > 0 else "LOSS",
            "entry_time_unix": trade.entry_time,
            "entry_time_readable": datetime.fromtimestamp(trade.entry_time / 1000).strftime("%Y-%m-%d %H:%M:%S"),
            "entry_price": trade.entry_price,
            "exit_time_unix": trade.exit_time,
            "exit_time_readable": datetime.fromtimestamp(trade.exit_time / 1000).strftime("%Y-%m-%d %H:%M:%S") if trade.exit_time else None,
            "exit_price": trade.exit_price,
            "exit_reason": trade.exit_reason,
            "pnl_percent": round(trade.pnl_pct, 2),
            "pnl_dollar": round((trade.pnl_pct / 100) * 1000, 2),
            "bars_held": trade.bars_held,
            "sl_price": trade.sl_price,
            "trailing_stop_pct": trade.trailing_stop_pct,
            "trend": trade.trend,
            "confidence": getattr(trade, 'confidence', 0.0)
        })
    
    with open(json_filename, 'w', encoding='utf-8') as f:
        json.dump({
            "metadata": {
                "symbol": symbol,
                "timeframe": timeframe,
                "period_days": days,
                "total_trades": len(trades),
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            },
            "summary": {
                "long_trades": {
                    "total": long_wins + long_losses,
                    "wins": long_wins,
                    "losses": long_losses,
                    "win_rate": f"{(long_wins / (long_wins + long_losses) * 100):.1f}%" if (long_wins + long_losses) > 0 else "0%"
                },
                "short_trades": {
                    "total": short_wins + short_losses,
                    "wins": short_wins,
                    "losses": short_losses,
                    "win_rate": f"{(short_wins / (short_wins + short_losses) * 100):.1f}%" if (short_wins + short_losses) > 0 else "0%"
                }
            },
            "trades": trades_data
        }, f, indent=2)
    
    # === Text Summary (konsola) ===
    print("\n" + "="*70)
    print("SZCZEGÓŁOWA ANALIZA TRANSAKCJI")
    print("="*70)
    print(f"\n📊 LONG Trades:")
    print(f"   Total: {long_wins + long_losses}")
    print(f"   Wins: {long_wins} ({(long_wins/(long_wins+long_losses)*100):.1f}%)" if (long_wins + long_losses) > 0 else "   Wins: 0")
    print(f"   Losses: {long_losses} ({(long_losses/(long_wins+long_losses)*100):.1f}%)" if (long_wins + long_losses) > 0 else "   Losses: 0")
    
    print(f"\n📊 SHORT Trades:")
    print(f"   Total: {short_wins + short_losses}")
    print(f"   Wins: {short_wins} ({(short_wins/(short_wins+short_losses)*100):.1f}%)" if (short_wins + short_losses) > 0 else "   Wins: 0")
    print(f"   Losses: {short_losses} ({(short_losses/(short_wins+short_losses)*100):.1f}%)" if (short_wins + short_losses) > 0 else "   Losses: 0")
    
    print(f"\n📄 Pliki wygenerowane:")
    print(f"   CSV: {csv_filename}")
    print(f"   JSON: {json_filename}")
    print(f"\n✅ Możesz teraz zaimportować {csv_filename} do Excel")
    print(f"   lub użyć dat/cen z pliku do analizy na TradingView")
    print("="*70 + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backtest Kameleon Strategy")
    parser.add_argument("--symbol", type=str, default="BTCUSDT", help="Symbol to test (default: BTCUSDT)")
    parser.add_argument("--timeframe", type=str, default="15m", help="Timeframe (default: 15m)")
    parser.add_argument("--days", type=int, default=7, help="Days to test (default: 7)")
    parser.add_argument("--trailing", type=float, default=0.5, help="Trailing stop percent (default: 0.5)")
    parser.add_argument("--risk", type=float, default=1.0, help="Risk percent per trade (default: 1.0)")
    parser.add_argument("--maxbars", type=int, default=1000, help="Max bars to hold (default: 1000)")
    parser.add_argument("--mode", type=str, default="current", 
                        choices=["current", "immediate", "adaptive", "immediate_be"],
                        help="Trailing mode: current (3-phase), immediate (from entry), adaptive (1.0→0.5%%), immediate_be (BE+trailing)")
    parser.add_argument("--adaptive-width", type=str, default=None,
                        help="Adaptive widths in format 'wide,medium,narrow' (e.g. '1.5,1.0,0.7')")
    parser.add_argument("--leverage", type=float, default=5.0,
                        help="Leverage multiplier (default: 5.0x for Bybit)")
    parser.add_argument("--variant", type=str, default="original",
                        choices=["original", "v1_confirmation", "v2_relaxed"],
                        help="Strategy variant: original (default), v1_confirmation, v2_relaxed")
    parser.add_argument("--entry-threshold", type=float, default=0.1,
                        help="Entry threshold as body fraction (e.g., 0.1 = 10%%, 0.3 = 30%%)")
    parser.add_argument("--max-sl-pct", type=float, default=None,
                        help="Optional cap for SL distance as %% of entry price (e.g., 35 for 35%%)")
    
    args = parser.parse_args()
    
    results = run_backtest_kameleon(
        symbol=args.symbol,
        timeframe=args.timeframe,
        days=args.days,
        trailing_stop_pct=args.trailing,
        risk_pct=args.risk,
        max_bars_hold=args.maxbars,
        trailing_mode=args.mode,
        adaptive_width=args.adaptive_width,
        leverage=args.leverage,
        strategy_variant=args.variant,
        entry_threshold=args.entry_threshold,
        max_sl_pct=args.max_sl_pct,
    )
    
    print_backtest_results(results)

