# VOLUME_TV – notes

## Idea
Strategia ma łapać ruchy po wybiciu + spike wolumenu na TradingView/Bybit (w praktyce: na danych OHLCV z Bybit via `utils/candles.py`).

## Minimalna logika (v0)
- timeframe: 5m (konfigurowalne)
- warunek główny: `volume_spike_ratio >= volume_spike_ratio_min`
- opcjonalnie: wymagaj breakout (`breakout_detection`) w kierunku trade
- opcjonalnie: filtr EMA (close powyżej EMA dla LONG, poniżej dla SHORT)

## Risk / execution
- Strategia tylko sugeruje SL/TP (%) i „czy handlować”.
- Plan i walidacje robi `trade_planner.build_trade_plan`.
- Wykonanie robi `bybit_trade_executor.send_order_from_plan`.

## Checklist
- [ ] DRY-RUN dla 1 symbolu
- [ ] DRY-RUN dla 5 symboli
- [ ] weryfikacja, że planner nie odrzuca zbyt często (RR / zakresy)
- [ ] dopiero potem LIVE
