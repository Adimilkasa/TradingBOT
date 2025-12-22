import argparse
import csv
import pathlib
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import ccxt

# Ensure TRADINGBOT/ is on sys.path when running as a standalone tool.
_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from strategies.kameleon import KameleonStrategy


_TIMEFRAME_MS: Dict[str, int] = {
    "1m": 1 * 60_000,
    "3m": 3 * 60_000,
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "45m": 45 * 60_000,
    "60m": 60 * 60_000,
    "1h": 60 * 60_000,
}


@dataclass
class Trade:
    symbol: str
    direction: str
    signal_tf: str
    entry_ts: int
    entry_price: float
    sl_price: float
    exit_ts: int
    exit_price: float
    exit_reason: str

    @property
    def pnl_pct(self) -> float:
        if self.direction == "LONG":
            return (self.exit_price - self.entry_price) / self.entry_price * 100.0
        return (self.entry_price - self.exit_price) / self.entry_price * 100.0


def _utc_now_ms() -> int:
    return int(time.time() * 1000)


def _parse_utc_iso(ts: str) -> Optional[datetime]:
    try:
        # Example: 2025-12-20T20:25:04Z
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        return datetime.fromisoformat(ts).astimezone(timezone.utc)
    except Exception:
        return None


def _resample_ohlcv(candles: List[list], target_ms: int, expected_group: int) -> List[list]:
    if not candles:
        return []

    buckets: Dict[int, List[list]] = {}
    for c in candles:
        try:
            ts = int(c[0])
        except Exception:
            continue
        b = ts // target_ms
        buckets.setdefault(b, []).append(c)

    out: List[list] = []
    for b in sorted(buckets.keys()):
        grp = sorted(buckets[b], key=lambda x: int(x[0]))
        if len(grp) != expected_group:
            continue
        try:
            ts_open = int(grp[0][0])
            o = float(grp[0][1])
            h = float(max(float(x[2]) for x in grp))
            l = float(min(float(x[3]) for x in grp))
            cl = float(grp[-1][4])
            v = float(sum(float(x[5]) for x in grp))
        except Exception:
            continue
        out.append([ts_open, o, h, l, cl, v])

    return out


def _ohlcv_to_dicts(ohlcv: List[list]) -> List[dict]:
    out: List[dict] = []
    for c in ohlcv:
        try:
            out.append(
                {
                    "timestamp": int(c[0]),
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": float(c[5]),
                }
            )
        except Exception:
            continue
    return out


def _ha_last_closed(ohlcv: List[list], tf: str) -> Optional[dict]:
    if not ohlcv:
        return None
    k = KameleonStrategy(timeframe=tf if tf != "60m" else "1h")
    ha = k._convert_to_heikin_ashi(_ohlcv_to_dicts(ohlcv))
    if not ha:
        return None
    return ha[-1]


def _is_favorable_for_entry(ha: dict, direction: str) -> bool:
    if not ha or bool(ha.get("is_doji")):
        return False
    if direction == "LONG":
        return bool(ha.get("is_green"))
    return bool(ha.get("is_red"))


def _is_opposite_or_doji(ha: dict, direction: str) -> bool:
    if not ha:
        return False
    if bool(ha.get("is_doji")):
        return True
    if direction == "LONG":
        return bool(ha.get("is_red"))
    return bool(ha.get("is_green"))


def _fetch_ohlcv_all(exchange, symbol: str, timeframe: str, since_ms: int, until_ms: int) -> List[list]:
    # Bybit typically supports up to 1000 candles per request for OHLCV.
    out: List[list] = []
    tf = "1h" if timeframe == "60m" else timeframe

    cursor = since_ms
    while True:
        batch = exchange.fetch_ohlcv(symbol, timeframe=tf, since=cursor, limit=1000)
        if not batch:
            break
        # Dedup on timestamp
        if out and int(batch[0][0]) <= int(out[-1][0]):
            batch = [c for c in batch if int(c[0]) > int(out[-1][0])]
        out.extend(batch)

        last_ts = int(out[-1][0])
        if last_ts >= until_ms:
            break

        # Advance by 1ms to avoid infinite loop
        cursor = last_ts + 1

        # Safety: avoid huge loops
        if len(out) > 200_000:
            break

        # Play nice with rate limits
        time.sleep(0.05)

    # Cut to until_ms
    out = [c for c in out if int(c[0]) <= until_ms]
    return out


