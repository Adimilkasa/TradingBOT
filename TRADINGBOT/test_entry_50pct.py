"""
Test strategii Kameleon 1h z wejściem na 50% korpusu świecy
"""
import sys
from backtest_kameleon import run_backtest

if __name__ == "__main__":
    print("="*70)
    print("TEST: Wejście na 50% korpusu świecy")
    print("="*70)
    
    # Nadpisz parametr entry_threshold w strategii
    from strategies.kameleon import KameleonStrategy
    original_calculate = KameleonStrategy._calculate_entry_params
    
    def calculate_with_50pct(self, signal_candle, direction, current_ema50):
        return original_calculate(self, signal_candle, direction, current_ema50, entry_threshold=0.5)
    
    KameleonStrategy._calculate_entry_params = calculate_with_50pct
    
    # Uruchom backtest
    results = run_backtest(
        symbol="BTCUSDT",
        timeframe="1h",
        days=30,
        trailing_mode="adaptive",
        leverage=5.0
    )
    
    print("\n" + "="*70)
    print("WYNIK: 50% korpusu")
    print("="*70)
