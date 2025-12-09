# 🚀 Quick Start - AI Consultation System

## Co się zmieniło?

AI teraz **pełni rolę konsultanta**, nie tylko executora. Sygnał z TradingView to trigger, ale **AI decyduje** czy, kiedy i po jakiej cenie wejść.

## 📋 Nowe Możliwości

### 1. **Konkretne Ceny** (nie tylko procenty)
```python
# AI zwraca:
{
  "decision": "GO",
  "entry_price": 50100,  # ← KONKRETNA CENA
  "sl_price": 49850,     # ← KONKRETNA CENA
  "tp_price": 50700      # ← KONKRETNA CENA
}
```

### 2. **Czekanie na Lepszą Cenę**
```python
# AI może powiedzieć: "Poczekaj na pullback"
{
  "decision": "DELAY",
  "wait_for_price": 49800,  # ← Czekaj aż cena tu dotrze
  "reason": "Wait for pullback to EMA50"
}
```

### 3. **Odrzucenie Setup'u**
```python
# AI może powiedzieć: "To nie ma sensu"
{
  "decision": "NO",
  "reason": "Against tactical bias"
}
```

---

## 🧪 Jak Przetestować

### Test 1: Podstawowy test AI
```bash
cd TRADINGBOT
python test_ai_consultation_flow.py
```

**Sprawdza:**
- ✅ Czy AI zwraca poprawny format
- ✅ Czy ceny są logiczne (SL < entry < TP dla LONG)
- ✅ Czy R:R ratio jest OK
- ✅ Czy trade_planner obsługuje ceny

---

### Test 2: Pełny flow webhook
```bash
# Terminal 1: Uruchom webhook server
python tv_webhook.py

# Terminal 2: Symuluj alert z TradingView
python simulate_webhook_vision.py
```

**Sprawdza:**
- ✅ Cały pipeline od alertu do decyzji AI
- ✅ Czy Vision API context jest używany
- ✅ Czy DELAY z wait_for_price działa
- ✅ Czy trade jest wykonywany (dry-run)

---

### Test 3: Sprawdź logi
```bash
# Windows PowerShell
Get-Content logs/tradingbot.log -Tail 50 | Select-String "AI decision|wait_for_price|Trade plan"
```

**Szukaj:**
```
AI decision received | symbol=BTC/USDT | decision=GO
🎯 AI suggests waiting for better price: 49800.0 | Current: 50100.0
Trade plan built | symbol=BTC/USDT | status=ok
```

---

## 📊 Przykłady Odpowiedzi AI

### ✅ GO - Wykonaj natychmiast
```json
{
  "decision": "GO",
  "reason": "Pullback to EMA50 complete, RSI oversold",
  "entry_price": 50020,
  "sl_price": 49750,
  "tp_price": 50800,
  "entry_type": "market",
  "confidence_score": 0.88
}
```
→ **System wykonuje trade natychmiast**

---

### ⏳ DELAY - Czekaj na lepszy moment
```json
{
  "decision": "DELAY",
  "reason": "Setup forming, wait for pullback to EMA",
  "wait_for_price": 49800,
  "entry_type": "wait_for_price",
  "entry_price": null,
  "sl_price": null,
  "tp_price": null,
  "confidence_score": 0.65
}
```
→ **System monitoruje cenę co 60s przez 15 min**

---

### ❌ NO - Odrzuć
```json
{
  "decision": "NO",
  "reason": "Against tactical BULLISH bias",
  "entry_price": null,
  "sl_price": null,
  "tp_price": null,
  "confidence_score": 0.0
}
```
→ **Trade nie jest wykonywany**

---

## ⚙️ Konfiguracja

### 1. API Keys (wymagane)
Utwórz `.env`:
```bash
OPENAI_API_KEY=sk-...
BYBIT_API_KEY=...
BYBIT_API_SECRET=...
```

### 2. Live Trading (domyślnie OFF)
`tv_webhook.py`:
```python
ENABLE_LIVE_TRADING = False  # True = realne zlecenia na Bybit
```

