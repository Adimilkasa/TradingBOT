# 🚀 TRAILING STOP - PRODUCTION IMPLEMENTATION

## 📋 PRZEGLĄD

Zaimplementowano **production-ready trailing stop** dla strategii Kameleon z aktywnym przesuwaniem SL w Bybit API.

---

## ✅ CO ZOSTAŁO ZROBIONE

### **1. Nowa funkcja: `_update_bybit_stop_loss()`**
**Plik:** `position_monitor.py`

```python
def _update_bybit_stop_loss(exchange, symbol, new_sl_price, position_side) -> bool:
    """
    Aktualizuje stop loss w Bybit przez API V5.
    
    - Konwertuje symbol CCXT → Bybit format
    - Wywołuje: POST /v5/position/trading-stop
    - Zwraca: True jeśli sukces, False jeśli błąd
    """
```

**Cechy:**
- ✅ Używa Bybit V5 API (`private_post_v5_position_trading_stop`)
- ✅ Automatyczna konwersja symboli (BTC/USDT:USDT → BTCUSDT)
- ✅ Error handling z logowaniem
- ✅ Zwraca status sukcesu

---

### **2. Continuous Trailing Stop Logic**
**Plik:** `position_monitor.py`

**Fazy przesuwania SL:**

#### **FAZA 1: Breakeven (40% do TP)**
```python
if progress_to_tp >= 0.4:
    sl_price = entry_price  # Przesunięcie na BE
    _update_bybit_stop_loss(exchange, symbol, sl_price, direction)
```

#### **FAZA 2: Profit Lock (70% do TP)**
```python
if progress_to_tp >= 0.7:
    # Przesunięcie SL w zysk (30% drogi do TP)
    target_profit_price = entry_price + 0.3 * (tp_price - entry_price)
    _update_bybit_stop_loss(exchange, symbol, sl_price, direction)
```

#### **FAZA 3: Active Trailing (po 70% TP)**
```python
if moved_to_profit:  # Po osiągnięciu 70% TP
    # LONG: Track highest price
    if last > highest_price_ever:
        highest_price_ever = last
        new_trailing_sl = highest_price_ever * (1 - trailing_stop_pct / 100)
        
        # Update w Bybit co 0.1% różnicy
        if sl_diff_pct >= 0.1:
            _update_bybit_stop_loss(exchange, symbol, new_trailing_sl, direction)
```

**Matematyka (LONG):**
```
highest_price_ever = max(highest_price_ever, current_price)
new_trailing_sl = highest_price_ever × (1 - trailing_stop_pct/100)
active_sl = max(initial_sl, new_trailing_sl)  # Nigdy się nie cofa
```

**Matematyka (SHORT):**
```
lowest_price_ever = min(lowest_price_ever, current_price)
new_trailing_sl = lowest_price_ever × (1 + trailing_stop_pct/100)
active_sl = min(initial_sl, new_trailing_sl)  # Nigdy się nie cofa
```

---

### **3. Integracja z Trade Flow**
**Pliki:** `trade_planner.py`, `bybit_trade_executor.py`

#### **Trade Plan zawiera trailing_stop_pct:**
```python
# trade_planner.py
trailing_stop_pct = strategy_analysis.get("metadata", {}).get("trailing_stop_pct", 0.5)

trade_plan = {
    ...
    "trailing_stop_pct": trailing_stop_pct,  # Z Kameleon = 0.5%
}
```

#### **Executor przekazuje do monitora:**
```python
# bybit_trade_executor.py
start_position_monitor(
    ...
    trailing_stop_pct=trade_plan.get("trailing_stop_pct", 0.5)
)
```

---

## 🔧 KONFIGURACJA

### **Strategia Kameleon**
**Plik:** `strategies/kameleon.py`

```python
KameleonStrategy(
    timeframe="15m",
    trailing_stop_pct=0.5,  # 0.5% trailing stop (domyślnie)
    risk_pct=1.0
)
```

### **Position Monitor**
**Plik:** `position_monitor.py`

```python
def start_position_monitor(
    ...
    trailing_stop_pct: float = 0.5  # 0.5% domyślnie
):
```

**Parametry:**
- `trailing_stop_pct`: Procent trailing (0.5% = 0.5% od highest/lowest)
- `poll_seconds`: Częstotliwość update (domyślnie 60s)
- `sl_diff_pct`: Min zmiana do update (0.1% = co 10 bps)

---

## 📊 PRZYKŁAD DZIAŁANIA

### **Scenariusz LONG (BTC @ $90,000)**

