# 🤖 AI Consultation Flow - Nowa Logika

## 📋 Przegląd

System został zaktualizowany aby **AI miał pełną kontrolę** nad decyzjami tradingowymi. Sygnał z TradingView jest tylko **wstępnym triggerem**, a AI:

1. ✅ **Konsultuje** czy sygnał jest sensowny
2. 🎯 **Wyznacza konkretne ceny** entry/SL/TP (nie tylko procenty)
3. ⏳ **Może opóźnić wejście** i zasugerować lepszą cenę
4. ❌ **Może odrzucić** setup jeśli nie spełnia kryteriów

---

## 🔄 Flow Systemu

```
TradingView Alert
       ↓
   tv_webhook.py
       ↓
   build_tactical_payload()  → Vision API context + świeczki
       ↓
   call_tactical_ai()  → AI analizuje i DECYDUJE
       ↓
    ┌─────────┬─────────┬─────────┐
    ↓         ↓         ↓         ↓
   GO       DELAY      NO     ERROR
    ↓         ↓         ↓         ↓
  entry    wait_for  reject   fallback
  + SL      price
  + TP
    ↓
 trade_planner  → Użyj cen z AI
    ↓
 bybit_executor → Wykonaj
```

---

## 🎯 AI Decision Types

### ✅ **GO** - Wykonaj teraz
AI zwraca:
```json
{
  "decision": "GO",
  "reason": "Pullback to EMA50 complete, RSI oversold bounce",
  "entry_price": 50100.0,
  "sl_price": 49850.0,
  "tp_price": 50700.0,
  "entry_type": "market",
  "confidence_score": 0.85
}
```

**Akcja systemu:**
- Użyj dokładnie tych cen (bez przeliczeń)
- Zbuduj trade_plan z qty z risk management
- Wyślij zlecenie MARKET na Bybit

---

### ⏳ **DELAY** - Czekaj na lepszą cenę
AI zwraca:
```json
{
  "decision": "DELAY",
  "reason": "Setup forming, wait for pullback to EMA",
  "wait_for_price": 49800.0,
  "entry_type": "wait_for_price",
  "entry_price": null,
  "sl_price": null,
  "tp_price": null,
  "confidence_score": 0.60
}
```

**Akcja systemu:**
- Loguj sugestię: `"🎯 AI suggests waiting for better price: 49800.0"`
- Uruchom `delay_followup_manager` (monitoruje cenę co 30-60s)
- Jeśli cena osiągnie `wait_for_price` → ponowne wywołanie AI
- Timeout: 15 min (configurable)

---

### ❌ **NO** - Odrzuć setup
AI zwraca:
```json
{
  "decision": "NO",
  "reason": "Against tactical bias, invalidation broken",
  "entry_price": null,
  "sl_price": null,
  "tp_price": null,
  "confidence_score": 0.0
}
```

**Akcja systemu:**
- Nie wykonuj trade
- Loguj powód odrzucenia
- Zwróć status `"skipped"`

---

## 🧠 AI Prompt - Kluczowe Zasady

### 1. **Alignment Check**
```
Signal direction MUSI być zgodny z tactical_perspective.bias
- tactical.bias = BEARISH → tylko SHORT
- tactical.bias = BULLISH → tylko LONG
- tactical.bias = NEUTRAL → ostrożnie, preferuj DELAY
```

### 2. **Entry Setup Validation**
```
- entry_setup.type = "wait" → DELAY
- entry_setup.type = "pullback" → sprawdź czy w trigger_zone
- entry_setup.type = "breakout" → sprawdź czy cena przebiła
- entry_setup.type = "rejection" → sprawdź knoty na 1m
```

### 3. **Timing Validation (Micro)**
```
- Ostatnie 3-5 świec 1m: potwierdzają entry?
- RSI: LONG < 40, SHORT > 60
- EMA: czy cena przy support/resistance?
```

### 4. **Konkretne Ceny (NOWE!)**
```
ENTRY PRICE:
- GO + timing perfect → entry_price = last_close (market)
- GO + lepszy poziom → entry_price = trigger_zone (limit)

STOP LOSS:
- Bazuj na entry_setup.invalidation
- LONG: sl_price = invalidation - 0.2%
- SHORT: sl_price = invalidation + 0.2%

TAKE PROFIT:
- Bazuj na immediate_levels (resistance/support)
- Minimum R:R = 1.5 (preferuj 2.0-3.0)
- Przykład: entry=50000, sl=49700 → tp=50900 (R:R=3.0)

DELAY Z CZEKANIEM:
- Setup forming → DELAY
- Podaj wait_for_price = poziom gdzie setup gotowy
- Przykład: "Wait for pullback to 49800 (EMA50)"
```

---

## 🔧 trade_planner - Nowa Logika

### Priorytet: Ceny z AI
```python
# 1. Sprawdź czy AI podał ceny
if ai_entry_price and ai_sl_price and ai_tp_price:
    # Użyj bezpośrednio (validate only)
    entry_price = ai_entry_price
    sl_price = ai_sl_price
    tp_price = ai_tp_price
    
    # Oblicz procenty dla monitoring (informacyjnie)
    sl_percent = abs((sl_price - entry_price) / entry_price) * 100
    
# 2. FALLBACK: Jeśli AI podał procenty (stare API)
else:
    # Stara logika: przelicz procenty na ceny
    entry_price = current_price
    sl_price = entry_price * (1 - sl_percent/100)
```

### Walidacja
```python
# Sprawdź czy SL/TP po właściwej stronie entry
if direction == "LONG":
    assert sl_price < entry_price
    assert tp_price > entry_price
else:
    assert sl_price > entry_price
    assert tp_price < entry_price

# Sprawdź minimalny R:R
rr_ratio = reward_per_unit / risk_per_unit
assert rr_ratio >= MIN_RR_BY_STRATEGY[strategy_type]
```

