from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import sys
from pathlib import Path
from typing import Any

import ccxt

# When executed as a script, Python sets sys.path[0] to this file's folder (tools/),
# so add the TRADINGBOT root to allow imports like `strategies.kameleon`.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from strategies.kameleon import KameleonStrategy


@dataclass(frozen=True)
class ReplayConfig:
    symbol: str
    entry_ts_utc: str
    timeframe: str = "5m"
    candles_back: int = 400
    fetch_limit: int = 600


def iso_to_ms(iso_utc: str) -> int:
    dt = datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    return int(dt.timestamp() * 1000)


def floor_to_tf_open_ms(ts_ms: int, tf_ms: int) -> int:
    return (ts_ms // tf_ms) * tf_ms


def ms_to_iso(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).isoformat()


def fetch_ohlcv_bybit(symbol: str, timeframe: str, since_ms: int, limit: int) -> list[list[Any]]:
    exchange = ccxt.bybit(
        {
            "enableRateLimit": True,
            "options": {"defaultType": "swap"},
        }
    )
    return exchange.fetch_ohlcv(symbol, timeframe=timeframe, since=since_ms, limit=limit)


def to_candle_dicts(raw: list[list[Any]], last_allowed_open_ms: int) -> list[dict[str, float]]:
    out: list[dict[str, float]] = []
    for ts, o, h, l, c, v in raw:
        if int(ts) <= int(last_allowed_open_ms):
            out.append(
                {
                    "timestamp": int(ts),
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c),
                    "volume": float(v),
                }
            )
    return out


def ha_tail(strategy: KameleonStrategy, candles: list[dict[str, float]], n: int = 6) -> list[str]:
    ha = strategy._convert_to_heikin_ashi(candles)

    def color(c: dict[str, Any]) -> str:
        if c.get("is_doji"):
            return "doji"
        if c.get("is_green"):
            return "green"
        if c.get("is_red"):
            return "red"
        return "unk"

    lines: list[str] = []
    for c in ha[-n:]:
        body_pct = (c["body_size"] / c["total_size"] * 100) if c["total_size"] else 0.0
        lines.append(
            f"{datetime.fromtimestamp(c['timestamp']/1000, tz=timezone.utc).strftime('%H:%M')}"
            f" {color(c):>5} body%={body_pct:>5.1f} o={c['open']:.5f} c={c['close']:.5f}"
        )
    return lines


def replay(config: ReplayConfig) -> None:
    entry_ms = iso_to_ms(config.entry_ts_utc)
    tf_ms = 5 * 60 * 1000 if config.timeframe == "5m" else None
    if tf_ms is None:
        raise ValueError(f"Only 5m supported in this debug script, got {config.timeframe}")

    # Bot uses only CLOSED candles. If entry is inside the current 5m candle,
    # last closed candle open time is previous boundary.
    boundary_open = floor_to_tf_open_ms(entry_ms, tf_ms)
    last_closed_open = boundary_open - tf_ms

    since_ms = last_closed_open - config.candles_back * tf_ms

    raw = fetch_ohlcv_bybit(config.symbol, config.timeframe, since_ms=since_ms, limit=config.fetch_limit)
    candles = to_candle_dicts(raw, last_allowed_open_ms=last_closed_open)

    print(f"entry_ts_utc={config.entry_ts_utc} entry_ms={entry_ms}")
    print(f"boundary_open_utc={ms_to_iso(boundary_open)}")
    print(f"last_closed_open_utc={ms_to_iso(last_closed_open)}")
    print(f"candles_used={len(candles)} raw_fetched={len(raw)} last_close={candles[-1]['close'] if candles else None}")

    cases = [
        (90, False),
        (90, True),
        (100, False),
        (100, True),
    ]

    for ema_period, strict in cases:
        s = KameleonStrategy(
            timeframe=config.timeframe,
            strict_correction_entry=strict,
            strict_first_body_pct=20.0,
            strict_second_body_pct_after_doji=30.0,
        )
        s.ema50_period = ema_period

        print("\n" + "=" * 80)
        print(f"CASE: EMA={ema_period} strict={strict}")
        for line in ha_tail(s, candles, n=8):
            print("  ", line)

        out = s.analyze(
            symbol="BEATUSDT",
            direction="LONG",
            candles={config.timeframe: candles},
            strategic_context={},
            consult_ai=False,
        )

        print(f"should_trade={out.get('should_trade')} reason={out.get('reason')}")
        if out.get("should_trade"):
            print(
                "entry/sl/tp=",
                out.get("entry_price"),
                out.get("stop_loss"),
                out.get("take_profit"),
            )


if __name__ == "__main__":
    replay(
        ReplayConfig(
            symbol="BEAT/USDT:USDT",
            entry_ts_utc="2025-12-21T20:07:22Z",
        )
    )
