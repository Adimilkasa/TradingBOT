"""
Multi-Symbol Trading Manager
Zarządza równoległym tradingiem na wielu kryptowalutach z alokacją kapitału.
AUTOMATYCZNA STRATEGIA KAMELEON - nie wymaga TradingView.
"""
import logging
import time
from typing import Dict, List, Optional
from datetime import datetime

from logging_config import setup_logging, setup_market_commentary_logger
setup_logging()
logger = logging.getLogger("multi_symbol")

# Market commentary logger (human-readable, osobny plik)
commentary_logger = setup_market_commentary_logger()

from account_info import create_bybit_client, fetch_total_equity_usdt
from strategies.kameleon import KameleonStrategy
from strategies.kameleon_xrp_scalping import KameleonXRPScalping
from strategies.kameleon_commentary import generate_detailed_commentary
from bybit_trailing_stop import set_bybit_trailing_stop

# =========================================================
# KONFIGURACJA TRADING PORTFOLIO
# =========================================================

TRADING_SYMBOLS = {
    "SOL/USDT:USDT": {
        "symbol": "SOLUSDT",
        "capital_pct": 25,  # 25% kapitału
        "max_positions": 1,  # Jedna pozycja na raz
        "strategy": "kameleon",
        "timeframe": "15m",
        "leverage": 10,  # ✅ Dźwignia 10x (przetestowana)
        "use_bybit_trailing_stop": True,  # ✅ Natywny Bybit trailing stop (działa bez bota!)
        "trailing_stop_pct": 0.5,  # 0.5% trailing stop
        "entry_threshold": 0.1,  # 10% korpusu
            "close_on_opposite_candle": True,  # Zamykaj na przeciwnym kolorze świecy
    },
    "1000BONK/USDT:USDT": {
        "symbol": "1000BONKUSDT",
        "capital_pct": 25,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "15m",
        "leverage": 8,  # ✅ Dźwignia 8x (przetestowana)
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
            "close_on_opposite_candle": True,
    },
    "BOBBOB/USDT:USDT": {
        "symbol": "BOBBOBUSDT",
        "capital_pct": 25,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "15m",
        "leverage": 5,  # ✅ Dźwignia 5x (przetestowana)
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "entry_threshold": 0.1,  # 10% korpusu (najlepsze w testach 15m)
            "close_on_opposite_candle": True,
    },
    "XRP/USDT:USDT": {
        "symbol": "XRPUSDT",
        "capital_pct": 25,  # 25% kapitału
        "max_positions": 1,
        "strategy": "kameleon_xrp_scalping",
        "timeframe": "5m",  # 5 minut - krótkie zagrania
        "leverage": 20,  # dźwignia 20x (zgodnie z dyspozycją)
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.3,  # 0.3% trailing (ciaśniejszy niż 1h)
        "take_profit_pct": 2.0,  # 2% take profit (1:2 R:R)
        "max_hold_minutes": 60,  # Max 60 minut na pozycji
            "close_on_opposite_candle": True,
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
        logger.debug(
            f"[{self.symbol}] Candle color update: new={color}, last={self.last_candle_color}, waiting={self.waiting_for_first_change}"
        )
        if self.waiting_for_first_change:
            if self.last_candle_color is None:
                # Pierwsza obserwowana świeca
                self.last_candle_color = color
                logger.info(f"[{self.symbol}] First observed candle after restart: {color}")
                return False
            elif self.last_candle_color != color:
                # Zmiana koloru - kończymy czekanie!
                logger.info(f"[{self.symbol}] ✅ Color changed: {self.last_candle_color} → {color}. Ready to trade!")
                self.waiting_for_first_change = False
                self.last_candle_color = color
                return True
            else:
                # Ten sam kolor - nadal czekamy
                logger.debug(f"[{self.symbol}] Still {color}, waiting for first change...")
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
            if config['strategy'] == 'kameleon_xrp_scalping':
                # XRP scalping - specjalna strategia z take profit
                self.strategies[ccxt_symbol] = KameleonXRPScalping(
                    timeframe=config['timeframe'],
                    trailing_stop_pct=config['trailing_stop_pct']
                )
            else:
                # Standard Kameleon strategy
                self.strategies[ccxt_symbol] = KameleonStrategy(
                    timeframe=config['timeframe'],
                    trailing_stop_pct=config['trailing_stop_pct'],
                    entry_threshold=config.get('entry_threshold', 0.1)
                )
        
        logger.info(f"MultiSymbolManager initialized with {len(self.symbols)} symbols")
        # Automatyczna synchronizacja pozycji z giełdą przy starcie
        self.connect_exchange()
        self.check_positions()
    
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
            # Loguj pełną listę pozycji z Bybit
            for pos in open_positions:
                symbol = pos.get('symbol')
                side = pos.get('side')
                size = pos.get('contracts')
                entry = pos.get('entryPrice')
                logger.info(f"  - Bybit: {symbol}: {side} {size} @ {entry}")
                # Zsynchronizuj ze stanem
                matched = False
                for ccxt_symbol, state in self.symbols.items():
                    # Poprawne mapowanie: sprawdź czy symbol z Bybit pasuje do config['symbol'] lub uproszczonej nazwy
                    bybit_symbol = symbol.replace('USDT:USDT','USDT').replace('/','').replace('1000BONK','BONK')
                    local_symbol = state.config['symbol'].replace('USDT','').replace('1000BONK','BONK')
                    if bybit_symbol.startswith(local_symbol):
                        matched = True
                        if not state.position_open:
                            logger.warning(f"⚠️ Position detected but not tracked: {symbol}. Syncing...")
                            state.position_open = True
                            state.position_direction = side
                            state.entry_price = entry
                if not matched:
                    logger.warning(f"❓ Bybit position {symbol} not mapped to any local symbol!")
            # Loguj stan lokalny po synchronizacji
            logger.info("📋 Local bot position states after sync:")
            for ccxt_symbol, state in self.symbols.items():
                logger.info(f"  - Bot: {ccxt_symbol} | open={state.position_open} | dir={state.position_direction} | entry={state.entry_price}")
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
        """Aktualizuj kolory świec dla wszystkich symboli i analizuj od razu po zmianie"""
        symbols_with_color_change = []
        
        for ccxt_symbol, state in self.symbols.items():
            color = self.get_current_candle_color(ccxt_symbol, state.config["timeframe"])
            if color:
                color_changed = state.update_candle_color(color)
                if color_changed:
                    # Zmiana koloru - dodaj do listy do natychmiastowej analizy
                    symbols_with_color_change.append(ccxt_symbol)
        
        # Jeśli były zmiany koloru, natychmiast analizuj te symbole
        if symbols_with_color_change:
            logger.info(f"\n🎯 Color change detected! Analyzing immediately: {', '.join([self.symbols[s].config['symbol'] for s in symbols_with_color_change])}")
            self._analyze_specific_symbols(symbols_with_color_change)
    
    def _analyze_specific_symbols(self, symbols_to_analyze: list):
        """Analizuje tylko określone symbole z priorytetem według siły sygnału"""
        import time
        
        # Lista sygnałów do wykonania: (ccxt_symbol, direction, signal_data, body_pct, symbol_name)
        pending_signals = []
        
        # Krok 1: Zbierz wszystkie sygnały (i generuj komentarze dla wszystkich symboli)
        for ccxt_symbol in symbols_to_analyze:
            state = self.symbols[ccxt_symbol]
            symbol_name = state.config['symbol']
            can_open_position = state.can_trade()  # Zapisz raz, użyj wielokrotnie
            
            try:
                timeframe = state.config['timeframe']
                logger.info(f"[{symbol_name}] Analyzing {timeframe} candles...")
                
                # Pobierz 150 świec dla analizy
                candles = self.exchange.fetch_ohlcv(ccxt_symbol, timeframe, limit=150)
                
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
                candles_dict = {timeframe: candles_data}
                strategic_context = {}
                
                # Zmienna na sygnały (użyjemy później do komentarza)
                long_signal = None
                short_signal = None
                signal_detected = False  # Flaga czy wykryto sygnał handlowy
                
                # Sprawdź LONG (tylko jeśli można otworzyć pozycję)
                if can_open_position:
                    long_signal = strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                    if long_signal and long_signal.get('should_trade') and long_signal.get('direction') == 'LONG':
                        # Oblicz body % z ostatniej świecy dla priorytetu
                        last_candle = candles_data[-1]
                        body = abs(last_candle['close'] - last_candle['open'])
                        full = last_candle['high'] - last_candle['low']
                        body_pct = (body / full * 100) if full > 0 else 0
                        
                        pending_signals.append({
                            'ccxt_symbol': ccxt_symbol,
                            'symbol_name': symbol_name,
                            'direction': 'LONG',
                            'signal_data': long_signal,
                            'body_pct': body_pct,
                            'confidence': long_signal.get('confidence', 0)
                        })
                        logger.info(f"[{symbol_name}] 🟢 LONG signal detected! Body: {body_pct:.1f}%, Confidence: {long_signal.get('confidence', 0):.2f}")
                        signal_detected = True
                
                # Sprawdź SHORT (tylko jeśli nie ma LONG i można otworzyć pozycję)
                if can_open_position and not signal_detected:
                    short_signal = strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                    if short_signal and short_signal.get('should_trade') and short_signal.get('direction') == 'SHORT':
                        # Oblicz body % z ostatniej świecy dla priorytetu
                        last_candle = candles_data[-1]
                        body = abs(last_candle['close'] - last_candle['open'])
                        full = last_candle['high'] - last_candle['low']
                        body_pct = (body / full * 100) if full > 0 else 0
                        
                        pending_signals.append({
                            'ccxt_symbol': ccxt_symbol,
                            'symbol_name': symbol_name,
                            'direction': 'SHORT',
                            'signal_data': short_signal,
                            'body_pct': body_pct,
                            'confidence': short_signal.get('confidence', 0)
                        })
                        logger.info(f"[{symbol_name}] 🔴 SHORT signal detected! Body: {body_pct:.1f}%, Confidence: {short_signal.get('confidence', 0):.2f}")
                        signal_detected = True
                
                # Jeśli nie wykryto sygnału - generuj komentarz (dla wszystkich, nawet waiting_for_first_change)
                if not signal_detected:
                    logger.debug(f"[{symbol_name}] No signal")
                
                # === MARKET COMMENTARY - Delayed (1 min dla 1h, 30s dla 5m) ===
                delay_seconds = 60 if timeframe == "1h" else 30
                logger.info(f"[{symbol_name}] ⏳ Commentary will appear in {delay_seconds}s...")
                time.sleep(delay_seconds)
                
                # Generate commentary (dla symbolu bez sygnału)
                try:
                    # Przeanalizuj oba kierunki i wybierz ten z wyższym progress
                    long_result = long_signal if long_signal else strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                    short_result = short_signal if short_signal else strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                    
                    long_passed = len(long_result.get('filters_passed', [])) if long_result else 0
                    short_passed = len(short_result.get('filters_passed', [])) if short_result else 0
                    
                    if long_passed >= short_passed:
                        analysis_direction = "LONG"
                        signal_result = long_result
                    else:
                        analysis_direction = "SHORT"
                        signal_result = short_result
                    
                    # Konwertuj HA i oblicz EMA50
                    ha_candles = strategy._convert_to_heikin_ashi(candles_data)
                    ema50 = strategy.calculate_indicator(candles_data, "ema", period=strategy.ema50_period)
                    
                    if ha_candles and ema50 and len(ema50) >= 2:
                        current_price = candles_data[-1]['close']
                        current_ema50 = ema50[-1]
                        trend_state = strategy._detect_trend(ha_candles, ema50, current_price, current_ema50)
                        
                        # Generate commentary
                        commentary = generate_detailed_commentary(
                            symbol=symbol_name,
                            timeframe=timeframe,
                            direction=analysis_direction,
                            ha_candles=ha_candles,
                            ema50=ema50,
                            trend_state=trend_state,
                            signal_result=signal_result,
                            trailing_stop_pct=strategy.trailing_stop_pct,
                            waiting_for_first_change=state.waiting_for_first_change
                        )
                        
                        # Log do osobnego pliku
                        commentary_logger.info(commentary)
                        logger.info(f"[{symbol_name}] ✅ Commentary generated")
                except Exception as comm_err:
                    logger.error(f"[{symbol_name}] Failed to generate commentary: {comm_err}")
                
            except Exception as e:
                logger.error(f"[{symbol_name}] Error analyzing strategy: {e}", exc_info=True)
        
        # Krok 2: Jeśli są sygnały, sortuj według body % (najsilniejszy pierwszy)
        if pending_signals:
            pending_signals.sort(key=lambda x: x['body_pct'], reverse=True)
            
            logger.info(f"\n{'='*70}")
            logger.info(f"📊 PRIORITY ORDER (by signal strength):")
            for i, sig in enumerate(pending_signals, 1):
                logger.info(f"  #{i} {sig['symbol_name']} {sig['direction']} - Body: {sig['body_pct']:.1f}%, Confidence: {sig['confidence']:.2f}")
            logger.info(f"{'='*70}\n")
            
            # Krok 3: Wykonaj zlecenia sekwencyjnie z 7s delay
            for i, sig in enumerate(pending_signals):
                if i > 0:
                    logger.info(f"⏳ Waiting 7 seconds before next order...")
                    time.sleep(7)
                
                logger.info(f"[{sig['symbol_name']}] 🚀 Executing {sig['direction']} position (Priority #{i+1})")
                self.open_position(sig['ccxt_symbol'], sig['direction'], sig['signal_data'])
    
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
        Czeka kilka sekund po zamknięciu najbliższej świecy aby dane były świeże.
        
        Dla 1h: świece zamykają się o pełnych godzinach → czeka 30s po zamknięciu
        Dla 5m: świece zamykają się co 5 minut → czeka 5s po zamknięciu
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
        
        elif timeframe == "5m":
            # Najbliższe zamknięcie 5m świecy (00, 05, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55)
            current_minute = now.minute
            minutes_to_next_close = 5 - (current_minute % 5)
            
            next_close = now.replace(second=0, microsecond=0)
            if minutes_to_next_close < 5:  # Nie jesteśmy dokładnie na zamknięciu
                next_close += timedelta(minutes=minutes_to_next_close)
            
            # Jeśli już minęło 5s po zamknięciu, czekamy na następne
            if now.second > 5 and minutes_to_next_close == 5:
                next_close += timedelta(minutes=5)
            
            # Dodaj 5 sekund po zamknięciu (szybsze dane dla 5m)
            target_time = next_close + timedelta(seconds=5)
            
            wait_seconds = (target_time - now).total_seconds()
            
            if wait_seconds > 0:
                logger.info(f"⏰ Next 5m candle closes at {next_close.strftime('%H:%M:%S')}")
                logger.info(f"⏳ Waiting until {target_time.strftime('%H:%M:%S')} (5s after close) = {wait_seconds:.0f}s")
                time.sleep(wait_seconds)
            else:
                logger.info(f"✅ Already past candle close time, proceeding...")
    
    def analyze_and_execute_signals(self):
        """
        Analizuje strategię Kameleon dla każdego symbolu i automatycznie otwiera pozycje.
        Używa priorytetyzacji według siły sygnału (body %).
        """
        import time
        
        # Lista sygnałów do wykonania
        pending_signals = []
        
        # Krok 1: Zbierz wszystkie sygnały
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
                candles_dict = {timeframe: candles_data}
                strategic_context = {}
                
                # Sprawdź LONG
                long_signal = strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                if long_signal and long_signal.get('should_trade') and long_signal.get('direction') == 'LONG':
                    # Oblicz body % z ostatniej świecy dla priorytetu
                    last_candle = candles_data[-1]
                    body = abs(last_candle['close'] - last_candle['open'])
                    full = last_candle['high'] - last_candle['low']
                    body_pct = (body / full * 100) if full > 0 else 0
                    
                    pending_signals.append({
                        'ccxt_symbol': ccxt_symbol,
                        'symbol_name': symbol_name,
                        'direction': 'LONG',
                        'signal_data': long_signal,
                        'body_pct': body_pct,
                        'confidence': long_signal.get('confidence', 0)
                    })
                    logger.info(f"[{symbol_name}] 🟢 LONG signal detected! Body: {body_pct:.1f}%, Confidence: {long_signal.get('confidence', 0):.2f}")
                    continue
                
                # Sprawdź SHORT
                short_signal = strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                if short_signal and short_signal.get('should_trade') and short_signal.get('direction') == 'SHORT':
                    # Oblicz body % z ostatniej świecy dla priorytetu
                    last_candle = candles_data[-1]
                    body = abs(last_candle['close'] - last_candle['open'])
                    full = last_candle['high'] - last_candle['low']
                    body_pct = (body / full * 100) if full > 0 else 0
                    
                    pending_signals.append({
                        'ccxt_symbol': ccxt_symbol,
                        'symbol_name': symbol_name,
                        'direction': 'SHORT',
                        'signal_data': short_signal,
                        'body_pct': body_pct,
                        'confidence': short_signal.get('confidence', 0)
                    })
                    logger.info(f"[{symbol_name}] 🔴 SHORT signal detected! Body: {body_pct:.1f}%, Confidence: {short_signal.get('confidence', 0):.2f}")
                    continue
                
                logger.debug(f"[{symbol_name}] No signal")
                
                # === MARKET COMMENTARY - Delayed (1 min dla 1h, 30s dla 5m) ===
                delay_seconds = 60 if timeframe == "1h" else 30
                logger.info(f"[{symbol_name}] ⏳ Commentary will appear in {delay_seconds}s...")
                time.sleep(delay_seconds)
                
                # Generate commentary (dla symbolu bez sygnału)
                try:
                    # Przeanalizuj oba kierunki i wybierz ten z wyższym progress
                    long_result = long_signal if long_signal else strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                    short_result = short_signal if short_signal else strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                    
                    long_passed = len(long_result.get('filters_passed', [])) if long_result else 0
                    short_passed = len(short_result.get('filters_passed', [])) if short_result else 0
                    
                    if long_passed >= short_passed:
                        analysis_direction = "LONG"
                        signal_result = long_result
                    else:
                        analysis_direction = "SHORT"
                        signal_result = short_result
                    
                    # Konwertuj HA i oblicz EMA50
                    ha_candles = strategy._convert_to_heikin_ashi(candles_data)
                    ema50 = strategy.calculate_indicator(candles_data, "ema", period=strategy.ema50_period)
                    
                    if ha_candles and ema50 and len(ema50) >= 2:
                        current_price = candles_data[-1]['close']
                        current_ema50 = ema50[-1]
                        trend_state = strategy._detect_trend(ha_candles, ema50, current_price, current_ema50)
                        
                        # Generate commentary
                        commentary = generate_detailed_commentary(
                            symbol=symbol_name,
                            timeframe=timeframe,
                            direction=analysis_direction,
                            ha_candles=ha_candles,
                            ema50=ema50,
                            trend_state=trend_state,
                            signal_result=signal_result,
                            trailing_stop_pct=strategy.trailing_stop_pct,
                            waiting_for_first_change=state.waiting_for_first_change
                        )
                        
                        # Log do osobnego pliku
                        commentary_logger.info(commentary)
                        logger.info(f"[{symbol_name}] ✅ Commentary generated")
                except Exception as comm_err:
                    logger.error(f"[{symbol_name}] Failed to generate commentary: {comm_err}")
                
            except Exception as e:
                logger.error(f"[{symbol_name}] Error analyzing strategy: {e}", exc_info=True)
        
        # Krok 2: Jeśli są sygnały, sortuj według body % (najsilniejszy pierwszy)
        if pending_signals:
            pending_signals.sort(key=lambda x: x['body_pct'], reverse=True)
            
            logger.info(f"\n{'='*70}")
            logger.info(f"📊 PRIORITY ORDER (by signal strength):")
            for i, sig in enumerate(pending_signals, 1):
                logger.info(f"  #{i} {sig['symbol_name']} {sig['direction']} - Body: {sig['body_pct']:.1f}%, Confidence: {sig['confidence']:.2f}")
            logger.info(f"{'='*70}\n")
            
            # Krok 3: Wykonaj zlecenia sekwencyjnie z 7s delay
            for i, sig in enumerate(pending_signals):
                if i > 0:
                    logger.info(f"⏳ Waiting 7 seconds before next order...")
                    time.sleep(7)
                
                logger.info(f"[{sig['symbol_name']}] 🚀 Executing {sig['direction']} position (Priority #{i+1})")
                self.open_position(sig['ccxt_symbol'], sig['direction'], sig['signal_data'])
    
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
        Czeka kilka sekund po zamknięciu najbliższej świecy aby dane były świeże.
        
        Dla 1h: świece zamykają się o pełnych godzinach → czeka 30s po zamknięciu
        Dla 5m: świece zamykają się co 5 minut → czeka 5s po zamknięciu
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
        
        elif timeframe == "5m":
            # Najbliższe zamknięcie 5m świecy (00, 05, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55)
            current_minute = now.minute
            minutes_to_next_close = 5 - (current_minute % 5)
            
            next_close = now.replace(second=0, microsecond=0)
            if minutes_to_next_close < 5:  # Nie jesteśmy dokładnie na zamknięciu
                next_close += timedelta(minutes=minutes_to_next_close)
            
            # Jeśli już minęło 5s po zamknięciu, czekamy na następne
            if now.second > 5 and minutes_to_next_close == 5:
                next_close += timedelta(minutes=5)
            
            # Dodaj 5 sekund po zamknięciu (szybsze dane dla 5m)
            target_time = next_close + timedelta(seconds=5)
            
            wait_seconds = (target_time - now).total_seconds()
            
            if wait_seconds > 0:
                logger.info(f"⏰ Next 5m candle closes at {next_close.strftime('%H:%M:%S')}")
                logger.info(f"⏳ Waiting until {target_time.strftime('%H:%M:%S')} (5s after close) = {wait_seconds:.0f}s")
                time.sleep(wait_seconds)
            else:
                logger.info(f"✅ Already past candle close time, proceeding...")
    
    def analyze_and_execute_signals(self):
        """
        Analizuje strategię Kameleon dla każdego symbolu i automatycznie otwiera pozycje.
        Używa priorytetyzacji według siły sygnału (body %).
        """
        import time
        
        # Lista sygnałów do wykonania
        pending_signals = []
        
        # Krok 1: Zbierz wszystkie sygnały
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
                candles_dict = {timeframe: candles_data}
                strategic_context = {}
                
                # Sprawdź LONG
                long_signal = strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                if long_signal and long_signal.get('should_trade') and long_signal.get('direction') == 'LONG':
                    # Oblicz body % z ostatniej świecy dla priorytetu
                    last_candle = candles_data[-1]
                    body = abs(last_candle['close'] - last_candle['open'])
                    full = last_candle['high'] - last_candle['low']
                    body_pct = (body / full * 100) if full > 0 else 0
                    
                    pending_signals.append({
                        'ccxt_symbol': ccxt_symbol,
                        'symbol_name': symbol_name,
                        'direction': 'LONG',
                        'signal_data': long_signal,
                        'body_pct': body_pct,
                        'confidence': long_signal.get('confidence', 0)
                    })
                    logger.info(f"[{symbol_name}] 🟢 LONG signal detected! Body: {body_pct:.1f}%, Confidence: {long_signal.get('confidence', 0):.2f}")
                    continue
                
                # Sprawdź SHORT
                short_signal = strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                if short_signal and short_signal.get('should_trade') and short_signal.get('direction') == 'SHORT':
                    # Oblicz body % z ostatniej świecy dla priorytetu
                    last_candle = candles_data[-1]
                    body = abs(last_candle['close'] - last_candle['open'])
                    full = last_candle['high'] - last_candle['low']
                    body_pct = (body / full * 100) if full > 0 else 0
                    
                    pending_signals.append({
                        'ccxt_symbol': ccxt_symbol,
                        'symbol_name': symbol_name,
                        'direction': 'SHORT',
                        'signal_data': short_signal,
                        'body_pct': body_pct,
                        'confidence': short_signal.get('confidence', 0)
                    })
                    logger.info(f"[{symbol_name}] 🔴 SHORT signal detected! Body: {body_pct:.1f}%, Confidence: {short_signal.get('confidence', 0):.2f}")
                    continue
                
                logger.debug(f"[{symbol_name}] No signal")
                
                # === MARKET COMMENTARY - Delayed (1 min dla 1h, 30s dla 5m) ===
                delay_seconds = 60 if timeframe == "1h" else 30
                logger.info(f"[{symbol_name}] ⏳ Commentary will appear in {delay_seconds}s...")
                time.sleep(delay_seconds)
                
                # Generate commentary (dla symbolu bez sygnału)
                try:
                    # Przeanalizuj oba kierunki i wybierz ten z wyższym progress
                    long_result = long_signal if long_signal else strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                    short_result = short_signal if short_signal else strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                    
                    long_passed = len(long_result.get('filters_passed', [])) if long_result else 0
                    short_passed = len(short_result.get('filters_passed', [])) if short_result else 0
                    
                    if long_passed >= short_passed:
                        analysis_direction = "LONG"
                        signal_result = long_result
                    else:
                        analysis_direction = "SHORT"
                        signal_result = short_result
                    
                    # Konwertuj HA i oblicz EMA50
                    ha_candles = strategy._convert_to_heikin_ashi(candles_data)
                    ema50 = strategy.calculate_indicator(candles_data, "ema", period=strategy.ema50_period)
                    
                    if ha_candles and ema50 and len(ema50) >= 2:
                        current_price = candles_data[-1]['close']
                        current_ema50 = ema50[-1]
                        trend_state = strategy._detect_trend(ha_candles, ema50, current_price, current_ema50)
                        
                        # Generate commentary
                        commentary = generate_detailed_commentary(
                            symbol=symbol_name,
                            timeframe=timeframe,
                            direction=analysis_direction,
                            ha_candles=ha_candles,
                            ema50=ema50,
                            trend_state=trend_state,
                            signal_result=signal_result,
                            trailing_stop_pct=strategy.trailing_stop_pct,
                            waiting_for_first_change=state.waiting_for_first_change
                        )
                        
                        # Log do osobnego pliku
                        commentary_logger.info(commentary)
                        logger.info(f"[{symbol_name}] ✅ Commentary generated")
                except Exception as comm_err:
                    logger.error(f"[{symbol_name}] Failed to generate commentary: {comm_err}")
                
            except Exception as e:
                logger.error(f"[{symbol_name}] Error analyzing strategy: {e}", exc_info=True)
        
        # Krok 2: Jeśli są sygnały, sortuj według body % (najsilniejszy pierwszy)
        if pending_signals:
            pending_signals.sort(key=lambda x: x['body_pct'], reverse=True)
            
            logger.info(f"\n{'='*70}")
            logger.info(f"📊 PRIORITY ORDER (by signal strength):")
            for i, sig in enumerate(pending_signals, 1):
                logger.info(f"  #{i} {sig['symbol_name']} {sig['direction']} - Body: {sig['body_pct']:.1f}%, Confidence: {sig['confidence']:.2f}")
            logger.info(f"{'='*70}\n")
            
            # Krok 3: Wykonaj zlecenia sekwencyjnie z 7s delay
            for i, sig in enumerate(pending_signals):
                if i > 0:
                    logger.info(f"⏳ Waiting 7 seconds before next order...")
                    time.sleep(7)
                
                logger.info(f"[{sig['symbol_name']}] 🚀 Executing {sig['direction']} position (Priority #{i+1})")
                self.open_position(sig['ccxt_symbol'], sig['direction'], sig['signal_data'])
    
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
        Czeka kilka sekund po zamknięciu najbliższej świecy aby dane były świeże.
        
        Dla 1h: świece zamykają się o pełnych godzinach → czeka 30s po zamknięciu
        Dla 5m: świece zamykają się co 5 minut → czeka 5s po zamknięciu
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
        
        elif timeframe == "5m":
            # Najbliższe zamknięcie 5m świecy (00, 05, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55)
            current_minute = now.minute
            minutes_to_next_close = 5 - (current_minute % 5)
            
            next_close = now.replace(second=0, microsecond=0)
            if minutes_to_next_close < 5:  # Nie jesteśmy dokładnie na zamknięciu
                next_close += timedelta(minutes=minutes_to_next_close)
            
            # Jeśli już minęło 5s po zamknięciu, czekamy na następne
            if now.second > 5 and minutes_to_next_close == 5:
                next_close += timedelta(minutes=5)
            
            # Dodaj 5 sekund po zamknięciu (szybsze dane dla 5m)
            target_time = next_close + timedelta(seconds=5)
            
            wait_seconds = (target_time - now).total_seconds()
            
            if wait_seconds > 0:
                logger.info(f"⏰ Next 5m candle closes at {next_close.strftime('%H:%M:%S')}")
                logger.info(f"⏳ Waiting until {target_time.strftime('%H:%M:%S')} (5s after close) = {wait_seconds:.0f}s")
                time.sleep(wait_seconds)
            else:
                logger.info(f"✅ Already past candle close time, proceeding...")
    
    def analyze_and_execute_signals(self):
        """
        Analizuje strategię Kameleon dla każdego symbolu i automatycznie otwiera pozycje.
        Używa priorytetyzacji według siły sygnału (body %).
        """
        import time
        
        # Lista sygnałów do wykonania
        pending_signals = []
        
        # Krok 1: Zbierz wszystkie sygnały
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
                candles_dict = {timeframe: candles_data}
                strategic_context = {}
                
                # Sprawdź LONG
                long_signal = strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                if long_signal and long_signal.get('should_trade') and long_signal.get('direction') == 'LONG':
                    # Oblicz body % z ostatniej świecy dla priorytetu
                    last_candle = candles_data[-1]
                    body = abs(last_candle['close'] - last_candle['open'])
                    full = last_candle['high'] - last_candle['low']
                    body_pct = (body / full * 100) if full > 0 else 0
                    
                    pending_signals.append({
                        'ccxt_symbol': ccxt_symbol,
                        'symbol_name': symbol_name,
                        'direction': 'LONG',
                        'signal_data': long_signal,
                        'body_pct': body_pct,
                        'confidence': long_signal.get('confidence', 0)
                    })
                    logger.info(f"[{symbol_name}] 🟢 LONG signal detected! Body: {body_pct:.1f}%, Confidence: {long_signal.get('confidence', 0):.2f}")
                    continue
                
                # Sprawdź SHORT
                short_signal = strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                if short_signal and short_signal.get('should_trade') and short_signal.get('direction') == 'SHORT':
                    # Oblicz body % z ostatniej świecy dla priorytetu
                    last_candle = candles_data[-1]
                    body = abs(last_candle['close'] - last_candle['open'])
                    full = last_candle['high'] - last_candle['low']
                    body_pct = (body / full * 100) if full > 0 else 0
                    
                    pending_signals.append({
                        'ccxt_symbol': ccxt_symbol,
                        'symbol_name': symbol_name,
                        'direction': 'SHORT',
                        'signal_data': short_signal,
                        'body_pct': body_pct,
                        'confidence': short_signal.get('confidence', 0)
                    })
                    logger.info(f"[{symbol_name}] 🔴 SHORT signal detected! Body: {body_pct:.1f}%, Confidence: {short_signal.get('confidence', 0):.2f}")
                    continue
                
                logger.debug(f"[{symbol_name}] No signal")
                
                # === MARKET COMMENTARY - Delayed (1 min dla 1h, 30s dla 5m) ===
                delay_seconds = 60 if timeframe == "1h" else 30
                logger.info(f"[{symbol_name}] ⏳ Commentary will appear in {delay_seconds}s...")
                time.sleep(delay_seconds)
                
                # Generate commentary (dla symbolu bez sygnału)
                try:
                    # Przeanalizuj oba kierunki i wybierz ten z wyższym progress
                    long_result = long_signal if long_signal else strategy.analyze(symbol_name, "LONG", candles_dict, strategic_context, consult_ai=False)
                    short_result = short_signal if short_signal else strategy.analyze(symbol_name, "SHORT", candles_dict, strategic_context, consult_ai=False)
                    
                    long_passed = len(long_result.get('filters_passed', [])) if long_result else 0
                    short_passed = len(short_result.get('filters_passed', [])) if short_result else 0
                    
                    if long_passed >= short_passed:
                        analysis_direction = "LONG"
                        signal_result = long_result
                    else:
                        analysis_direction = "SHORT"
                        signal_result = short_result
                    
                    # Konwertuj HA i oblicz EMA50
                    ha_candles = strategy._convert_to_heikin_ashi(candles_data)
                    ema50 = strategy.calculate_indicator(candles_data, "ema", period=strategy.ema50_period)
                    
                    if ha_candles and ema50 and len(ema50) >= 2:
                        current_price = candles_data[-1]['close']
                        current_ema50 = ema50[-1]
                        trend_state = strategy._detect_trend(ha_candles, ema50, current_price, current_ema50)
                        
                        # Generate commentary
                        commentary = generate_detailed_commentary(
                            symbol=symbol_name,
                            timeframe=timeframe,
                            direction=analysis_direction,
                            ha_candles=ha_candles,
                            ema50=ema50,
                            trend_state=trend_state,
                            signal_result=signal_result,
                            trailing_stop_pct=strategy.trailing_stop_pct,
                            waiting_for_first_change=state.waiting_for_first_change
                        )
                        
                        # Log do osobnego pliku
                        commentary_logger.info(commentary)
                        logger.info(f"[{symbol_name}] ✅ Commentary generated")
                except Exception as comm_err:
                    logger.error(f"[{symbol_name}] Failed to generate commentary: {comm_err}")
                
            except Exception as e:
                logger.error(f"[{symbol_name}] Error analyzing strategy: {e}", exc_info=True)
        
        # Krok 2: Jeśli są sygnały, sortuj według body % (najsilniejszy pierwszy)
        if pending_signals:
            pending_signals.sort(key=lambda x: x['body_pct'], reverse=True)
            
            logger.info(f"\n{'='*70}")
            logger.info(f"📊 PRIORITY ORDER (by signal strength):")
            for i, sig in enumerate(pending_signals, 1):
                logger.info(f"  #{i} {sig['symbol_name']} {sig['direction']} - Body: {sig['body_pct']:.1f}%, Confidence: {sig['confidence']:.2f}")
            logger.info(f"{'='*70}\n")
            
            # Krok 3: Wykonaj zlecenia sekwencyjnie z 7s delay
            for i, sig in enumerate(pending_signals):
                if i > 0:
                    logger.info(f"⏳ Waiting 7 seconds before next order...")
                    time.sleep(7)
                
                logger.info(f"[{sig['symbol_name']}] 🚀 Executing {sig['direction']} position (Priority #{i+1})")
                self.open_position(sig['ccxt_symbol'], sig['direction'], sig['signal_data'])
    
    def open_position(self, ccxt_symbol: str, direction: str, signal: dict):
        """
        Otwiera pozycję na Bybit zgodnie z sygnałem strategii.
        """
        state = self.symbols[ccxt_symbol]
        # Zabezpieczenie: sprawdź stan na giełdzie przed otwarciem
        positions = self.exchange.fetch_positions()
        for pos in positions:
            symbol = pos.get('symbol')
            size = float(pos.get('contracts', 0))
            if size != 0 and (state.config['symbol'] in symbol or ccxt_symbol.split(':')[0].replace('/', '') in symbol.replace('USDT', '')):
                logger.warning(f"[{ccxt_symbol}] Position already open on Bybit! Skipping open.")
                return
        
        symbol_name = state.config['symbol']
        leverage = state.config.get('leverage', 5)
        trailing_pct = state.config.get('trailing_stop_pct', 0.5)
        
        try:
            # Parametry wejścia ze strategii
            # Wyciągnij ceny z top-level albo z sekcji entry/sl_params
            entry_price = signal.get('entry_price') or signal.get('entry_conditions', {}).get('price')
            stop_loss = signal.get('stop_loss') or signal.get('sl_params', {}).get('price')
            take_profit = signal.get('take_profit')
            if take_profit is None:
                tp_params = signal.get('tp_params', {})
                if tp_params.get('type') == 'fixed_price':
                    take_profit = tp_params.get('price')
            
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
        Główna pętla monitoringu z DUAL TIMEFRAME:
        - Symbole 5m: sprawdzane co 5 minut
        - Symbole 15m: sprawdzane na początku każdego bloku 15m (XX:00/15/30/45)
        - Symbole 1h (jeśli są): sprawdzane raz na godzinę (XX:00)
        """
        logger.info("🚀 Starting DUAL TIMEFRAME multi-symbol monitoring loop...")
        # Harmonogram zależny od konfiguracji timeframów
        symbols_1h = [s for s, cfg in TRADING_SYMBOLS.items() if cfg['timeframe'] == '1h']
        symbols_15m = [s for s, cfg in TRADING_SYMBOLS.items() if cfg['timeframe'] == '15m']
        symbols_5m = [s for s, cfg in TRADING_SYMBOLS.items() if cfg['timeframe'] == '5m']

        names_1h = ', '.join([TRADING_SYMBOLS[s]['symbol'] for s in symbols_1h]) or 'none'
        names_15m = ', '.join([TRADING_SYMBOLS[s]['symbol'] for s in symbols_15m]) or 'none'
        names_5m = ', '.join([TRADING_SYMBOLS[s]['symbol'] for s in symbols_5m]) or 'none'

        logger.info(f"📅 5m symbols: {names_5m} -> checked every 5 minutes")
        if symbols_15m:
            logger.info(f"📅 15m symbols: {names_15m} -> checked every 15 minutes at XX:00/15/30/45")
        if symbols_1h:
            logger.info(f"📅 1h symbols: {names_1h} -> checked every hour at XX:00:30")
        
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

        # Pozostawiamy czekanie na pierwszą zmianę koloru po restarcie, aby nie wchodzić w pozycję w trakcie korekty
        
        logger.info(f"\n📊 PORTFOLIO CONFIGURATION:")
        logger.info(f"   1h symbols: {names_1h}")
        logger.info(f"   15m symbols: {names_15m}")
        logger.info(f"   5m symbols: {names_5m}")
        
        # NATYCHMIASTOWA ANALIZA PRZY STARCIE (dla testów live)
        logger.info("\n🚀 IMMEDIATE ANALYSIS ON STARTUP (test mode)")
        
        # Sprawdź 1h symbole
        if symbols_1h:
            logger.info(f"📊 Fetching latest 1h candles for: {names_1h}")
            self._analyze_specific_symbols(symbols_1h)

        # Sprawdź 15m symbole (np. BOBBOB)
        if symbols_15m:
            logger.info(f"📊 Fetching latest 15m candles for: {names_15m}")
            self._analyze_specific_symbols(symbols_15m)
        
        # Sprawdź 5m symbole
        if symbols_5m:
            logger.info(f"📊 Fetching latest 5m candles for: {names_5m}")
            self._analyze_specific_symbols(symbols_5m)
        
        logger.info("\n✅ Initial analysis complete. Switching to normal schedule...")
        
        # Czekaj na najbliższe zamknięcie świecy 5m przed główną pętlą
        logger.info("\n⏰ Synchronizing with next 5m candle close...")
        self.wait_for_next_candle_close(timeframe="5m")
        
        # Główna pętla - wykonuje się co 5 minut
        iteration_5m = 0
        iteration_1h = 0
        
        while True:
            iteration_5m += 1
            # Automatyczna synchronizacja stanu pozycji z giełdą (Bybit)
            self.check_positions()
            # Co 5 minut sprawdzamy XRP
            if iteration_5m > 1:
                self.wait_for_next_candle_close(timeframe="5m")
            current_time = datetime.now()
            logger.info(f"\n{'='*70}")
            logger.info(f"5M ITERATION #{iteration_5m} @ {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
            logger.info(f"{'='*70}")
            
            try:
                # Sprawdź czy to pełna godzina (XX:00-XX:05) i/lub blok 15m (XX:00-XX:04, XX:15-XX:19, XX:30-XX:34, XX:45-XX:49)
                is_hourly_check = current_time.minute < 5
                is_15m_check = (current_time.minute % 15) < 5
                
                if is_hourly_check:
                    iteration_1h += 1
                    logger.info(f"⏰ HOURLY CHECK #{iteration_1h} (1h symbols + 5m symbols)")
                    
                    # 1. Aktualizuj equity co 10 godzinnych iteracji
                    if iteration_1h % 10 == 0:
                        self.update_equity()
                        allocations = self.calculate_allocations()
                        for ccxt_symbol, allocated in allocations.items():
                            self.symbols[ccxt_symbol].allocated_capital = allocated
                    
                    # 2. Sprawdź wszystkie pozycje
                    self.check_positions()
                    
                    # 3. Sprawdź 1h symbole
                    if symbols_1h:
                        logger.info(f"📊 [1H] Analyzing: {names_1h}")
                        self._analyze_specific_symbols(symbols_1h)
                    
                    # 4. Sprawdź 15m symbole (np. BOBBOB)
                    if symbols_15m:
                        logger.info("📊 [15M] Analyzing 15m symbols...")
                        self._analyze_specific_symbols(symbols_15m)

                    # 5. Sprawdź 5m symbole (XRP)
                    if symbols_5m:
                        logger.info("📊 [5M] Analyzing XRP...")
                        self._analyze_specific_symbols(symbols_5m)
                else:
                    # Nie godzinna iteracja - 15m (co blok 15m) + 5m
                    logger.info(f"⏱️  5-MINUTE CHECK (5m symbols + conditional 15m)")
                    
                    # Sprawdź pozycje (szybkie, 5m + ewentualnie 15m)
                    for ccxt_symbol in symbols_5m + symbols_15m:
                        state = self.symbols[ccxt_symbol]
                        if state.position_open:
                            logger.info(f"[{state.config['symbol']}] Position active: {state.position_direction} @ {state.entry_price:.6f}")
                    
                    # Sprawdź 5m symbole (XRP)
                    if symbols_5m:
                        logger.info("📊 [5M] Analyzing XRP...")
                        self._analyze_specific_symbols(symbols_5m)

                    # Sprawdź 15m symbole na początku każdego bloku 15m
                    if is_15m_check and symbols_15m:
                        logger.info("📊 [15M] Analyzing 15m symbols...")
                        self._analyze_specific_symbols(symbols_15m)
                
                # Status summary (zawsze)
                logger.info(self.get_status_summary())
                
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
    logger.info(f"Capital allocation: {', '.join([f"{cfg['symbol']}={cfg['capital_pct']}%" for cfg in TRADING_SYMBOLS.values()])}")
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
        logger.error(f"Unexpected error: {e}", exc_info=True)
        logger.info("Shutting down due to unexpected error. Monitor the logs for details.")