# Prompt dla nowego Copilota – tworzenie nowej strategii (repo: TRADINGBOT)

Użyj tego promptu w nowym Copilocie/agentcie, żeby od razu pracował na istniejącej architekturze i nie przepisywał systemu od zera.

## Kontekst projektu (już istnieje)
To repo to bot na Bybit (USDT linear perpetuals) z dwoma trybami wejścia:
1) **Webhook z TradingView** (Flask) – wejście z alertu → Tactical AI → planner → executor
2) **AI-only (screenshots/collage)** – TradingView screenshoty/TV collage + Vision briefs → Tactical AI → planner → executor

### Gotowe klocki, których NIE wolno przepisywać
- Bybit przez CCXT:
  - klient: `account_info.create_bybit_client`
  - wykonanie: `bybit_trade_executor.send_order_from_plan`
  - trailing stop: `bybit_trailing_stop.py`
- Budowa planu i walidacje RR/SL/TP:
  - `trade_planner.build_trade_plan` (oraz walidacje w `trade_planner.py`)
- Webhook serwer (Flask):
  - `tv_webhook.py` endpoint `POST /tv-webhook` + metryki `GET /metrics`
- TradingView capture/collage:
  - `tools/tv_capture_batch.py` (Chrome remote debugging, aktualizuje `ai_tv_screen.json`)
  - start systemu: `tools/start_ai_trading_system.ps1`
- Tactical AI i prompty:
  - prompt: `ai_brain_tactical.py`
  - call: `ai_call_tactical.py`
  - payload builder: `tactical_executor.build_tactical_payload`
- Vision briefs:
  - `strategic_analyst.py`

### Środowisko / zależności (już zainstalowane w venv)
- `ccxt`, `Flask`, `openai`, `selenium`, `pillow`, `python-dotenv`, `pandas`, `numpy`, `requests`, `websocket-client`, `aiohttp`.
- Python z venv: `.venv` w root repo.

## Cel zadania
Chcę dodać **nową strategię w osobnym folderze**, tak aby:
- konfiguracja strategii była prosta i nie mieszała się ze starą logiką,
- wykonanie zleceń na Bybit było tylko przez istniejące moduły (planner/executor),
- strategia mogła działać w DRY-RUN i dopiero potem LIVE.

## Wymagania projektowe
- Nie dodawaj nowych zależności pip (chyba że absolutnie konieczne).
- Zostaw domyślnie **DRY-RUN**.
- Używaj istniejących flag/env:
  - `ENABLE_LIVE_TRADING=1` (wymusza realne zlecenia w webhook pipeline)
  - `AI_ONLY_MODE=1` (wyłącza webhook, żeby nie mieszać triggerów)
  - `WEBHOOK_SECRET` (opcjonalna weryfikacja webhooka)
- Strategie trzymamy w nowym folderze: `TRADINGBOT/strategies_new/<strategy_name>/`.

## Co masz zbudować (konkretnie)
1) Nowy folder `TRADINGBOT/strategies_new/<strategy_name>/` z plikami:
   - `strategy.py` – klasa strategii (może dziedziczyć po `strategies/base_strategy.py`)
   - `config.json` – parametry strategii
   - `notes.md` – opis reguł i checklist testów
2) Runner (skrypt uruchomieniowy) w `TRADINGBOT/tools/` (np. `run_strategy_<name>.py`), który:
   - ładuje config
   - pobiera świece przez `utils/candles.load_or_fetch`
   - odpala `strategy.analyze(...)`
   - jeśli `should_trade == True`:
     - buduje trade plan przez `trade_planner.build_trade_plan`
     - w DRY-RUN loguje plan
     - w LIVE wywołuje `bybit_trade_executor.send_order_from_plan(..., dry_run=False)`
3) Minimalne logowanie:
   - loguj powód decyzji strategii (reasoning)
   - loguj odrzucenia (np. brak świec, RR invalid)

## Granice odpowiedzialności
- Strategia podejmuje decyzję + proponuje parametry (SL/TP/risk/leverage), ale **nie wysyła zleceń bezpośrednio**.
- Wykonanie i walidacje robi istniejący planner/executor.

## Jak testować
- Najpierw uruchom runner w DRY-RUN dla 1 symbolu.
- Potem test na kilku symbolach (bez realnych zleceń).
- Dopiero potem LIVE.

## Styl pracy
- Zmiany minimalne.
- Bez refactorów „przy okazji”.
- Jeśli musisz dotknąć istniejących plików, rób to małymi commitowalnymi krokami.

---

## Dodatkowa informacja dla Copilota
W repo istnieje `strategy_router.py` i `TRADINGBOT/strategies/`, ale aktualny pipeline tactical payload (`tactical_executor.py`) nie korzysta ze strategii z routera.
Dlatego nową strategię wdrażaj najpierw jako osobny runner + config w `strategies_new/`.
Jeśli później zechcemy integrować strategię z AI promptem, wtedy dopiero dołożymy „strategy hint” do payloadu lub do `ai_call_tactical.py`.
