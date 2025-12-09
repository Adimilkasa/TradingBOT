# backtest_xrp_month.py

import json
import time
import logging
from datetime import datetime
from typing import Dict, List, Any

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("backtest_xrp")

from openai import RateLimitError  # wyjątek rate-limit z biblioteki openai

from data_warmer import fetch_all_timeframes, ema, rsi, atr, avg_volume
from ai_call import call_ai_module

Candle = List[float]


def build_market_and_trend_context_at(
    symbol: str,
    all_tfs: Dict[str, List[Candle]],
    ts_end_ms: int,
) -> Dict[str, Any]:
    """
    Buduje strukturę 'market' + trend_context NA DANY MOMENT (ts_end_ms),
    ucinając świece przyszłe (ts > ts_end_ms).
    """
    # 1. Ucinamy wszystkie TF-y w miejscu ts_end_ms
    timeframes: Dict[str, List[Candle]] = {}
    for tf, candles in all_tfs.items():
        sliced = [c for c in candles if c[0] <= ts_end_ms]
        timeframes[tf] = sliced

    tf_1m = timeframes.get("1m", [])
    tf_5m = timeframes.get("5m", [])
    tf_15m = timeframes.get("15m", [])
    tf_1h = timeframes.get("1h", [])
    tf_4h = timeframes.get("4h", [])

    def closes(candles: List[Candle]) -> List[float]:
        return [c[4] for c in candles]

    closes_1m = closes(tf_1m)
    closes_5m = closes(tf_5m)
    closes_15m = closes(tf_15m)
    closes_1h = closes(tf_1h)
    closes_4h = closes(tf_4h)

    last_close_1m = closes_1m[-1] if closes_1m else None
    last_close_5m = closes_5m[-1] if closes_5m else None
    last_close_15m = closes_15m[-1] if closes_15m else None
    last_close_1h = closes_1h[-1] if closes_1h else None
    last_close_4h = closes_4h[-1] if closes_4h else None

    # 2. Wskaźniki – identyczny styl jak w pozostałych plikach
    indicators: Dict[str, Any] = {
        "last_close_1m": last_close_1m,
        "last_close_5m": last_close_5m,
        "last_close_15m": last_close_15m,
        "last_close_1h": last_close_1h,
        "last_close_4h": last_close_4h,
        "ema_20_1m": ema(closes_1m, 20) if closes_1m else None,
        "ema_50_1m": ema(closes_1m, 50) if closes_1m else None,
        "ema_20_5m": ema(closes_5m, 20) if closes_5m else None,
        "ema_50_5m": ema(closes_5m, 50) if closes_5m else None,
        "rsi_14_1m": rsi(closes_1m, 14) if closes_1m else None,
        "rsi_14_5m": rsi(closes_5m, 14) if closes_5m else None,
        "rsi_14_15m": rsi(closes_15m, 14) if closes_15m else None,
        "atr_14_15m": atr(tf_15m, 14) if tf_15m else None,
        "atr_14_1h": atr(tf_1h, 14) if tf_1h else None,
        "volume_avg_20_1m": avg_volume(tf_1m, 20) if tf_1m else None,
        "volume_avg_20_5m": avg_volume(tf_5m, 20) if tf_5m else None,
    }

    # 3. Prosta klasyfikacja trendu (up / down / sideways)
    def classify_trend(closes_list: List[float], bars_back: int) -> str:
        if not closes_list or len(closes_list) <= bars_back:
            return "unknown"
        start = closes_list[-(bars_back + 1)]
        end = closes_list[-1]
        if start == 0:
            return "unknown"
        change_pct = (end - start) / start * 100.0
        if change_pct > 0.5:
            return "up"
        if change_pct < -0.5:
            return "down"
        return "sideways"

    trend_context = {
        "trend_1h_last_8h": classify_trend(closes_1h, 8),
        "trend_1h_last_12h": classify_trend(closes_1h, 12),
        "trend_4h_last_8h": classify_trend(closes_4h, 2),
        "trend_4h_last_12h": classify_trend(closes_4h, 3),
        "trend_4h_last_48h": classify_trend(closes_4h, 12),
    }

    market = {
        "symbol": symbol,
        "exchange": "Bybit",
        "timeframes": timeframes,
        "indicators": indicators,
    }

    return {"market": market, "trend_context": trend_context}