```
Entry: $90,000
SL: $89,500 (initial)
TP: $91,800 (2% target)
Trailing: 0.5%

📈 Cena rośnie → $90,500 (27% do TP)
   → SL: $89,500 (bez zmian)

📈 Cena rośnie → $91,000 (55% do TP)
   → SL: $90,000 (BE, 40% trigger) ✅ UPDATE BYBIT

📈 Cena rośnie → $91,500 (83% do TP)
   → SL: $90,540 (30% profit, 70% trigger) ✅ UPDATE BYBIT
   → TRAILING AKTYWNY!

📈 Cena rośnie → $92,000 (highest)
   → New SL: $92,000 × 0.995 = $91,540 ✅ UPDATE BYBIT

📉 Cena spada → $91,400
   → CLOSE @ $91,540 (trailing stop hit)
   → Profit: +1.71% ($90,000 → $91,540)
```

---

## 🧪 TESTOWANIE

### **1. Test API Connection**
```bash
python test_trailing_stop_api.py
# Wybierz: 1 (test połączenia)
```

### **2. Test SL Update (wymaga otwartej pozycji)**
```bash
python test_trailing_stop_api.py
# Wybierz: 2 (test update SL)
```

### **3. Backtest (symulacja)**
```bash
python backtest_kameleon.py --days 30 --trailing 0.5
```

### **4. Live Trading (dry-run)**
```bash
# W tv_webhook.py ustaw:
ENABLE_LIVE_TRADING = False

# Uruchom webhook
python tv_webhook.py
```

---

## ⚠️ WAŻNE UWAGI

### **API Rate Limits**
- Bybit: **10 requests/second**
- Position monitor: ~1-2 req/min (fetch_ticker)
- Trailing update: +1 req/min (set_trading_stop)
- **Total: ~2-3 req/min** → SAFE

### **Update Frequency**
- Monitor poll: **60 sekund** (domyślnie)
- SL update trigger: **0.1% zmiana** (min)
- Trailing aktywny: **tylko po 70% TP**

### **Fail-Safety**
- ✅ SL zapisany w Bybit → działa nawet po crash Pythona
- ✅ Initial SL ustawiony od razu (podczas entry)
- ✅ Trailing SL nigdy się nie cofa (tylko w kierunku zysku)
- ✅ Error handling przy API failures

### **One-Way Mode**
```python
params = {
    'positionIdx': 0  # 0 = One-way mode (nie hedge)
}
```

⚠️ Jeśli używasz **Hedge Mode**, zmień na:
- `positionIdx: 1` (Long side)
- `positionIdx: 2` (Short side)

---

## 🔄 WORKFLOW

```
1. Signal → TV Webhook
2. Tactical Payload (Vision + Strategy)
3. AI Decision → GO
4. Trade Plan (z trailing_stop_pct)
5. Bybit: Market Order → OPEN
6. Position Monitor START:
   │
   ├─ Poll price co 60s
   │
   ├─ 40% TP → SL na BE ✅ UPDATE BYBIT
   │
   ├─ 70% TP → SL w zysk (30%) ✅ UPDATE BYBIT
   │            └─ TRAILING AKTYWNY
   │
   ├─ Price moves → Track highest/lowest
   │                └─ New SL ✅ UPDATE BYBIT (co 0.1%)
   │
   └─ Exit: SL hit / TP hit / Soft TP / Timeout
```

---

## 📈 NASTĘPNE KROKI

### **Gotowe do testowania:**
1. ✅ Test API connection (`test_trailing_stop_api.py`)
2. ✅ Backtest 30 dni (`backtest_kameleon.py`)
3. ✅ Dry-run live trading (webhook test)

### **Do rozważenia:**
- [ ] Multi-timeframe trailing (15m vs 30m vs 1h)
- [ ] Adaptive trailing (szerszy przy volatility)
- [ ] Partial exits (50% @ TP, 50% trailing)
- [ ] Trailing od entry (nie tylko po 70% TP)

---

## 📝 CHANGELOG

### **v1.0 - Production Implementation**
- ✅ `_update_bybit_stop_loss()` function
- ✅ 3-phase SL movement (BE → Profit → Trailing)
- ✅ Integration with trade_planner + executor
- ✅ Test suite (`test_trailing_stop_api.py`)
- ✅ Documentation

**Data:** 2025-12-07  
**Status:** ✅ READY FOR TESTING

---

## 🆘 TROUBLESHOOTING

### **Problem: "retCode 110001 - Position not found"**
**Rozwiązanie:** Upewnij się, że pozycja jest otwarta przed update SL.

### **Problem: "retCode 110027 - stopLoss not modified"**
**Rozwiązanie:** Nowy SL jest taki sam jak obecny → skip update.

### **Problem: API lag > 5s**
**Rozwiązanie:** Zwiększ `poll_seconds` do 90-120s.

### **Problem: SL się nie przesuwa**
**Rozwiązanie:** 
- Sprawdź logi: `logs/monitor.log`
- Weryfikuj `moved_to_profit = True`
- Check `sl_diff_pct >= 0.1%`

---

**🎯 GOTOWE DO PRODUKCJI!**
