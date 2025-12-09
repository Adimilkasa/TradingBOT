"""
XRP Scalping Strategy - 5min Timeframe
=======================================
Dedykowana strategia dla XRP z agresywnym trailing stop i TP 1:2

Parametry:
- Timeframe: 5min (szybkie wejścia/wyjścia)
- Trailing Stop: 0.3% (ciasny, maksymalizuje zysk)
- Risk/Reward: 1:2 (SL 1%, TP 2%)
- Body threshold: 30% (jak główna strategia)

Różnice vs główna strategia:
- Węższy trailing stop (0.3% vs 0.5%)
- Krótszy timeframe (5min vs 1h)
- Take profit aktywny (2% target)
- Szybsze exity (max 12 świec = 1h holding time)
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategies.kameleon import KameleonStrategy
from typing import Dict, Any


class KameleonXRPScalping(KameleonStrategy):
    """
    XRP Scalping - agresywna wersja strategii Kameleon dla 5min
    """
    
    def __init__(self, *args, **kwargs):
        # Override parametrów dla scalping
        kwargs['timeframe'] = '5m'
        kwargs['trailing_stop_pct'] = 0.3  # Ciasny trailing (0.3% vs 0.5%)
        kwargs['risk_pct'] = 1.0  # 1% risk per trade
        kwargs['atr_filter'] = False  # Wyłącz ATR dla 5m (zbyt restrykcyjny)
        
        super().__init__(*args, **kwargs)
        
        self.variant_name = "XRP_SCALPING_5M"
        
        # XRP-specific parameters
        self.take_profit_pct = 2.0  # 2% take profit (1:2 R:R)
        self.max_bars_hold = 12  # Max 12x5min = 60min holding time
        self.enable_take_profit = True  # Aktywuj TP dla scalping
        
        self.logger.info(f"[{self.variant_name}] Initialized XRP Scalping Strategy")
        self.logger.info(f"  Timeframe: {self.timeframe}")
        self.logger.info(f"  Trailing Stop: {self.trailing_stop_pct}%")
        self.logger.info(f"  Take Profit: {self.take_profit_pct}% (R:R 1:2)")
        self.logger.info(f"  Max Hold: {self.max_bars_hold} bars ({self.max_bars_hold * 5}min)")
        self.logger.info(f"  ATR Filter: {'ENABLED' if self.atr_filter else 'DISABLED (optimized for 5m)'}")
    
    def analyze(
        self,
        symbol: str,
        direction: str,
        candles: Dict[str, list],
        strategic_context: Dict[str, Any],
        consult_ai: bool = False  # Wyłącz AI dla szybkości
    ) -> Dict[str, Any]:
        """
        Analiza z modyfikacjami dla scalping
        """
        # Wywołaj bazową analizę
        result = super().analyze(symbol, direction, candles, strategic_context, consult_ai=False)
        
        # Jeśli jest sygnał, dodaj parametry scalping
        if result and result.get('should_trade'):
            entry_price = result.get('entry_price')
            sl_price = result.get('stop_loss')
            
            if entry_price and sl_price:
                # Oblicz TP (1:2 risk:reward)
                sl_distance = abs(entry_price - sl_price)
                tp_distance = sl_distance * 2  # 1:2 R:R
                
                if direction == "LONG":
                    tp_price = entry_price + tp_distance
                else:  # SHORT
                    tp_price = entry_price - tp_distance
                
                # Dodaj TP do wyniku
                result['take_profit'] = tp_price
                result['take_profit_pct'] = self.take_profit_pct
                result['max_bars_hold'] = self.max_bars_hold
                result['strategy_variant'] = self.variant_name
                # Struktura zgodna z egzekutorem (fallback dla tp_params)
                result['tp_params'] = {
                    'type': 'fixed_price',
                    'price': tp_price
                }
                
                self.logger.info(f"[{self.variant_name}] {direction} Signal:")
                self.logger.info(f"  Entry: {entry_price:.4f}")
                self.logger.info(f"  SL: {sl_price:.4f} ({result.get('sl_distance_pct', 0):.2f}%)")
                self.logger.info(f"  TP: {tp_price:.4f} ({self.take_profit_pct:.2f}%)")
                self.logger.info(f"  R:R = 1:2")
        
        return result
    
    def calculate_position_size(self, capital: float, entry_price: float, sl_price: float, leverage: float = 10) -> float:
        """
        Oblicz wielkość pozycji dla 1% risk
        """
        risk_amount = capital * (self.risk_pct / 100)  # 1% kapitału
        sl_distance_pct = abs(entry_price - sl_price) / entry_price
        
        # Position size = risk / (sl_distance * leverage)
        position_value = risk_amount / sl_distance_pct
        position_size = (position_value * leverage) / entry_price
        
        return position_size