def _build_series(exchange, symbol: str, signal_tf: str, since_ms: int, until_ms: int) -> Dict[str, List[list]]:
    raise RuntimeError("Use _build_series2 with explicit fast/slow TF")


def _build_series2(
    exchange,
    symbol: str,
    *,
    fast_tf: str,
    slow_tf: str,
    signal_tf: str,
    stabilize_tf: Optional[str],
    since_ms: int,
    until_ms: int,
) -> Dict[str, List[list]]:
    """Build OHLCV series needed by the tv_ha_align approximation.

    - fast_tf: replaces 5m in the live logic
    - slow_tf: replaces 15m in the live logic
    - signal_tf: timeframe the signal is based on (can match fast/slow)
    """

    series: Dict[str, List[list]] = {}

    ofast = _fetch_ohlcv_all(exchange, symbol, fast_tf, since_ms, until_ms)
    oslow = _fetch_ohlcv_all(exchange, symbol, slow_tf, since_ms, until_ms)
    series[fast_tf] = ofast
    series[slow_tf] = oslow

    # Optional stabilization TF (e.g., 15m)
    if stabilize_tf and stabilize_tf not in {fast_tf, slow_tf, signal_tf}:
        series[stabilize_tf] = _fetch_ohlcv_all(exchange, symbol, stabilize_tf, since_ms, until_ms)

    if signal_tf in {fast_tf, slow_tf}:
        # already fetched
        pass
    elif signal_tf == "45m" and slow_tf == "15m":
        # Special legacy case from live bot: resample 45m from 15m
        series["45m"] = _resample_ohlcv(oslow, target_ms=_TIMEFRAME_MS["45m"], expected_group=3)
    else:
        series[signal_tf] = _fetch_ohlcv_all(exchange, symbol, signal_tf, since_ms, until_ms)

    return series


def _index_by_ts(ohlcv: List[list]) -> Dict[int, int]:
    return {int(c[0]): i for i, c in enumerate(ohlcv)}


def _slice_upto(ohlcv: List[list], idx: int, lookback: int = 80) -> List[list]:
    start = max(0, idx - lookback + 1)
    return ohlcv[start : idx + 1]


def _infer_direction_from_signal_ha(series: Dict[str, List[list]], signal_tf: str, idx: int) -> Optional[str]:
    ohlcv = series.get(signal_tf, [])
    if idx < 0 or idx >= len(ohlcv):
        return None
    ha = _ha_last_closed(_slice_upto(ohlcv, idx, lookback=120), signal_tf)
    if not ha or bool(ha.get("is_doji")):
        return None
    if bool(ha.get("is_green")):
        return "LONG"
    if bool(ha.get("is_red")):
        return "SHORT"
    return None


