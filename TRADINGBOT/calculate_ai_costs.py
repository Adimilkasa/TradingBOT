# calculate_ai_costs.py
"""
Kalkulator kosztów zapytań do OpenAI GPT-4.1-mini
"""

# ================================================================
# CENNIK OpenAI GPT-4.1-MINI (grudzień 2024)
# https://openai.com/api/pricing/
# ================================================================

# Input (prompt tokens)
PRICE_INPUT_PER_1M_TOKENS = 0.15      # $0.15 za 1,000,000 tokenów
# Output (completion tokens)  
PRICE_OUTPUT_PER_1M_TOKENS = 0.60     # $0.60 za 1,000,000 tokenów

# Dla ułatwienia - przeliczamy na 1000 tokenów
PRICE_INPUT_PER_1K = PRICE_INPUT_PER_1M_TOKENS / 1000    # $0.00015
PRICE_OUTPUT_PER_1K = PRICE_OUTPUT_PER_1M_TOKENS / 1000  # $0.0006


def calculate_single_request_cost(input_tokens, output_tokens):
    """Koszt pojedynczego zapytania"""
    input_cost = (input_tokens / 1000) * PRICE_INPUT_PER_1K
    output_cost = (output_tokens / 1000) * PRICE_OUTPUT_PER_1K
    total_cost = input_cost + output_cost
    return {
        "input_cost_usd": input_cost,
        "output_cost_usd": output_cost,
        "total_cost_usd": total_cost,
        "total_cost_pln": total_cost * 4.0  # Przybliżony kurs USD/PLN
    }