---

## 📊 Przykłady Real-World

### Przykład 1: Perfect Setup → GO
```
Sytuacja:
- Symbol: BTC/USDT
- Signal: LONG @ 50100
- Strategic: Daily BULLISH, Tactical BULLISH confidence=0.85
- Entry setup: pullback @ trigger_zone=[50000, 50050]
- Last close: 50020 (w trigger zone!)
- RSI: 38 (oversold)

AI Decision:
{
  "decision": "GO",
  "reason": "Pullback complete at EMA50, RSI oversold, high confidence",
  "entry_price": 50020,
  "sl_price": 49750,  // invalidation - 0.2%
  "tp_price": 50800,  // resistance level
  "entry_type": "market",
  "confidence_score": 0.88
}

Rezultat:
✅ Trade wykonany natychmiast
R:R = (50800-50020)/(50020-49750) = 2.89 ✅
```

### Przykład 2: Setup Forming → DELAY
```
Sytuacja:
- Symbol: BTC/USDT
- Signal: LONG @ 50300
- Strategic: Daily BULLISH, Tactical BULLISH confidence=0.70
- Entry setup: pullback @ trigger_zone=[50000, 50050]
- Last close: 50300 (ZA WYSOKO! Czekamy na pullback)
- RSI: 62 (neutral)

AI Decision:
{
  "decision": "DELAY",
  "reason": "Setup forming, wait for pullback to EMA50 zone",
  "wait_for_price": 50050,  // górna granica trigger_zone
  "entry_type": "wait_for_price",
  "confidence_score": 0.65
}

Rezultat:
⏳ System monitoruje cenę co 60s
📊 Jeśli cena spadnie do 50050 → ponowne wywołanie AI
⏱️ Timeout: 15 min
```

### Przykład 3: Against Bias → NO
```
Sytuacja:
- Symbol: BTC/USDT
- Signal: SHORT @ 50100
- Strategic: Daily BULLISH, Tactical BULLISH confidence=0.80
- Entry setup: rejection @ resistance (ale BULLISH bias!)
- Last close: 50100

AI Decision:
{
  "decision": "NO",
  "reason": "Signal SHORT conflicts with tactical BULLISH bias",
  "entry_price": null,
  "sl_price": null,
  "tp_price": null,
  "confidence_score": 0.0
}

Rezultat:
❌ Trade odrzucony
📝 Logowany powód: against tactical bias
```

---

## 🔍 Kompatybilność Wsteczna

System wspiera **oba formaty** odpowiedzi AI:

### Nowy format (ceny):
```json
{
  "decision": "GO",
  "entry_price": 50100,
  "sl_price": 49850,
  "tp_price": 50700
}
```

### Stary format (procenty):
```json
{
  "decision": "GO",
  "sl_percent": 0.5,
  "tp_percent": 1.2
}
```

`trade_planner` automatycznie wykrywa i obsługuje oba!

---

## 🚀 Jak Przetestować

### 1. Test AI Prompt
```bash
cd TRADINGBOT
python ai_call_tactical.py
```

### 2. Test Webhook Flow
```bash
# Terminal 1: Uruchom webhook server
python tv_webhook.py

# Terminal 2: Symuluj alert
python simulate_webhook_vision.py
```

### 3. Sprawdź Logi
```bash
tail -f logs/tradingbot.log | grep "AI decision\|wait_for_price\|Trade plan"
```

---

## ⚙️ Konfiguracja

### Timeouty DELAY
`delay_followup_manager.py`:
```python
MAX_FOLLOWUP_MINUTES = 15  # Jak długo czekać
FOLLOWUP_INTERVAL_SECONDS = 60  # Co ile sprawdzać cenę
```

### Min R:R per strategia
`trade_planner.py`:
```python
MIN_RR_BY_STRATEGY = {
    "trend_follow": 1.5,
    "mean_reversion": 1.0,
    "breakout_scalp": 1.0,
}
```

---

## 📈 Metryki

Webhook server (`/metrics` endpoint) pokazuje:
```json
{
  "webhooks_received": 45,
  "webhooks_processed": 42,
  "webhooks_ignored_1m": 2,
  "webhooks_ignored_stale_data": 1,
  "trades_attempted": 15,
  "trades_successful": 12,
  "trades_failed": 3
}
```

---

## ✅ Co się zmieniło

| Przed | Teraz |
|-------|-------|
| AI zwraca tylko procenty SL/TP | AI zwraca **konkretne ceny** |
| Entry = ostatnia cena z 1m | AI może **zasugerować lepszą cenę** |
| DELAY = czekaj bez celu | DELAY = **czekaj na konkretną cenę** |
| System ślepo wykonuje sygnał | AI **konsultuje i decyduje** |
| R:R liczony z procent | R:R z **rzeczywistych cen** |

---

## 🎓 Filozofia

> **"Sygnał TradingView to tylko TRIGGER, nie rozkaz"**

AI otrzymuje:
- ✅ Strategiczny kontekst (Vision API daily + tactical brief)
- ✅ Aktualne świeczki (1m + 5m)
- ✅ Wskaźniki techniczne (EMA, RSI)
- ✅ Kierunek sygnału (LONG/SHORT)

AI decyduje:
- 🎯 Czy timing jest dobry (GO)
- ⏳ Czy lepiej poczekać (DELAY + wait_for_price)
- ❌ Czy setup jest zły (NO)
- 💰 Dokładne ceny entry/SL/TP

**System realizuje tylko to, co AI zatwierdzi!**

---

Gotowe! 🚀