def build_backtest_payload(
    symbol: str,
    direction: str,
    timeframe: str,
    all_tfs: Dict[str, List[Candle]],
    ts_end_ms: int,
) -> Dict[str, Any]:
    """
    Payload dla BRAIN-a na daną chwilę w historii.
    Struktura zgodna z tym, co dostaje z tv_webhook / ai_payload.
    """
    ctx = build_market_and_trend_context_at(symbol, all_tfs, ts_end_ms)
    market = ctx["market"]
    trend_context = ctx["trend_context"]

    dt = datetime.utcfromtimestamp(ts_end_ms / 1000.0)

    capital_profile = {
        "total_equity": 1000.0,
        "scalping_bucket_pct": 0.30,
        "intra_bucket_pct": 0.30,
        "swing_bucket_pct": 0.40,
        "max_risk_per_trade_pct": 0.02,
        "risk_mode": "normal",
        "max_active_positions": 5,
        "max_exposure_pct": 0.50,
        "high_leverage_allowed": True,
    }

    position_context = {
        "has_open_position": False,
        "open_position": None,
        "daily_pl": 0.0,
        "trades_today": 0,
        "daily_loss_limit_hit": False,
        "daily_trades_limit_hit": False,
        "active_positions_count": 0,
        "current_exposure_pct": 0.0,
        "session_name": "US",
        "session_loss_streak": 0,
        "three_losses_in_session": False,
    }

    payload = {
        "timestamp": dt.isoformat() + "Z",
        "symbol": symbol,
        "signal": {
            "direction": direction,
            "timeframe": timeframe,
            "label": "backtest",
            "note": "syntetyczny sygnał z backtestu (co kilka minut)",
        },
        "market": market,
        "position_context": position_context,
        "capital_profile": capital_profile,
        "trend_context": trend_context,
    }
    return payload


def simulate_trade_sl_tp(
    direction: str,
    decision: Dict[str, Any],
    entry_price: float,
    candles_1m: List[Candle],
    start_idx: int,
    max_hold_minutes: int = 240,
) -> str:
    """
    Prosta symulacja:
    - wejście po entry_price,
    - SL / TP z decyzji AI (sl_percent / tp_percent),
    - sprawdzamy po kolei świece 1m, co zostało trafione pierwsze,
    - jeśli nic do max_hold_minutes → rozliczamy po cenie końcowej.
    Zwraca: "win", "loss", "breakeven", "timeout" lub "no_sl_tp".
    """
    sl_pct = float(decision.get("sl_percent", 0) or 0)
    tp_pct = float(decision.get("tp_percent", 0) or 0)

    if sl_pct <= 0 or tp_pct <= 0 or entry_price <= 0:
        return "no_sl_tp"

    direction = direction.upper()

    if direction == "LONG":
        sl_price = entry_price * (1.0 - sl_pct / 100.0)
        tp_price = entry_price * (1.0 + tp_pct / 100.0)
    else:  # SHORT
        sl_price = entry_price * (1.0 + sl_pct / 100.0)
        tp_price = entry_price * (1.0 - tp_pct / 100.0)

    max_bars = min(max_hold_minutes, len(candles_1m) - start_idx - 1)
    hit = None

    for i in range(start_idx + 1, start_idx + 1 + max_bars):
        ts, o, h, l, c, v = candles_1m[i]

        if direction == "LONG":
            if l <= sl_price:
                hit = "loss"
                break
            if h >= tp_price:
                hit = "win"
                break
        else:  # SHORT
            if h >= sl_price:
                hit = "loss"
                break
            if l <= tp_price:
                hit = "win"
                break

    if hit is not None:
        return hit

    if max_bars <= 0:
        return "timeout"

    exit_price = candles_1m[start_idx + max_bars][4]

    if direction == "LONG":
        if exit_price > entry_price:
            return "win"
        if exit_price < entry_price:
            return "loss"
        return "breakeven"
    else:
        if exit_price < entry_price:
            return "win"
        if exit_price > entry_price:
            return "loss"
        return "breakeven"


