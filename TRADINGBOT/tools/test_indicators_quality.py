#!/usr/bin/env python3
"""
Test nowych wskaźników z quality metrics (edge cases handling).
Pokazuje jak funkcje ema() i rsi() obsługują:
- za mało danych
- outliers (anomalie cenowe)
- wartości None/NaN
"""
import sys
import json
from pathlib import Path

# Dodaj ścieżkę do głównego katalogu
sys.path.insert(0, str(Path(__file__).parent.parent))

from utils.candles import ema, rsi, sanitize_values

def print_section(title):
    print("\n" + "="*70)
    print(f"  {title}")
    print("="*70)

def print_result(label, result):
    print(f"\n{label}:")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    print("\n" + "="*70)
    print("  TEST WSKAŹNIKÓW Z QUALITY METRICS")
    print("="*70)
    
    # ========================================================================
    # Test 1: Normalne dane (wystarczająca ilość, bez anomalii)
    # ========================================================================
    print_section("Test 1: Normalne dane (50 świec, brak anomalii)")
    
    normal_prices = [45000 + i * 10 for i in range(50)]  # Lekki trend wzrostowy
    
    ema_result = ema(normal_prices, 20, "BTC/USDT", "5m")
    print_result("EMA(20) na normalnych danych", ema_result)
    
    rsi_result = rsi(normal_prices, 14, "BTC/USDT", "5m")
    print_result("RSI(14) na normalnych danych", rsi_result)
    
    # ========================================================================
    # Test 2: Za mało danych
    # ========================================================================
    print_section("Test 2: Za mało danych (10 świec, wymaga 20)")
    
    insufficient_prices = [45000 + i * 10 for i in range(10)]
    
    ema_result = ema(insufficient_prices, 20, "BTC/USDT", "5m")
    print_result("EMA(20) z za małą ilością danych", ema_result)
    
    rsi_result = rsi(insufficient_prices, 14, "BTC/USDT", "5m")
    print_result("RSI(14) z za małą ilością danych", rsi_result)
    
    # ========================================================================
    # Test 3: Outliers (anomalie cenowe)
    # ========================================================================
    print_section("Test 3: Dane z outliers (flash crash / pump)")
    
    prices_with_outliers = [45000 + i * 10 for i in range(50)]
    # Wstrzykujemy anomalie
    prices_with_outliers[25] = 100000  # Flash pump (+122%)
    prices_with_outliers[30] = 5000    # Flash crash (-89%)
    
    ema_result = ema(prices_with_outliers, 20, "BTC/USDT", "5m")
    print_result("EMA(20) z outliers", ema_result)
    
    rsi_result = rsi(prices_with_outliers, 14, "BTC/USDT", "5m")
    print_result("RSI(14) z outliers", rsi_result)
    
    # ========================================================================
    # Test 4: Dane z None i wartościami nieprawidłowymi
    # ========================================================================
    print_section("Test 4: Dane z None, NaN, ujemnymi wartościami")
    
    dirty_prices = [45000, 45100, None, 45200, float('nan'), 45300, -999, 45400, 45500]
    dirty_prices.extend([45000 + i * 10 for i in range(10, 50)])  # Dokładamy więcej danych
    
    sanitized = sanitize_values(dirty_prices, "BTC/USDT", "test_context")
    print_result("Sanitize_values() na brudnych danych", sanitized)
    
    ema_result = ema(dirty_prices, 20, "BTC/USDT", "5m")
    print_result("EMA(20) po sanityzacji", ema_result)
    
    # ========================================================================
    # Test 5: Confidence degradation (48 świec zamiast 50)
    # ========================================================================
    print_section("Test 5: Confidence degradation (96% kompletności danych)")
    
    almost_complete = [45000 + i * 10 for i in range(48)]  # 48/50 = 96%
    
    ema_result = ema(almost_complete, 50, "BTC/USDT", "5m")
    print_result("EMA(50) z 48 świec (confidence: 0.96)", ema_result)
    
    # ========================================================================
    # Test 6: Edge case - wszystkie wartości to outliers
    # ========================================================================
    print_section("Test 6: Edge case - ekstremalne outliers (wszystkie wartości)")
    
    extreme_outliers = [1000000, 500, 2000000, 300, 1500000]  # Ogromna zmienność
    
    ema_result = ema(extreme_outliers, 3, "TEST/USDT", "1m")
    print_result("EMA(3) na ekstremalnych outliers", ema_result)
    
    # ========================================================================
    # Podsumowanie
    # ========================================================================
    print("\n" + "="*70)
    print("  PODSUMOWANIE")
    print("="*70)
    print("""
✅ Wskaźniki teraz zwracają quality metrics:
   - value: wartość wskaźnika (lub None jeśli invalid)
   - confidence: pewność obliczenia (0.0 - 1.0)
   - data_points: ile świec użyto
   - required_points: ile było wymagane
   - outliers_removed: ile anomalii usunięto
   - invalid_removed: ile None/NaN/inf usunięto
   - valid: czy wynik jest wiarygodny

✅ AI dostaje pełny kontekst jakości danych i może:
   - Odrzucić sygnał jeśli confidence < 0.9
   - Być ostrożniejsze jeśli wykryto outliers
   - Preferować DELAY gdy brakuje danych

✅ Bezpieczeństwo:
   - Bot nie podejmie decyzji na złych danych "w ciemno"
   - Każda anomalia jest logowana
   - Transparentność dla analizy post-trade
    """)
    print("="*70 + "\n")
