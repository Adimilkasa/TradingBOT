"""
Market Commentary Extension for Kameleon Strategy
Detailed human-readable analysis z emoji, progress bars, predictions
"""

from typing import Dict, Any, List
from datetime import datetime


def calculate_setup_progress(filters_passed: List[str], filters_failed: List[str]) -> Dict[str, Any]:
    """
    Oblicza progress setupu (ile kryteriów spełnionych).
    
    Returns:
        {
            "total_criteria": int,
            "passed_criteria": int,
            "progress_pct": float,
            "progress_bar": str (emoji bar)
        }
    """
    total = len(filters_passed) + len(filters_failed)
    passed = len(filters_passed)
    progress_pct = (passed / total * 100) if total > 0 else 0
    
    # Emoji progress bar: ████████░░ (10 blocks)
    filled_blocks = int(progress_pct / 10)
    empty_blocks = 10 - filled_blocks
    progress_bar = "█" * filled_blocks + "░" * empty_blocks
    
    return {
        "total_criteria": total,
        "passed_criteria": passed,
        "progress_pct": progress_pct,
        "progress_bar": progress_bar
    }


def predict_next_step(symbol: str, direction: str, ha_candles: List[Dict], 
                     ema50: List[float], filters_passed: List[str], 
                     filters_failed: List[str], waiting_for_first_change: bool) -> str:
    """
    Przewiduje co musi się stać w następnej świecy aby powstał sygnał.
    
    Returns:
        str: Human-readable prediction
    """
    last_ha = ha_candles[-1]
    current_ema50 = ema50[-1]
    is_green = last_ha['is_green']
    is_red = last_ha['is_red']
    
    prediction = []
    prediction.append("\n   🔮 PROGNOZA NASTĘPNEJ ŚWIECY")
    prediction.append(f"      📍 Co musi się wydarzyć dla wejścia {direction}:")
    
    if waiting_for_first_change:
        # Czeka na first color change
        if direction == "LONG":
            if is_red:
                prediction.append("         1. Świeca HA zmienia się na ZIELONĄ (bycze odwrócenie) ← KRYTYCZNE")
                prediction.append("         2. Korpus zielonej świecy ≥ 30% całego zakresu")
                prediction.append(f"         3. Zielona świeca zamyka się powyżej EMA50 ${current_ema50:.4f}")
            else:
                prediction.append("         1. Poczekaj najpierw na CZERWONĄ świecę korekcyjną")
                prediction.append("         2. Potem ZIELONE odwrócenie (pierwsza zmiana koloru)")
                prediction.append("         3. Zielony korpus ≥ 30% zakresu")
        else:  # SHORT
            if is_green:
                prediction.append("         1. Świeca HA zmienia się na CZERWONĄ (niedźwiedzie odwrócenie) ← KRYTYCZNE")
                prediction.append("         2. Korpus czerwonej świecy ≥ 30% całego zakresu")
                prediction.append(f"         3. Czerwona świeca zamyka się poniżej EMA50 ${current_ema50:.4f}")
            else:
                prediction.append("         1. Poczekaj najpierw na ZIELONĄ świecę korekcyjną")
                prediction.append("         2. Potem CZERWONE odwrócenie (pierwsza zmiana koloru)")
                prediction.append("         3. Czerwony korpus ≥ 30% zakresu")
    else:
        # Już tradinguje - szuka setupu
        if direction == "LONG":
            if is_green:
                prediction.append("         1. Poczekaj na CZERWONĄ korektę (cofnięcie)")
                prediction.append("         2. Potem ZIELONA świeca odwrócenia")
                prediction.append("         3. Zielony korpus ≥ 30% zakresu")
                prediction.append(f"         4. Zamknięcie powyżej EMA50 ${current_ema50:.4f}")
            else:
                prediction.append("         1. Świeca HA zmienia się na ZIELONĄ (bycze odwrócenie) ← NASTĘPNY KROK")
                prediction.append("         2. Korpus zielonej świecy ≥ 30% całego zakresu")
                prediction.append(f"         3. Zielona świeca zamyka się powyżej EMA50 ${current_ema50:.4f}")
        else:  # SHORT
            if is_red:
                prediction.append("         1. Poczekaj na ZIELONĄ korektę (odbicie)")
                prediction.append("         2. Potem CZERWONA świeca odwrócenia")
                prediction.append("         3. Czerwony korpus ≥ 30% zakresu")
                prediction.append(f"         4. Zamknięcie poniżej EMA50 ${current_ema50:.4f}")
            else:
                prediction.append("         1. Świeca HA zmienia się na CZERWONĄ (niedźwiedzie odwrócenie) ← NASTĘPNY KROK")
                prediction.append("         2. Korpus czerwonej świecy ≥ 30% całego zakresu")
                prediction.append(f"         3. Czerwona świeca zamyka się poniżej EMA50 ${current_ema50:.4f}")
    
    # Scenario przykładowy
    prediction.append("")
    if direction == "LONG":
        prediction.append("      💡 Scenariusz: Jeśli następna świeca będzie ZIELONA z mocnym korpusem:")
        prediction.append("         → Sygnał LONG zostanie uruchomiony")
        prediction.append(f"         → Wejście: ~${last_ha['close']:.4f} (30% zielonego korpusu od dołu)")
        prediction.append("         → SL: dolny knot zielonej świecy")
    else:
        prediction.append("      💡 Scenariusz: Jeśli następna świeca będzie CZERWONA z mocnym korpusem:")
        prediction.append("         → Sygnał SHORT zostanie uruchomiony")
        prediction.append(f"         → Wejście: ~${last_ha['close']:.4f} (30% czerwonego korpusu od góry)")
        prediction.append("         → SL: górny knot czerwonej świecy")
    
    return "\n".join(prediction)


