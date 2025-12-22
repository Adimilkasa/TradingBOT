from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict

from logging_config import setup_logging

setup_logging()
logger = logging.getLogger("run_strategy_volume_tv")

from bybit_trade_executor import send_order_from_plan
from trade_planner import build_trade_plan
from utils.candles import load_or_fetch
from utils.normalization import normalize_symbol

from strategies_new.VOLUME_TV.strategy import VolumeTvStrategy, load_config


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run VOLUME_TV strategy (DRY-RUN by default)")
    p.add_argument("--symbol", required=True, help="Symbol CCXT, e.g. BTC/USDT")
    p.add_argument("--direction", default="LONG", choices=["LONG", "SHORT"], help="Trade direction")
    p.add_argument("--timeframe", default=None, help="Override strategy timeframe (e.g. 5m, 15m)")
    p.add_argument("--live", action="store_true", help="Place real orders on Bybit (requires ENABLE_LIVE_TRADING=1)")
    return p.parse_args()


def main() -> int:
    args = _parse_args()

    symbol = normalize_symbol(args.symbol)
    if not symbol:
        logger.error(f"Invalid/unsupported symbol: {args.symbol}")
        return 2

    cfg_path = Path(__file__).resolve().parents[1] / "strategies_new" / "VOLUME_TV" / "config.json"
    cfg = load_config(cfg_path)
    if args.timeframe:
        cfg.timeframe = str(args.timeframe).strip()

    if args.live:
        # Safety: align with rest of repo conventions.
        if str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip().lower() not in {"1", "true", "yes"}:
            logger.error("Refusing LIVE: set ENABLE_LIVE_TRADING=1 in env to confirm intent")
            return 2

    strategy = VolumeTvStrategy(cfg)

    candles_tf = load_or_fetch(symbol, cfg.timeframe, ignore_ttl=True) or []
    candles_1m = load_or_fetch(symbol, "1m", ignore_ttl=True) or []

    candles: Dict[str, Any] = {
        cfg.timeframe: candles_tf,
        "1m": candles_1m,
    }

    analysis = strategy.analyze(symbol=symbol, direction=args.direction, candles=candles, strategic_context={})
    logger.info(f"[VOLUME_TV] analysis: {json.dumps(analysis, ensure_ascii=False)}")

    if not analysis.get("should_trade"):
        logger.info("[VOLUME_TV] should_trade=False -> no plan")
        return 0

    # Build a planner-compatible decision (percentage-based; planner converts using last 1m close).
    decision = {
        "decision": "GO",
        "chosen_strategy": str(getattr(cfg, "strategy_type", "breakout_scalp")),
        "sl_percent": float((analysis.get("sl_params") or {}).get("percent") or cfg.sl_percent),
        "tp_percent": float((analysis.get("tp_params") or {}).get("percent") or cfg.tp_percent),
        "entry_type": "market",
    }

    payload = {
        "symbol": symbol,
        "signal": {"direction": args.direction, "timeframe": cfg.timeframe},
        "candles": {"1m": candles_1m},
    }

    plan = build_trade_plan(payload, decision)
    logger.info(f"[VOLUME_TV] trade_plan: {json.dumps(plan, ensure_ascii=False)}")

    dry_run = not args.live
    result = send_order_from_plan(symbol, args.direction, plan, dry_run=dry_run)
    logger.info(f"[VOLUME_TV] executor_result: {json.dumps(result, ensure_ascii=False)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
