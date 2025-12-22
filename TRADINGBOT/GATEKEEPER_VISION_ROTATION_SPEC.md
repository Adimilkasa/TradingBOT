# Gatekeeper + Vision TOP2 Slots — Spec (v1.1)

Status: APPROVED (no interpretation).

## 0) Goal
- Avoid waiting days on dead markets.
- Minimize Vision cost.
- Keep risk model constant.
- Rotate instruments **event-driven per-slot**, not on a fixed timer.

## 1) Fixed Foundations (must not change)
- Exchange: Bybit
- Instruments: USDT linear perpetuals only
- Concurrent traded instruments in Vision: **max 2** (Slot A + Slot B)
- Stop loss: price-based, dynamic, **0.8%–2.0%**, hard max **2.0%**
- Adaptive leverage: **min x2**, max x10, EXTREME volatility => **x2**
- Gatekeeper hierarchy:
  - **5m** = primary trend detector (decides if market is eligible)
  - **15m** = RR guardrail only (may block entries, never defines trend)

## 2) Definitions
### 2.1 EMA70 slope (5m)
- Timeframe: 5m
- Indicator: EMA(70)
- Lookback: 12 bars (≈60 minutes)
- Formula:
  - `slope_pct = (ema70_now - ema70_12_bars_ago) / ema70_12_bars_ago * 100`
- Thresholds:
  - `TREND_UP` if `slope_pct > +0.15%`
  - `TREND_DOWN` if `slope_pct < -0.15%`
  - `FLAT/WEAK` otherwise (`-0.15% <= slope_pct <= +0.15%`)
- Notes:
  - Slope is ONLY for “trend alive vs dead”, not entry timing.
  - Do NOT use: 3–5 bar slope, degrees angles, linear regression.

### 2.2 5m Trend State
Gatekeeper outputs one of:
- `UP`
- `DOWN`
- `NEUTRAL`

Rules:
- If EMA70 slope is FLAT/WEAK and/or structure breaks => `NEUTRAL`.
- Consolidation ABOVE EMA70 is NOT neutral by itself.
- For LONG eligibility: price must not **persistently close** below EMA70.
- For SHORT eligibility: price must not persistently close above EMA70.

Data requirements:
- To compute EMA70 + 12-bar slope, require at least `70 + 12` 5m candles.

### 2.3 Volatility Class (5m)
- Use 5m volatility metric: `atr_pct_5m` (preferred) or candle range %.
- Classes (percent values refer to % of price):
  - `LOW` if `<= 1.5%`
  - `MED` if `> 1.5% and <= 3%`
  - `HIGH` if `> 3% and <= 5%`
  - `EXTREME` if `> 5%`

### 2.4 Leverage Mapping (risk normalization)
- Base mapping by volatility class:
  - `LOW` => 10
  - `MED` => 6–8
  - `HIGH` => 3–4
  - `EXTREME` => 2
- Hard bounds:
  - min leverage = 2
  - max leverage = 10
- Safety cap to keep “max pain” consistent:
  - `leverage <= floor(20 / sl_percent)`
  - Example: SL=2% => leverage<=10.

Implementation note:
- Gatekeeper may output `recommended_leverage` based on volatility class only.
- Trade planner may apply final caps using actual chosen SL%.

## 3) 15m HTF Barrier (RR guardrail)
### 3.1 Purpose
- HTF barrier is NOT trend detection.
- It only answers: “Is there enough room to TP with SL <= 2%?”

### 3.2 Swing High/Low detection (15m)
- Lookback: 24–48 bars (6–12 hours)
- Swing High at index `i` if:
  - `high[i] > high[i-1]` and `high[i] > high[i-2]` AND
  - `high[i] > high[i+1]` and `high[i] > high[i+2]`
- Swing Low analogous.
- Do NOT use: pivots, fibs, EMA on 15m as barrier.

### 3.3 HTF BLOCK rule (assumed SL = 2.0% ALWAYS)
Hard rule:
- HTF barrier check **always assumes SL = 2%** (max allowed), regardless of later Vision SL choice.

