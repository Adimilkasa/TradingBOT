"""
Multi-Symbol Trading Manager
Zarządza równoległym tradingiem na wielu kryptowalutach z alokacją kapitału.
AUTOMATYCZNA STRATEGIA KAMELEON - nie wymaga TradingView.
"""
import logging
import time
import threading
from typing import Dict, List, Optional
from datetime import datetime

from logging_config import setup_logging, setup_market_commentary_logger
setup_logging()
logger = logging.getLogger("multi_symbol")

# Market commentary logger (human-readable, osobny plik)
commentary_logger = setup_market_commentary_logger()

from account_info import create_bybit_client, fetch_total_equity_usdt
from position_monitor import start_position_monitor
from strategies.kameleon import KameleonStrategy
from strategies.kameleon_commentary import generate_detailed_commentary
from bybit_trailing_stop import set_bybit_trailing_stop

# Global switch: turn off/on market commentary logging
MARKET_COMMENTARY_ENABLED = False

# =========================================================
# KONFIGURACJA TRADING PORTFOLIO - LIVE OPTIMIZED
# =========================================================
# Bazuje na wynikach backtestu:
# XRP 5m: WR 73.9%, ROI +21.84%, PF 4.87 ✅ EXCELLENT (Najlepszy WR)
# SOL 5m: WR 66.7%, ROI +25.21%, PF 3.21 ✅ BEST ROI (42 trades)
# BOBBOB 5m: WR 55.2%, ROI +24.30%, PF 2.25 ✅ VERY GOOD

