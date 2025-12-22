"""compare_backtest_variants.py

Prints a compact comparison table for saved backtest JSON results.
Used to compare:
1) AGRESYWNA_FULL (TP/SL/trailing)
2) AGRESYWNA + HA management (raw wick SL)
3) AGRESYWNA + HA management (HA wick SL)

Usage (example):
  python tools/compare_backtest_variants.py \
    tools/output/agresywna_full_....json \
    tools/output/kameleon_ha_flip_....json \
    tools/output/kameleon_ha_flip_....json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Optional


def _get(d: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    cur: Any = d
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
    return default if cur is None else cur


def _fmt_pct(x: Optional[float]) -> str:
    if x is None:
        return ""
    return f"{x:.2f}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", help="Paths to JSON result files")
    args = ap.parse_args()

    rows = []
    for fp in args.files:
        p = Path(fp)
        data = json.loads(p.read_text(encoding="utf-8"))
        meta = _get(data, "meta", default={}) or {}
        stats = _get(data, "stats", default={}) or {}

        config_name = meta.get("config_name")
        sl_source = meta.get("sl_source")
        if sl_source is None and "kameleon_ha_flip" in p.stem:
            sl_source = "raw"
        if config_name:
            name = config_name
        elif sl_source:
            name = f"KAMELEON_HA_FLIP_{sl_source.upper()}_SL"
        else:
            name = p.stem

        # Prefer net stats when present
        roi = stats.get("total_roi_net")
        if roi is None:
            roi = stats.get("total_roi")
        if roi is None:
            roi = stats.get("total_roi_pct", 0.0)

        pf = stats.get("profit_factor_net")
        if pf is None:
            pf = stats.get("profit_factor", 0.0)

        dd = stats.get("max_drawdown_pct_net")
        if dd is None:
            dd = stats.get("max_drawdown_pct")

        rows.append(
            {
                "file": p.as_posix(),
                "name": name,
                "trades": stats.get("total_trades", 0),
                "wr": stats.get("win_rate", 0.0),
                "roi": roi,
                "pf": pf,
                "dd": dd,
                "fee": meta.get("fee_rate"),
                "sl": sl_source or "n/a",
            }
        )

    print("variant\ttrades\tWR%\tROI%\tPF\tMaxDD%\tfee\tSL\tfile")
    for idx, r in enumerate(rows, 1):
        fee = r["fee"]
        fee_s = "" if fee is None else f"{fee*100:.3f}%"
        print(
            f"{idx}. {r['name']}\t{r['trades']}\t{r['wr']:.1f}\t{r['roi']:+.2f}\t{r['pf']:.2f}\t{_fmt_pct(r['dd'])}\t{fee_s}\t{r['sl']}\t{r['file']}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