### 3. Timeouty DELAY
`delay_followup_manager.py`:
```python
MAX_FOLLOWUP_MINUTES = 15     # Jak długo czekać na wait_for_price
FOLLOWUP_INTERVAL_SECONDS = 60  # Co ile sprawdzać cenę
```

### 4. Min R:R per strategia
`trade_planner.py`:
```python
MIN_RR_BY_STRATEGY = {
    "trend_follow": 1.5,      # Minimum 1.5:1 reward:risk
    "mean_reversion": 1.0,
    "breakout_scalp": 1.0,
}
```

---

## 🔍 Debug

### Problem: AI zwraca DELAY bez wait_for_price
```python
# Sprawdź logi:
AI decision received | decision=DELAY
# Szukaj:
wait_for_price: null  # ← Brak sugestii ceny
```

**Fix:** Prompt AI może wymagać doprecyzowania. Sprawdź `ai_brain_tactical.py`.

---

### Problem: Trade plan status=invalid
```python
Trade plan built | status=invalid | reason="LONG: SL must be < entry"
```

**Fix:** AI zwrócił złe ceny (SL po złej stronie). AI wymaga lepszej walidacji w prompcie.

---

### Problem: R:R ratio < minimum
```python
Trade plan built | status=invalid | reason="R:R 1.2 below minimum 1.5"
```

**Fix:** AI wyznaczył zbyt wąski TP. Zwiększ minimalny R:R lub popraw prompt.

---

## 📈 Monitoring

### Webhook Metrics
```bash
curl http://127.0.0.1:8000/metrics
```

```json
{
  "webhooks_received": 45,
  "webhooks_processed": 42,
  "trades_attempted": 15,
  "trades_successful": 12,
  "trades_failed": 3
}
```

---

## 🎯 Best Practices

### 1. **Zawsze sprawdzaj Vision Context**
```bash
ls -l strategic_cache/
# Powinny być:
# BTCUSDT_daily_brief.json
# BTCUSDT_tactical_brief.json
```

### 2. **Sprawdź screenshoty przed testem**
```bash
ls -l screenshots/
# Powinny być aktualne (< 24h):
# BTCUSDT_1D_*.png
# BTCUSDT_15m_*.png
```

### 3. **Testuj najpierw z dry-run**
```python
ENABLE_LIVE_TRADING = False  # Start with this!
```

### 4. **Monitoruj logi w czasie rzeczywistym**
```bash
Get-Content logs/tradingbot.log -Wait -Tail 20
```

---

## 🚨 Troubleshooting

| Problem | Rozwiązanie |
|---------|-------------|
| `AI completion has no choices` | Sprawdź OPENAI_API_KEY i quota |
| `Tactical payload build failed` | Brak screenshots lub strategic briefs |
| `Trade plan invalid: prices null` | AI zwrócił DELAY/NO, nie GO |
| `R:R below minimum` | Zwiększ TP w prompcie AI |
| `Against tactical bias` | Signal direction vs Vision context mismatch |

---

## 📚 Dokumentacja

- **[AI_CONSULTATION_FLOW.md](AI_CONSULTATION_FLOW.md)** - Pełna dokumentacja flow
- **[QUICKSTART_VISION.md](QUICKSTART_VISION.md)** - Vision API setup
- **[PRODUCTION_GUIDE.md](PRODUCTION_GUIDE.md)** - Deployment guide

---

## ✅ Checklist Before Live Trading

- [ ] `.env` z API keys skonfigurowany
- [ ] Screenshots są aktualne (< 24h)
- [ ] Strategic briefs są aktualne
- [ ] Test `test_ai_consultation_flow.py` przechodzi
- [ ] Test `simulate_webhook_vision.py` przechodzi
- [ ] `ENABLE_LIVE_TRADING = True` ustawione
- [ ] Monitoring logów aktywny
- [ ] Equity na koncie Bybit > 100 USDT

---

Gotowe! 🚀