def _simulate_symbol(
    exchange,
    symbol: str,
    signal_tf: str,
    fast_tf: str,
    slow_tf: str,
    stabilize_tf: Optional[str],
    stabilize_confirmations: int,
    days: int,
    signal_expire_minutes: int,
    doji_confirm_delay_seconds: int,
) -> List[Trade]:
    now_ms = _utc_now_ms()
    since_ms = now_ms - int((days + 1) * 24 * 60 * 60 * 1000)  # +1 day warmup

    series = _build_series2(
        exchange,
        symbol,
        fast_tf=fast_tf,
        slow_tf=slow_tf,
        signal_tf=signal_tf,
        stabilize_tf=stabilize_tf,
        since_ms=since_ms,
        until_ms=now_ms,
    )
    idx_fast = _index_by_ts(series[fast_tf])
    idx_slow = _index_by_ts(series[slow_tf])
    idx_stab = _index_by_ts(series[stabilize_tf]) if stabilize_tf else {}

    stabilize_confirmations = max(1, int(stabilize_confirmations or 1))

    signal_idx_map = _index_by_ts(series.get(signal_tf, []))

    required_tfs = {fast_tf, slow_tf}
    if signal_tf not in {fast_tf, slow_tf}:
        required_tfs.add(signal_tf)
    if stabilize_tf and stabilize_tf not in {fast_tf, slow_tf, signal_tf}:
        required_tfs.add(stabilize_tf)

    in_position = False
    open_dir: str = ""
    entry_price = 0.0
    entry_ts = 0
    sl_price = 0.0
    doji_seen_at_ts: Optional[int] = None

    monitor_tf = fast_tf if signal_tf == slow_tf else slow_tf

    pending_signal: Optional[Tuple[str, int, int]] = None  # (direction, received_ts, deadline_ts)
    trades: List[Trade] = []

    candles_fast = series[fast_tf]

    for i_fast, c_fast in enumerate(candles_fast):
        ts = int(c_fast[0])
        if ts < now_ms - days * 24 * 60 * 60 * 1000:
            continue

        # 1) If in position: check SL intrabar (5m) + monitor exits on monitor TF close.
        if in_position:
            high = float(c_fast[2])
            low = float(c_fast[3])
            close = float(c_fast[4])

            # SL check (intrabar)
            if open_dir == "LONG" and low <= sl_price:
                trades.append(
                    Trade(
                        symbol=symbol,
                        direction=open_dir,
                        signal_tf=signal_tf,
                        entry_ts=entry_ts,
                        entry_price=entry_price,
                        sl_price=sl_price,
                        exit_ts=ts,
                        exit_price=sl_price,
                        exit_reason="sl_hit",
                    )
                )
                in_position = False
                pending_signal = None
                doji_seen_at_ts = None
                continue
            if open_dir == "SHORT" and high >= sl_price:
                trades.append(
                    Trade(
                        symbol=symbol,
                        direction=open_dir,
                        signal_tf=signal_tf,
                        entry_ts=entry_ts,
                        entry_price=entry_price,
                        sl_price=sl_price,
                        exit_ts=ts,
                        exit_price=sl_price,
                        exit_reason="sl_hit",
                    )
                )
                in_position = False
                pending_signal = None
                doji_seen_at_ts = None
                continue

            # Exit checks only on monitor TF candle closes
            if monitor_tf == fast_tf:
                # on each fast_tf close
                ha_fast = _ha_last_closed(_slice_upto(series[fast_tf], i_fast, lookback=120), fast_tf)
                if ha_fast and bool(ha_fast.get("is_doji")):
                    trades.append(
                        Trade(
                            symbol=symbol,
                            direction=open_dir,
                            signal_tf=signal_tf,
                            entry_ts=entry_ts,
                            entry_price=entry_price,
                            sl_price=sl_price,
                            exit_ts=ts,
                            exit_price=close,
                            exit_reason=f"ha_{fast_tf}_doji",
                        )
                    )
                    in_position = False
                    pending_signal = None
                    doji_seen_at_ts = None
                    continue

                if ha_fast and _is_opposite_or_doji(ha_fast, open_dir):
                    trades.append(
                        Trade(
                            symbol=symbol,
                            direction=open_dir,
                            signal_tf=signal_tf,
                            entry_ts=entry_ts,
                            entry_price=entry_price,
                            sl_price=sl_price,
                            exit_ts=ts,
                            exit_price=close,
                            exit_reason=f"ha_opposite_{fast_tf}",
                        )
                    )
                    in_position = False
                    pending_signal = None
                    doji_seen_at_ts = None
                    continue

            else:
                # monitor slow_tf closes: act only when ts exists in slow_tf series
                j_slow = idx_slow.get(ts)
                if j_slow is not None:
                    ha_slow = _ha_last_closed(_slice_upto(series[slow_tf], j_slow, lookback=120), slow_tf)
                    if not ha_slow:
                        pass
                    else:
                        if bool(ha_slow.get("is_doji")):
                            if doji_seen_at_ts is None:
                                doji_seen_at_ts = ts
                            else:
                                # after delay, confirm on 5m
                                if ts - doji_seen_at_ts >= doji_confirm_delay_seconds * 1000:
                                    ha_fast = _ha_last_closed(_slice_upto(series[fast_tf], i_fast, lookback=120), fast_tf)
                                    if ha_fast and _is_opposite_or_doji(ha_fast, open_dir):
                                        trades.append(
                                            Trade(
                                                symbol=symbol,
                                                direction=open_dir,
                                                signal_tf=signal_tf,
                                                entry_ts=entry_ts,
                                                entry_price=entry_price,
                                                sl_price=sl_price,
                                                exit_ts=ts,
                                                exit_price=close,
                                                exit_reason=f"ha_opposite_{slow_tf}_confirm_{fast_tf}",
                                            )
                                        )
                                        in_position = False
                                        pending_signal = None
                                        doji_seen_at_ts = None
                                        continue
                        else:
                            doji_seen_at_ts = None
                            if _is_opposite_or_doji(ha_slow, open_dir):
                                trades.append(
                                    Trade(
                                        symbol=symbol,
                                        direction=open_dir,
                                        signal_tf=signal_tf,
                                        entry_ts=entry_ts,
                                        entry_price=entry_price,
                                        sl_price=sl_price,
                                        exit_ts=ts,
                                        exit_price=close,
                                        exit_reason=f"ha_opposite_{slow_tf}",
                                    )
                                )
                                in_position = False
                                pending_signal = None
                                continue

            # still in position
            continue

        # 2) Not in position: create a new "signal" on signal TF closes.
        sig_idx = signal_idx_map.get(ts)
        if sig_idx is not None:
            direction = _infer_direction_from_signal_ha(series, signal_tf, sig_idx)
            if direction:
                pending_signal = (
                    direction,
                    ts,
                    ts + signal_expire_minutes * 60 * 1000,
                )

        # 3) If there is a pending signal, try to wait for alignment.
        if not pending_signal:
            continue

        direction, received_ts, deadline_ts = pending_signal
        if ts > deadline_ts:
            pending_signal = None
            continue

        ok_all = True
        for tf_req in sorted(required_tfs):
            # Grab last closed candle index for this timeframe at current 5m timestamp
            if tf_req == fast_tf:
                j = i_fast
            elif tf_req == slow_tf:
                j = idx_slow.get(ts)
                if j is None:
                    ok_all = False
                    continue
            elif stabilize_tf and tf_req == stabilize_tf:
                j = idx_stab.get(ts)
                if j is None:
                    ok_all = False
                    continue
            else:
                j = signal_idx_map.get(ts)
                if j is None:
                    ok_all = False
                    continue

            ha = _ha_last_closed(_slice_upto(series[tf_req], j, lookback=120), tf_req)
            if not ha or not _is_favorable_for_entry(ha, direction):
                ok_all = False
                continue

            # If this is the stabilization TF, optionally require multiple consecutive closes.
            if stabilize_tf and tf_req == stabilize_tf and stabilize_confirmations > 1:
                for back in range(1, stabilize_confirmations):
                    j_prev = j - back
                    if j_prev < 0:
                        ok_all = False
                        break
                    ha_prev = _ha_last_closed(_slice_upto(series[tf_req], j_prev, lookback=120), tf_req)
                    if not ha_prev or not _is_favorable_for_entry(ha_prev, direction):
                        ok_all = False
                        break
                if not ok_all:
                    continue

        if not ok_all:
            continue

        # 4) Enter at current 5m close
        entry_price = float(c_fast[4])
        entry_ts = ts
        open_dir = direction

        # SL from last closed HA candle on signal timeframe at entry time
        sig_j = signal_idx_map.get(ts)
        if sig_j is None:
            # If signal TF candle not aligned with this 5m tick (e.g., entry on 5m boundary), use last available.
            # Find nearest earlier candle.
            prev_ts = max((t for t in signal_idx_map.keys() if t <= ts), default=None)
            sig_j = signal_idx_map.get(prev_ts) if prev_ts is not None else None

        if sig_j is None:
            pending_signal = None
            continue

        ha_sig = _ha_last_closed(_slice_upto(series[signal_tf], sig_j, lookback=120), signal_tf)
        if not ha_sig:
            pending_signal = None
            continue

        buf = 0.001
        if open_dir == "LONG":
            sl_price = float(ha_sig.get("low")) * (1.0 - buf)
        else:
            sl_price = float(ha_sig.get("high")) * (1.0 + buf)

        in_position = True
        pending_signal = None
        doji_seen_at_ts = None

    return trades


