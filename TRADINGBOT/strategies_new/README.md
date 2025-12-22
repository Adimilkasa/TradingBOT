# strategies_new

Ten folder jest przeznaczony na **nowe strategie** i ich konfiguracje, tak aby nie mieszać zmian z istniejącymi strategiami w `TRADINGBOT/strategies/`.

## Co tu trzymamy
- `*/strategy.py` – kod strategii (logika sygnału / filtrów / parametrów ryzyka)
- `*/config.json` – ustawienia strategii (np. limity SL/TP, risk%, dozwolone timeframy)
- `*/notes.md` – krótki opis założeń i checklisty testów

## Jak to spiąć z systemem (minimum)
Ten repo ma już gotowe klocki do wykonywania zleceń na Bybit oraz do trybu AI-only (TradingView screenshot/collage).
Najbezpieczniejszy workflow wdrażania nowej strategii:
1) Najpierw uruchamiaj w DRY-RUN (bez realnych zleceń).
2) Dodaj prosty runner (np. w `TRADINGBOT/tools/`) który:
   - zbierze dane (świece z `utils/candles.py` i/lub strategic context z `strategic_analyst.py`),
   - wywoła logikę strategii,
   - zbuduje plan przez `trade_planner.build_trade_plan`,
   - opcjonalnie wykona przez `bybit_trade_executor.send_order_from_plan`.

Przykładowy szablon znajdziesz w `strategies_new/template_strategy/`.