def main():
    symbol = "XRP/USDT"
    signal_timeframe = "5m"
    direction = "LONG"  # możesz zmienić na "SHORT" i odpalić drugi test

    all_tfs = fetch_all_timeframes(symbol)
    candles_1m = all_tfs.get("1m", [])
    tf_1h = all_tfs.get("1h", [])
    tf_4h = all_tfs.get("4h", [])

    if not candles_1m:
        logger.error("[BACKTEST] Brak świec 1m – sprawdź data_cache / data_warmer.")
        return

    # 🔹 1) Obliczamy od kiedy mamy PEŁNY kontekst trendu 1h/4h
    # potrzebujemy min. 12 świec 1h (12h) i 12 świec 4h (48h)
    trend_ready_ts_candidates = []

    if len(tf_1h) > 12:
        trend_ready_ts_candidates.append(tf_1h[12][0])  # po 12 świecach 1h
    if len(tf_4h) > 12:
        trend_ready_ts_candidates.append(tf_4h[12][0])  # po 12 świecach 4h (48h historii)

    trend_ready_ts = max(trend_ready_ts_candidates) if trend_ready_ts_candidates else None

    total_candles = len(candles_1m)

    # 🔹 2) 30 dni do tyłu (na podstawie timestampów 1m)
    days_back = 30
    ms_30d = days_back * 24 * 60 * 60 * 1000
    last_ts = candles_1m[-1][0]
    start_ts = last_ts - ms_30d

    # 🔹 3) Budujemy listę indeksów 1m, na których będziemy odpalać BRAIN-a
    valid_indices = []
    for i, c in enumerate(candles_1m):
        ts = c[0]
        if ts < start_ts:
            continue
        # pomijamy okres, gdzie nie ma pełnego kontekstu trendu 1h/4h
        if trend_ready_ts is not None and ts < trend_ready_ts:
            continue
        valid_indices.append(i)

    if len(valid_indices) < 20:
        logger.warning("[BACKTEST] Za mało danych z pełnym kontekstem trendu – używam całego zakresu 30 dni bez filtra trend_ready.")
        valid_indices = [i for i, c in enumerate(candles_1m) if c[0] >= start_ts]

    # 🔹 4) Ile próbek (sygnałów) w miesiącu – żeby nie zabić API
    MAX_STEPS = 50  # zmniejszone z 80 -> mniej wywołań, mniejsze ryzyko rate limitu
    step = max(5, len(valid_indices) // MAX_STEPS)
    indices = valid_indices[::step]

    logger.info(
        f"[BACKTEST] Start – symbol={symbol}, TF sygnału={signal_timeframe}, zakres={days_back} dni."
    )
    logger.info(f"[BACKTEST] Ilość kroków (prób co kilka minut): {len(indices)}")
    if trend_ready_ts is not None:
        dt_trend = datetime.utcfromtimestamp(trend_ready_ts / 1000.0)
        logger.info(f"[BACKTEST] Pierwszy moment z pełnym trendem 1h/4h: {dt_trend} UTC")

    stats = {
        "signals_total": 0,
        "go_trades": 0,
        "delay": 0,
        "no": 0,
        "wins": 0,
        "losses": 0,
        "breakeven": 0,
        "timeout": 0,
        "no_sl_tp": 0,
    }

    for idx in indices:
        ts_ms = candles_1m[idx][0]
        dt = datetime.utcfromtimestamp(ts_ms / 1000.0)

        payload = build_backtest_payload(
            symbol=symbol,
            direction=direction,
            timeframe=signal_timeframe,
            all_tfs=all_tfs,
            ts_end_ms=ts_ms,
        )

        # Wywołanie BRAIN-a
        try:
            decision = call_ai_module(payload)
        except RateLimitError as e:
            logger.error("\n[BACKTEST] Rate limit z OpenAI – przerywam test.")
            logger.error(str(e))
            break
        except Exception as e:
            logger.warning("\n[BACKTEST] Inny błąd przy wywołaniu AI – pomijam ten krok.")
            logger.warning(str(e))
            continue

        d = (decision.get("decision") or "").upper()
        stats["signals_total"] += 1

        logger.info("\n" + "=" * 80)
        logger.info(f"[KROK] {dt} | idx_1m={idx}")
        logger.info("[AI DECISION]")
        logger.info(json.dumps(decision, indent=2, ensure_ascii=False))

        if d == "DELAY":
            stats["delay"] += 1
            continue
        if d == "NO":
            stats["no"] += 1
            continue
        if d != "GO":
            continue

        # Tu faktycznie "wchodzimy" w trade
        stats["go_trades"] += 1

        last_close_1m = payload["market"]["indicators"].get("last_close_1m")
        entry_price = float(last_close_1m or candles_1m[idx][4])

        outcome = simulate_trade_sl_tp(
            direction=direction,
            decision=decision,
            entry_price=entry_price,
            candles_1m=candles_1m,
            start_idx=idx,
            max_hold_minutes=240,  # max 4h trzymania
        )

        stats[outcome] += 1

        logger.info(f"[TRADE SIM] entry={entry_price:.4f}, outcome={outcome}")

        # Mała pauza, żeby nie wpaść w rate limit
        time.sleep(0.3)

    logger.info("\n" + "#" * 80)
    logger.info("# PODSUMOWANIE BACKTESTU")
    logger.info("#" * 80)
    logger.info(json.dumps(stats, indent=2, ensure_ascii=False))

    realized_trades = stats["wins"] + stats["losses"]
    if realized_trades > 0:
        win_rate = stats["wins"] / realized_trades * 100.0
        logger.info(f"\nPrzybliżony win-rate (tylko zamknięte SL/TP): {win_rate:.2f}%")
    else:
        logger.info("\nBrak zagrań z pełnym SL/TP – win-rate niepoliczalny.")


if __name__ == "__main__":
    main()