def _pick_last3_symbols_from_journal(journal_path: str) -> List[Tuple[str, str]]:
    # Returns list of (symbol, timeframe)
    rows: List[dict] = []
    with open(journal_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            if (r.get("event") or "").strip() != "entry":
                continue
            if (r.get("strategy") or "").strip() != "tv_ha_align":
                continue
            if (r.get("mode") or "").strip() != "live":
                continue
            rows.append(r)

    # sort by ts_utc
    def key(r: dict) -> int:
        dt = _parse_utc_iso((r.get("ts_utc") or "").strip())
        return int(dt.timestamp()) if dt else 0

    rows.sort(key=key)

    picked: List[Tuple[str, str]] = []
    seen = set()
    for r in reversed(rows):
        sym = (r.get("symbol") or "").strip()
        tf = (r.get("timeframe") or "").strip()
        if not sym or not tf:
            continue
        if sym in seen:
            continue
        seen.add(sym)
        picked.append((sym, tf))
        if len(picked) >= 3:
            break

    return list(reversed(picked))


def _summarize(symbol: str, trades: List[Trade]) -> dict:
    if not trades:
        return {
            "symbol": symbol,
            "trades": 0,
            "win_rate": 0.0,
            "net_pnl_pct": 0.0,
            "avg_pnl_pct": 0.0,
        }

    pnls = [t.pnl_pct for t in trades]
    wins = [p for p in pnls if p > 0]
    return {
        "symbol": symbol,
        "trades": len(trades),
        "win_rate": (len(wins) / len(trades)) * 100.0,
        "net_pnl_pct": sum(pnls),
        "avg_pnl_pct": sum(pnls) / len(trades),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--journal", type=str, default="TRADINGBOT/logs/trade_journal_v2.csv")
    ap.add_argument("--signal-expire-min", type=int, default=60)
    ap.add_argument("--doji-confirm-sec", type=int, default=300)
    ap.add_argument("--fast-tf", type=str, default="5m", help="Fast alignment TF (default: 5m)")
    ap.add_argument("--slow-tf", type=str, default="15m", help="Slow alignment TF (default: 15m)")
    ap.add_argument(
        "--stabilize-tf",
        type=str,
        default=None,
        help="Optional additional stabilization TF (e.g., 15m) that must also align at entry",
    )
    ap.add_argument(
        "--stabilize-confirmations",
        type=int,
        default=1,
        help="How many consecutive stabilization candles must align (default: 1)",
    )
    ap.add_argument("--symbols", nargs="*", default=None, help="Override symbols (CCXT linear like X/USDT:USDT)")
    ap.add_argument("--tfs", nargs="*", default=None, help="Override signal timeframes, parallel to --symbols")
    args = ap.parse_args()

    if args.symbols is not None and args.tfs is not None and len(args.symbols) != len(args.tfs):
        raise SystemExit("--symbols and --tfs must have same length")

    if args.symbols is None:
        picked = _pick_last3_symbols_from_journal(args.journal)
        if not picked:
            print(f"No tv_ha_align live entries found in journal: {args.journal}")
            return 2
        targets = picked
    else:
        targets = [(s, (args.tfs[i] if args.tfs else "45m")) for i, s in enumerate(args.symbols)]

    fast_tf = str(args.fast_tf).strip().lower()
    slow_tf = str(args.slow_tf).strip().lower()
    stabilize_tf = str(args.stabilize_tf).strip().lower() if args.stabilize_tf else None
    if fast_tf not in _TIMEFRAME_MS:
        raise SystemExit(f"Unsupported --fast-tf: {fast_tf}")
    if slow_tf not in _TIMEFRAME_MS:
        raise SystemExit(f"Unsupported --slow-tf: {slow_tf}")
    if stabilize_tf and stabilize_tf not in _TIMEFRAME_MS:
        raise SystemExit(f"Unsupported --stabilize-tf: {stabilize_tf}")

    # Public-only client (no API keys) to avoid affecting the live bot's private rate limits.
    exchange = ccxt.bybit(
        {
            "enableRateLimit": True,
            "options": {
                "defaultType": "swap",
            },
        }
    )

    print(f"Backtest tv_ha_align approximation | days={args.days} | symbols={len(targets)}")
    print(
        f"Assumptions: signals from signal-TF HA color; entry when {fast_tf}+{slow_tf}(+signalTF) HA align; "
        f"exit per monitor HA opposite/doji + SL-intrabar (monitor uses: fast_tf if signal_tf==slow_tf else slow_tf)."
    )
    if stabilize_tf:
        conf_n = max(1, int(args.stabilize_confirmations or 1))
        if conf_n == 1:
            print(f"Stabilization: also require HA alignment on {stabilize_tf} at entry.")
        else:
            print(f"Stabilization: require {conf_n} consecutive HA candles aligned on {stabilize_tf} at entry.")

    all_trades: List[Trade] = []
    for sym, tf in targets:
        tf = tf.strip().lower()
        if tf == "1h":
            tf = "60m"
        if tf not in _TIMEFRAME_MS:
            print(f"Skip {sym}: unsupported signal timeframe {tf}")
            continue

        print(f"\n--- {sym} (signal_tf={tf}, fast={fast_tf}, slow={slow_tf}) ---")
        trades = _simulate_symbol(
            exchange,
            sym,
            tf,
            fast_tf,
            slow_tf,
            stabilize_tf,
            int(args.stabilize_confirmations or 1),
            days=args.days,
            signal_expire_minutes=args.signal_expire_min,
            doji_confirm_delay_seconds=args.doji_confirm_sec,
        )
        all_trades.extend(trades)

        s = _summarize(sym, trades)
        print(
            f"Trades={s['trades']} | WinRate={s['win_rate']:.1f}% | NetPnL={s['net_pnl_pct']:+.2f}% | AvgPnL={s['avg_pnl_pct']:+.2f}%"
        )

        # Show last 3 trades
        for t in trades[-3:]:
            dt_entry = datetime.fromtimestamp(t.entry_ts / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            dt_exit = datetime.fromtimestamp(t.exit_ts / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            print(
                f"  {dt_entry} {t.direction} -> {dt_exit} pnl={t.pnl_pct:+.2f}% reason={t.exit_reason}"
            )

    if all_trades:
        total = _summarize("ALL", all_trades)
        print(
            f"\n=== TOTAL === Trades={total['trades']} | WinRate={total['win_rate']:.1f}% | NetPnL={total['net_pnl_pct']:+.2f}% | AvgPnL={total['avg_pnl_pct']:+.2f}%"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
