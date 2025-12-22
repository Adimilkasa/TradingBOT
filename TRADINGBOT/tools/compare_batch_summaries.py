from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Row:
    symbol: str
    trades: int
    wr: float
    roi_net: float
    pf_net: float
    maxdd_net: float


def parse_summary_txt(path: Path) -> list[Row]:
    raw = path.read_bytes()
    # PowerShell's Tee-Object often writes UTF-16LE text on Windows.
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff") or (raw.count(b"\x00") > len(raw) // 10):
        text = raw.decode("utf-16", errors="ignore")
    else:
        text = raw.decode("utf-8", errors="ignore")

    lines = text.splitlines()

    rows: list[Row] = []
    row_re = re.compile(
        r"^(?P<symbol>[A-Z0-9_]+)\t(?P<trades>\d+)\t(?P<wr>[0-9.]+)\t(?P<roi>[+-]?[0-9.]+)\t(?P<pf>[0-9.]+)\t(?P<dd>[0-9.]+)\s*$"
    )

    for line in lines:
        s = line.strip("\r\n")
        if not s:
            continue
        if s.lower().startswith("symbol\t"):
            continue

        m = row_re.match(s)
        if not m:
            continue

        rows.append(
            Row(
                symbol=m.group("symbol"),
                trades=int(m.group("trades")),
                wr=float(m.group("wr")),
                roi_net=float(m.group("roi")),
                pf_net=float(m.group("pf")),
                maxdd_net=float(m.group("dd")),
            )
        )

    return rows


def agg(rows: list[Row]) -> dict[str, float]:
    total_trades = sum(r.trades for r in rows)
    weighted_wr = (sum(r.trades * r.wr for r in rows) / total_trades) if total_trades else 0.0
    total_roi_net = sum(r.roi_net for r in rows)
    avg_maxdd = (sum(r.maxdd_net for r in rows) / len(rows)) if rows else 0.0

    return {
        "total_trades": float(total_trades),
        "weighted_wr": float(weighted_wr),
        "total_roi_net": float(total_roi_net),
        "avg_maxdd": float(avg_maxdd),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="Path to first summary txt")
    ap.add_argument("--b", required=True, help="Path to second summary txt")
    ap.add_argument("--label-a", default="A")
    ap.add_argument("--label-b", default="B")
    args = ap.parse_args()

    a_path = Path(args.a)
    b_path = Path(args.b)

    a_rows = parse_summary_txt(a_path)
    b_rows = parse_summary_txt(b_path)

    a = {r.symbol: r for r in a_rows}
    b = {r.symbol: r for r in b_rows}

    print(f"AGG {args.label_a}: {agg(a_rows)}")
    print(f"AGG {args.label_b}: {agg(b_rows)}")
    print(f"\nDELTA ({args.label_b}-{args.label_a}) per symbol:")

    all_syms = sorted(set(a.keys()) | set(b.keys()))
    for sym in all_syms:
        if sym not in a or sym not in b:
            print(f"{sym:10s} missing")
            continue
        ra = a[sym]
        rb = b[sym]
        print(
            f"{sym:10s} trades {rb.trades - ra.trades:+4d} | "
            f"WR {rb.wr - ra.wr:+6.1f} | "
            f"ROI {rb.roi_net - ra.roi_net:+8.2f} | "
            f"PF {rb.pf_net - ra.pf_net:+8.2f} | "
            f"MaxDD {rb.maxdd_net - ra.maxdd_net:+7.2f}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
