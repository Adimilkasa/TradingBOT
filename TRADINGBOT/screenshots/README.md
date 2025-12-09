# 📸 Screenshots Folder

## NAMING CONVENTION (UPROSZCZONA)

**DOBRA WIADOMOŚĆ:** Możesz nazywać pliki jak chcesz! ✅

GPT-4 Vision rozpoznaje z obrazu:
- Timeframe (widzi "15m", "1h", "4h", "1D" w TradingView)
- Symbol (widzi "BTCUSDT" na wykresie)
- Data/godzina (widzi oś czasu)

### MINIMALNE WYMAGANIA:

**Dla Daily (1D/4h):**
- Nazwa MUSI zawierać: symbol (btc/xrp/sol) + słowo kluczowe (daily/1d/4h)
- Przykłady:
  - `btc_daily.png` ✅
  - `BTCUSDT_daily_20251206.png` ✅
  - `screenshot_bitcoin_1d.png` ✅
  - `wykres_btc_4h.png` ✅

**Dla Tactical (15m):**
- Nazwa MUSI zawierać: symbol (btc/xrp/sol) + słowo kluczowe (15m/15min)
- Przykłady:
  - `btc_15m.png` ✅
  - `BTCUSDT_15m_20251206_1200.png` ✅
  - `xrp15min.png` ✅
  - `chart_sol_15m.png` ✅

**NAJPROŚCIEJ:**
- `btc_daily.png` (nadpisujesz gdy robisz nowy)
- `btc_15m.png` (nadpisujesz co 30 min)

**LUB z timestampem (jeśli chcesz historię):**
- `btc_daily_20251206.png`
- `btc_15m_20251206_1200.png`

---

## JAK ZROBIĆ DOBRY SCREENSHOT?

### Daily (1D timeframe):
1. **Otwórz TradingView:** https://www.tradingview.com/chart/
2. **Symbol:** BTCUSDT
3. **Timeframe:** 1D (Daily)
4. **Zoom:** Pokaż ostatnie **2-4 tygodnie**
5. **Widoczne elementy:**
   - Świece (candlesticks)
   - Trend lines (jeśli narysowałeś)
   - Volume (opcjonalnie)
6. **Zapisz:** Pełny ekran wykresu (bez paneli bocznych)

### Tactical (15m timeframe):
1. **Symbol:** BTCUSDT (ten sam co daily)
2. **Timeframe:** 15m
3. **Zoom:** Pokaż ostatnie **6-12 godzin**
4. **Widoczne elementy:**
   - Świece
   - Recent price action
   - Volume
5. **Zapisz:** Pełny ekran wykresu

---

## QUALITY CHECKLIST

✅ **Dobry screenshot:**
- Wyraźne świece (nie pixelowane)
- Widoczne High/Low/Open/Close każdej świecy
- Osie X (czas) i Y (cena) widoczne
- Brak overlayów (pop-ups, alerts)
- Dobry kontrast (nie za ciemny/jasny)

❌ **Zły screenshot:**
- Zbyt mały zoom (świece nieczytelne)
- Zbyt duży zoom (za mało kontekstu)
- Panele boczne zakrywają wykres
- Watermark TradingView na środku
- Screenshot z telefonu (quality loss)

---

## PRZYKŁADOWY WORKFLOW

### Dzień 1 (6 grudnia 2025, 9:00):
```
1. Zrób daily screen → BTCUSDT_daily_20251206_090000.png
2. Zrób 15m screen → BTCUSDT_15m_20251206_090000.png
3. Wrzuć do tego folderu
4. Uruchom: python manual_test_vision.py BTC/USDT
```

### Dzień 1 (9:30):
```
1. Zrób nowy 15m screen → BTCUSDT_15m_20251206_093000.png
2. Wrzuć tutaj (daily nie trzeba, jest cached)
3. Uruchom test ponownie
```

### Dzień 1 (10:00):
```
1. Zrób nowy 15m screen → BTCUSDT_15m_20251206_100000.png
2. Wrzuć tutaj
3. System automatycznie użyje najnowszego
```

---

## FILE MANAGEMENT

### Retention Policy:
- **Daily:** Trzymaj ostatnie **7 dni** (old usuwaj)
- **Tactical:** Trzymaj **bieżący dzień** (na koniec dnia usuwaj)

### Storage:
- Daily screen: ~200-500 KB każdy
- Tactical screen: ~200-500 KB każdy
- 1 dzień (1 daily + 48 tactical) = ~25 MB
- 1 tydzień = ~150 MB

(Negligible storage, ale możesz usuwać stare)

---

## FAQ

**Q: Czy mogę zrobić screenshot telefonu?**
A: Lepiej z komputera (wyższa quality), ale telefon też działa jeśli:
- High resolution (min 1920×1080)
- Wyraźne świece
- Brak UI overlays

**Q: Czy muszę używać TradingView?**
A: Nie, każda platforma z candlestick chart działa (Binance, Bybit, MT4). Ważne żeby było czytelne.

**Q: Co jeśli zapomniałem zrobić daily screen?**
A: Możesz zrobić retrospektywnie - ustaw TradingView na konkretną datę (time machine) i zapisz.

**Q: Czy mogę używać ciemnego/jasnego motywu?**
A: Oba OK, GPT-4 Vision radzi sobie z oboma. Wybierz co wolisz.

**Q: Jak często aktualizować daily screen?**
A: 1x dziennie wystarczy (rano lub wieczorem). Daily trend nie zmienia się co godzinę.

**Q: Jak często aktualizować 15m screen?**
A: Co 30 min idealnie. Możesz też 60 min jeśli mniej aktywny trading.

---

**Happy screenshotting! 📸**