def market_interpretation(symbol: str, direction: str, ha_candles: List[Dict],
                         ema50: List[float], trend_state: Dict, filters_passed: List[str],
                         filters_failed: List[str], signal_result: Dict) -> str:
    """
    Generuje AI-style interpretację stanu rynku.
    """
    last_ha = ha_candles[-1]
    current_price = last_ha['close']
    current_ema50 = ema50[-1]
    is_green = last_ha['is_green']
    trend = trend_state['trend']
    
    # Analiza sytuacji
    body_pct = (last_ha['body_size'] / last_ha['total_size'] * 100) if last_ha['total_size'] > 0 else 0
    price_vs_ema = ((current_price - current_ema50) / current_ema50) * 100
    
    interpretation = []
    interpretation.append("\n   💭 INTERPRETACJA RYNKU")
    
    # Body strength
    if body_pct >= 70:
        body_strength = "bardzo mocna"
    elif body_pct >= 50:
        body_strength = "mocna"
    elif body_pct >= 30:
        body_strength = "umiarkowana"
    else:
        body_strength = "słaba"
    
    # Trend comment
    if trend == "UPTREND":
        if is_green:
            trend_comment = f"{body_strength.capitalize()} zielona świeca w ugruntowanym trendzie wzrostowym."
        else:
            trend_comment = f"{body_strength.capitalize()} czerwona świeca w trendzie wzrostowym sugeruje zdrowe cofnięcie."
    elif trend == "DOWNTREND":
        if is_green:
            trend_comment = f"{body_strength.capitalize()} zielona świeca w trendzie spadkowym - potencjalne odwrócenie lub odbicie."
        else:
            trend_comment = f"{body_strength.capitalize()} czerwona świeca kontynuuje momentum trendu spadkowego."
    else:
        trend_comment = "Rynek w strefie neutralnej - brak wyraźnego kierunku."
    
    interpretation.append(f"      {trend_comment}")
    
    # EMA50 position
    if abs(price_vs_ema) < 1:
        ema_comment = "Cena blisko EMA50 - faza konsolidacji."
    elif price_vs_ema > 0:
        ema_comment = f"Cena {abs(price_vs_ema):.1f}% powyżej EMA50 - struktura bycza nienaruszona."
    else:
        ema_comment = f"Cena {abs(price_vs_ema):.1f}% poniżej EMA50 - struktura niedźwiedzia."
    
    interpretation.append(f"      {ema_comment}")
    
    # Setup status
    if signal_result.get('should_trade'):
        setup_comment = f"Setup {direction} potwierdzony - wszystkie kryteria spełnione. Gotowe do wejścia."
    else:
        missing_count = len(filters_failed)
        if missing_count == 1:
            setup_comment = f"Setup {len(filters_passed)}/{len(filters_passed)+len(filters_failed)} - brakuje tylko 1 kryterium."
        else:
            setup_comment = f"Setup {len(filters_passed)}/{len(filters_passed)+len(filters_failed)} - potrzeba jeszcze {missing_count} kryteriów."
    
    interpretation.append(f"      {setup_comment}")
    
    # Next action
    if filters_failed:
        main_blocker = filters_failed[0]
        if "waiting_for_first_change" in main_blocker:
            interpretation.append("      Aktualnie czekam na pierwszą zmianę koloru aby aktywować trading.")
        elif "no_signal_candle" in main_blocker or "correction" in main_blocker.lower():
            if direction == "LONG":
                interpretation.append("      Czekam na cofnięcie (czerwona HA) i potem zielone odwrócenie.")
            else:
                interpretation.append("      Czekam na odbicie (zielona HA) i potem czerwone odwrócenie.")
    
    return "\n".join(interpretation)


