"""analyze_volatility_vs_performance.py

Verifies the hypothesis that large performance differences are driven by
short-term price volatility differences between symbols.

It:
- Loads AGRESYWNA_FULL result JSON files (net ROI/PF/DD if present)
- Fetches matching OHLCV from Bybit via ccxt
- Computes volatility metrics on 5m candles, including "10-minute move" stats
- Prints a compact table and simple correlations.

Usage:
  python tools/analyze_volatility_vs_performance.py \
    tools/output/agresywna_full_BEAT_...30d_....json \
    tools/output/agresywna_full_SOL_...30d_....json

Or auto-pick latest per symbol from tools/output:
  python tools/analyze_volatility_vs_performance.py --auto --days 30 --timeframe 5m

Notes:
- "10m move" is computed as abs(Close_t - Close_{t-2}) / Close_{t-2} * 100.
- ATR% is ATR(14) / Close * 100.
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd


def _make_bybit_client():
    import ccxt

    return ccxt.bybit(
        {
            "enableRateLimit": True,
            "timeout": 10000,
            "options": {
                "defaultType": "swap",
                "fetchMarkets": {"types": ["linear"]},
            },
        }
    )


def fetch_candles(client, symbol: str, timeframe: str, days: int, warmup_days: int = 2) -> pd.DataFrame:
    since = int((datetime.now() - timedelta(days=days + warmup_days)).timestamp() * 1000)
    all_candles: List[list] = []

    while True:
        candles = client.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        if not candles:
            break
        all_candles.extend(candles)
        since = candles[-1][0] + 1
        if len(candles) < 1000:
            break

    df = pd.DataFrame(all_candles, columns=["timestamp", "open", "high", "low", "close", "volume"])
    if df.empty:
        return df

    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
    return df


def _true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - prev_close).abs()
    tr3 = (df["low"] - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)


def _atr_pct(df: pd.DataFrame, period: int = 14) -> pd.Series:
    tr = _true_range(df)
    atr = tr.rolling(period).mean()
    return (atr / df["close"]) * 100.0


@dataclass
class Perf:
    symbol: str
    timeframe: str
    days: int
    trades: int
    wr: float
    roi_net: float
    pf_net: float
    maxdd_net: float
    file: str


def _load_perf(json_path: Path) -> Perf:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    meta = (data.get("meta") or {})
    stats = (data.get("stats") or {})

    roi_net = stats.get("total_roi_net")
    if roi_net is None:
        roi_net = stats.get("total_roi")

    pf_net = stats.get("profit_factor_net")
    if pf_net is None:
        pf_net = stats.get("profit_factor")

    dd_net = stats.get("max_drawdown_pct_net")
    if dd_net is None:
        dd_net = stats.get("max_drawdown_pct")
    if dd_net is None:
        dd_net = 0.0

    return Perf(
        symbol=str(meta.get("symbol", "")),
        timeframe=str(meta.get("timeframe", "")),
        days=int(meta.get("max_hold_candles", 0) and meta.get("max_hold_candles") is not None and meta.get("days", 0) or meta.get("days", 0) or 0)  # legacy guard
        if False
        else int(meta.get("days", meta.get("window_days", meta.get("lookback_days", meta.get("backtest_days", meta.get("period_days", 0))))) or 0),
        trades=int(stats.get("total_trades", 0)),
        wr=float(stats.get("win_rate", 0.0)),
        roi_net=float(roi_net or 0.0),
        pf_net=float(pf_net or 0.0),
        maxdd_net=float(dd_net or 0.0),
        file=json_path.as_posix(),
    )


def _auto_pick_latest(output_dir: Path, timeframe: str, days: int) -> List[Path]:
    # Pick latest agresywna_full_*_{timeframe}_{days}d_*.json per symbol prefix
    candidates = list(output_dir.glob(f"agresywna_full_*_{timeframe}_{days}d_*.json"))
    if not candidates:
        return []

    by_key: Dict[str, Path] = {}
    for p in candidates:
        # key = symbol part between agresywna_full_ and _{timeframe}_{days}d
        stem = p.stem
        marker = f"_{timeframe}_{days}d_"
        if marker not in stem:
            continue
        key = stem.split(marker)[0].replace("agresywna_full_", "")
        prev = by_key.get(key)
        if prev is None or p.stat().st_mtime > prev.stat().st_mtime:
            by_key[key] = p

    return list(by_key.values())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", help="Paths to AGRESYWNA_FULL JSON results")
    ap.add_argument("--auto", action="store_true", help="Auto-pick latest results from tools/output")
    ap.add_argument("--timeframe", default="5m")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--warmup-days", type=int, default=2)
    args = ap.parse_args()

    # Keep output clean; avoid any project loggers.
    logging.raiseExceptions = False
    logging.disable(logging.CRITICAL)

    output_dir = Path(__file__).resolve().parent / "output"

    files: List[Path] = [Path(f) for f in args.files]
    if args.auto:
        files.extend(_auto_pick_latest(output_dir, args.timeframe, args.days))

    files = [f for f in files if f.exists()]
    if not files:
        raise SystemExit("No result JSON files provided/found.")

    perfs = [_load_perf(p) for p in files]

    client = _make_bybit_client()

    rows: List[Dict[str, Any]] = []
    for perf in perfs:
        sym = perf.symbol
        if not sym:
            continue

        df = fetch_candles(client, sym, args.timeframe, args.days, warmup_days=args.warmup_days)
        if df.empty:
            rows.append(
                {
                    "symbol": sym,
                    "trades": perf.trades,
                    "wr": perf.wr,
                    "roi_net": perf.roi_net,
                    "pf_net": perf.pf_net,
                    "maxdd_net": perf.maxdd_net,
                    "m10_p50": None,
                    "m10_p90": None,
                    "m10_p95": None,
                    "atr14_mean": None,
                    "range_mean": None,
                    "file": perf.file,
                }
            )
            continue

        period_start = datetime.now() - timedelta(days=args.days)
        df = df[df["timestamp"] >= period_start].reset_index(drop=True)
        if len(df) < 20:
            continue

        # Volatility metrics
        # 5m candle body% and range%
        range_pct = (df["high"] - df["low"]) / df["open"] * 100.0

        # 10-minute move (2 candles)
        close = df["close"].astype(float)
        m10 = (close - close.shift(2)).abs() / close.shift(2) * 100.0

        atr14 = _atr_pct(df, 14)

        rows.append(
            {
                "symbol": sym,
                "trades": perf.trades,
                "wr": perf.wr,
                "roi_net": perf.roi_net,
                "pf_net": perf.pf_net,
                "maxdd_net": perf.maxdd_net,
                "m10_p50": float(m10.quantile(0.50)),
                "m10_p90": float(m10.quantile(0.90)),
                "m10_p95": float(m10.quantile(0.95)),
                "atr14_mean": float(atr14.mean()),
                "range_mean": float(range_pct.mean()),
                "file": perf.file,
            }
        )

    out = pd.DataFrame(rows)
    if out.empty:
        raise SystemExit("No rows computed.")

    # Pretty print
    display = out.copy()
    display["wr"] = display["wr"].map(lambda x: f"{x:.1f}")
    for c in ["roi_net", "pf_net", "maxdd_net", "m10_p50", "m10_p90", "m10_p95", "atr14_mean", "range_mean"]:
        display[c] = display[c].map(lambda x: "" if pd.isna(x) else f"{float(x):.2f}")

    print("symbol\ttrades\tWR%\tROI_net%\tPF_net\tMaxDD_net%\t10m_p50%\t10m_p90%\t10m_p95%\tATR14_mean%\trange_mean%")
    for _, r in display.iterrows():
        print(
            f"{r['symbol']}\t{r['trades']}\t{r['wr']}\t{r['roi_net']}\t{r['pf_net']}\t{r['maxdd_net']}\t{r['m10_p50']}\t{r['m10_p90']}\t{r['m10_p95']}\t{r['atr14_mean']}\t{r['range_mean']}"
        )

    # Simple correlations (exclude low-trade symbols to reduce noise)
    corr_df = out.copy()
    corr_df = corr_df[corr_df["trades"] >= 10].dropna(subset=["roi_net", "m10_p50", "m10_p90", "atr14_mean"])  # type: ignore
    if len(corr_df) >= 3:
        print("\nCORRELATIONS (trades>=10)")
        print(f"corr(ROI_net, 10m_p50): {corr_df['roi_net'].corr(corr_df['m10_p50']):.3f}")
        print(f"corr(ROI_net, 10m_p90): {corr_df['roi_net'].corr(corr_df['m10_p90']):.3f}")
        print(f"corr(ROI_net, ATR14_mean): {corr_df['roi_net'].corr(corr_df['atr14_mean']):.3f}")
        print(f"corr(ROI_net, range_mean): {corr_df['roi_net'].corr(corr_df['range_mean']):.3f}")
    else:
        print("\nCORRELATIONS skipped (not enough symbols with trades>=10 and volatility data).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
