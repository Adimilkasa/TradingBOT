# 📸 Vision-Based Trading System - Quick Start Guide

## 🎯 CEL SYSTEMU

System używa **GPT-4 Vision API** do analizy screensh otów TradingView, aby określić:
- **Daily perspective** (trend wielotygodniowy, kluczowe poziomy S/R)
- **Tactical perspective** (setup entry na najbliższe 30-60 min)

Następnie lekki AI decision module decyduje o **timing entry** na podstawie:
- Strategic Brief (z Vision)
- Minimalne dane OHLCV (ostatnie 30-60 min świec)

---

## 📁 STRUKTURA PLIKÓW

```
TRADINGBOT/
├── strategic_analyst.py       # Vision API integration (analizuje screeny)
├── ai_brain_tactical.py        # Nowy krótki prompt tactical
├── ai_call_tactical.py         # Tactical AI caller (max_tokens=250)
├── tactical_executor.py        # Lightweight payload builder
├── manual_test_vision.py       # Test script (TU ZACZYNAMY!)
│
├── screenshots/                # ← TU WRZUCASZ SCREENY
│   ├── BTCUSDT_daily_20251206_120000.png
│   ├── BTCUSDT_15m_20251206_120530.png
│   └── README_screenshots.md
│
├── strategic_cache/            # Cache Vision analysis (auto-generated)
│   ├── BTCUSDT_daily_brief.json
│   └── BTCUSDT_tactical_brief.json
│
└── data_cache/                 # OHLCV data (as before)
```

---

## 🚀 QUICK START (5 KROKÓW)

### **KROK 1: Zrób screenshoty w TradingView**

**DOBRA WIADOMOŚĆ:** Nazywaj pliki jak chcesz! Vision rozpozna timeframe z obrazu. ✅

#### A) **Daily Screenshot** (1x dzień)
1. Otwórz TradingView: https://www.tradingview.com/chart/
2. Symbol: **BTCUSDT** (lub inny)
3. Timeframe: **Daily (1D)** lub **4h**
4. Ustaw widok: **ostatnie 2-4 tygodnie** widoczne
5. Zapisz screenshot z nazwą zawierającą: **btc** + **daily** (lub 1d/4h)
   
   **Przykłady OK:**
   ```
   btc_daily.png
   BTCUSDT_daily_20251206.png
   screenshot_bitcoin_1d.png
   ```

#### B) **15m Screenshot** (co 30 min)
1. Ten sam symbol: **BTCUSDT**
2. Timeframe: **15m**
3. Ustaw widok: **ostatnie 6-12 godzin** widoczne
4. Zapisz screenshot z nazwą zawierającą: **btc** + **15m** (lub 15min)
   
   **Przykłady OK:**
   ```
   btc_15m.png
   BTCUSDT_15m_20251206_1200.png
   xrp15min.png
   ```

#### 💡 PRO TIP:
- **Najprostsze:** `btc_daily.png` i `btc_15m.png` (nadpisujesz przy każdej aktualizacji)
- **Z historią:** `btc_daily_20251206.png` (zachowujesz stare screeny)
- Vision rozpozna timeframe z samego obrazu, nazwa to tylko hint dla systemu plików

---

### **KROK 2: Przenieś screeny do folderu**

```powershell
# Przejdź do projektu
cd "C:\Users\mm\Downloads\TRADINGBOT_WITH_BACKTEST (1)\TRADINGBOT"

# Sprawdź czy folder screenshots istnieje
dir screenshots

# Skopiuj swoje screeny tam
# (możesz użyć Explorera lub copy)
```

Przykładowa struktura po skopiowaniu:
```
screenshots/
├── BTCUSDT_daily_20251206_120000.png
└── BTCUSDT_15m_20251206_120530.png
```

---

### **KROK 3: Test Vision Analysis (bez AI decision)**

```powershell
# Test 1: Tylko Daily analysis
python strategic_analyst.py BTC/USDT
```

**Oczekiwany output:**
```json
{
  "timeframe": "daily",
  "bias": "BEARISH",
  "confidence": 0.8,
  "trend": "downtrend",
  "structure": "LH-LL confirmed",
  "key_levels": {
    "resistance": [95500, 96200],
    "support": [94200, 93800]
  },
  "patterns_detected": ["lower highs forming"],
  "momentum": "stable",
  "summary": "Market in clear downtrend..."
}
```