def generate_detailed_commentary(symbol: str, timeframe: str, direction: str, 
                                ha_candles: List[Dict], ema50: List[float],
                                trend_state: Dict, signal_result: Dict, 
                                trailing_stop_pct: float,
                                waiting_for_first_change: bool = False) -> str:
    """
    Generuje detailed human-readable market commentary.
    
    Args:
        symbol: Symbol (np. BTCUSDT)
        timeframe: Timeframe (1h, 5m)
        direction: LONG lub SHORT
        ha_candles: Lista HA candles
        ema50: Lista EMA50 values
        trend_state: Trend state dict
        signal_result: Wynik analyze() z wszystkimi filtrami
        trailing_stop_pct: Trailing stop %
        waiting_for_first_change: Czy czeka na first color change
    
    Returns:
        str: Formatted commentary z emoji, progress bar, predictions
    """
    if not ha_candles or not ema50 or len(ema50) < 2:
        return f"\n[{symbol}] Insufficient data for commentary\n"
    
    # Dane
    last_ha = ha_candles[-1]
    current_price = last_ha['close']
    current_ema50 = ema50[-1]
    
    # Progress
    filters_passed = signal_result.get('filters_passed', [])
    filters_failed = signal_result.get('filters_failed', [])
    progress = calculate_setup_progress(filters_passed, filters_failed)
    
    # Build commentary
    lines = []
    lines.append("\n" + "="*70)
    lines.append(f"📊 [{symbol} {timeframe}] SZCZEGÓŁOWA ANALIZA RYNKU @ {datetime.now().strftime('%H:%M:%S')}")
    lines.append("   " + "━"*66)
    
    # CURRENT CANDLE
    candle_icon = "🟢" if last_ha['is_green'] else "🔴"
    candle_color = "ZIELONA" if last_ha['is_green'] else "CZERWONA"
    body_pct = (last_ha['body_size'] / last_ha['total_size'] * 100) if last_ha['total_size'] > 0 else 0
    price_change_pct = ((last_ha['close'] - last_ha['open']) / last_ha['open'] * 100) if last_ha['open'] > 0 else 0
    
    lines.append("")
    lines.append("   🕐 AKTUALNA ŚWIECA (Heikin-Ashi)")
    lines.append(f"      Kolor: {candle_icon} {candle_color}")
    lines.append(f"      Open: ${last_ha['open']:.4f} → Close: ${last_ha['close']:.4f} (Δ {price_change_pct:+.2f}%)")
    
    body_status = "MOCNY KORPUS ✅" if body_pct >= 30 else "SŁABY KORPUS ⚠️"
    lines.append(f"      Korpus: {body_pct:.1f}% całego zakresu ({body_status})")
    lines.append(f"      Zakres: ${last_ha['wick_low']:.4f} - ${last_ha['wick_high']:.4f}")
    
    # TREND ANALYSIS
    trend_icon = "📈" if trend_state['trend'] == "UPTREND" else "📉" if trend_state['trend'] == "DOWNTREND" else "↔️"
    price_vs_ema_pct = ((current_price - current_ema50) / current_ema50) * 100
    ema_slope_pct = trend_state.get('ema_slope', 0) * 100
    
    lines.append("")
    lines.append("   📈 ANALIZA TRENDU")
    lines.append(f"      Status: {trend_state['trend']} {'✅' if trend_state['trend'] != 'NEUTRAL' else '⚠️'}")
    lines.append(f"      Aktualna cena: ${current_price:.4f}")
    
    if price_vs_ema_pct > 0:
        lines.append(f"      EMA50: ${current_ema50:.4f} ({price_vs_ema_pct:+.2f}% powyżej, BYCZO ✅)")
    else:
        lines.append(f"      EMA50: ${current_ema50:.4f} ({price_vs_ema_pct:+.2f}% poniżej, NIEDŹWIEDZIE ✅)")
    
    slope_status = "ROŚNIE ✅" if ema_slope_pct > 0 else "SPADA ✅" if ema_slope_pct < 0 else "PŁASKO ⚠️"
    lines.append(f"      Nachylenie EMA50: {ema_slope_pct:+.2f}% ({slope_status})")
    
    # SIGNAL STATUS
    lines.append("")
    lines.append("   🎯 STATUS SYGNAŁU")
    lines.append(f"      Sprawdzany kierunek: {direction}")
    
    if signal_result.get('should_trade'):
        lines.append(f"      Wynik: ✅ SYGNAŁ {direction} POTWIERDZONY")
        
        entry = signal_result.get('entry_conditions', {}).get('price', 0)
        sl = signal_result.get('sl_params', {}).get('price', 0)
        sl_pct = signal_result.get('sl_params', {}).get('percent', 0)
        
        lines.append("")
        lines.append("      🎯 PARAMETRY WEJŚCIA:")
        lines.append(f"         Wejście: ${entry:.6f}")
        lines.append(f"         SL: ${sl:.6f} ({sl_pct:.2f}% ryzyko)")
        lines.append(f"         Trailing Stop: {trailing_stop_pct}%")
    else:
        lines.append(f"      Wynik: ❌ BRAK SYGNAŁU")
        
        lines.append("")
        lines.append(f"      ✅ Filtry spełnione ({len(filters_passed)}/{progress['total_criteria']}):")
        for fp in filters_passed[:5]:  # Max 5 linii
            lines.append(f"         ✓ {fp}")
        if len(filters_passed) > 5:
            lines.append(f"         ... oraz {len(filters_passed)-5} więcej")
        
        if filters_failed:
            lines.append("")
            lines.append(f"      ❌ Filtry niespełnione ({len(filters_failed)}/{progress['total_criteria']}):")
            for ff in filters_failed:
                lines.append(f"         ✗ {ff}")
    
    # NEAR-MISS ALERT
    if not signal_result.get('should_trade') and progress['progress_pct'] >= 65:
        lines.append("")
        lines.append("   ⚠️  ALERT - BLISKO SYGNAŁU")
        lines.append(f"      Postęp setupu: {progress['progress_bar']} {progress['progress_pct']:.0f}% ukończone ({progress['passed_criteria']}/{progress['total_criteria']} kryteria spełnione)")
        
        if filters_failed:
            main_issue = filters_failed[0].split(':')[0] if ':' in filters_failed[0] else filters_failed[0]
            lines.append(f"      Brakuje: {main_issue}")
    
    # NEXT STEP PREDICTION
    prediction = predict_next_step(
        symbol, direction, ha_candles, ema50, 
        filters_passed, filters_failed, waiting_for_first_change
    )
    lines.append(prediction)
    
    # MARKET INTERPRETATION
    interpretation = market_interpretation(
        symbol, direction, ha_candles, ema50, trend_state,
        filters_passed, filters_failed, signal_result
    )
    lines.append(interpretation)
    
    lines.append("")
    lines.append("   " + "━"*66)
    lines.append("="*70 + "\n")
    
    return "\n".join(lines)