TRADING_SYMBOLS = {
    "NIGHT/USDT:USDT": {
        "symbol": "NIGHTUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "JELLYJELLY/USDT:USDT": {
        "symbol": "JELLYJELLYUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "BEAT/USDT:USDT": {
        "symbol": "BEATUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "CYS/USDT:USDT": {
        "symbol": "CYSUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "US/USDT:USDT": {
        "symbol": "USUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "LIGHT/USDT:USDT": {
        "symbol": "LIGHTUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "HANA/USDT:USDT": {
        "symbol": "HANAUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "IRYS/USDT:USDT": {
        "symbol": "IRYSUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
    "PIEVERSE/USDT:USDT": {
        "symbol": "PIEVERSEUSDT",
        "capital_pct": 50,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "5m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "take_profit_pct": 6.0,
        "min_sl_pct": 1.5,
        "max_sl_pct": 1.5,
        "min_confidence": 0.6,
        "entry_threshold": 0.1,
        "atr_filter": False,
        "atr_multiplier": 0.7,
        "close_on_opposite_candle": True,
        "partial_tp_enabled": True,
        "partial_tp_level": 3.0,
        "partial_tp_percent": 30.0,
    },
}

# WEEKEND OVERRIDE: 1m scalping, stały TP, brak partial/dynamic TP, niskie opóźnienia
WEEKEND_OVERRIDE = {
    "timeframe": "1m",
    "use_bybit_trailing_stop": False,
    "partial_tp_enabled": False,
    "partial_tp_level": 3.0,
    "partial_tp_percent": 0.0,
    "dynamic_tp_enabled": False,
    "max_hold_minutes": 30,
    "take_profit_pct": 1.0,
}

for _cfg in TRADING_SYMBOLS.values():
    _cfg.update(WEEKEND_OVERRIDE)

# 10% rezerwy na koszty/safety
RESERVED_CAPITAL_PCT = 10

# =========================================================
# RISK MANAGEMENT LIMITS - LIVE OPTIMIZED
# =========================================================
RISK_PER_TRADE_PCT = 0.5  # 0.5% kapitału ryzykowane na jedno trade (niższe ryzyko dla małego salda)
MAX_OPEN_TRADES = 2  # Maksymalnie 2 pozycje jednocześnie
MAX_DAILY_LOSS_PCT = 3.0  # Max 3% dziennej straty (stop trading na dzisiaj)
MAX_TOTAL_RISK_PCT = 3.0  # Suma ryzyka wszystkich otwartych pozycji max 3%

# SL Calculation (ATR-based)
SL_ATR_MULTIPLIER = 1.5  # Ile ATR od entry dla SL
ATR_PERIOD = 14  # Okres ATR (14 świec - standard)
TRAILING_ATR_MULTIPLIER = 1.5  # Ile ATR pod szczytem dla trailing SL

# Dynamic TP Thresholds
REJECTION_WICK_RATIO = 0.6  # 60% świecy to knot przeciwny
REJECTION_BODY_RATIO = 0.5  # Body ≤ 50% średniej
MOMENTUM_FADE_RATIO = 0.5  # Body ≤ 50% poprzedniej świecy
MOMENTUM_BODY_RATIO = 0.6  # Body ≤ 60% średniej
MSS_THRESHOLD = 0.002  # 0.2% różnicy w swing points
VOLATILITY_COMPRESSION_RATIO = 0.4  # Body ≤ 40% ATR
VOLATILITY_COMPRESSION_CANDLES = 2  # Min 2 świece z rzędu

logger.info(f"📊 Risk Management Limits:")
logger.info(f"   Risk per trade: {RISK_PER_TRADE_PCT}%")
logger.info(f"   Max open trades: {MAX_OPEN_TRADES}")
logger.info(f"   Max daily loss: {MAX_DAILY_LOSS_PCT}%")
logger.info(f"   Max total risk: {MAX_TOTAL_RISK_PCT}%")


def validate_portfolio_allocation(trading_symbols: dict, reserved_pct: float) -> None:
    """
    Waliduje czy suma alokacji kapitału jest sensowna.
    
    Args:
        trading_symbols: Słownik konfiguracji symboli
        reserved_pct: Procent zarezerwowanego kapitału
    
    Raises:
        ValueError: Jeśli suma alokacji + rezerwa < 100%
    """
    total_allocated = sum(config["capital_pct"] for config in trading_symbols.values())
    total_with_reserve = total_allocated + reserved_pct
    details = ", ".join([f"{k}: {v['capital_pct']}%" for k, v in trading_symbols.items()])

    if total_with_reserve < 100:
        raise ValueError(
            "Portfolio allocation too low: "
            f"Allocated {total_allocated}% + Reserved {reserved_pct}% = {total_with_reserve}% (< 100%). "
            f"Details: {details}"
        )

    if total_with_reserve > 100:
        logger.warning(
            "Portfolio allocation exceeds 100% (oversubscribed). "
            f"Allocated {total_allocated}% + Reserved {reserved_pct}% = {total_with_reserve}%. "
            "To kontrolowane przez MAX_OPEN_TRADES oraz sizing per symbol."
        )
        return

    logger.info(f"✅ Portfolio allocation validated: {total_allocated}% allocated + {reserved_pct}% reserved = 100%")


# Waliduj portfolio przy starcie
validate_portfolio_allocation(TRADING_SYMBOLS, RESERVED_CAPITAL_PCT)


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
        self.position_size = 0.0
        self.last_candle_color = None  # "green" or "red"
        self.waiting_for_first_change = True  # Czeka na pierwszą zmianę koloru
        self.last_signal_time = None
        self.pending_stop_order_id = None  # ID oczekującego stopu
        self.pending_stop_data = None  # Dane potrzebne po fill
        
    def can_trade(self) -> bool:
        """Czy można otworzyć nową pozycję?"""
        if self.position_open:
            logger.debug(f"[{self.symbol}] Cannot trade: position already open")
            return False
        if self.pending_stop_order_id:
            logger.debug(f"[{self.symbol}] Cannot trade: pending stop order {self.pending_stop_order_id}")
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
        self.position_size = 0.0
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
        self.position_size = 0.0


class MultiSymbolManager:
    """Zarządza portfolio wielu symboli"""
    
    def __init__(self):
        self.symbols = {}
        self.total_equity = 0.0
        self.exchange = None
        
        # =========================================================
        # RISK MANAGEMENT TRACKING
        # =========================================================
        self.starting_equity = 0.0  # Equity na początku dnia
        self.daily_pnl = 0.0  # Dzienny P&L w USDT
        self.daily_loss_limit_hit = False  # Czy osiągnięto limit straty
        self.trades_today = []  # Lista tradów z dzisiaj
        self.session_start_time = datetime.now()
        
        logger.info(f"🔒 Risk Management initialized:")
        logger.info(f"   Session start: {self.session_start_time.strftime('%Y-%m-%d %H:%M:%S')}")
        
        # Inicjalizacja stanów symboli
        for ccxt_symbol, config in TRADING_SYMBOLS.items():
            self.symbols[ccxt_symbol] = SymbolState(ccxt_symbol, config)
        
        # Inicjalizacja strategii Kameleon dla każdego symbolu
        self.strategies = {}
        for ccxt_symbol, config in TRADING_SYMBOLS.items():
            # ✅ Wszystkie symbole używają bazowej strategii Kameleon
            self.strategies[ccxt_symbol] = KameleonStrategy(
                timeframe=config.get('timeframe', '5m'),
                trailing_stop_pct=config['trailing_stop_pct'],
                entry_threshold=config.get('entry_threshold', 0.1),
                atr_filter=config.get('atr_filter', True),
                min_sl_pct=config.get('min_sl_pct'),  # ✅ NOWE
                max_sl_pct=config.get('max_sl_pct'),  # ✅ NOWE
                take_profit_pct=config.get('take_profit_pct'),  # ✅ NOWE
                atr_multiplier=config.get('atr_multiplier', 0.7),  # ✅ NOWE
                min_confidence=config.get('min_confidence', 0.70),
            )

            logger.info(
                f"[CFG][{config['symbol']}] tf={config.get('timeframe','5m')} | "
                f"min_conf={config.get('min_confidence', 0.70)} | TP={config.get('take_profit_pct', 'n/a')}% | "
                f"SL={config.get('min_sl_pct','-')}/{config.get('max_sl_pct','-')}% | "
                f"trail={config.get('trailing_stop_pct','-')}% | entry_th={config.get('entry_threshold','-')} | "
                f"atr_filter={config.get('atr_filter', True)} atr_mult={config.get('atr_multiplier', 0.7)}"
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
            prev_equity = self.total_equity
            self.total_equity = fetch_total_equity_usdt()
            
            # Ustaw starting equity przy pierwszym odczycie
            if self.starting_equity == 0.0:
                self.starting_equity = self.total_equity
                logger.info(f"💰 Starting equity set: {self.starting_equity:.2f} USDT")
            
            # Oblicz dzienny PnL
            self.daily_pnl = self.total_equity - self.starting_equity
            daily_pnl_pct = (self.daily_pnl / self.starting_equity * 100) if self.starting_equity > 0 else 0
            
            logger.info(f"💰 Total equity: {self.total_equity:.2f} USDT | Daily P&L: {self.daily_pnl:+.2f} USDT ({daily_pnl_pct:+.2f}%)")
            
            # Sprawdź daily loss limit
            if self.daily_pnl < 0:
                daily_loss_pct = abs(self.daily_pnl / self.starting_equity * 100)
                if daily_loss_pct >= MAX_DAILY_LOSS_PCT:
                    if not self.daily_loss_limit_hit:
                        logger.error(f"🚨 DAILY LOSS LIMIT HIT: {daily_loss_pct:.2f}% >= {MAX_DAILY_LOSS_PCT}%")
                        logger.error(f"🚨 STOP TRADING FOR TODAY! Loss: {self.daily_pnl:.2f} USDT")
                        self.daily_loss_limit_hit = True
            
            return True
        except Exception as e:
            logger.error(f"Failed to fetch equity: {e}")
            return False
    
    def can_open_new_trade(self) -> tuple[bool, str]:
        """
        Sprawdza czy można otworzyć nową pozycję zgodnie z risk limits.
        Returns: (can_trade, reason)
        """
        # Sprawdź daily loss limit
        if self.daily_loss_limit_hit:
            return (False, f"Daily loss limit hit ({MAX_DAILY_LOSS_PCT}% max)")
        
        # Sprawdź liczbę otwartych pozycji
        open_count = sum(1 for s in self.symbols.values() if s.position_open)
        if open_count >= MAX_OPEN_TRADES:
            return (False, f"Max open trades reached ({open_count}/{MAX_OPEN_TRADES})")
        
        # Sprawdź total risk exposure (będzie dokładniej policzone przy sizing)
        total_risk_exposure = 0.0
        for state in self.symbols.values():
            if state.position_open:
                # Przybliżone ryzyko jako % kapitału (SL distance * capital)
                total_risk_exposure += RISK_PER_TRADE_PCT
        
        if total_risk_exposure >= MAX_TOTAL_RISK_PCT:
            return (False, f"Max total risk reached ({total_risk_exposure:.1f}% >= {MAX_TOTAL_RISK_PCT}%)")
        
        return (True, "OK")
    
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
            matched_symbols = set()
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
                        matched_symbols.add(ccxt_symbol)
                        matched = True
                        if not state.position_open:
                            logger.warning(f"⚠️ Position detected but not tracked: {symbol}. Syncing...")
                            state.position_open = True
                            state.position_direction = side
                            state.entry_price = entry
                if not matched:
                    logger.warning(f"❓ Bybit position {symbol} not mapped to any local symbol!")
            # Jeśli lokalnie mamy pozycję, ale na giełdzie jej nie ma → wyczyść stan
            for ccxt_symbol, state in self.symbols.items():
                if state.position_open and ccxt_symbol not in matched_symbols:
                    logger.warning(f"⚠️ Local state shows open position for {ccxt_symbol}, but none on Bybit. Clearing state.")
                    state.position_open = False
                    state.position_direction = None
                    state.entry_price = None
                    state.entry_time = None
                    state.position_size = 0.0
                    # Alokacja zostanie przywrócona poniżej
            
            # Odśwież alokacje kapitału dla wszystkich symboli (po zamknięciu pozycji allocated_capital=0)
            allocations = self.calculate_allocations()
            for ccxt_symbol, allocated in allocations.items():
                self.symbols[ccxt_symbol].allocated_capital = allocated
            
            # Loguj stan lokalny po synchronizacji
            logger.info("📋 Local bot position states after sync:")
            for ccxt_symbol, state in self.symbols.items():
                logger.info(f"  - Bot: {ccxt_symbol} | open={state.position_open} | dir={state.position_direction} | entry={state.entry_price}")
            return open_positions
        except Exception as e:
            logger.error(f"Failed to check positions: {e}")
            return []
    
    def get_current_candle_color(self, symbol: str, timeframe: str = "1h", num_candles: int = 1) -> Optional[any]:
        """
        Pobiera kolor ostatnich zamkniętych świec HEIKIN-ASHI.
        Args:
            num_candles: ile ostatnich świec zwrócić (1 = tylko ostatnia, 3 = 3 ostatnie)
        Returns: 
            - jeśli num_candles=1: "green" lub "red" lub None
            - jeśli num_candles>1: lista kolorów ["red", "green", "red"] lub None
        """
        try:
            # Pobierz więcej świec dla konwersji HA (potrzebujemy historii)
            ohlcv = self.exchange.fetch_ohlcv(symbol, timeframe, limit=150)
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
            if len(ha_candles) < (num_candles + 1):
                return None
            
            if num_candles == 1:
                # Przedostatnia HA świeca = ostatnia zamknięta
                ha_candle = ha_candles[-2]
                ha_open = ha_candle['open']
                ha_close = ha_candle['close']
                
                color = "green" if ha_close >= ha_open else "red"
                logger.debug(f"[{symbol}] Last closed HA candle: {color} (HA_O:{ha_open:.6f} HA_C:{ha_close:.6f})")
                return color
            else:
                # Zwróć listę ostatnich N zamkniętych świec
                colors = []
                for i in range(num_candles, 0, -1):
                    ha_candle = ha_candles[-(i+1)]  # -2, -3, -4...
                    ha_open = ha_candle['open']
                    ha_close = ha_candle['close']
                    color = "green" if ha_close >= ha_open else "red"
                    colors.append(color)
                logger.debug(f"[{symbol}] Last {num_candles} closed HA candles: {colors}")
                return colors
            
        except Exception as e:
            logger.error(f"Failed to get HA candle color for {symbol}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None
    
    def initialize_candle_history(self):
        """
        Inicjalizuje historię świec przy starcie bota.
        Zaciąga ostatnie 3 świece i sprawdza czy już była zmiana koloru.
        Jeśli tak - od razu odblokowuje trading dla tego symbolu.
        """
        logger.info("\n🔍 Initializing candle history (last 3 candles)...")
        
        for ccxt_symbol, state in self.symbols.items():
            symbol_name = state.config['symbol']
            try:
                # Zaciągnij ostatnie 3 zamknięte świece HA
                colors = self.get_current_candle_color(ccxt_symbol, state.config["timeframe"], num_candles=3)
                
                if not colors or len(colors) < 3:
                    logger.warning(f"[{symbol_name}] ⚠️ Cannot get 3 candles, will wait for first change")
                    continue
                
                # colors[0] = świeca sprzed 2, colors[1] = świeca sprzed 1, colors[2] = ostatnia
                color_prev2 = colors[0]
                color_prev1 = colors[1]
                color_last = colors[2]
                
                logger.info(f"[{symbol_name}] Last 3 HA candles: {color_prev2} → {color_prev1} → {color_last}")
                
                # Ustaw last_candle_color na przedostatnią świecę
                state.last_candle_color = color_prev1
                
                # Sprawdź czy ostatnia świeca ma inny kolor niż poprzednia
                if color_last != color_prev1:
                    # Zmiana już nastąpiła! Odblokuj trading
                    logger.info(f"[{symbol_name}] ✅ Color change detected in history: {color_prev1} → {color_last}. Ready to trade!")
                    state.waiting_for_first_change = False
                    state.last_candle_color = color_last
                else:
                    # Brak zmiany - czekaj na następną
                    logger.info(f"[{symbol_name}] ⏳ No recent color change ({color_prev1}→{color_last}). Waiting for next change...")
                    state.waiting_for_first_change = True
                    
            except Exception as e:
                logger.error(f"[{symbol_name}] ❌ Failed to initialize candle history: {e}")
                import traceback
                logger.error(traceback.format_exc())
        
        logger.info("✅ Candle history initialization complete\n")
    
    def update_all_candle_colors(self):
        """Aktualizuj kolory świec dla wszystkich symboli i analizuj od razu po zmianie."""
        symbols_with_color_change = []
        
        for ccxt_symbol, state in self.symbols.items():
            symbol_name = state.config['symbol']
            color = self.get_current_candle_color(ccxt_symbol, state.config["timeframe"])
            if color:
                prev = state.last_candle_color
                color_changed = state.update_candle_color(color)
                # Loguj kolory na INFO dla przejrzystości
                logger.info(
                    f"[COLOR][{symbol_name}] prev={prev} new={color} waiting={state.waiting_for_first_change} changed={color_changed}"
                )
                # Odblokowanie TYLKO przez update_candle_color() gdy wykryje zmianę koloru
                # Usunięto duplikację - waiting_for_first_change odblokowywany w SymbolState.update_candle_color()
                if color_changed:
                    symbols_with_color_change.append(ccxt_symbol)
            else:
                logger.error(f"[COLOR][{symbol_name}] ❌ Failed to get HA color (returned None)")
        
        if symbols_with_color_change:
            logger.info(
                f"\n🎯 Color change detected! Analyzing immediately: {', '.join([self.symbols[s].config['symbol'] for s in symbols_with_color_change])}"
            )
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
                    elif long_signal:
                        self._log_rejection(symbol_name, "LONG", long_signal)
                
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
                    elif short_signal:
                        self._log_rejection(symbol_name, "SHORT", short_signal)
                
                # Jeśli nie wykryto sygnału - generuj komentarz (dla wszystkich, nawet waiting_for_first_change)
                if not signal_detected:
                    logger.debug(f"[{symbol_name}] No signal")
                
                # MARKET COMMENTARY (disabled when MARKET_COMMENTARY_ENABLED=False)
                if MARKET_COMMENTARY_ENABLED:
                    if timeframe == "1h":
                        delay_seconds = 60
                    elif timeframe == "1m":
                        delay_seconds = 10
                    else:
                        delay_seconds = 30
                    logger.info(f"[{symbol_name}] ⏳ Commentary will appear in {delay_seconds}s...")
                    time.sleep(delay_seconds)

                    try:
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
                        
                        ha_candles = strategy._convert_to_heikin_ashi(candles_data)
                        ema50 = strategy.calculate_indicator(candles_data, "ema", period=strategy.ema50_period)
                        
                        if ha_candles and ema50 and len(ema50) >= 2:
                            current_price = candles_data[-1]['close']
                            current_ema50 = ema50[-1]
                            trend_state = strategy._detect_trend(ha_candles, ema50, current_price, current_ema50)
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

    def _log_rejection(self, symbol_name: str, direction: str, result: dict):
        """Loguje przyczynę odrzucenia sygnału w formie jednej linijki."""
        if not result or result.get("should_trade"):
            return
        reason = result.get("filters_failed") or result.get("reject_reason") or result.get("reasoning") or result.get("reason")
        if isinstance(reason, list):
            reason = "; ".join(str(r) for r in reason)
        logger.info(f"[{symbol_name}] REJECT {direction}: {reason}")

    def _log_positions_snapshot(self, context: str):
        """Loguje krótką listę otwartych pozycji z giełdy (pierwsze 5)."""
        try:
            positions = self.exchange.fetch_positions()
            open_positions = [p for p in positions if float(p.get('contracts', 0) or 0) != 0]
            snippet = open_positions[:5]
            if not snippet:
                logger.info(f"[POS SNAPSHOT][{context}] open=0")
                return
            for pos in snippet:
                logger.info(
                    f"[POS SNAPSHOT][{context}] {pos.get('symbol')} {pos.get('side')} size={pos.get('contracts')} entry={pos.get('entryPrice')}"
                )
        except Exception as e:
            logger.error(f"[POS SNAPSHOT][{context}] failed: {e}")
    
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
                logger.debug(
                    f"[SKIP][{state.config['symbol']}] can_trade=False | waiting_for_first_change={state.waiting_for_first_change} | "
                    f"position_open={state.position_open} | last_color={state.last_candle_color}"
                )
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
                    limit=200  # zapewnia >=130 swiec dla EMA i bufor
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
                elif long_signal:
                    self._log_rejection(symbol_name, "LONG", long_signal)
                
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
                elif short_signal:
                    self._log_rejection(symbol_name, "SHORT", short_signal)
                
                logger.debug(f"[{symbol_name}] No signal")

                # Market commentary (respect global flag)
                if not MARKET_COMMENTARY_ENABLED:
                    continue

                delay_seconds = 30  # 30s for all 5m timeframes
                logger.info(f"[{symbol_name}] ⏳ Commentary will appear in {delay_seconds}s...")
                time.sleep(delay_seconds)
                
                try:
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
                    
                    ha_candles = strategy._convert_to_heikin_ashi(candles_data)
                    ema50 = strategy.calculate_indicator(candles_data, "ema", period=strategy.ema50_period)
                    
                    if ha_candles and ema50 and len(ema50) >= 2:
                        current_price = candles_data[-1]['close']
                        current_ema50 = ema50[-1]
                        trend_state = strategy._detect_trend(ha_candles, ema50, current_price, current_ema50)
                        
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
        Używa krótkich sleep() z możliwością przerwania przez Ctrl+C.
        
        Dla 1h: świece zamykają się o pełnych godzinach → czeka 30s po zamknięciu
        Dla 5m: świece zamykają się co 5 minut → czeka 5s po zamknięciu
        Dla 1m: świece zamykają się co minutę → czeka 3s po zamknięciu
        """
        import time
        from datetime import datetime, timedelta

        now = datetime.now()

        if timeframe == "1h":
            next_close = now.replace(minute=0, second=0, microsecond=0)
            if now >= next_close + timedelta(seconds=30):
                next_close += timedelta(hours=1)
            target_time = next_close + timedelta(seconds=30)
            wait_seconds = (target_time - now).total_seconds()
            if wait_seconds <= 0:
                # Jeśli minęliśmy bufor, ustaw następne pełne zamknięcie
                next_close += timedelta(hours=1)
                target_time = next_close + timedelta(seconds=30)
                wait_seconds = (target_time - now).total_seconds()
            logger.info(f"⏰ Next 1h candle closes at {next_close.strftime('%H:%M:%S')}")
            logger.info(f"⏳ Waiting until {target_time.strftime('%H:%M:%S')} (30s after close) = {wait_seconds:.0f}s")
            # Sleep w krótkich interwałach aby umożliwić Ctrl+C
            while (datetime.now() < target_time):
                time.sleep(1)

        elif timeframe == "5m":
            # Najbliższe zamknięcie to zaokrąglenie w górę do 5 minut
            base = now.replace(second=0, microsecond=0)
            minutes_offset = (5 - (base.minute % 5)) % 5
            if minutes_offset == 0:
                minutes_offset = 5
            next_close = base + timedelta(minutes=minutes_offset)
            target_time = next_close + timedelta(seconds=5)
            if now >= target_time:
                next_close += timedelta(minutes=5)
                target_time = next_close + timedelta(seconds=5)
            wait_seconds = (target_time - now).total_seconds()
            logger.info(f"⏰ Next 5m candle closes at {next_close.strftime('%H:%M:%S')}")
            logger.info(f"⏳ Waiting until {target_time.strftime('%H:%M:%S')} (5s after close) = {wait_seconds:.0f}s")
            # Sleep w krótkich interwałach aby umożliwić Ctrl+C
            while (datetime.now() < target_time):
                time.sleep(1)

        elif timeframe == "1m":
            # Zaokrąglamy do kolejnej pełnej minuty i dodajemy bufor 3s
            next_close = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
            target_time = next_close + timedelta(seconds=3)
            if now >= target_time:
                next_close += timedelta(minutes=1)
                target_time = next_close + timedelta(seconds=3)
            wait_seconds = (target_time - now).total_seconds()
            logger.info(f"⏰ Next 1m candle closes at {next_close.strftime('%H:%M:%S')}")
            logger.info(f"⏳ Waiting until {target_time.strftime('%H:%M:%S')} (3s after close) = {wait_seconds:.0f}s")
            # Sleep w krótkich interwałach aby umożliwić Ctrl+C
            while (datetime.now() < target_time):
                time.sleep(1)
    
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
                delay_seconds = 30  # All symbols use 5m timeframe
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
        
        # ============================================================
        # KROK 0: SPRAWDŹ RISK MANAGEMENT LIMITS
        # ============================================================
        can_trade, reason = self.can_open_new_trade()
        if not can_trade:
            logger.warning(f"[{state.config['symbol']}] ❌ TRADE BLOCKED: {reason}")
            return
        
        # Zabezpieczenie: sprawdź stan na giełdzie przed otwarciem
        positions = self.exchange.fetch_positions()
        self._log_positions_snapshot("pre-open")
        for pos in positions:
            symbol = pos.get('symbol')
            size = float(pos.get('contracts', 0))
            if size != 0 and (state.config['symbol'] in symbol or ccxt_symbol.split(':')[0].replace('/', '') in symbol.replace('USDT', '')):
                logger.warning(f"[{ccxt_symbol}] Position already open on Bybit! Skipping open.")
                return
        
        symbol_name = state.config['symbol']
        leverage = state.config.get('leverage', 5)
        trailing_pct = state.config.get('trailing_stop_pct', 0.5)
        
        logger.info(f"[{symbol_name}] ✅ Risk limits OK - proceeding with {direction} position")
        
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

            # Wymuś sztywny TP z configu, gdy dynamiczny TP jest wyłączony (np. weekend scalp)
            tp_pct_cfg = state.config.get('take_profit_pct')
            if tp_pct_cfg is not None and not state.config.get('dynamic_tp_enabled', True):
                take_profit = entry_price * (1 + tp_pct_cfg / 100) if direction == 'LONG' else entry_price * (1 - tp_pct_cfg / 100)
                logger.info(
                    f"[{symbol_name}] 🔒 Forcing fixed TP from config: {tp_pct_cfg}% -> {take_profit:.6f} (dynamic TP disabled)"
                )
            
            if not entry_price or not stop_loss:
                logger.error(f"[{symbol_name}] Missing entry_price or stop_loss in signal")
                return

            # --- SL z poprzedniej świecy (high/low) ---
            tf = state.config.get('timeframe', '5m')
            try:
                candles = self.exchange.fetch_ohlcv(ccxt_symbol, tf, limit=3)
                if len(candles) >= 2:
                    prev = candles[-2]  # ostatnia zamknięta świeca
                    prev_high, prev_low = prev[2], prev[3]
                    original_sl = stop_loss
                    if direction == 'LONG':
                        stop_loss = prev_low
                    else:  # SHORT
                        stop_loss = prev_high
                    logger.info(
                        f"[{symbol_name}] SL from previous candle ({tf}) -> {stop_loss:.6f} "
                        f"(was {original_sl:.6f})"
                    )
            except Exception as e:
                logger.warning(f"[{symbol_name}] Cannot set SL from previous candle ({tf}): {e}")

            # Sprawdź, czy cena rynkowa dotknęła poziomu wybicia
            try:
                ticker = self.exchange.fetch_ticker(ccxt_symbol)
                last_price = (
                    ticker.get('last')
                    or ticker.get('close')
                    or (ticker.get('info') or {}).get('lastPrice')
                )
            except Exception as price_err:
                logger.error(f"[{symbol_name}] Cannot fetch ticker for breakout check: {price_err}")
                return

            if last_price is None:
                logger.error(f"[{symbol_name}] Ticker returned no price for breakout check")
                return

            use_market = False
            if direction == 'LONG':
                if last_price < entry_price:
                    logger.info(
                        f"[{symbol_name}] ⏸️  Waiting for breakout: price {last_price:.4f} < entry {entry_price:.4f}"
                    )
                    return
                if last_price >= entry_price:
                    use_market = True  # wybicie już zaszło, wchodzimy marketem
            else:  # SHORT
                if last_price > entry_price:
                    logger.info(
                        f"[{symbol_name}] ⏸️  Waiting for breakdown: price {last_price:.4f} > entry {entry_price:.4f}"
                    )
                    return
                if last_price <= entry_price:
                    use_market = True  # wybicie już zaszło, wchodzimy marketem
            
            # ============================================================
            # RISK-BASED POSITION SIZING (nowy system)
            # ============================================================
            # Użyj globalnej stałej RISK_PER_TRADE_PCT zdefiniowanej w tym pliku
            
            # Oblicz ryzyko w USDT (np. 0.5% kapitału)
            risk_amount_usdt = self.total_equity * (RISK_PER_TRADE_PCT / 100)
            
            # Oblicz dystans SL w cenie (jeśli market, użyj bieżącej ceny jako entry_exec)
            entry_exec = last_price if use_market else entry_price
            sl_distance = abs(entry_exec - stop_loss)
            
            # Position size = Risk / SL distance (w kontraktach bazowych)
            # Dla leveraged trading: contracts = (risk_usdt / sl_distance_per_contract)
            # sl_distance_per_contract = sl_distance (bo 1 kontrakt = 1 USDT wartości)
            
            # Z lewarem: position_size_usdt = risk_usdt * leverage / (sl_distance / entry_price)
            # Prostsze: contracts = (risk_usdt / (sl_distance / entry_price)) / entry_price
            
            sl_distance_pct = sl_distance / entry_price
            
            # Wielkość pozycji w kontraktach z uwzględnieniem lewara
            # Formuła: size = (risk_in_usdt * leverage) / (entry_price * sl_distance_pct)
            amount = (risk_amount_usdt * leverage) / (entry_price * sl_distance_pct)
            
            def _round_amount(symbol: str, amt: float) -> float:
                if "BONK" in symbol:
                    return round(amt, 0)
                if "BOBBOB" in symbol:
                    return round(amt, 1)
                return round(amt, 2)

            logger.info(f"[{symbol_name}] 📊 RISK-BASED POSITION SIZING:")
            logger.info(f"   Total equity: {self.total_equity:.2f} USDT")
            logger.info(f"   Risk per trade: {RISK_PER_TRADE_PCT}% = {risk_amount_usdt:.2f} USDT")
            logger.info(f"   SL distance: {sl_distance:.6f} ({sl_distance_pct*100:.2f}%)")
            logger.info(f"   Calculated size: {amount:.2f} contracts")
            
            # Zaokrąglij do odpowiedniej precyzji
            amount = _round_amount(ccxt_symbol, amount)
            
            def _submit_with_retries(create_order_fn, initial_amount: float):
                retry_amount = initial_amount
                last_err = None
                for attempt in range(3):
                    amt = _round_amount(ccxt_symbol, retry_amount)
                    try:
                        return create_order_fn(amt), amt
                    except Exception as e:
                        msg = str(e)
                        if (
                            "110007" in msg
                            or "InsufficientFunds" in msg
                            or "not enough" in msg
                        ) and retry_amount > 0:
                            retry_amount *= 0.7
                            last_err = e
                            logger.warning(
                                f"[{symbol_name}] ⚠️ Insufficient funds (110007). Retrying with smaller size: {retry_amount:.4f}"
                            )
                            continue
                        raise
                if last_err:
                    raise last_err
                raise RuntimeError("Order submission failed without error")

            logger.info(f"[{symbol_name}] Opening {direction} position:")
            logger.info(f"   Entry: ${entry_exec:.4f}")
            logger.info(f"   Stop Loss: ${stop_loss:.4f} ({sl_distance_pct*100:.2f}% distance)")
            if take_profit:
                logger.info(f"   Take Profit: ${take_profit:.4f}")
            else:
                logger.info(f"   Take Profit: DYNAMIC (conditions-based)")
            logger.info(f"   Size: {amount:.2f} contracts")
            logger.info(f"   Risk: {risk_amount_usdt:.2f} USDT ({RISK_PER_TRADE_PCT:.1f}% of equity)")
            logger.info(f"   Leverage: {leverage}x")
            
            # Ustaw dźwignię
            try:
                self.exchange.set_leverage(leverage, ccxt_symbol)
                logger.info(f"   ✅ Leverage set to {leverage}x")
            except Exception as e:
                if "not modified" in str(e):
                    logger.info(f"   ✅ Leverage already at {leverage}x")
                else:
                    raise
            
            side = 'buy' if direction == 'LONG' else 'sell'
            trigger_direction = 1 if direction == 'LONG' else 2  # Bybit: 1=rise, 2=fall

            if use_market:
                # Wybicie już nastąpiło → wchodzimy marketem natychmiast
                order, used_amount = _submit_with_retries(
                    lambda amt: self.exchange.create_order(
                        symbol=ccxt_symbol,
                        type='market',
                        side=side,
                        amount=amt,
                        price=None,
                        params={
                            'reduceOnly': False,
                            'positionIdx': 0,
                            'timeInForce': 'GTC',
                            'category': 'linear',
                        }
                    ),
                    amount,
                )
                fill_price = (
                    order.get('average')
                    or order.get('price')
                    or entry_exec
                )
                logger.info(f"   ✅ Market order filled (est.) @ {fill_price:.4f}")
                state.pending_stop_order_id = None
                state.pending_stop_data = {
                    'direction': direction,
                    'entry_price': fill_price,
                    'stop_loss': stop_loss,
                    'take_profit': take_profit,
                    'amount': used_amount,
                    'leverage': leverage,
                    'trailing_pct': trailing_pct,
                    'signal': signal,
                }
                # Finalizuj od razu (ustaw SL/TP i stan pozycji)
                self._finalize_filled_entry(state, ccxt_symbol)
                return
            else:
                # Wyślij zlecenie stop jako market z parametrem stopPrice (Bybit wymaga orderFilter=StopOrder)
                order, used_amount = _submit_with_retries(
                    lambda amt: self.exchange.create_order(
                        symbol=ccxt_symbol,
                        type='market',
                        side=side,
                        amount=amt,
                        price=None,
                        params={
                            'stopPrice': entry_price,
                            'triggerDirection': trigger_direction,
                            'orderFilter': 'StopOrder',
                            'reduceOnly': False,
                            'positionIdx': 0,
                            'timeInForce': 'GTC',
                            'category': 'linear',
                        }
                    ),
                    amount,
                )

                logger.info(f"   ✅ Stop order placed! ID: {order.get('id')} @ stopPrice {entry_price:.4f}")
                # Zapamiętaj zlecenie i uruchom watcher fill
                state.pending_stop_order_id = order.get('id')
                state.pending_stop_data = {
                    'direction': direction,
                    'entry_price': entry_price,
                    'stop_loss': stop_loss,
                    'take_profit': take_profit,
                    'amount': used_amount,
                    'leverage': leverage,
                    'trailing_pct': trailing_pct,
                    'signal': signal,
                }

                watcher = threading.Thread(
                    target=self._watch_stop_fill,
                    name=f"WatchStop-{symbol_name}",
                    args=(state, ccxt_symbol, order.get('id')),
                    daemon=True,
                )
                watcher.start()
                logger.info(f"   🔍 Stop watcher started for order {order.get('id')}")
                return
            
        except Exception as e:
            logger.error(f"[{symbol_name}] Failed to open position: {e}", exc_info=True)

    def _watch_stop_fill(self, state: SymbolState, ccxt_symbol: str, order_id: str):
        """Czeka na fill zlecenia stop i po fill ustawia SL/TP oraz monitor."""
        symbol_name = state.config['symbol']
        if not order_id:
            logger.error(f"[{symbol_name}] No order_id provided to stop watcher")
            state.pending_stop_order_id = None
            state.pending_stop_data = None
            return

        max_checks = 600  # ~50 minut przy 5s
        for i in range(max_checks):
            try:
                fetched = self.exchange.fetch_order(order_id, ccxt_symbol)
            except Exception as fetch_err:
                logger.warning(f"[{symbol_name}] ⚠️ fetch_order({order_id}) failed (attempt {i+1}/{max_checks}): {fetch_err}")
                time.sleep(5)
                continue

            status = (fetched or {}).get('status', '')
            filled_amt = (fetched or {}).get('filled') or 0
            avg_price = (fetched or {}).get('average') or (fetched or {}).get('price')

            if status.lower() in ('closed', 'filled') or filled_amt > 0:
                logger.info(f"[{symbol_name}] ✅ Stop order filled (id={order_id})")
                if state.pending_stop_data and avg_price:
                    state.pending_stop_data['entry_price'] = avg_price
                state.pending_stop_order_id = None
                self._finalize_filled_entry(state, ccxt_symbol)
                return

            if status.lower() in ('canceled', 'cancelled', 'rejected', 'expired'):
                logger.info(f"[{symbol_name}] ⛔ Stop order {order_id} {status}, clearing pending")
                state.pending_stop_order_id = None
                state.pending_stop_data = None
                state.waiting_for_first_change = True
                return

            time.sleep(5)

        logger.warning(f"[{symbol_name}] ⏸️ Stop order {order_id} still pending after watcher timeout; leaving it on exchange and keeping trading blocked.")

    def _finalize_filled_entry(self, state: SymbolState, ccxt_symbol: str):
        """Po fill stopu ustawia SL/TP, trailing i uruchamia monitor."""
        data = state.pending_stop_data or {}
        symbol_name = state.config['symbol']
        direction = data.get('direction')
        entry_price = data.get('entry_price')
        stop_loss = data.get('stop_loss')
        take_profit = data.get('take_profit')
        amount = data.get('amount')
        leverage = data.get('leverage') or state.config.get('leverage', 5)
        trailing_pct = data.get('trailing_pct', state.config.get('trailing_stop_pct', 0.5))
        signal = data.get('signal') or {}

        if not entry_price or not stop_loss or not amount or not direction:
            logger.error(f"[{symbol_name}] Missing data to finalize filled entry; clearing pending")
            state.pending_stop_order_id = None
            state.pending_stop_data = None
            return

        position_value_usdt = amount * entry_price / leverage
        state.open_position(direction, entry_price, position_value_usdt)
        state.position_size = amount

        # Ustaw FIXED SL/TP
        logger.info(f"   🛡️  Setting FIXED SL/TP on Bybit (backup protection)...")
        try:
            bybit_symbol = ccxt_symbol.replace("/USDT:USDT", "USDT").replace("/", "")
            params = {
                'category': 'linear',
                'symbol': bybit_symbol,
                'stopLoss': str(stop_loss),
                'positionIdx': 0
            }
            if take_profit:
                params['takeProfit'] = str(take_profit)
                logger.info(f"   📍 Bybit SL: {stop_loss:.4f} | TP: {take_profit:.4f}")
            else:
                logger.info(f"   📍 Bybit SL: {stop_loss:.4f} | TP: DYNAMIC")

            response = self.exchange.private_post_v5_position_trading_stop(params)
            if response.get('retCode') == 0:
                logger.info(f"   ✅ FIXED SL/TP set on Bybit successfully")
            else:
                logger.error(f"   ❌ Failed to set SL/TP: {response.get('retMsg')}")
        except Exception as sl_tp_err:
            logger.error(f"   ❌ Exception setting SL/TP: {sl_tp_err}")
            logger.warning(f"   ⚠️  Position open WITHOUT Bybit SL/TP protection!")

        # Trailing stop (opcjonalnie)
        if state.config.get('use_bybit_trailing_stop'):
            logger.info(f"   🎯 Setting Bybit native trailing stop: {trailing_pct}%")
            success = set_bybit_trailing_stop(
                self.exchange,
                ccxt_symbol,
                direction,
                trailing_pct
            )
            if success:
                logger.info(f"   ✅ Bybit trailing stop activated")
            else:
                logger.warning(f"   ⚠️  Trailing stop setup failed, but fixed SL/TP active")

        logger.info(f"[{symbol_name}] 🚀 {direction} POSITION ACTIVE (protected by Bybit SL/TP)")

        # Uruchom monitor pozycji
        logger.info(f"   🔍 Starting position monitor thread...")

        def _monitor_position():
            monitor_thread_name = f"Monitor-{symbol_name}-{direction}"
            try:
                logger.info(f"[{monitor_thread_name}] 🟢 Monitor thread STARTED")

                fallback_tp_pct = state.config.get('take_profit_pct', 2.0) / 100
                effective_tp = take_profit
                if effective_tp is None:
                    effective_tp = entry_price * (1 + fallback_tp_pct) if direction == 'LONG' else entry_price * (1 - fallback_tp_pct)

                logger.info(f"[{monitor_thread_name}] Entry: {entry_price:.4f} | SL: {stop_loss:.4f} | TP: {effective_tp:.4f}")

                monitor_result = start_position_monitor(
                    symbol=ccxt_symbol,
                    direction=direction,
                    entry_price=entry_price,
                    sl_price=stop_loss,
                    tp_price=effective_tp,
                    timeframe=state.config['timeframe'],
                    max_hold_minutes=state.config.get('max_hold_minutes', 60),
                    soft_tp_trigger_ratio=signal.get('soft_tp_trigger_ratio', 0.7),
                    max_pullback_after_soft_tp=signal.get('max_pullback_after_soft_tp_percent', 0.5),
                    trailing_stop_pct=state.config.get('trailing_stop_pct', 0.5),
                    partial_tp_enabled=state.config.get('partial_tp_enabled', False),
                    partial_tp_level=state.config.get('partial_tp_level', 3.0),
                    partial_tp_percent=state.config.get('partial_tp_percent', 30.0),
                    dynamic_tp_enabled=state.config.get('dynamic_tp_enabled', True)
                )

                logger.info(f"[{monitor_thread_name}] Monitor exit signal: {monitor_result}")

                exit_price = monitor_result.get('last_price', entry_price) if isinstance(monitor_result, dict) else entry_price
                exit_side = 'sell' if direction == 'LONG' else 'buy'
                try:
                    exchange_for_close = create_bybit_client()
                    if state.position_size > 0:
                        exchange_for_close.create_market_order(
                            symbol=ccxt_symbol,
                            side=exit_side,
                            amount=state.position_size,
                        )
                        logger.info(f"[{symbol_name}] ✅ Closed position via monitor ({exit_side})")
                except Exception as close_err:
                    logger.error(f"[{symbol_name}] ❌ Failed to close position after monitor exit: {close_err}")

                state.close_position(exit_price, reason=str(monitor_result.get('status', 'monitor_exit')) if isinstance(monitor_result, dict) else 'monitor_exit')
                state.waiting_for_first_change = True
                logger.info(f"[{monitor_thread_name}] 🔴 Monitor thread FINISHED")

            except Exception as monitor_err:
                logger.error(f"[{monitor_thread_name}] 💥 CRITICAL: Monitor thread CRASHED: {monitor_err}", exc_info=True)
                logger.error(f"[{monitor_thread_name}] ⚠️  Position remains OPEN but UNMONITORED!")
                logger.error(f"[{monitor_thread_name}] ⚠️  Bybit SL/TP will protect, but manual check recommended!")

        monitor_thread = threading.Thread(target=_monitor_position, name=f"Monitor-{symbol_name}", daemon=True)
        monitor_thread.start()
        logger.info(f"   ✅ Monitor thread started: {monitor_thread.name}")

        state.pending_stop_data = None
        state.pending_stop_order_id = None
    
    def run_monitoring_loop(self, check_interval_seconds: int = 60):
        """
        Główna pętla monitoringu z DUAL TIMEFRAME:
        - Symbole 5m: sprawdzane co 5 minut
        - Symbole 15m: sprawdzane na początku każdego bloku 15m (XX:00/15/30/45)
        - Symbole 1h (jeśli są): sprawdzane raz na godzinę (XX:00)
        """
        logger.info("🚀 Starting DUAL TIMEFRAME multi-symbol monitoring loop...")
        # Harmonogram zależny od konfiguracji timeframów
        symbols_1m = [s for s, cfg in TRADING_SYMBOLS.items() if cfg['timeframe'] == '1m']
        symbols_5m = [s for s, cfg in TRADING_SYMBOLS.items() if cfg['timeframe'] == '5m']
        symbols_15m = [s for s, cfg in TRADING_SYMBOLS.items() if cfg['timeframe'] == '15m']
        symbols_1h = [s for s, cfg in TRADING_SYMBOLS.items() if cfg['timeframe'] == '1h']

        names_1m = ', '.join([TRADING_SYMBOLS[s]['symbol'] for s in symbols_1m]) or 'none'
        names_5m = ', '.join([TRADING_SYMBOLS[s]['symbol'] for s in symbols_5m]) or 'none'
        names_15m = ', '.join([TRADING_SYMBOLS[s]['symbol'] for s in symbols_15m]) or 'none'
        names_1h = ', '.join([TRADING_SYMBOLS[s]['symbol'] for s in symbols_1h]) or 'none'

        if symbols_1m:
            logger.info(f"📅 1m symbols: {names_1m} -> checked every minute")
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

        # Inicjalizacja historii świec - zaciągnij 3 ostatnie świece i sprawdź czy już była zmiana
        self.initialize_candle_history()
        
        logger.info(f"\n📊 PORTFOLIO CONFIGURATION:")
        logger.info(f"   1m symbols: {names_1m}")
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

        # Sprawdź 1m symbole
        if symbols_1m:
            logger.info(f"📊 Fetching latest 1m candles for: {names_1m}")
            self._analyze_specific_symbols(symbols_1m)
        
        logger.info("\n✅ Initial analysis complete. Switching to normal schedule...")

        # Zainicjuj kolory HA i wykrywaj pierwszy flip, aby zdjąć blokadę waiting_for_first_change
        self.update_all_candle_colors()
        
        # Czekaj na najbliższe zamknięcie świecy (1m jeśli jest, inaczej 5m) przed główną pętlą
        if symbols_1m:
            logger.info("\n⏰ Synchronizing with next 1m candle close...")
            self.wait_for_next_candle_close(timeframe="1m")
        else:
            logger.info("\n⏰ Synchronizing with next 5m candle close...")
            self.wait_for_next_candle_close(timeframe="5m")

        iteration_1m = 0
        iteration_1h = 0

        while True:
            iteration_1m += 1
            # Automatyczna synchronizacja stanu pozycji z giełdą (Bybit)
            self.check_positions()
            # Czekaj do zamknięcia 1m świecy (lub 5m, jeśli nie ma 1m symboli)
            if iteration_1m > 1:
                if symbols_1m:
                    self.wait_for_next_candle_close(timeframe="1m")
                else:
                    self.wait_for_next_candle_close(timeframe="5m")

            # Aktualizuj kolory HA i zdejmuj blokadę po pierwszej zmianie koloru
            self.update_all_candle_colors()
            current_time = datetime.now()
            logger.info(f"\n{'='*70}")
            logger.info(f"1M ITERATION #{iteration_1m} @ {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
            logger.info(f"{'='*70}")
            
            try:
                # Sprawdź czy to pełna godzina / blok 15m / blok 5m / zawsze 1m
                is_hourly_check = current_time.minute == 0
                is_15m_check = (current_time.minute % 15) == 0
                is_5m_check = (current_time.minute % 5) == 0

                # 1m symbole analizujemy każdą iterację
                if symbols_1m:
                    logger.info("📊 [1M] Analyzing 1m symbols...")
                    self._analyze_specific_symbols(symbols_1m)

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
                    if symbols_5m and is_5m_check:
                        logger.info("📊 [5M] Analyzing 5m symbols...")
                        self._analyze_specific_symbols(symbols_5m)
                else:
                    # Nie godzinna iteracja - 1m (zawsze), 5m co 5 minut, 15m co 15 minut
                    if symbols_5m or symbols_15m:
                        logger.info(f"⏱️  INTRADAY CHECK (1m always + 5m/15m when due)")

                    # Sprawdź pozycje (szybkie, 1m/5m/15m)
                    for ccxt_symbol in symbols_1m + symbols_5m + symbols_15m:
                        state = self.symbols[ccxt_symbol]
                        if state.position_open:
                            logger.info(f"[{state.config['symbol']}] Position active: {state.position_direction} @ {state.entry_price:.6f}")
                    
                    # Sprawdź 5m symbole (co 5 minut)
                    if symbols_5m and is_5m_check:
                        logger.info("📊 [5M] Analyzing 5m symbols...")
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
