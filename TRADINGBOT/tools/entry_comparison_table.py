from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Stats:
    trades: int
    wins: int
    losses: int
    wr: float
    roi_net: float
    maxdd_net: float


def _as_float(x: Any) -> float:
    try:
        return float(x)
    except Exception:
        return 0.0


def _as_int(x: Any) -> int:
    try:
        return int(x)
    except Exception:
        return 0


def load_summary(path: Path) -> tuple[dict[str, Any], dict[str, Stats]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    by_sym: dict[str, Stats] = {}
    for r in data.get("results", []):
        sym = str(r.get("user_symbol") or r.get("symbol") or "").strip().upper()
        if not sym:
            continue
        by_sym[sym] = Stats(
            trades=_as_int(r.get("trades")),
            wins=_as_int(r.get("wins")),
            losses=_as_int(r.get("losses")),
            wr=_as_float(r.get("wr")),
            roi_net=_as_float(r.get("roi_net")),
            maxdd_net=_as_float(r.get("maxdd_net")),
        )
    return data.get("meta", {}), by_sym


def fmt_pct(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}%"


def fmt_num(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}"


def agg(stats: dict[str, Stats]) -> dict[str, float]:
    total_trades = sum(s.trades for s in stats.values())
    weighted_wr = (sum(s.trades * s.wr for s in stats.values()) / total_trades) if total_trades else 0.0
    total_roi = sum(s.roi_net for s in stats.values())
    avg_dd = (sum(s.maxdd_net for s in stats.values()) / len(stats)) if stats else 0.0
    return {
        "total_trades": float(total_trades),
        "weighted_wr": float(weighted_wr),
        "total_roi_net": float(total_roi),
        "avg_maxdd": float(avg_dd),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, help="Baseline summary JSON")
    ap.add_argument("--corr", required=True, help="Correction-entry summary JSON")
    ap.add_argument("--corr-ema90", required=True, help="Correction-entry EMA90 summary JSON")
    args = ap.parse_args()

    meta_base, base = load_summary(Path(args.baseline))
    meta_corr, corr = load_summary(Path(args.corr))
    meta_e90, e90 = load_summary(Path(args.corr_ema90))

    # Prefer explicit symbol list from any meta.
    syms = [str(s).strip().upper() for s in (meta_base.get("symbols") or meta_corr.get("symbols") or meta_e90.get("symbols") or [])]
    syms = [s for s in syms if s]
    if not syms:
        syms = sorted(set(base.keys()) | set(corr.keys()) | set(e90.keys()))

    print("\nAGGREGATES")
    print(f"- Baseline: {agg(base)}")
    print(f"- Corr:     {agg(corr)}")
    print(f"- Corr90:   {agg(e90)}")

    # Main comparison table
    headers = [
        "Symbol",
        "Base Trades",
        "Base W",
        "Base L",
        "Base WR%",
        "Base ROI(net)",
        "Base MaxDD",
        "Corr Trades",
        "Corr W",
        "Corr L",
        "Corr WR%",
        "Corr ROI(net)",
        "Corr MaxDD",
        "Corr90 Trades",
        "Corr90 W",
        "Corr90 L",
        "Corr90 WR%",
        "Corr90 ROI(net)",
        "Corr90 MaxDD",
    ]

    def row_for(sym: str):
        b = base.get(sym, Stats(0, 0, 0, 0.0, 0.0, 0.0))
        c = corr.get(sym, Stats(0, 0, 0, 0.0, 0.0, 0.0))
        n = e90.get(sym, Stats(0, 0, 0, 0.0, 0.0, 0.0))
        return [
            sym,
            str(b.trades),
            str(b.wins),
            str(b.losses),
            f"{b.wr:.1f}",
            fmt_num(b.roi_net),
            fmt_num(b.maxdd_net),
            str(c.trades),
            str(c.wins),
            str(c.losses),
            f"{c.wr:.1f}",
            fmt_num(c.roi_net),
            fmt_num(c.maxdd_net),
            str(n.trades),
            str(n.wins),
            str(n.losses),
            f"{n.wr:.1f}",
            fmt_num(n.roi_net),
            fmt_num(n.maxdd_net),
        ]

    # Markdown table
    print("\nTABLE")
    print("| " + " | ".join(headers) + " |")
    print("|" + "|".join(["---"] * len(headers)) + "|")
    for sym in syms:
        print("| " + " | ".join(row_for(sym)) + " |")

    # Delta table: Corr - Base and Corr90 - Base
    print("\nDELTA (Corr-Base) and (Corr90-Base)")
    dh = [
        "Symbol",
        "ΔTrades Corr",
        "ΔWR Corr (pp)",
        "ΔROI Corr",
        "ΔMaxDD Corr",
        "ΔTrades Corr90",
        "ΔWR Corr90 (pp)",
        "ΔROI Corr90",
        "ΔMaxDD Corr90",
    ]
    print("| " + " | ".join(dh) + " |")
    print("|" + "|".join(["---"] * len(dh)) + "|")
    for sym in syms:
        b = base.get(sym, Stats(0, 0, 0, 0.0, 0.0, 0.0))
        c = corr.get(sym, Stats(0, 0, 0, 0.0, 0.0, 0.0))
        n = e90.get(sym, Stats(0, 0, 0, 0.0, 0.0, 0.0))
        print(
            "| "
            + " | ".join(
                [
                    sym,
                    f"{c.trades - b.trades:+d}",
                    f"{(c.wr - b.wr):+.1f}",
                    f"{(c.roi_net - b.roi_net):+.2f}",
                    f"{(c.maxdd_net - b.maxdd_net):+.2f}",
                    f"{n.trades - b.trades:+d}",
                    f"{(n.wr - b.wr):+.1f}",
                    f"{(n.roi_net - b.roi_net):+.2f}",
                    f"{(n.maxdd_net - b.maxdd_net):+.2f}",
                ]
            )
            + " |"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