✅ Jeśli widzisz JSON z analizą → Vision działa!  
❌ Jeśli error → sprawdź:
- Czy screeny są w `screenshots/`?
- Czy `OPENAI_API_KEY` jest w `.env`?
- Czy masz kredyty na OpenAI?

---

### **KROK 4: Test Tactical Payload**

```powershell
# Test 2: Zbuduj tactical payload
python tactical_executor.py BTC/USDT SHORT 15m
```

**Oczekiwany output:**
```
✅ Payload built successfully!

Payload size estimate:
  - Candles 1m: 30 × 6 values
  - Candles 5m: 12 × 6 values
  - Strategic context: ~300-500 tokens
  - Total estimate: ~800-1000 tokens

Strategic Context Summary:
  Daily bias: BEARISH (confidence: 0.8)
  Tactical bias: BEARISH (confidence: 0.75)
  Entry setup: pullback → SHORT

Indicators:
  last_close: 95110.5
  ema20_5m: 95300.2
  ema50_5m: 95500.8
  rsi14_1m: 42.3
```

✅ Jeśli widzisz payload → integration działa!  
❌ Jeśli "Cannot build payload" → możliwe że:
- Signal direction (SHORT) vs bias (BULLISH) conflict
- To jest pre-filter, to DOBRA rzecz!

---

### **KROK 5: Full Test (Vision + Tactical AI)**

```powershell
# Test 3: Pełny workflow
python manual_test_vision.py BTC/USDT SHORT 15m
```

**Oczekiwany output (przykład):**
```
======================================================================
 TEST: Vision-Based Trading System
======================================================================
Symbol: BTC/USDT
Signal: SHORT @ 15m

Krok 1/5: Sprawdzanie screensh otów...
✅ Daily screenshot: BTCUSDT_daily_20251206_120000.png
✅ 15m screenshot: BTCUSDT_15m_20251206_120530.png

======================================================================
 Krok 2/5: Analiza Daily Screenshot (Vision API)
======================================================================
✅ Daily Brief:
   Bias: BEARISH (confidence: 0.8)
   Trend: downtrend
   Structure: LH-LL confirmed
   Key Levels:
     Support: [94200, 93800]
     Resistance: [95500, 96200]
   Summary: Market in clear downtrend, price rejecting resistance...

======================================================================
 Krok 3/5: Analiza 15m Screenshot (Vision API)
======================================================================
✅ Tactical Brief:
   Bias: BEARISH (confidence: 0.75)
   Alignment with daily: aligned
   Local trend: mini_downtrend
   Entry Setup:
     Type: pullback
     Direction: SHORT
     Trigger zone: [95000, 95200]
     Invalidation: 95600
   Summary: Pullback to EMA resistance forming, wait for rejection...

======================================================================
 Krok 4/5: Budowanie Tactical Payload
======================================================================
✅ Payload built successfully
   Candles: 30 × 1m + 12 × 5m
   Indicators: ['last_close', 'ema20_5m', 'ema50_5m', 'rsi14_1m']
   Last price: 95110.5

   Payload size estimate:
     Characters: 3,245
     Tokens (est): ~811

======================================================================
 Krok 5/5: Tactical AI Decision
======================================================================
✅ AI Decision received:
{
  "decision": "GO",
  "reason": "Pullback to EMA, RSI neutral, aligned with bearish bias",
  "sl_percent": 0.8,
  "tp_percent": 1.6,
  "entry_type": "limit",
  "confidence_score": 0.75
}

======================================================================
 PODSUMOWANIE
======================================================================
📊 Vision Analysis:
   Daily bias: BEARISH (80% confidence)
   Tactical bias: BEARISH (75% confidence)
   Entry setup: pullback → SHORT

🎯 Tactical Decision:
   Decision: GO
   Reason: Pullback to EMA, RSI neutral, aligned with bearish bias
   SL: 0.80%
   TP: 1.60%
   Entry type: limit
   Confidence: 75%
   Risk:Reward: 1:2.00

✅ Test completed successfully!
```

---

## 📊 INTERPRETACJA WYNIKÓW

### ✅ **SUKCES:**
- Vision przeanalizował oba screeny
- Tactical payload zbudowany (zgodność bias + signal)
- AI zwrócił decision GO/DELAY/NO
- R:R sensowny (>1.5)

### ⚠️ **PARTIAL SUKCES (OK!):**
- Payload rejected: "Signal direction conflicts with bias"
  → To jest **pre-filter w akcji** - chroni przed bad trades!
- Decision = DELAY: "Setup forming but not ready"
  → AI czeka na lepszy moment