Distance rule:
- For LONG (5m trend UP):
  - find nearest confirmed 15m swing high above current price
  - `distance_to_resistance = (swing_high - price)`
  - `sl_assumed = price * 0.02`
  - if `distance_to_resistance < 1.2 * sl_assumed` => `BLOCKED_BY_HTF`
- For SHORT (5m trend DOWN):
  - nearest confirmed 15m swing low below price
  - `distance_to_support = (price - swing_low)`
  - `sl_assumed = price * 0.02`
  - if `distance_to_support < 1.2 * sl_assumed` => `BLOCKED_BY_HTF`

### 3.4 15m Opposite Trend block
15m may block only if clearly opposite:
- If 5m is UP but 15m is clearly DOWN => `BLOCKED_BY_15M_OPPOSITE`
- If 5m is DOWN but 15m is clearly UP => `BLOCKED_BY_15M_OPPOSITE`

15m NEUTRAL does NOT block.

## 4) Slot System (TOP2 Vision)
### 4.1 Slots
- Two slots: A and B.
- Only rotate the slot that is “dead”; never rotate both unless both are dead.

### 4.2 Slot Protection
Do NOT replace a slot when:
- `in_position == true`, OR
- `has_pending_entry == true`

### 4.3 Slot Replace Trigger
A slot becomes `NEEDS_REPLACE` when:
- 5m trend becomes `NEUTRAL` OR
- EMA70 slope becomes FLAT/WEAK for 30–60 minutes OR
- structure breaks (HH/HL invalid for long; LH/LL invalid for short)

## 5) Forced Exit on Trend Death (while in position)
User decision: if trend dies while in position, prefer early exit to avoid SL.

Rule:
- If gatekeeper marks the symbol as `NEEDS_REPLACE` AND `in_position==true`:
  - trigger a **forced market exit** (reduceOnly) with reason `trend_invalidated_gatekeeper`.

Implementation guideline:
- Prefer implementing as a small, explicit “exit signal” consumed by `position_monitor`.

## 6) State File Contract
Create a single state file (workspace-relative path):
- `TRADINGBOT/active_slots.json`

### 6.1 JSON Schema (informal)
```json
{
  "version": "1.1",
  "timestamp_utc": "2025-12-15T00:00:00Z",
  "slots": {
    "A": {
      "symbol": "DOGE/USDT",
      "status": "ACTIVE",
      "trend_5m": "UP",
      "slope_pct_5m": 0.22,
      "trend_start_ts_utc": "2025-12-15T10:00:00Z",
      "last_confirmed_ts_utc": "2025-12-15T10:55:00Z",
      "volatility_class": "MED",
      "recommended_leverage": 8,
      "guardrail_15m": "OK",
      "blocked_reason": null,
      "in_position": false,
      "has_pending_entry": false
    },
    "B": {
      "symbol": "SUI/USDT",
      "status": "ACTIVE",
      "trend_5m": "DOWN",
      "slope_pct_5m": -0.31,
      "trend_start_ts_utc": "2025-12-15T09:25:00Z",
      "last_confirmed_ts_utc": "2025-12-15T10:55:00Z",
      "volatility_class": "EXTREME",
      "recommended_leverage": 2,
      "guardrail_15m": "BLOCKED_BY_HTF",
      "blocked_reason": "distance_to_swing < 1.2*SL(2%)",
      "in_position": false,
      "has_pending_entry": false
    }
  }
}
```

## 7) Integration Points (minimal changes)
### 7.1 Trade Planner
- Raise SL clamp to max 2.0%.
- Apply adaptive leverage.

### 7.2 AI-only loop
- Read active symbols from `active_slots.json` instead of static `AI_SYMBOLS`.

### 7.3 Collage loop
- Build collage only for the current slot symbols.
- If a slot changes, do an immediate collage refresh.

### 7.4 Position Monitor
- Add/consume an exit signal for `trend_invalidated_gatekeeper`.

## 8) Rollout Steps (safe)
1) Implement SL clamp to 2.0% (planner-only change).
2) Implement adaptive leverage in planner (no rotation yet).
3) Add gatekeeper script that writes `active_slots.json` (log-only; no forced exit).
4) Switch collage loop to consume slots.
5) Switch AI-only loop to consume slots.
6) Add forced exit and enable it last.

