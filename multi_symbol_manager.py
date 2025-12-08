"""
Multi-Symbol Trading Manager
Zarządza równoległym tradingiem na wielu kryptowalutach z alokacją kapitału.
AUTOMATYCZNA STRATEGIA KAMELEON - nie wymaga TradingView.
"""
import logging
import time
from typing import Dict, List, Optional
from datetime import datetime

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("multi_symbol")

from account_info import create_bybit_client, fetch_total_equity_usdt
from strategies.kameleon import KameleonStrategy
from bybit_trailing_stop import set_bybit_trailing_stop

# =========================================================
# KONFIGURACJA TRADING PORTFOLIO
# =========================================================

TRADING_SYMBOLS = {
    "SOL/USDT:USDT": {
        "symbol": "SOLUSDT",
        "capital_pct": 30,  # 30% kapitału
        "max_positions": 1,  # Jedna pozycja na raz
        "strategy": "kameleon",
        "timeframe": "1h",
        "leverage": 10,  # ✅ Dźwignia 10x (przetestowana)
        "use_bybit_trailing_stop": True,  # ✅ Natywny Bybit trailing stop (działa bez bota!)
        "trailing_stop_pct": 0.5,  # 0.5% trailing stop
    },
    "1000BONK/USDT:USDT": {
        "symbol": "1000BONKUSDT",
        "capital_pct": 30,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "1h",
        "leverage": 8,  # ✅ Dźwignia 8x (przetestowana)
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
    },
    "BOBBOB/USDT:USDT": {
        "symbol": "BOBBOBUSDT",
        "capital_pct": 30,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "1h",
        "leverage": 5,  # ✅ Dźwignia 5x (przetestowana)
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
    },
}

# Rezerwa 10% kapitału na margines i bezpieczeństwo
RESERVED_CAPITAL_PCT = 10


# =========================================================
# STATE TRACKING
# =========================================================

class SymbolState:
    """Śledzi stan każdego symbolu"""
    def __init__(self, symbol: str, config: dict):
        self.symbol = symbol
        self.config = config
        self.position_open = False
        self.position_direction = None  # "LONG" or "SHORT"
        self.entry_price = None
        self.entry_time = None
        self.allocated_capital = 0.0
        self.last_candle_color = None  # "green" or "red"
        self.waiting_for_first_change = True  # Czeka na pierwszą zmianę koloru
        self.last_signal_time = None
        
    def can_trade(self) -> bool:
        """Czy można otworzyć nową pozycję?"""
        if self.position_open:
            logger.debug(f"[{self.symbol}] Cannot trade: position already open")
            return False
        if self.waiting_for_first_change:
            logger.debug(f"[{self.symbol}] Cannot trade: waiting for first color change")
            return False
        return True
    
    def update_candle_color(self, color: str) -> bool:
        """
        Aktualizuje kolor świecy i sprawdza czy nastąpiła zmiana.
        Returns True jeśli była zmiana koloru (koniec waiting).
        """
        if self.waiting_for_first_change:
            if self.last_candle_color is None:
                # Pierwsza obserwowana świeca
                self.last_candle_color = color
                logger.info(f"[{self.symbol}] First observed candle: {color}")
                return False
            elif self.last_candle_color != color:
                # Zmiana koloru - kończymy czekanie!
                logger.info(f"[{self.symbol}] ✅ Color changed: {self.last_candle_color} → {color}. Ready to trade!")
                self.waiting_for_first_change = False
                self.last_candle_color = color
                return True
            else:
                # Ten sam kolor - nadal czekamy
                logger.debug(f"[{self.symbol}] Still {color}, waiting for change...")
                return False
        else:
            # Już tradingujemy - normalnie aktualizuj kolor
            if self.last_candle_color != color:
                logger.debug(f"[{self.symbol}] Candle color change: {self.last_candle_color} → {color}")
            self.last_candle_color = color
            return False
    
    def open_position(self, direction: str, entry_price: float, capital: float):
        """Otwiera pozycję"""
        self.position_open = True
        self.position_direction = direction
        self.entry_price = entry_price
        self.entry_time = datetime.now()
        self.allocated_capital = capital
        logger.info(f"[{self.symbol}] Position opened: {direction} @ {entry_price} (capital: {capital:.2f} USDT)")
    
    def close_position(self, exit_price: float, reason: str):
        """Zamyka pozycję"""
        if not self.position_open:
            return
        
        pnl = 0.0
        if self.position_direction == "LONG":
            pnl = (exit_price - self.entry_price) / self.entry_price * self.allocated_capital
        else:  # SHORT
            pnl = (self.entry_price - exit_price) / self.entry_price * self.allocated_capital
        
        hold_time = (datetime.now() - self.entry_time).total_seconds() / 60 if self.entry_time else 0
        
        logger.info(
            f"[{self.symbol}] Position closed: {self.position_direction} @ {exit_price} | "
            f"PnL: {pnl:+.2f} USDT ({pnl/self.allocated_capital*100:+.2f}%) | "
            f"Reason: {reason} | Hold: {hold_time:.1f}m"
        )
        
        self.position_open = False
        self.position_direction = None
        self.entry_price = None
        self.entry_time = None
        self.allocated_capital = 0.0