### ❌ **FAILURE:**
- "No screenshots found" → Dodaj screeny
- "Vision API error" → Sprawdź API key, credits
- "AI parse error" → Sprawdź logi, może rate limit

---

## 💰 KOSZTY (OpenAI API)

### Vision API (GPT-4o):
- **Input**: $2.50 / 1M tokens
- **Output**: $10.00 / 1M tokens
- **Image** (512×512): ~765 tokens

**Per request:**
- Daily analysis: ~1,300 tokens = **$0.0033** (~0.33¢)
- Tactical analysis: ~1,300 tokens = **$0.0033** (~0.33¢)

### Tactical AI (GPT-4o-mini):
- **Input**: $0.15 / 1M tokens
- **Output**: $0.60 / 1M tokens

**Per request:**
- Tactical decision: ~1,200 tokens = **$0.0002** (~0.02¢)

### **RAZEM (za 1 dzień testów):**
- 1 daily screen = $0.0033
- 48 tactical screens (co 30 min) = 48 × $0.0033 = $0.16
- 50 webhooks (tactical AI) = 50 × $0.0002 = $0.01
- **TOTAL: ~$0.17/dzień** = **$5/miesiąc**

---

## 🔄 CYKL PRACY (DAILY ROUTINE)

### **RAZ DZIENNIE (rano):**
1. Otwórz TradingView
2. Zrób screenshot daily (1D timeframe)
3. Zapisz jako: `BTCUSDT_daily_YYYYMMDD_090000.png`
4. Wrzuć do `screenshots/`

### **CO 30 MINUT (podczas tradingu):**
1. Zrób screenshot 15m
2. Zapisz jako: `BTCUSDT_15m_YYYYMMDD_HHMMSS.png`
3. Wrzuć do `screenshots/`
4. (Opcjonalnie) Uruchom `python manual_test_vision.py BTC/USDT SHORT 15m`

### **Na webhook (automatic):**
Bot automatycznie:
1. Wykryje najnowsze screeny
2. Użyje cached Vision analysis (jeśli <30 min)
3. Zbuduje tactical payload
4. Zapyta Tactical AI o decision
5. Execute lub ignore

---

## 🐛 TROUBLESHOOTING

### Problem: "No screenshots found"
**Fix:** Sprawdź naming convention:
```
✅ BTCUSDT_daily_20251206_120000.png
✅ BTCUSDT_15m_20251206_120530.png
❌ btc_daily.png (zły format)
❌ BTC_USDT_daily.png (slash zepsuje pattern)
```

### Problem: "Vision API error: 401 Unauthorized"
**Fix:** Sprawdź `.env`:
```bash
OPENAI_API_KEY=sk-proj-xxxxx...
```

### Problem: "Strategic context unavailable"
**Fix:** 
1. Uruchom osobno: `python strategic_analyst.py BTC/USDT`
2. Sprawdź czy `strategic_cache/` się tworzy
3. Jeśli Vision działa ale cache nie → może permissions issue

### Problem: "Rate limit 429"
**Fix:** 
1. Sprawdź usage: https://platform.openai.com/usage
2. Dodaj sleep między requestami (już jest `time.sleep(1.5)`)
3. Rozważ upgrade tier ($50 credit → Tier 2)

---

## ✨ NEXT STEPS

### **Faza Testowa (teraz - 1 tydzień):**
- [ ] Zrób 10+ testów z różnymi scenami
- [ ] Sprawdź czy Vision analysis jest sensowna
- [ ] Sprawdź czy Tactical AI decisions są OK
- [ ] Zapisuj wyniki (win/loss manual tracking)

### **Faza Integracji (za tydzień):**
- [ ] Integruj z `tv_webhook.py`
- [ ] Dodaj auto-refresh co 30 min (scheduler)
- [ ] Dodaj logging każdej decyzji
- [ ] Test na demo account

### **Faza Automatyzacji (za 2 tygodnie):**
- [ ] Selenium auto-screenshot
- [ ] Redis cache zamiast JSON
- [ ] Multi-symbol support
- [ ] Production deployment

---

## 📞 SUPPORT

Jeśli coś nie działa:
1. Sprawdź logi: `logs/tradingbot.log`
2. Uruchom każdy moduł osobno (strategic_analyst.py, tactical_executor.py)
3. Sprawdź czy screenshots są OK (otwórz w image viewer)
4. Wrzuć log error tutaj

---

**Powodzenia! 🚀**
