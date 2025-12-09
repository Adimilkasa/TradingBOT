# Ustawienia TradingBOT

TRADING_SYMBOLS = {
    "SOL/USDT:USDT": {
        "symbol": "SOLUSDT",
        "capital_pct": 25,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "15m",
        "leverage": 10,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "entry_threshold": 0.1,
        "close_on_opposite_candle": True,
    },
    "1000BONK/USDT:USDT": {
        "symbol": "1000BONKUSDT",
        "capital_pct": 25,
        "max_positions": 1,
        "strategy": "kameleon",
        "timeframe": "15m",
        "leverage": 8,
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
        "leverage": 5,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.5,
        "entry_threshold": 0.1,
        "close_on_opposite_candle": True,
    },
    "XRP/USDT:USDT": {
        "symbol": "XRPUSDT",
        "capital_pct": 25,
        "max_positions": 1,
        "strategy": "kameleon_xrp_scalping",
        "timeframe": "5m",
        "leverage": 20,
        "use_bybit_trailing_stop": True,
        "trailing_stop_pct": 0.3,
        "take_profit_pct": 2.0,
        "max_hold_minutes": 60,
        "close_on_opposite_candle": True,
    },
}

RESERVED_CAPITAL_PCT = 10

# Synchronizacja pozycji z giełdą przy starcie
SYNC_POSITIONS_ON_START = True