class MultiSymbolManager:
    """Zarządza portfolio wielu symboli"""
    
    def __init__(self):
        self.symbols = {}
        self.total_equity = 0.0
        self.exchange = None
        
        # Inicjalizacja stanów symboli
        for ccxt_symbol, config in TRADING_SYMBOLS.items():
            self.symbols[ccxt_symbol] = SymbolState(ccxt_symbol, config)
        
        # Inicjalizacja strategii Kameleon dla każdego symbolu
        self.strategies = {}
        for ccxt_symbol, config in TRADING_SYMBOLS.items():
            self.strategies[ccxt_symbol] = KameleonStrategy(
                timeframe=config['timeframe'],
                trailing_stop_pct=config['trailing_stop_pct']
            )
        
        logger.info(f"MultiSymbolManager initialized with {len(self.symbols)} symbols")
    
    def connect_exchange(self):
        """Połącz z Bybit"""
        try:
            self.exchange = create_bybit_client()
            logger.info("✅ Connected to Bybit")
            return True
        except Exception as e:
            logger.error(f"❌ Failed to connect to Bybit: {e}")
            return False
    
    def update_equity(self):
        """Aktualizuj całkowity kapitał"""
        try:
            self.total_equity = fetch_total_equity_usdt()
            logger.info(f"💰 Total equity: {self.total_equity:.2f} USDT")
            return True
        except Exception as e:
            logger.error(f"Failed to fetch equity: {e}")
            return False
    
    def calculate_allocations(self) -> Dict[str, float]:
        """
        Oblicz alokację kapitału dla każdego symbolu.
        Returns: {symbol: allocated_usdt}
        """
        allocations = {}
        available_capital = self.total_equity * (100 - RESERVED_CAPITAL_PCT) / 100
        
        for ccxt_symbol, state in self.symbols.items():
            allocated = available_capital * state.config["capital_pct"] / 100
            allocations[ccxt_symbol] = allocated
            logger.debug(f"[{state.config['symbol']}] Allocated: {allocated:.2f} USDT ({state.config['capital_pct']}%)")
        
        return allocations
    
    def check_positions(self):
        """Sprawdź otwarte pozycje na Bybit i zsynchronizuj stan"""
        try:
            positions = self.exchange.fetch_positions()
            open_positions = [p for p in positions if float(p.get('contracts', 0)) != 0]
            
            logger.info(f"📊 Open positions on Bybit: {len(open_positions)}")
            
            for pos in open_positions:
                symbol = pos.get('symbol')
                side = pos.get('side')
                size = pos.get('contracts')
                entry = pos.get('entryPrice')
                
                logger.info(f"  - {symbol}: {side} {size} @ {entry}")
                
                # Zsynchronizuj ze stanem
                for ccxt_symbol, state in self.symbols.items():
                    if state.config['symbol'] in symbol:
                        if not state.position_open:
                            logger.warning(f"⚠️ Position detected but not tracked: {symbol}. Syncing...")
                            state.position_open = True
                            state.position_direction = side
                            state.entry_price = entry
            
            return open_positions
            
        except Exception as e:
            logger.error(f"Failed to check positions: {e}")
            return []
    
    def get_current_candle_color(self, symbol: str, timeframe: str = "1h") -> Optional[str]:
        """
        Pobiera kolor ostatniej zamkniętej świecy HEIKIN-ASHI.
        Returns: "green" lub "red" lub None przy błędzie
        """
        try:
            # Pobierz więcej świec dla konwersji HA (potrzebujemy historii)
            ohlcv = self.exchange.fetch_ohlcv(symbol, timeframe, limit=50)
            if len(ohlcv) < 2:
                return None
            
            # Konwertuj na format dla strategii
            candles_data = []
            for c in ohlcv:
                candles_data.append({
                    'timestamp': c[0],
                    'open': c[1],
                    'high': c[2],
                    'low': c[3],
                    'close': c[4],
                    'volume': c[5]
                })
            
            # Użyj strategii do konwersji na Heikin-Ashi
            strategy = self.strategies.get(symbol)
            if not strategy:
                logger.error(f"No strategy found for {symbol}")
                return None
            
            # Konwertuj na HA
            ha_candles = strategy._convert_to_heikin_ashi(candles_data)
            if len(ha_candles) < 2:
                return None
            
            # Przedostatnia HA świeca = ostatnia zamknięta
            ha_candle = ha_candles[-2]
            ha_open = ha_candle['open']
            ha_close = ha_candle['close']
            
            color = "green" if ha_close >= ha_open else "red"
            logger.debug(f"[{symbol}] Last closed HA candle: {color} (HA_O:{ha_open:.6f} HA_C:{ha_close:.6f})")
            return color
            
        except Exception as e:
            logger.error(f"Failed to get HA candle color for {symbol}: {e}")
            return None
    
    def update_all_candle_colors(self):
        """Aktualizuj kolory świec dla wszystkich symboli"""
        for ccxt_symbol, state in self.symbols.items():
            color = self.get_current_candle_color(ccxt_symbol, state.config["timeframe"])
            if color:
                state.update_candle_color(color)
    
    def get_status_summary(self) -> str:
        """Zwraca podsumowanie statusu wszystkich symboli"""
        lines = [
            f"\n{'='*70}",
            f"MULTI-SYMBOL PORTFOLIO STATUS",
            f"{'='*70}",
            f"Total Equity: {self.total_equity:.2f} USDT",
            f"",
        ]
        
        for ccxt_symbol, state in self.symbols.items():
            status = "🟢 OPEN" if state.position_open else "⚪ CLOSED"
            waiting = " (⏳ waiting for color change)" if state.waiting_for_first_change else ""
            pos_info = f" | {state.position_direction} @ {state.entry_price}" if state.position_open else ""
            
            lines.append(
                f"{state.config['symbol']:15} | {status}{waiting} | "
                f"Capital: {state.allocated_capital:.2f} USDT{pos_info}"
            )
        
        lines.append(f"{'='*70}\n")
        return "\n".join(lines)
    
    def wait_for_next_candle_close(self, timeframe: str = "1h"):
        """
        Czeka do 30 sekund po zamknięciu najbliższej świecy.
        
        Dla 1h: świece zamykają się o pełnych godzinach (00:00, 01:00, 02:00...)
        Czeka do XX:00:30 (30 sekund po zamknięciu)
        """
        import time
        from datetime import datetime, timedelta
        
        now = datetime.now()
        
        if timeframe == "1h":
            # Najbliższa pełna godzina
            next_close = now.replace(minute=0, second=0, microsecond=0)
            if now.minute > 0 or now.second > 30:
                # Jeśli minęła 00:30, czekamy na następną godzinę
                next_close += timedelta(hours=1)
            
            # Dodaj 30 sekund po zamknięciu
            target_time = next_close + timedelta(seconds=30)
            
            wait_seconds = (target_time - now).total_seconds()
            
            if wait_seconds > 0:
                logger.info(f"⏰ Next 1h candle closes at {next_close.strftime('%H:%M:%S')}")
                logger.info(f"⏳ Waiting until {target_time.strftime('%H:%M:%S')} (30s after close) = {wait_seconds:.0f}s")
                time.sleep(wait_seconds)
            else:
                logger.info(f"✅ Already past candle close time, proceeding...")
    
    def analyze_and_execute_signals(self):
        """
        Analizuje strategię Kameleon dla każdego symbolu i automatycznie otwiera pozycje.
        """
        for ccxt_symbol, state in self.symbols.items():
            # Pomiń jeśli nie można tradować
            if not state.can_trade():
                continue
            
            try:
                symbol_name = state.config['symbol']
                timeframe = state.config['timeframe']
                leverage = state.config.get('leverage', 5)
                
                logger.info(f"[{symbol_name}] Analyzing {timeframe} candles...")
                
                # Pobierz świece (potrzebujemy ~100 dla EMA50 + bufor)
                candles = self.exchange.fetch_ohlcv(
                    ccxt_symbol,
                    timeframe=timeframe,
                    limit=150
                )
                
                if not candles or len(candles) < 100:
                    logger.warning(f"[{symbol_name}] Not enough candles ({len(candles)})")
                    continue
                
                # Konwertuj do formatu dla strategii
                candles_data = []
                for c in candles:
                    candles_data.append({
                        'timestamp': c[0],
                        'open': c[1],
                        'high': c[2],
                        'low': c[3],
                        'close': c[4],
                        'volume': c[5]
                    })
                
                # Analiza strategii Kameleon
                strategy = self.strategies[ccxt_symbol]
                
                # Sprawdź LONG
                long_signal = strategy.analyze(candles_data, direction="LONG")
                if long_signal and long_signal.get('signal') == 'LONG':
                    logger.info(f"[{symbol_name}] 🟢 LONG signal detected! Confidence: {long_signal.get('confidence', 0):.2f}")
                    self.open_position(ccxt_symbol, "LONG", long_signal)
                    continue
                
                # Sprawdź SHORT
                short_signal = strategy.analyze(candles_data, direction="SHORT")
                if short_signal and short_signal.get('signal') == 'SHORT':
                    logger.info(f"[{symbol_name}] 🔴 SHORT signal detected! Confidence: {short_signal.get('confidence', 0):.2f}")
                    self.open_position(ccxt_symbol, "SHORT", short_signal)
                    continue
                
                logger.debug(f"[{symbol_name}] No signal")
                
            except Exception as e:
                logger.error(f"[{symbol_name}] Error analyzing strategy: {e}", exc_info=True)
    
    def open_position(self, ccxt_symbol: str, direction: str, signal: dict):
        """
        Otwiera pozycję na Bybit zgodnie z sygnałem strategii.
        """
        state = self.symbols[ccxt_symbol]
        symbol_name = state.config['symbol']
        leverage = state.config.get('leverage', 5)
        trailing_pct = state.config.get('trailing_stop_pct', 0.5)
        
        try:
            # Parametry wejścia ze strategii
            entry_price = signal.get('entry_price')
            stop_loss = signal.get('stop_loss')
            take_profit = signal.get('take_profit')
            
            if not entry_price or not stop_loss:
                logger.error(f"[{symbol_name}] Missing entry_price or stop_loss in signal")
                return
            
            # Oblicz wielkość pozycji
            capital = state.allocated_capital
            position_value = capital * leverage
            amount = position_value / entry_price
            
            # Zaokrąglij do odpowiedniej precyzji
            if "BONK" in ccxt_symbol:
                amount = round(amount, 0)
            elif "BOBBOB" in ccxt_symbol:
                amount = round(amount, 1)
            else:
                amount = round(amount, 2)
            
            logger.info(f"[{symbol_name}] Opening {direction} position:")
            logger.info(f"   Entry: ${entry_price:.4f}")
            logger.info(f"   Size: {amount}")
            logger.info(f"   Capital: {capital:.2f} USDT (Leverage: {leverage}x)")
            logger.info(f"   Stop Loss: ${stop_loss:.4f}")
            if take_profit:
                logger.info(f"   Take Profit: ${take_profit:.4f}")
            
            # Ustaw dźwignię
            try:
                self.exchange.set_leverage(leverage, ccxt_symbol)
                logger.info(f"   ✅ Leverage set to {leverage}x")
            except Exception as e:
                if "not modified" in str(e):
                    logger.info(f"   ✅ Leverage already at {leverage}x")
                else:
                    raise
            
            # Otwórz pozycję market order
            side = 'buy' if direction == 'LONG' else 'sell'
            order = self.exchange.create_market_order(
                symbol=ccxt_symbol,
                side=side,
                amount=amount,
            )
            
            logger.info(f"   ✅ Position opened! Order ID: {order['id']}")
            
            # Aktualizuj stan
            state.open_position(direction, entry_price, capital)
            
            # Ustaw natywny Bybit trailing stop (działa server-side!)
            if state.config.get('use_bybit_trailing_stop'):
                logger.info(f"   🎯 Setting Bybit native trailing stop: {trailing_pct}%")
                success = set_bybit_trailing_stop(
                    self.exchange,
                    symbol_name,
                    direction,
                    trailing_pct
                )
                if success:
                    logger.info(f"   ✅ Bybit trailing stop activated")
                else:
                    logger.warning(f"   ⚠️  Trailing stop setup failed, but position is open")
            
            logger.info(f"[{symbol_name}] 🚀 {direction} POSITION ACTIVE")
            
        except Exception as e:
            logger.error(f"[{symbol_name}] Failed to open position: {e}", exc_info=True)
    
    def run_monitoring_loop(self, check_interval_seconds: int = 60):
        """
        Główna pętla monitoringu zsynchronizowana z zamknięciami świec 1h.
        Sprawdza pozycje 30s po każdym zamknięciu świecy 1h.
        """
        logger.info("🚀 Starting multi-symbol monitoring loop...")
        logger.info("📅 Monitoring synchronized with 1h candle closes (checks at XX:00:30)")
        
        # Połączenie z Bybit
        if not self.connect_exchange():
            logger.error("Cannot start without exchange connection!")
            return
        
        # Aktualizacja equity
        self.update_equity()
        
        # Obliczenie alokacji
        allocations = self.calculate_allocations()
        for ccxt_symbol, allocated in allocations.items():
            self.symbols[ccxt_symbol].allocated_capital = allocated
        
        # Sprawdzenie istniejących pozycji
        self.check_positions()
        
        # Czekaj na najbliższe zamknięcie świecy przed rozpoczęciem
        logger.info("\n⏰ Synchronizing with next 1h candle close...")
        self.wait_for_next_candle_close(timeframe="1h")
        
        # Aktualizacja kolorów świec (początkowa obserwacja po zamknięciu)
        logger.info("\n📊 Fetching closed 1h candles...")
        self.update_all_candle_colors()
        
        # Status początkowy
        logger.info(self.get_status_summary())
        
        logger.info(
            f"⏳ Waiting for first color change on each symbol before starting trading...\n"
            f"   This ensures we don't enter mid-trend."
        )
        
        # Główna pętla - wykonuje się co godzinę o XX:00:30
        iteration = 0
        while True:
            iteration += 1
            
            # Czekaj na następne zamknięcie świecy 1h
            if iteration > 1:  # Nie czekaj w pierwszej iteracji (już czekaliśmy przed pętlą)
                self.wait_for_next_candle_close(timeframe="1h")
            
            logger.info(f"\n{'='*70}")
            logger.info(f"MONITORING ITERATION #{iteration} @ {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            logger.info(f"{'='*70}")
            
            try:
                # 1. Aktualizuj equity co 10 iteracji
                if iteration % 10 == 0:
                    self.update_equity()
                    allocations = self.calculate_allocations()
                    for ccxt_symbol, allocated in allocations.items():
                        self.symbols[ccxt_symbol].allocated_capital = allocated
                
                # 2. Sprawdź pozycje
                self.check_positions()
                
                # 3. Aktualizuj kolory świec (30s po zamknięciu - świeże dane)
                logger.info("📊 Fetching latest closed 1h candles...")
                self.update_all_candle_colors()
                
                # 4. Status
                logger.info(self.get_status_summary())
                
                # 5. Informacje o gotowości do tradingu
                ready_symbols = [s.config['symbol'] for s in self.symbols.values() if not s.waiting_for_first_change]
                waiting_symbols = [s.config['symbol'] for s in self.symbols.values() if s.waiting_for_first_change]
                
                if ready_symbols:
                    logger.info(f"✅ Ready to trade: {', '.join(ready_symbols)}")
                if waiting_symbols:
                    logger.info(f"⏳ Waiting for color change: {', '.join(waiting_symbols)}")
                
                # 6. AUTOMATYCZNA ANALIZA STRATEGII KAMELEON (bez TradingView)
                logger.info("\n🔍 Analyzing Kameleon strategy signals...")
                self.analyze_and_execute_signals()
                
            except Exception as e:
                logger.error(f"Error in monitoring loop: {e}", exc_info=True)


# =========================================================
# ZASADY AWARYJNE - RECONNECTION LOGIC
# =========================================================

def check_internet_connection(exchange) -> bool:
    """Sprawdza połączenie z internetem przez ping do Bybit"""
    try:
        exchange.fetch_ticker("BTCUSDT")
        return True
    except Exception as e:
        logger.warning(f"Internet connection check failed: {e}")
        return False


def reconnect_with_backoff(manager: MultiSymbolManager, max_retries: int = 5) -> bool:
    """
    Próbuje ponownie połączyć z Bybit z exponential backoff.
    
    Returns:
        True jeśli udało się połączyć, False po wyczerpaniu prób
    """
    backoff_base = 5  # sekundy
    
    for attempt in range(1, max_retries + 1):
        logger.warning(f"🔄 Reconnection attempt {attempt}/{max_retries}...")
        
        if manager.connect_exchange():
            logger.info(f"✅ Reconnected successfully on attempt {attempt}")
            # Po reconnection zsynchronizuj stan pozycji
            manager.check_positions()
            return True
        
        if attempt < max_retries:
            wait_time = backoff_base * (2 ** (attempt - 1))
            logger.warning(f"⏳ Waiting {wait_time}s before retry...")
            time.sleep(wait_time)
    
    logger.error(f"❌ Failed to reconnect after {max_retries} attempts")
    return False


# =========================================================
# ENTRY POINT
# =========================================================

if __name__ == "__main__":
    logger.info("="*70)
    logger.info("MULTI-SYMBOL TRADING SYSTEM - LIVE MONITORING")
    logger.info("="*70)
    logger.info(f"Trading symbols: {', '.join([cfg['symbol'] for cfg in TRADING_SYMBOLS.values()])}")
    logger.info(f"Capital allocation: {', '.join([f'{cfg['symbol']}={cfg['capital_pct']}%' for cfg in TRADING_SYMBOLS.values()])}")
    logger.info(f"Reserved capital: {RESERVED_CAPITAL_PCT}%")
    logger.info(f"Strategy: Kameleon (30% body entry, adaptive trailing stop)")
    logger.info("="*70)
    logger.info("")
    
    logger.info("⚠️  IMPORTANT: Waiting for first color change on each symbol before trading.")
    logger.info("   This prevents entering mid-trend and ensures we start fresh.")
    logger.info("")
    
    manager = MultiSymbolManager()
    
    try:
        manager.run_monitoring_loop(check_interval_seconds=60)
    except KeyboardInterrupt:
        logger.info("\n\n🛑 Manual stop requested. Shutting down...")
        logger.info("Note: Open positions remain active on Bybit. Monitor them manually or restart bot.")
    except Exception as e:
        logger.error(f"Fatal error in main loop: {e}", exc_info=True)
        logger.info("🔄 Attempting emergency reconnection...")
        if reconnect_with_backoff(manager):
            logger.info("✅ Reconnected. Restarting monitoring...")
            manager.run_monitoring_loop()
        else:
            logger.error("❌ Could not reconnect. Manual intervention required.")