def analyze_current_situation():
    """Analiza obecnej sytuacji z dużym payload'em"""
    
    print("=" * 80)
    print("ANALIZA KOSZTÓW ZAPYTAŃ DO OPENAI GPT-4.1-MINI")
    print("=" * 80)
    print()
    
    # Obecna sytuacja
    print("📊 OBECNA SYTUACJA (pełny cache, wszystkie świece):")
    print("-" * 80)
    
    system_prompt_tokens = 2000  # Szacunek dla SYSTEM_PROMPT w ai_brain.py
    current_payload_tokens = 84229  # Z analyze_payload_size.py
    current_input_tokens = system_prompt_tokens + current_payload_tokens
    current_output_tokens = 500  # Szacunek dla JSON response AI
    
    print(f"  System prompt:     ~{system_prompt_tokens:>6,} tokenów")
    print(f"  User payload:      ~{current_payload_tokens:>6,} tokenów")
    print(f"  ────────────────────────────────")
    print(f"  Input RAZEM:       ~{current_input_tokens:>6,} tokenów")
    print(f"  Output (response): ~{current_output_tokens:>6,} tokenów")
    print()
    
    current = calculate_single_request_cost(current_input_tokens, current_output_tokens)
    
    print(f"💰 KOSZT JEDNEGO ZAPYTANIA:")
    print(f"  Input:  ${current['input_cost_usd']:.6f} USD")
    print(f"  Output: ${current['output_cost_usd']:.6f} USD")
    print(f"  ────────────────────────────────")
    print(f"  RAZEM:  ${current['total_cost_usd']:.6f} USD (~{current['total_cost_pln']:.4f} PLN)")
    print()
    
    # Backtest 81 sygnałów
    print("🔬 KOSZT BACKTESTU (81 sygnałów):")
    print("-" * 80)
    backtest_cost_usd = current['total_cost_usd'] * 81
    backtest_cost_pln = current['total_cost_pln'] * 81
    print(f"  81 sygnałów × ${current['total_cost_usd']:.6f}")
    print(f"  = ${backtest_cost_usd:.2f} USD (~{backtest_cost_pln:.2f} PLN)")
    print()
    
    # Koszt LIVE tradingu
    print("📈 KOSZT LIVE TRADINGU (szacunki):")
    print("-" * 80)
    scenarios = [
        ("1 sygnał/godzinę × 24h/dzień", 24),
        ("1 sygnał/15min × 24h/dzień", 96),
        ("100 sygnałów/dzień", 100),
        ("1000 sygnałów/miesiąc", 1000),
    ]
    
    for label, count in scenarios:
        cost_usd = current['total_cost_usd'] * count
        cost_pln = current['total_cost_pln'] * count
        print(f"  {label}:")
        print(f"    ${cost_usd:.2f} USD (~{cost_pln:.2f} PLN)")
    print()
    
    print("=" * 80)
    print()
    
    # Optymalizacja
    print("=" * 80)
    print("🎯 PO OPTYMALIZACJI (tylko ostatnie 100 świec z każdego TF):")
    print("-" * 80)
    
    optimized_payload_tokens = 10000  # Szacunek po redukcji
    optimized_input_tokens = system_prompt_tokens + optimized_payload_tokens
    optimized_output_tokens = 500
    
    print(f"  System prompt:     ~{system_prompt_tokens:>6,} tokenów")
    print(f"  User payload:      ~{optimized_payload_tokens:>6,} tokenów (zamiast {current_payload_tokens:,})")
    print(f"  ────────────────────────────────")
    print(f"  Input RAZEM:       ~{optimized_input_tokens:>6,} tokenów")
    print(f"  Output (response): ~{optimized_output_tokens:>6,} tokenów")
    print()
    
    optimized = calculate_single_request_cost(optimized_input_tokens, optimized_output_tokens)
    
    print(f"💰 KOSZT JEDNEGO ZAPYTANIA (po optymalizacji):")
    print(f"  Input:  ${optimized['input_cost_usd']:.6f} USD")
    print(f"  Output: ${optimized['output_cost_usd']:.6f} USD")
    print(f"  ────────────────────────────────")
    print(f"  RAZEM:  ${optimized['total_cost_usd']:.6f} USD (~{optimized['total_cost_pln']:.4f} PLN)")
    print()
    
    # Oszczędności
    savings_per_request_usd = current['total_cost_usd'] - optimized['total_cost_usd']
    savings_per_request_pln = current['total_cost_pln'] - optimized['total_cost_pln']
    savings_pct = (savings_per_request_usd / current['total_cost_usd']) * 100
    
    print(f"💵 OSZCZĘDNOŚCI NA JEDNYM ZAPYTANIU:")
    print(f"  ${savings_per_request_usd:.6f} USD (~{savings_per_request_pln:.4f} PLN)")
    print(f"  Redukcja: {savings_pct:.1f}%")
    print()
    
    # Backtest po optymalizacji
    print("🔬 KOSZT BACKTESTU (81 sygnałów) - PO OPTYMALIZACJI:")
    print("-" * 80)
    backtest_opt_usd = optimized['total_cost_usd'] * 81
    backtest_opt_pln = optimized['total_cost_pln'] * 81
    backtest_savings_usd = backtest_cost_usd - backtest_opt_usd
    backtest_savings_pln = backtest_cost_pln - backtest_opt_pln
    
    print(f"  81 sygnałów × ${optimized['total_cost_usd']:.6f}")
    print(f"  = ${backtest_opt_usd:.2f} USD (~{backtest_opt_pln:.2f} PLN)")
    print(f"  Oszczędność: ${backtest_savings_usd:.2f} USD (~{backtest_savings_pln:.2f} PLN)")
    print()
    
    # LIVE po optymalizacji
    print("📈 KOSZT LIVE TRADINGU - PO OPTYMALIZACJI:")
    print("-" * 80)
    for label, count in scenarios:
        cost_usd = optimized['total_cost_usd'] * count
        cost_pln = optimized['total_cost_pln'] * count
        old_cost_usd = current['total_cost_usd'] * count
        savings_usd = old_cost_usd - cost_usd
        print(f"  {label}:")
        print(f"    ${cost_usd:.2f} USD (~{cost_pln:.2f} PLN)")
        print(f"    Oszczędność: ${savings_usd:.2f} USD/okres")
    print()
    
    print("=" * 80)
    print("🎓 WNIOSKI:")
    print("=" * 80)
    print(f"1. Obecnie jedno zapytanie kosztuje: ${current['total_cost_usd']:.6f} USD (~{current['total_cost_pln']:.4f} PLN)")
    print(f"2. Po optymalizacji (100 świec): ${optimized['total_cost_usd']:.6f} USD (~{optimized['total_cost_pln']:.4f} PLN)")
    print(f"3. Oszczędność: {savings_pct:.1f}% na każdym zapytaniu")
    print()
    print(f"4. Backtest (81 sygnałów):")
    print(f"   - Teraz: ${backtest_cost_usd:.2f} USD (~{backtest_cost_pln:.2f} PLN)")
    print(f"   - Po opt: ${backtest_opt_usd:.2f} USD (~{backtest_opt_pln:.2f} PLN)")
    print(f"   - Oszczędność: ${backtest_savings_usd:.2f} USD")
    print()
    print(f"5. LIVE trading (100 sygnałów/dzień):")
    print(f"   - Teraz: ${current['total_cost_usd'] * 100:.2f} USD/dzień")
    print(f"   - Po opt: ${optimized['total_cost_usd'] * 100:.2f} USD/dzień")
    print()
    print("⚠️ WAŻNE: Optymalizacja nie tylko obniży koszty, ale również:")
    print("   - Uniknie rate limit errors (429)")
    print("   - Przyspieszy czas odpowiedzi API")
    print("   - Zmniejszy ryzyko timeout'ów")
    print("=" * 80)


if __name__ == "__main__":
    analyze_current_situation()
