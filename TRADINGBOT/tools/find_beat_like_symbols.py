"""find_beat_like_symbols.py

Goal
----
Pick 20 Bybit USDT perpetual symbols (by 24h quote volume), run the AGRESYWNA_FULL
backtest on them using a fixed configuration, and report 5-8 symbols with results
most similar to BEAT.

This is meant to be a practical discovery tool, not an optimizer.

Example
-------
python tools/find_beat_like_symbols.py --days 30 --top-n 20 --similar-n 8

Notes
-----
- Uses Bybit linear swaps (symbols like BASE/USDT:USDT).
- Uses the same backtest engine as tools/backtest_agresywna_full_batch.py.
- Sets TRADINGBOT_DISABLE_FILE_LOGGING=1 and TRADINGBOT_LOG_LEVEL=WARNING to
  keep console output manageable.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import pathlib
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

# Ensure TRADINGBOT/ is on sys.path when running as a standalone tool.
_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from tools.backtest_agresywna_full import _make_bybit_client, fetch_candles, run_backtest_agresywna_full  # type: ignore


logger = logging.getLogger(__name__)


@dataclass
class Row:
    user_symbol: str
    symbol: str
    trades: int
    wr: float
    roi_net: Optional[float]
    pf_net: Optional[float]
    maxdd_net: Optional[float]
    json_path: str


def _safe_float(x: Any) -> Optional[float]:
    try:
        if x is None:
            return None
        v = float(x)
        if v != v:  # NaN
            return None
        return v
    except Exception:
        return None


def _normalize_user_symbol_from_market_symbol(market_symbol: str) -> str:
    # "BTC/USDT:USDT" -> "BTCUSDT"
    base = market_symbol.split("/")[0]
    return f"{base}USDT"


def _is_linear_usdt_swap(m: Dict[str, Any]) -> bool:
    # CCXT market schema varies; use defensive checks.
    if not m:
        return False
    if m.get("active") is False:
        return False

    if m.get("swap") is True:
        pass
    else:
        # Some clients might not expose swap bool; fall back to type.
        if str(m.get("type") or "").lower() != "swap":
            return False

    quote = (m.get("quote") or "").upper()
    settle = (m.get("settle") or "").upper()
    if quote != "USDT":
        return False
    if settle and settle != "USDT":
        return False

    symbol = str(m.get("symbol") or "")
    # Bybit linear swap symbols usually contain ":USDT".
    if ":" in symbol and not symbol.endswith(":USDT"):
        return False

    return True


def _quote_volume_usdt_from_ticker(t: Dict[str, Any]) -> Optional[float]:
    # Prefer quoteVolume if available.
    qv = _safe_float(t.get("quoteVolume"))
    if qv is not None:
        return qv

    # Fallback: baseVolume * last
    base_vol = _safe_float(t.get("baseVolume"))
    last = _safe_float(t.get("last"))
    if base_vol is not None and last is not None:
        return base_vol * last

    # Bybit often provides turnover in info.
    info = t.get("info") or {}
    for key in ("turnover24h", "quoteVolume24h", "quoteVolume"):
        val = _safe_float(info.get(key))
        if val is not None:
            return val

    return None


def _pick_top_symbols(client, top_n: int, exclude: List[str]) -> List[str]:
    markets = client.load_markets()
    symbols = [m["symbol"] for m in markets.values() if _is_linear_usdt_swap(m)]

    # Try a bulk ticker fetch first (fast). Fall back to per-symbol.
    volumes: Dict[str, float] = {}
    tickers: Dict[str, Any] = {}
    try:
        tickers = client.fetch_tickers(symbols)
    except Exception:
        tickers = {}

    if tickers:
        for sym, t in tickers.items():
            qv = _quote_volume_usdt_from_ticker(t)
            if qv is None:
                continue
            volumes[sym] = float(qv)
    else:
        # Per-symbol fallback (slower but robust)
        for sym in symbols:
            try:
                t = client.fetch_ticker(sym)
            except Exception:
                continue
            qv = _quote_volume_usdt_from_ticker(t)
            if qv is None:
                continue
            volumes[sym] = float(qv)

    ranked = sorted(volumes.items(), key=lambda kv: kv[1], reverse=True)

    picked: List[str] = []
    exclude_set = {e.strip().upper() for e in exclude if e}
    for sym, _ in ranked:
        if sym.upper() in exclude_set:
            continue
        picked.append(sym)
        if len(picked) >= top_n:
            break

    return picked


def _fmt(x: Optional[float], nd: int = 2) -> str:
    if x is None:
        return ""
    return f"{x:.{nd}f}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeframe", default="5m")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--warmup-days", type=int, default=2)
    ap.add_argument("--top-n", type=int, default=20, help="How many symbols to backtest (by 24h quote volume).")
    ap.add_argument("--similar-n", type=int, default=8, help="How many BEAT-like symbols to output.")

    ap.add_argument("--fee-rate", type=float, default=0.0006)
    ap.add_argument("--use-atr", action="store_true", default=True)
    ap.add_argument("--atr-period", type=int, default=14)
    ap.add_argument("--sl-atr", type=float, default=1.0)
    ap.add_argument("--tp-atr", type=float, default=1.6)
    ap.add_argument("--trailing-trigger", type=float, default=0.0)
    ap.add_argument("--trailing-pct", type=float, default=0.2)

    ap.add_argument("--min-trades", type=int, default=10)
    ap.add_argument("--exclude", default="", help="Comma-separated market symbols to exclude, e.g. BTC/USDT:USDT")
    args = ap.parse_args()

    # Keep runs stable/quiet on Windows.
    os.environ["TRADINGBOT_DISABLE_FILE_LOGGING"] = "1"
    os.environ.setdefault("TRADINGBOT_LOG_LEVEL", "WARNING")
    logging.getLogger().setLevel(logging.WARNING)

    client = _make_bybit_client()

    exclude = [x.strip() for x in args.exclude.split(",") if x.strip()]
    candidates = _pick_top_symbols(client, top_n=int(args.top_n), exclude=exclude)

    # Always include BEAT baseline in the run.
    beat_sym = "BEAT/USDT:USDT"
    run_list = [beat_sym] + [s for s in candidates if s != beat_sym]

    print("SELECTED SYMBOLS (by 24h quote volume)")
    for s in run_list:
        print(f"- {s}")
    print()

    out_dir = Path(__file__).resolve().parent / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    rows: List[Row] = []

    total = len(run_list)
    for idx, sym in enumerate(run_list, start=1):
        user_sym = _normalize_user_symbol_from_market_symbol(sym)

        print(f"[{idx}/{total}] Fetch + backtest {user_sym} ({sym}) ...")
        df = fetch_candles(client, sym, args.timeframe, args.days, warmup_days=args.warmup_days)
        if df.empty:
            print(f"[{idx}/{total}] SKIP {user_sym}: no candles")
            continue

        result = run_backtest_agresywna_full(
            df,
            symbol=sym,
            timeframe=args.timeframe,
            fee_rate=float(args.fee_rate),
            use_atr=bool(args.use_atr),
            atr_period=int(args.atr_period),
            sl_atr_mult=float(args.sl_atr),
            tp_atr_mult=float(args.tp_atr),
            trailing_trigger=float(args.trailing_trigger),
            trailing_pct=float(args.trailing_pct),
        )

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_symbol = sym.replace("/", "_").replace(":", "_")
        base = f"beat_like_{safe_symbol}_{args.timeframe}_{args.days}d_{stamp}"
        json_path = out_dir / f"{base}.json"
        with json_path.open("w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

        stats = result.get("stats", {})
        rows.append(
            Row(
                user_symbol=user_sym,
                symbol=sym,
                trades=int(stats.get("total_trades", 0) or 0),
                wr=float(stats.get("win_rate", 0.0) or 0.0),
                roi_net=_safe_float(stats.get("total_roi_net")),
                pf_net=_safe_float(stats.get("profit_factor_net")),
                maxdd_net=_safe_float(stats.get("max_drawdown_pct_net", stats.get("max_drawdown_pct"))),
                json_path=json_path.as_posix(),
            )
        )

        last = rows[-1]
        print(
            f"[{idx}/{total}] DONE {last.user_symbol}: trades={last.trades} WR={last.wr:.1f}% "
            f"ROI_net={_fmt(last.roi_net, 2)} PF_net={_fmt(last.pf_net, 2)} MaxDD={_fmt(last.maxdd_net, 2)}"
        )

    if not rows:
        print("No results.")
        return 2

    # Baseline: BEAT
    beat_row = next((r for r in rows if r.symbol == beat_sym), None)
    if beat_row is None:
        print("BEAT baseline missing (no data?)")
        return 3

    beat_roi = beat_row.roi_net or 0.0
    beat_wr = beat_row.wr
    beat_dd = beat_row.maxdd_net or 0.0

    # Similarity filter: start strict, relax if needed.
    def is_similar(r: Row, roi_mult: float, dd_mult: float) -> bool:
        if r.symbol == beat_sym:
            return False
        if r.trades < int(args.min_trades):
            return False
        if r.roi_net is None or r.maxdd_net is None:
            return False
        if beat_roi > 0:
            if r.roi_net < beat_roi * roi_mult:
                return False
        else:
            # If BEAT baseline is non-positive, require at least positive ROI.
            if r.roi_net <= 0:
                return False
        if beat_dd > 0:
            if r.maxdd_net > beat_dd * dd_mult:
                return False
        return True

    filtered: List[Row] = []
    for roi_mult, dd_mult in ((0.50, 2.0), (0.35, 2.5), (0.25, 3.0)):
        filtered = [r for r in rows if is_similar(r, roi_mult, dd_mult)]
        if len(filtered) >= max(5, int(args.similar_n)):
            break

    # Rank similar symbols by ROI_net desc, then WR desc.
    filtered_sorted = sorted(
        filtered,
        key=lambda r: (
            (r.roi_net or float("-inf")),
            r.wr,
            -(r.maxdd_net or 0.0),
        ),
        reverse=True,
    )

    top_similar = filtered_sorted[: int(args.similar_n)]

    # Print summary
    print("CONFIG")
    print(
        f"timeframe={args.timeframe} days={args.days} fee={args.fee_rate} "
        f"ATR({args.atr_period}) SL={args.sl_atr} TP={args.tp_atr} trailing_trigger={args.trailing_trigger} trailing_pct={args.trailing_pct}"
    )
    print()

    print("BEAT BASELINE")
    print(
        f"BEAT | trades={beat_row.trades} WR={beat_wr:.1f}% ROI_net={beat_roi:+.2f}% PF_net={_fmt(beat_row.pf_net)} MaxDD_net={_fmt(beat_dd)}%"
    )
    print()

    print("TOP 20 CANDIDATES")
    # show (excluding BEAT baseline row) - keep it short
    cand_rows = [r for r in rows if r.symbol != beat_sym]
    cand_rows = sorted(cand_rows, key=lambda r: (r.roi_net or float("-inf")), reverse=True)
    for r in cand_rows[: min(20, len(cand_rows))]:
        print(
            f"{r.user_symbol}\ttrades={r.trades}\tWR={r.wr:.1f}%\tROI_net={_fmt(r.roi_net,2)}\tPF_net={_fmt(r.pf_net,2)}\tMaxDD={_fmt(r.maxdd_net,2)}\t{r.symbol}"
        )
    print()

    print("BEAT-LIKE (selected)")
    if not top_similar:
        print("No symbols met similarity thresholds. See TOP 20 list for closest alternatives.")
    else:
        for r in top_similar:
            print(
                f"{r.user_symbol}\ttrades={r.trades}\tWR={r.wr:.1f}%\tROI_net={_fmt(r.roi_net,2)}\tPF_net={_fmt(r.pf_net,2)}\tMaxDD={_fmt(r.maxdd_net,2)}\t{r.symbol}\tjson={r.json_path}"
            )

    # Also write a machine-readable summary
    summary_path = out_dir / f"beat_like_summary_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    payload = {
        "config": {
            "timeframe": args.timeframe,
            "days": int(args.days),
            "fee_rate": float(args.fee_rate),
            "use_atr": bool(args.use_atr),
            "atr_period": int(args.atr_period),
            "sl_atr": float(args.sl_atr),
            "tp_atr": float(args.tp_atr),
            "trailing_trigger": float(args.trailing_trigger),
            "trailing_pct": float(args.trailing_pct),
            "min_trades": int(args.min_trades),
            "top_n": int(args.top_n),
            "similar_n": int(args.similar_n),
        },
        "beat_baseline": beat_row.__dict__,
        "all_results": [r.__dict__ for r in rows],
        "beat_like": [r.__dict__ for r in top_similar],
    }
    with summary_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    print()
    print(f"Saved summary: {summary_path.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
