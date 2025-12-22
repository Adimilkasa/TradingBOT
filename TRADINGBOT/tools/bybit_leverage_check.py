r"""Bybit leverage check (safe, no orders).

Tries to set leverage for configured symbols and prints result per symbol.
Does NOT place any orders.

Usage:
  Set-Location "...\TRADINGBOT"
  & "..\.venv\Scripts\python.exe" tools\bybit_leverage_check.py

Env:
- LEVERAGE_CHECK_SYMBOLS: comma-separated (default: BTC/USDT:USDT,ETH/USDT:USDT,DOGE/USDT:USDT,SUI/USDT:USDT)
- LEVERAGE_CHECK_VALUE: leverage integer (default: 10)

Exit codes:
- 0: all OK
- 2: at least one symbol failed
"""

from __future__ import annotations

import os
import sys
import time
import multiprocessing as mp
from pathlib import Path
from typing import List, Tuple

# Ensure TRADINGBOT root importable when running from tools/
sys.path.append(str(Path(__file__).resolve().parents[1]))

from account_info import create_bybit_client


def _worker_set_leverage(symbol: str, leverage: int, q: "mp.Queue") -> None:
    try:
        ex = create_bybit_client()
        ex.set_leverage(leverage, symbol)
        q.put((symbol, True, f"leverage set to {leverage}x"))
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "not modified" in low or "leverage not modified" in low:
            q.put((symbol, True, f"leverage already {leverage}x"))
        else:
            q.put((symbol, False, msg))


def _parse_symbols(raw: str) -> List[str]:
    symbols = [s.strip() for s in (raw or "").split(",") if s.strip()]
    if symbols:
        return symbols
    return ["BTC/USDT:USDT", "ETH/USDT:USDT", "DOGE/USDT:USDT", "SUI/USDT:USDT"]


def main() -> int:
    leverage = int(float(os.getenv("LEVERAGE_CHECK_VALUE", "10")))
    symbols = _parse_symbols(os.getenv("LEVERAGE_CHECK_SYMBOLS", ""))
    per_symbol_timeout_s = float(os.getenv("LEVERAGE_CHECK_TIMEOUT_SECONDS", "30"))

    print("=" * 80)
    print("BYBIT LEVERAGE CHECK (NO ORDERS)")
    print("=" * 80)
    print(f"Target leverage: {leverage}x")
    print(f"Symbols: {', '.join(symbols)}")
    print()

    any_fail = False
    ctx = mp.get_context("spawn")

    for sym in symbols:
        q: "mp.Queue" = ctx.Queue()
        p = ctx.Process(target=_worker_set_leverage, args=(sym, leverage, q), daemon=True)
        p.start()

        p.join(timeout=per_symbol_timeout_s)
        if p.is_alive():
            any_fail = True
            p.terminate()
            p.join(timeout=5)
            print(f"[FAIL] {sym}: timeout after {per_symbol_timeout_s:.0f}s")
            continue

        try:
            symbol, ok, detail = q.get_nowait()
        except Exception:
            any_fail = True
            print(f"[FAIL] {sym}: no result returned")
            continue

        if ok:
            print(f"[OK] {symbol}: {detail}")
        else:
            any_fail = True
            print(f"[FAIL] {symbol}: {detail}")

    print()
    if any_fail:
        print("Result: FAIL — some symbols could not set leverage.")
        return 2

    print("Result: OK — leverage setting confirmed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
