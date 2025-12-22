"""backtest_agresywna_full_batch.py

Batch runner for AGRESYWNA_FULL backtest across multiple symbols.

Defaults chosen to match recent comparisons:
- timeframe: 5m
- days: 30
- fee-rate: 0.0006 (0.06% taker per side)

Examples:
  python tools/backtest_agresywna_full_batch.py --symbols ASRUSDT,SOL,XRP,DOGE,XPINUSDT,AKEUSDT
  python tools/backtest_agresywna_full_batch.py --days 7 --timeframe 5m --symbols SOL,XRP

Notes:
- Symbols provided like "ASRUSDT" or "SOL" are normalized to Bybit linear swap format: "BASE/USDT:USDT".
- If a symbol can't be fetched on Bybit, the runner continues and reports failures.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import pathlib
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd

# Ensure TRADINGBOT/ is on sys.path when running as a standalone tool.
_TRADINGBOT_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(_TRADINGBOT_DIR) not in sys.path:
    sys.path.insert(0, str(_TRADINGBOT_DIR))

from tools.backtest_agresywna_full import _make_bybit_client, fetch_candles, run_backtest_agresywna_full  # type: ignore


def _disable_project_logging() -> None:
    # Some modules configure RotatingFileHandlers on import; on Windows this can
    # fail if the log file is open in another process. We aggressively detach
    # and close all handlers.
    logging.raiseExceptions = False

    root = logging.getLogger()
    for h in list(root.handlers):
        try:
            root.removeHandler(h)
            h.close()
        except Exception:
            pass

    # Detach handlers from all known loggers
    for lg in list(logging.root.manager.loggerDict.values()):
        if isinstance(lg, logging.Logger):
            for h in list(lg.handlers):
                try:
                    lg.removeHandler(h)
                    h.close()
                except Exception:
                    pass
            lg.propagate = False
            lg.disabled = True


def _normalize_symbol(user_symbol: str) -> str:
    s = user_symbol.strip().upper()
    s = s.replace("/", "").replace(":", "")
    if not s:
        raise ValueError("Empty symbol")

    base = s
    if s.endswith("USDT") and len(s) > 4:
        base = s[: -4]

    return f"{base}/USDT:USDT"


def _fmt(x: Any, nd: int = 2) -> str:
    if x is None:
        return ""
    try:
        return f"{float(x):.{nd}f}"
    except Exception:
        return str(x)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--symbols",
        required=True,
        help="Comma-separated list, e.g. ASRUSDT,SOL,XRP,DOGE,XPINUSDT,AKEUSDT",
    )
    ap.add_argument("--timeframe", default="5m")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--fee-rate", type=float, default=0.0006)
    ap.add_argument("--warmup-days", type=int, default=2)
    ap.add_argument("--use-atr", action="store_true", help="Use ATR-scaled SL/TP (instead of fixed percent).")
    ap.add_argument("--atr-period", type=int, default=14)
    ap.add_argument("--sl-atr", type=float, default=1.0)
    ap.add_argument("--tp-atr", type=float, default=3.0)
    ap.add_argument(
        "--trailing-trigger",
        type=float,
        default=0.5,
        help="Trailing activation point as a fraction of distance to TP (0.0=start immediately, 0.5=halfway).",
    )
    ap.add_argument("--trailing-pct", type=float, default=0.5, help="Trailing stop distance in percent (e.g. 0.5).")
    ap.add_argument("--ema-period", type=int, default=90, help="EMA period for trend filter (default 90).")
    ap.add_argument(
        "--strict-correction-entry",
        action="store_true",
        help="Enter only on the 1st candle after correction (or 2nd if 1st was doji) with body thresholds.",
    )
    ap.add_argument("--strict-first-body-pct", type=float, default=20.0, help="Min HA body%% for 1st candle after correction.")
    ap.add_argument(
        "--strict-second-body-pct-after-doji",
        type=float,
        default=30.0,
        help="Min HA body%% for 2nd candle after correction when the 1st was doji.",
    )
    ap.add_argument(
        "--summary-json",
        default=None,
        help="Optional path to write aggregated results JSON for this batch run.",
    )
    args = ap.parse_args()

    # Prevent RotatingFileHandler rollover issues on Windows during batch runs.
    os.environ["TRADINGBOT_DISABLE_FILE_LOGGING"] = "1"
    # Reduce console spam from strategy filters during large batches.
    os.environ.setdefault("TRADINGBOT_LOG_LEVEL", "WARNING")

    _disable_project_logging()

    # Ensure a sane default even if some module calls logging.basicConfig later.
    logging.getLogger().setLevel(logging.WARNING)

    client = _make_bybit_client()

    user_symbols = [x.strip() for x in args.symbols.split(",") if x.strip()]
    normalized: List[Tuple[str, str]] = []
    for us in user_symbols:
        normalized.append((us, _normalize_symbol(us)))

    out_dir = Path(__file__).resolve().parent / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    results: List[Dict[str, Any]] = []
    failures: List[Dict[str, str]] = []

    for user_sym, sym in normalized:
        try:
            df = fetch_candles(client, sym, args.timeframe, args.days, warmup_days=args.warmup_days)
            if df.empty:
                raise RuntimeError("No candles fetched")

            period_start = datetime.now() - timedelta(days=args.days)
            df = df[df["timestamp"] >= period_start].reset_index(drop=True)
            if df.empty:
                raise RuntimeError("No candles in evaluation window")

            result = run_backtest_agresywna_full(
                df,
                symbol=sym,
                timeframe=args.timeframe,
                fee_rate=args.fee_rate,
                use_atr=bool(args.use_atr),
                atr_period=int(args.atr_period),
                sl_atr_mult=float(args.sl_atr),
                tp_atr_mult=float(args.tp_atr),
                trailing_trigger=float(args.trailing_trigger),
                trailing_pct=float(args.trailing_pct),
                strict_correction_entry=bool(args.strict_correction_entry),
                strict_first_body_pct=float(args.strict_first_body_pct),
                strict_second_body_pct_after_doji=float(args.strict_second_body_pct_after_doji),
                ema_period=int(args.ema_period),
            )

            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_symbol = sym.replace("/", "_").replace(":", "_")
            suffix = "atr" if args.use_atr else "pct"
            base = f"agresywna_full_{suffix}_{safe_symbol}_{args.timeframe}_{args.days}d_{stamp}"

            json_path = out_dir / f"{base}.json"
            csv_path = out_dir / f"{base}.csv"

            with json_path.open("w", encoding="utf-8") as f:
                json.dump(result, f, indent=2, ensure_ascii=False)

            pd.DataFrame(result["trades"]).to_csv(csv_path, index=False)

            stats = result.get("stats", {})
            results.append(
                {
                    "user_symbol": user_sym,
                    "symbol": sym,
                    "trades": stats.get("total_trades", 0),
                    "wins": stats.get("wins", 0),
                    "losses": stats.get("losses", 0),
                    "wr": stats.get("win_rate", 0.0),
                    "roi_net": stats.get("total_roi_net", None),
                    "pf_net": stats.get("profit_factor_net", None),
                    "maxdd_net": stats.get("max_drawdown_pct_net", stats.get("max_drawdown_pct", None)),
                    "json": json_path.as_posix(),
                    "csv": csv_path.as_posix(),
                }
            )

            print(
                f"{user_sym} -> {sym} | Trades {stats.get('total_trades', 0)} | WR {stats.get('win_rate', 0.0):.1f}% | "
                f"ROI(net) {stats.get('total_roi_net', 0.0):+.2f}% | PF(net) {stats.get('profit_factor_net', 0.0):.2f} | "
                f"MaxDD(net) {stats.get('max_drawdown_pct_net', stats.get('max_drawdown_pct', 0.0)):.2f}%"
            )

        except Exception as e:
            failures.append({"user_symbol": user_sym, "symbol": sym, "error": str(e)})
            print(f"FAILED {user_sym} -> {sym}: {e}")

    print("\nSUMMARY")
    print("symbol\ttrades\tWR%\tROI_net%\tPF_net\tMaxDD_net%")
    for r in results:
        print(
            f"{r['user_symbol']}\t{r['trades']}\t{float(r['wr']):.1f}\t{_fmt(r['roi_net'])}\t{_fmt(r['pf_net'])}\t{_fmt(r['maxdd_net'])}"
        )

    if failures:
        print("\nFAILURES")
        for f in failures:
            print(f"{f['user_symbol']} -> {f['symbol']}: {f['error']}")

    if args.summary_json:
        summary_path = Path(args.summary_json)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        payload: Dict[str, Any] = {
            "meta": {
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "symbols": [x[0] for x in normalized],
                "timeframe": args.timeframe,
                "days": int(args.days),
                "fee_rate": float(args.fee_rate),
                "use_atr": bool(args.use_atr),
                "atr_period": int(args.atr_period),
                "sl_atr": float(args.sl_atr),
                "tp_atr": float(args.tp_atr),
                "trailing_trigger": float(args.trailing_trigger),
                "trailing_pct": float(args.trailing_pct),
                "strict_correction_entry": bool(args.strict_correction_entry),
                "strict_first_body_pct": float(args.strict_first_body_pct),
                "strict_second_body_pct_after_doji": float(args.strict_second_body_pct_after_doji),
                "ema_period": int(args.ema_period),
            },
            "results": results,
            "failures": failures,
        }
        summary_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nWrote summary JSON: {summary_path.as_posix()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
