r"""Gatekeeper slot updater (Spec v1.1 + Universe from Bybit).

Writes:
- TRADINGBOT/active_slots.json
- TRADINGBOT/gatekeeper_state.json (internal persistence for trend_start_timestamp)

Hard requirements implemented:
1) Universe source = Bybit USDT linear perpetuals.
     We periodically fetch Top N markets by 24h turnover/volume.
2) Each coin goes through the same stages:
     - Stage 2: 5m operational trend alive?
             * EMA70 slope over 12 bars (±0.15%)
             * price not persistently closing on the wrong side of EMA70
             * 5m structure: LONG=HH+HL, SHORT=LL+LH (via swing pivots 2L/2R)
     - Stage 3: volatility class (ATR% 5m) -> recommended leverage (min x2, max x10)
     - Stage 4: 15m HTF barrier (always assume SL=2%, block if distance < 1.2*SL)
3) From TREND_UP/TREND_DOWN coins, pick TOP2 by newest trend_start_timestamp.
    Slot protection: do not replace a slot if it currently has an open position on Bybit
    or has a queued pending entry (ai_pending_entries.json).

Env:
- GATEKEEPER_UNIVERSE_SIZE: default 25
- GATEKEEPER_MIN_UNIVERSE_SIZE: default 20
- GATEKEEPER_MAX_UNIVERSE_SIZE: default 30
- GATEKEEPER_MAX_EVALUATIONS: optional cap for how many symbols to evaluate from the universe (0=all)
- GATEKEEPER_STOP_AFTER_ELIGIBLE: optional early-stop after finding N eligible symbols (0=disabled)
- GATEKEEPER_BAD_CLOSES_LOOKBACK: default 12
- GATEKEEPER_BAD_CLOSES_MAX: default 3  (allowed bad-side closes within lookback)

Usage:
    Set-Location "...\TRADINGBOT"
    & "..\.venv\Scripts\python.exe" tools\gatekeeper_update_slots.py
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

# Ensure repo root importable when running from tools/
sys.path.append(str(Path(__file__).resolve().parents[1]))

from utils.candles import atr
from pending_entry_queue import list_pending


Candle = List[float]


EMA_PERIOD = 70
SLOPE_LOOKBACK_BARS_5M = 12
SLOPE_THRESHOLD_PCT = 0.15

# Price-vs-EMA persistence check ("regularnie po złej stronie")
DEFAULT_BAD_CLOSES_LOOKBACK = 12
DEFAULT_BAD_CLOSES_MAX = 3

# Swing detection uses strict 2-left/2-right.
SWING_LR = 2
DEFAULT_SWING_LOOKBACK_5M = 72  # ~6 hours
DEFAULT_SWING_LOOKBACK_15M = 48  # ~12 hours

DEFAULT_UNIVERSE_SIZE = 25
DEFAULT_MIN_UNIVERSE_SIZE = 20
DEFAULT_MAX_UNIVERSE_SIZE = 30

DEFAULT_UNIVERSE_TIMEOUT_SECONDS = 25
DEFAULT_OHLCV_TIMEOUT_SECONDS = 12

BYBIT_BASE_URL = os.getenv("BYBIT_BASE_URL", "https://api.bybit.com").strip() or "https://api.bybit.com"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _parse_symbols(raw: str) -> List[str]:
    symbols = [s.strip() for s in (raw or "").split(",") if s.strip()]
    return symbols


def _truthy_env(name: str, default: str = "0") -> bool:
    return str(os.getenv(name, default)).strip().lower() in {"1", "true", "yes", "y", "on"}


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        return float(v)
    except Exception:
        return None


def _symbol_variants(sym: str) -> set[str]:
    """Return a set of comparable symbol variants.

    The codebase sometimes uses ccxt settle-suffix symbols (e.g. "X/USDT:USDT")
    and sometimes the shorter form ("X/USDT"). For slot protection we treat
    them as equivalent.
    """
    s = (sym or "").strip()
    if not s:
        return set()

    out = {s}
    if ":" in s:
        out.add(s.split(":", 1)[0])
    else:
        # In this bot we trade USDT linear perps, so the settle suffix is typically :USDT.
        if s.endswith("/USDT"):
            out.add(s + ":USDT")
    return out


def _get_pending_entry_symbols() -> set[str]:
    syms: set[str] = set()
    try:
        for it in list_pending() or []:
            s = it.get("symbol")
            if isinstance(s, str) and s.strip():
                syms.update(_symbol_variants(s.strip()))
    except Exception:
        return set()
    return syms


def _get_open_position_symbols_ccxt_raw() -> set[str]:
    """Best-effort: read open Bybit USDT linear positions via ccxt raw endpoint.

    This avoids ccxt.load_markets() and only calls the signed v5 positions endpoint.
    """

    try:
        from account_info import create_bybit_client

        ex = create_bybit_client()
        resp = ex.private_get_v5_position_list({
            "category": "linear",
            "settleCoin": "USDT",
            "limit": 200,
        })
        lst = (((resp or {}).get("result") or {}).get("list")) or []
        out: set[str] = set()
        for p in lst:
            size = _safe_float(p.get("size")) or 0.0
            if abs(size) <= 0.0:
                continue
            bybit_sym = p.get("symbol")
            if not isinstance(bybit_sym, str) or not bybit_sym:
                continue
            sym_ccxt = _ccxt_symbol_from_bybit(bybit_sym)
            if sym_ccxt:
                out.add(sym_ccxt)
        return out
    except Exception:
        return set()


def _ema_series(values: List[float], period: int) -> List[Optional[float]]:
    if period <= 0:
        return [None for _ in values]
    if len(values) < period:
        return [None for _ in values]

    out: List[Optional[float]] = [None for _ in values]

    sma = sum(values[:period]) / period
    out[period - 1] = float(sma)

    k = 2.0 / (period + 1.0)
    prev = float(sma)
    for i in range(period, len(values)):
        v = float(values[i])
        prev = (v - prev) * k + prev
        out[i] = float(prev)

    return out


def _ema_slope_pct(candles: List[Candle], period: int, lookback_bars: int) -> Optional[float]:
    closes = [float(c[4]) for c in candles]
    ema_series = _ema_series(closes, period)

    idx_now = len(closes) - 1
    idx_past = idx_now - lookback_bars

    if idx_past < 0:
        return None

    ema_now = ema_series[idx_now]
    ema_past = ema_series[idx_past]
    if ema_now is None or ema_past is None or ema_past == 0:
        return None

    return (ema_now - ema_past) / ema_past * 100.0


def _trend_from_slope(slope_pct: Optional[float]) -> str:
    if slope_pct is None:
        return "NEUTRAL"
    if slope_pct > SLOPE_THRESHOLD_PCT:
        return "UP"
    if slope_pct < -SLOPE_THRESHOLD_PCT:
        return "DOWN"
    return "NEUTRAL"


def _ema_now(candles: List[Candle], period: int) -> Optional[float]:
    closes = [float(c[4]) for c in candles]
    ema_series = _ema_series(closes, period)
    if not ema_series:
        return None
    return ema_series[-1]


def _bad_side_closes(candles: List[Candle], ema_now_value: float, trend: str, lookback: int) -> int:
    if lookback <= 0:
        return 0
    recent = candles[-lookback:]
    closes = [float(c[4]) for c in recent]
    if trend == "UP":
        return sum(1 for c in closes if c < ema_now_value)
    if trend == "DOWN":
        return sum(1 for c in closes if c > ema_now_value)
    return 0


def _volatility_class_from_atr_pct(atr_pct_5m: Optional[float]) -> str:
    if atr_pct_5m is None:
        return "MED"
    if atr_pct_5m <= 1.5:
        return "LOW"
    if atr_pct_5m <= 3.0:
        return "MED"
    if atr_pct_5m <= 5.0:
        return "HIGH"
    return "EXTREME"


def _recommended_leverage(vol_class: str) -> int:
    base = {
        "LOW": 10,
        "MED": 8,
        "HIGH": 4,
        "EXTREME": 2,
    }.get(vol_class, 3)
    return int(max(2, min(10, base)))


def _bybit_get(path: str, params: Dict[str, Any], timeout_s: float) -> Optional[Dict[str, Any]]:
    url = BYBIT_BASE_URL.rstrip("/") + path
    try:
        resp = requests.get(url, params=params, timeout=timeout_s)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            return None
        if int(data.get("retCode", -1)) != 0:
            return None
        return data
    except Exception:
        return None


def _ccxt_symbol_from_bybit(symbol_bybit: str) -> Optional[str]:
    # Bybit linear symbols are like ENAUSDT.
    s = (symbol_bybit or "").strip().upper()
    if not s.endswith("USDT"):
        return None
    base = s[: -len("USDT")]
    if not base:
        return None
    return f"{base}/USDT:USDT"


def _bybit_symbol_from_ccxt(symbol_ccxt: str) -> Optional[str]:
    s = (symbol_ccxt or "").strip().upper()
    if "/" not in s:
        return None
    base, quote = s.split("/", 1)
    quote = quote.split(":", 1)[0]
    if quote != "USDT":
        return None
    if not base:
        return None
    return f"{base}{quote}"


def _find_swings(candles: List[Candle], lookback: int) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    # Returns (swing_highs, swing_lows) as (index, price)
    if len(candles) < (SWING_LR * 2 + 3):
        return ([], [])

    start = max(0, len(candles) - lookback)
    segment = candles[start:]

    highs = [float(c[2]) for c in segment]
    lows = [float(c[3]) for c in segment]

    swing_highs: List[Tuple[int, float]] = []
    swing_lows: List[Tuple[int, float]] = []

    for i in range(SWING_LR, len(segment) - SWING_LR):
        h = highs[i]
        if (
            h > highs[i - 1]
            and h > highs[i - 2]
            and h > highs[i + 1]
            and h > highs[i + 2]
        ):
            swing_highs.append((start + i, h))

        l = lows[i]
        if (
            l < lows[i - 1]
            and l < lows[i - 2]
            and l < lows[i + 1]
            and l < lows[i + 2]
        ):
            swing_lows.append((start + i, l))

    return (swing_highs, swing_lows)


def _structure_ok_5m(trend: str, candles_5m: List[Candle]) -> bool:
    swing_highs, swing_lows = _find_swings(candles_5m, lookback=DEFAULT_SWING_LOOKBACK_5M)

    if trend == "UP":
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return False
        prev_high, last_high = swing_highs[-2][1], swing_highs[-1][1]
        prev_low, last_low = swing_lows[-2][1], swing_lows[-1][1]
        return (last_high > prev_high) and (last_low > prev_low)

    if trend == "DOWN":
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return False
        prev_high, last_high = swing_highs[-2][1], swing_highs[-1][1]
        prev_low, last_low = swing_lows[-2][1], swing_lows[-1][1]
        return (last_low < prev_low) and (last_high < prev_high)

    return False


def _htf_guardrail_15m(trend_5m: str, price: float, candles_15m: List[Candle]) -> Tuple[str, Optional[str]]:
    if trend_5m not in ("UP", "DOWN"):
        return ("OK", None)

    swing_highs, swing_lows = _find_swings(candles_15m, lookback=DEFAULT_SWING_LOOKBACK_15M)
    sl_assumed = float(price) * 0.02

    if trend_5m == "UP":
        candidates = [p for _, p in swing_highs if p > price]
        if not candidates:
            return ("OK", None)
        nearest = min(candidates)
        distance = nearest - price
        if distance < 1.2 * sl_assumed:
            return ("BLOCKED_BY_HTF", "distance_to_swing < 1.2*SL(2%)")
        return ("OK", None)

    # DOWN
    candidates = [p for _, p in swing_lows if p < price]
    if not candidates:
        return ("OK", None)
    nearest = max(candidates)
    distance = price - nearest
    if distance < 1.2 * sl_assumed:
        return ("BLOCKED_BY_HTF", "distance_to_swing < 1.2*SL(2%)")
    return ("OK", None)


@dataclass
class SlotEval:
    symbol: str
    decision: str  # TREND_UP | TREND_DOWN | BLOCKED_BY_HTF | OUT
    trend_5m: str  # UP | DOWN | NEUTRAL
    slope_pct_5m: Optional[float]
    volatility_class: str
    recommended_leverage: int
    guardrail_15m: str
    blocked_reason: Optional[str]
    trend_start_ts_utc: Optional[str]


def _build_universe_bybit_top_volume(top_n: int, timeout_s: float) -> List[str]:
    data = _bybit_get("/v5/market/tickers", params={"category": "linear"}, timeout_s=timeout_s)
    if not data:
        return []
    result = data.get("result") or {}
    items = result.get("list")
    if not isinstance(items, list):
        return []

    scored: List[Tuple[str, float]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        sym = item.get("symbol")
        if not isinstance(sym, str):
            continue
        ccxt_sym = _ccxt_symbol_from_bybit(sym)
        if not ccxt_sym:
            continue
        turnover = item.get("turnover24h")
        if turnover is None:
            continue
        try:
            scored.append((ccxt_sym, float(turnover)))
        except Exception:
            continue

    scored.sort(key=lambda x: x[1], reverse=True)
    return [s for s, _ in scored[:top_n]]


def _fetch_ohlcv_bybit(symbol_ccxt: str, timeframe: str, limit: int, timeout_s: float) -> Optional[List[Candle]]:
    symbol_bybit = _bybit_symbol_from_ccxt(symbol_ccxt)
    if not symbol_bybit:
        return None

    interval_map = {"5m": "5", "15m": "15"}
    interval = interval_map.get(timeframe)
    if not interval:
        return None

    data = _bybit_get(
        "/v5/market/kline",
        params={
            "category": "linear",
            "symbol": symbol_bybit,
            "interval": interval,
            "limit": str(int(limit)),
        },
        timeout_s=timeout_s,
    )
    if not data:
        return None
    result = data.get("result") or {}
    items = result.get("list")
    if not isinstance(items, list):
        return None

    out: List[Candle] = []
    for row in items:
        if not isinstance(row, list) or len(row) < 6:
            continue
        try:
            ts = float(row[0])
            o = float(row[1])
            h = float(row[2])
            l = float(row[3])
            c = float(row[4])
            v = float(row[5])
            out.append([ts, o, h, l, c, v])
        except Exception:
            continue

    out.sort(key=lambda c: c[0])
    return out or None


def _evaluate_symbol(symbol: str, gatekeeper_state: Dict[str, Any]) -> Optional[SlotEval]:
    # Hard timeouts per HTTP request.
    ohlcv_timeout = float(os.getenv("GATEKEEPER_OHLCV_TIMEOUT_SECONDS", str(DEFAULT_OHLCV_TIMEOUT_SECONDS)))
    candles_5m = _fetch_ohlcv_bybit(
        symbol,
        timeframe="5m",
        limit=max(120, EMA_PERIOD + SLOPE_LOOKBACK_BARS_5M + 5),
        timeout_s=ohlcv_timeout,
    )
    candles_15m = _fetch_ohlcv_bybit(symbol, timeframe="15m", limit=90, timeout_s=ohlcv_timeout)

    if not candles_5m or len(candles_5m) < (EMA_PERIOD + SLOPE_LOOKBACK_BARS_5M):
        return None
    if not candles_15m or len(candles_15m) < 20:
        return None

    price = float(candles_5m[-1][4])
    ema70_now_5m = _ema_now(candles_5m, EMA_PERIOD)
    if ema70_now_5m is None:
        return None

    slope_pct = _ema_slope_pct(candles_5m, EMA_PERIOD, SLOPE_LOOKBACK_BARS_5M)
    trend_5m = _trend_from_slope(slope_pct)

    # Stage 2.1: slope must be TREND_UP/DOWN
    if trend_5m == "NEUTRAL":
        return SlotEval(
            symbol=symbol,
            decision="OUT",
            trend_5m=trend_5m,
            slope_pct_5m=float(slope_pct) if slope_pct is not None else None,
            volatility_class="MED",
            recommended_leverage=2,
            guardrail_15m="OK",
            blocked_reason="neutral_slope",
            trend_start_ts_utc=None,
        )

    # Stage 2.2: price vs EMA70 persistence
    bad_lookback = int(os.getenv("GATEKEEPER_BAD_CLOSES_LOOKBACK", str(DEFAULT_BAD_CLOSES_LOOKBACK)))
    bad_max = int(os.getenv("GATEKEEPER_BAD_CLOSES_MAX", str(DEFAULT_BAD_CLOSES_MAX)))
    bad = _bad_side_closes(candles_5m, float(ema70_now_5m), trend_5m, bad_lookback)
    if bad > bad_max:
        return SlotEval(
            symbol=symbol,
            decision="OUT",
            trend_5m=trend_5m,
            slope_pct_5m=float(slope_pct) if slope_pct is not None else None,
            volatility_class="MED",
            recommended_leverage=2,
            guardrail_15m="OK",
            blocked_reason=f"bad_side_closes>{bad_max} (got {bad}/{bad_lookback})",
            trend_start_ts_utc=None,
        )

    # Stage 2.3: market structure on 5m
    if not _structure_ok_5m(trend_5m, candles_5m):
        return SlotEval(
            symbol=symbol,
            decision="OUT",
            trend_5m=trend_5m,
            slope_pct_5m=float(slope_pct) if slope_pct is not None else None,
            volatility_class="MED",
            recommended_leverage=2,
            guardrail_15m="OK",
            blocked_reason="structure_break_5m",
            trend_start_ts_utc=None,
        )

    # Stage 3: volatility -> leverage
    atr_val = atr(candles_5m, period=14)
    atr_pct_5m = (float(atr_val) / price * 100.0) if (atr_val is not None and price > 0) else None
    vol_class = _volatility_class_from_atr_pct(atr_pct_5m)
    lev = _recommended_leverage(vol_class)

    # Stage 4: HTF barrier (15m)
    guardrail, blocked_reason = _htf_guardrail_15m(trend_5m, price, candles_15m)

    # Stage 5: final decision
    decision = "TREND_UP" if trend_5m == "UP" else "TREND_DOWN"
    if guardrail != "OK":
        decision = "BLOCKED_BY_HTF"

    # trend_start_timestamp persistence per symbol + trend
    ts_now = _utc_now_iso()
    state = (gatekeeper_state.get("symbols") if isinstance(gatekeeper_state, dict) else None) or {}
    sym_state = state.get(symbol) if isinstance(state, dict) else None
    sym_state = sym_state if isinstance(sym_state, dict) else {}
    prev_trend = sym_state.get("trend_5m")
    prev_start = sym_state.get("trend_start_ts_utc")

    trend_start_ts = prev_start
    if prev_trend != trend_5m or not trend_start_ts:
        trend_start_ts = ts_now

    return SlotEval(
        symbol=symbol,
        decision=decision,
        trend_5m=trend_5m,
        slope_pct_5m=float(slope_pct) if slope_pct is not None else None,
        volatility_class=vol_class,
        recommended_leverage=int(lev),
        guardrail_15m=guardrail,
        blocked_reason=blocked_reason,
        trend_start_ts_utc=trend_start_ts,
    )


def main() -> int:
    dry_run = _truthy_env("GATEKEEPER_DRY_RUN", "0")
    root = Path(__file__).resolve().parents[1]
    out_path = root / "active_slots.json"

    state_path = root / "gatekeeper_state.json"

    # Universe selection strictly from Bybit (no manual list)
    min_n = int(os.getenv("GATEKEEPER_MIN_UNIVERSE_SIZE", str(DEFAULT_MIN_UNIVERSE_SIZE)))
    max_n = int(os.getenv("GATEKEEPER_MAX_UNIVERSE_SIZE", str(DEFAULT_MAX_UNIVERSE_SIZE)))
    n = int(os.getenv("GATEKEEPER_UNIVERSE_SIZE", str(DEFAULT_UNIVERSE_SIZE)))
    n = max(min_n, min(max_n, n))

    universe_timeout = float(os.getenv("GATEKEEPER_UNIVERSE_TIMEOUT_SECONDS", str(DEFAULT_UNIVERSE_TIMEOUT_SECONDS)))
    universe = _build_universe_bybit_top_volume(top_n=n, timeout_s=universe_timeout)
    if not universe:
        print("[gatekeeper] Universe empty (Bybit fetch_tickers failed or no linear USDT swaps).")
        return 2

    # Large universes can make the slot updater take a very long time (2 HTTP calls per symbol).
    # These knobs let you keep UniverseSize high (for breadth) while bounding runtime.
    max_evals = int(os.getenv("GATEKEEPER_MAX_EVALUATIONS", "0") or "0")
    if max_evals > 0:
        universe = universe[: max(1, max_evals)]

    existing = _read_json(out_path) or {}
    slots_existing = (existing.get("slots") if isinstance(existing, dict) else None) or {}

    # Allow downstream systems (Vision/TV) to blacklist symbols that are not supported on TradingView.
    exclude_syms = set(_parse_symbols(os.getenv("GATEKEEPER_EXCLUDE_SYMBOLS", "")))

    # Real-time slot protection sources
    pending_syms = _get_pending_entry_symbols()
    open_pos_syms: set[str] = set()
    if str(os.getenv("GATEKEEPER_ENABLE_POSITION_PROTECTION", "1")).strip() not in {"0", "false", "False"}:
        open_pos_syms = _get_open_position_symbols_ccxt_raw()

    gatekeeper_state = _read_json(state_path) or {}

    timestamp = _utc_now_iso()

    results: List[SlotEval] = []
    stop_after_eligible = int(os.getenv("GATEKEEPER_STOP_AFTER_ELIGIBLE", "0") or "0")
    eligible_seen = 0
    for sym in universe:
        try:
            ev = _evaluate_symbol(sym, gatekeeper_state)
        except Exception:
            ev = None
        if ev is None:
            continue
        results.append(ev)

        if ev.decision in ("TREND_UP", "TREND_DOWN") and ev.symbol not in exclude_syms:
            eligible_seen += 1
            if stop_after_eligible > 0 and eligible_seen >= stop_after_eligible:
                break

    # Update persistent state for trend_start_ts
    state_symbols: Dict[str, Any] = (gatekeeper_state.get("symbols") if isinstance(gatekeeper_state, dict) else None) or {}
    if not isinstance(state_symbols, dict):
        state_symbols = {}
    for r in results:
        if r.trend_start_ts_utc is None:
            continue
        state_symbols[r.symbol] = {
            "trend_5m": r.trend_5m,
            "trend_start_ts_utc": r.trend_start_ts_utc,
            "last_seen_ts_utc": timestamp,
        }
    gatekeeper_state_out = {
        "version": "1.1",
        "timestamp_utc": timestamp,
        "symbols": state_symbols,
    }
    if dry_run:
        print("[gatekeeper] DRY_RUN=1 -> not writing gatekeeper_state.json")
    else:
        _atomic_write_json(state_path, gatekeeper_state_out)

    eligible = [r for r in results if r.decision in ("TREND_UP", "TREND_DOWN")]
    blocked = [r for r in results if r.decision == "BLOCKED_BY_HTF"]
    out = [r for r in results if r.decision == "OUT"]

    def _sort_key(r: SlotEval) -> str:
        return r.trend_start_ts_utc or ""

    eligible.sort(key=_sort_key, reverse=True)

    # Slot protection
    def _protected(slot_name: str) -> bool:
        prev = slots_existing.get(slot_name)
        if not isinstance(prev, dict):
            return False
        prev_symbol = prev.get("symbol")
        if not isinstance(prev_symbol, str) or not prev_symbol:
            return False
        prev_vars = _symbol_variants(prev_symbol)
        return bool(prev_vars & open_pos_syms) or bool(prev_vars & pending_syms)

    def _same_symbol(a: str, b: str) -> bool:
        if not a or not b:
            return False
        try:
            return bool(_symbol_variants(a) & _symbol_variants(b))
        except Exception:
            return a == b

    def _find_eval_for(symbol: str) -> Optional[SlotEval]:
        if not symbol:
            return None
        for r in results:
            try:
                if _same_symbol(r.symbol, symbol):
                    return r
            except Exception:
                continue
        return None

    used: set[str] = set()
    new_slots: Dict[str, Any] = {}
    for slot_name in ("A", "B"):
        prev = slots_existing.get(slot_name)
        prev = prev if isinstance(prev, dict) else {}

        prev_symbol = prev.get("symbol")
        prev_symbol = str(prev_symbol) if isinstance(prev_symbol, str) and prev_symbol else ""
        prev_status = str(prev.get("status") or "").strip().upper()

        chosen: Optional[SlotEval] = None
        hold_pending = (
            prev_status == "PENDING"
            and bool(prev_symbol)
            and (not bool(prev.get("vision_invalid", False)))
        )

        if _protected(slot_name) or hold_pending:
            # Keep previous symbol, but refresh its evaluation if present.
            if prev_symbol:
                chosen = _find_eval_for(prev_symbol)
                if chosen is None:
                    chosen = SlotEval(
                        symbol=str(prev_symbol),
                        decision="OUT",
                        trend_5m="NEUTRAL",
                        slope_pct_5m=None,
                        volatility_class=str(prev.get("volatility_class") or "MED"),
                        recommended_leverage=int(prev.get("recommended_leverage") or 2),
                        guardrail_15m="OK",
                        blocked_reason=(
                            "pending_hold_symbol_not_in_universe_or_fetch_failed"
                            if hold_pending
                            else "protected_slot_symbol_not_in_universe_or_fetch_failed"
                        ),
                        trend_start_ts_utc=str(prev.get("trend_start_ts_utc") or timestamp),
                    )
        else:
            for r in eligible:
                if r.symbol in exclude_syms:
                    continue
                if r.symbol in used:
                    continue
                chosen = r
                break

        if chosen is None:
            # No replacement found; keep prev symbol if any.
            prev_symbol = prev.get("symbol")
            chosen_symbol = str(prev_symbol) if isinstance(prev_symbol, str) and prev_symbol else (universe[0] if universe else "")
            new_slots[slot_name] = {
                "symbol": chosen_symbol,
                "status": "NEEDS_REPLACE",
                "trend_5m": "NEUTRAL",
                "slope_pct_5m": None,
                "trend_start_ts_utc": prev.get("trend_start_ts_utc") or timestamp,
                "last_confirmed_ts_utc": timestamp,
                "volatility_class": prev.get("volatility_class") or "MED",
                "recommended_leverage": int(prev.get("recommended_leverage") or 2),
                "guardrail_15m": "OK",
                "blocked_reason": "no_eligible_candidates",
                "in_position": bool(chosen_symbol and (chosen_symbol in open_pos_syms)),
                "has_pending_entry": bool(chosen_symbol and (chosen_symbol in pending_syms)),
                "vision_invalid": bool(prev.get("vision_invalid", False)),
                "vision_invalid_reason": prev.get("vision_invalid_reason"),
            }
            continue

        used.add(chosen.symbol)
        is_trend = chosen.decision in ("TREND_UP", "TREND_DOWN")
        same_symbol = False
        if prev_symbol:
            try:
                same_symbol = bool(_symbol_variants(chosen.symbol) & _symbol_variants(prev_symbol))
            except Exception:
                same_symbol = chosen.symbol == prev_symbol
        if not is_trend:
            status = "NEEDS_REPLACE"
        else:
            # Hard coupling: new symbols must first pass TV capture + strategic brief refresh.
            # Mark as PENDING when the symbol changes; keep previous status when unchanged.
            if not same_symbol:
                status = "PENDING"
            else:
                prev_status = str(prev.get("status") or "").strip().upper()
                status = prev_status if prev_status in ("ACTIVE", "PENDING") else "ACTIVE"

        # Reset vision_invalid flags when the symbol changes; preserve when staying on the same symbol.
        vision_invalid = bool(prev.get("vision_invalid", False)) if same_symbol else False
        vision_invalid_reason = prev.get("vision_invalid_reason") if same_symbol else None
        new_slots[slot_name] = {
            "symbol": chosen.symbol,
            "status": status,
            "trend_5m": chosen.trend_5m,
            "slope_pct_5m": chosen.slope_pct_5m,
            "trend_start_ts_utc": chosen.trend_start_ts_utc or timestamp,
            "last_confirmed_ts_utc": timestamp,
            "volatility_class": chosen.volatility_class,
            "recommended_leverage": int(chosen.recommended_leverage),
            "guardrail_15m": chosen.guardrail_15m,
            "blocked_reason": chosen.blocked_reason,
            "in_position": bool(chosen.symbol in open_pos_syms),
            "has_pending_entry": bool(chosen.symbol in pending_syms),
            "vision_invalid": vision_invalid,
            "vision_invalid_reason": vision_invalid_reason,
        }

    payload = {
        "version": "1.1",
        "timestamp_utc": timestamp,
        "slots": new_slots,
    }

    if dry_run:
        print("[gatekeeper] DRY_RUN=1 -> not writing active_slots.json")
    else:
        _atomic_write_json(out_path, payload)
    print(
        f"[gatekeeper] universe={len(universe)} scanned={len(results)} eligible={len(eligible)} blocked_htf={len(blocked)} out={len(out)}\n"
        f"[gatekeeper] slots: A={new_slots.get('A', {}).get('symbol')} B={new_slots.get('B', {}).get('symbol')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
