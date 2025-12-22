"""AI-only trading loop.

This runner makes trading decisions based on the latest TradingView screenshots
(Vision strategic briefs) + minimal OHLCV, without requiring TradingView webhooks.

It is designed to replace the old "TV alert -> webhook" trigger.

Safety:
- Respects ENABLE_LIVE_TRADING (dry-run if disabled)
- Skips if there is already an open position for a symbol
- Skips if there is already a pending queued entry for a symbol
- Respects MAX_OPEN_TRADES

Env vars:
- AI_SYMBOLS: comma-separated, e.g. "BTC/USDT,ETH/USDT,DOGE/USDT,SUI/USDT"
- AI_TIMEFRAME: e.g. "15m" (default)
- AI_TIMEFRAME_OVERRIDES: comma-separated, e.g. "SUI/USDT=5m" or "SUI=5m"
- AI_DECISION_INTERVAL_SECONDS: loop delay (default 60)
- AI_LOOP_MAX_ITERATIONS: if >0, stop after N loop iterations (diagnostics)
"""

import logging
import os
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

# Ensure repo root (TRADINGBOT/) is importable when running from tools/.
sys.path.append(str(Path(__file__).resolve().parents[1]))

from logging_config import setup_logging
from logging_config import setup_market_commentary_logger

setup_logging()
logger = logging.getLogger("ai_only_loop")

AI_COMMENTARY_ENABLED = str(os.getenv("AI_COMMENTARY_ENABLED", os.getenv("MARKET_COMMENTARY_ENABLED", "0"))).strip() in {
    "1",
    "true",
    "True",
    "YES",
    "yes",
}
commentary_logger = setup_market_commentary_logger() if AI_COMMENTARY_ENABLED else None

from account_info import create_bybit_client
from strategic_analyst import get_combined_strategic_context
from tactical_executor import build_tactical_payload
from ai_call_tactical import call_tactical_ai
from collage_vision_decider import call_collage_vision_decisions
from trade_planner import build_trade_plan
from bybit_trade_executor import send_order_from_plan
from bybit_trade_executor import _to_bybit_linear_symbol
from pending_entry_queue import enqueue_trade_plan, list_pending


ENABLE_LIVE_TRADING = str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip() in {"1", "true", "True", "YES", "yes"}
MAX_OPEN_TRADES = int(os.getenv("MAX_OPEN_TRADES", "2"))
AI_TIMEFRAME = (os.getenv("AI_TIMEFRAME", "15m") or "15m").strip()
AI_TIMEFRAME_OVERRIDES_RAW = (os.getenv("AI_TIMEFRAME_OVERRIDES", "") or "").strip()
INTERVAL_SECONDS = int(float(os.getenv("AI_DECISION_INTERVAL_SECONDS", "60")))
MAX_ITERATIONS = int(float(os.getenv("AI_LOOP_MAX_ITERATIONS", "0")))

# Optional: evaluate both LONG and SHORT per symbol and let tactical AI decide.
# This helps catch short-term reversals even if the higher-level bias is lagging.
AI_ALLOW_BOTH_DIRECTIONS = str(os.getenv("AI_ALLOW_BOTH_DIRECTIONS", "0")).strip() in {"1", "true", "True", "YES", "yes"}

DEFAULT_SYMBOLS = ["BTC/USDT", "ETH/USDT", "DOGE/USDT", "SUI/USDT"]


def _fetch_last_price(exchange, symbol_ccxt: str) -> Optional[float]:
    try:
        ticker = exchange.fetch_ticker(symbol_ccxt)
        return float(ticker.get("last"))
    except Exception as e:
        logger.warning(f"fetch_ticker failed for {symbol_ccxt}: {e}")
        return None


def _trigger_condition_met(entry_mode: str, direction: str, entry_zone: Any, wait_for_price: Any, last: float) -> bool:
    """Return True if the current price meets the waiting-entry condition."""

    try:
        d = str(direction or "LONG").upper()
    except Exception:
        d = "LONG"

    mode = str(entry_mode or "market_now")

    if mode == "wait_for_zone":
        try:
            if isinstance(entry_zone, (list, tuple)) and len(entry_zone) == 2:
                z0, z1 = float(entry_zone[0]), float(entry_zone[1])
                if z0 > z1:
                    z0, z1 = z1, z0
                return z0 <= float(last) <= z1
        except Exception:
            return False
        return False

    if mode == "wait_for_price":
        if wait_for_price is None:
            return False
        try:
            target = float(wait_for_price)
        except Exception:
            return False

        # Interpretation: "wait for better price".
        # LONG: trigger when price <= target
        # SHORT: trigger when price >= target
        if d == "LONG":
            return float(last) <= target
        return float(last) >= target

    return False


def _reprice_plan_for_market_entry(trade_plan: Dict[str, Any], last_price: float) -> Dict[str, Any]:
    """Adjust entry/SL/TP/qty to match a market fill at last_price.

    This prevents the monitor from using stale entry_price when we place a market order.
    """

    try:
        direction = str(trade_plan.get("direction") or "LONG").upper()
        sl_percent = float(trade_plan.get("sl_percent") or 0.0)
        tp_percent = float(trade_plan.get("tp_percent") or 0.0)
        risk_usdt = float(trade_plan.get("risk_usdt") or 0.0)
        leverage = float(trade_plan.get("leverage") or 0)
    except Exception:
        return trade_plan

    entry_price = float(last_price)

    if direction == "LONG":
        sl_price = entry_price * (1 - sl_percent / 100.0)
        tp_price = entry_price * (1 + tp_percent / 100.0)
        risk_per_unit = entry_price - sl_price
    else:
        sl_price = entry_price * (1 + sl_percent / 100.0)
        tp_price = entry_price * (1 - tp_percent / 100.0)
        risk_per_unit = sl_price - entry_price

    if risk_per_unit <= 0:
        return trade_plan

    qty = risk_usdt / risk_per_unit
    position_value_usdt = qty * entry_price
    margin_usdt = position_value_usdt / leverage if leverage and leverage > 0 else position_value_usdt

    updated = dict(trade_plan)
    updated["entry_price"] = round(entry_price, 4)
    updated["sl_price"] = round(sl_price, 4)
    updated["tp_price"] = round(tp_price, 4)
    updated["qty"] = round(qty, 4)
    updated["position_value_usdt"] = round(position_value_usdt, 2)
    updated["margin_usdt"] = round(margin_usdt, 2)
    return updated


def _normalize_symbol_key(s: str) -> str:
    raw = (s or "").strip().upper()
    raw = raw.replace(" ", "")
    if not raw:
        return ""
    # Allow formats: "SUI/USDT", "SUIUSDT", "BINANCE:SUIUSDT"
    if ":" in raw:
        raw = raw.split(":", 1)[1]
    return raw.replace("/", "")


def _base_symbol_key(s: str) -> str:
    """Return base asset key for override matching.

    Examples:
    - "SUI/USDT" -> "SUI"
    - "BINANCE:SUIUSDT" -> "SUI"
    - "SUIUSDT" -> "SUI"
    """
    raw = (s or "").strip().upper().replace(" ", "")
    if not raw:
        return ""
    if ":" in raw:
        raw = raw.split(":", 1)[1]
    if "/" in raw:
        raw = raw.split("/", 1)[0]
    # Common USDT perpetual naming like BTCUSDT
    if raw.endswith("USDT") and len(raw) > 4:
        raw = raw[: -len("USDT")]
    return raw


def _parse_timeframe_overrides(raw: str) -> Dict[str, str]:
    """Parse overrides like: 'SUI/USDT=5m,BTC=15m'. Keys are normalized symbols."""
    out: Dict[str, str] = {}
    for part in (raw or "").split(","):
        item = part.strip()
        if not item:
            continue
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        key = _normalize_symbol_key(k)
        tf = (v or "").strip()
        if key and tf:
            out[key] = tf
    return out


AI_TIMEFRAME_OVERRIDES = _parse_timeframe_overrides(AI_TIMEFRAME_OVERRIDES_RAW)

# Decision source:
# - tactical_ai: existing path (strategic briefs + minimal OHLCV -> text-only AI)
# - collage_vision: 1 Vision call on the 2x2 collage (rows=symbols, cols=15m/5m)
AI_DECISION_SOURCE = (os.getenv("AI_DECISION_SOURCE", "tactical_ai") or "tactical_ai").strip().lower()
AI_COLLAGE_DECISIONS_ONLY = str(os.getenv("AI_COLLAGE_DECISIONS_ONLY", "0")).strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
# Optional safety: skip using a stale collage (seconds). 0 disables.
try:
    # Default: 15 minutes.
    # Rationale: many setups generate collages on a fixed cadence (e.g. every 10 minutes).
    # If you want strict freshness (e.g. 5 minutes), set AI_COLLAGE_MAX_AGE_SECONDS=300.
    AI_COLLAGE_MAX_AGE_SECONDS = int(float(os.getenv("AI_COLLAGE_MAX_AGE_SECONDS", "900")))
except Exception:
    AI_COLLAGE_MAX_AGE_SECONDS = 0

# Entry validity TTL (minutes) for GO signals.
try:
    ENTRY_SIGNAL_TTL_MINUTES = int(float(os.getenv("ENTRY_SIGNAL_TTL_MINUTES", "60")))
except Exception:
    ENTRY_SIGNAL_TTL_MINUTES = 60
ENTRY_SIGNAL_TTL_MINUTES = max(1, min(240, int(ENTRY_SIGNAL_TTL_MINUTES)))


def _timeframe_for_symbol(symbol: str) -> str:
    sym_key = _normalize_symbol_key(symbol)
    base_key = _base_symbol_key(symbol)
    return (AI_TIMEFRAME_OVERRIDES.get(sym_key) or AI_TIMEFRAME_OVERRIDES.get(base_key) or AI_TIMEFRAME).strip()


def _symbol_key(symbol: str) -> str:
    raw = (symbol or "").strip().upper()
    raw = raw.split(":", 1)[0]
    raw = raw.replace("/", "")
    raw = "".join(ch for ch in raw if ch.isalnum())
    return raw


def _is_collage_image(path: Path) -> bool:
    """Return True if the path looks like a TradingView collage image.

    Safety guard: collage_vision must never run on arbitrary single-tile PNGs.
    """

    try:
        name = path.name.upper()
    except Exception:
        return False
    return name.startswith("TV_COLLAGE")


def _mark_collage_refresh_required(reason: str, expected_symbols: List[str], collage_path: Optional[Path]) -> None:
    """Write a small runtime marker that the system is waiting for a fresh/aligned collage."""

    try:
        _write_json_atomic(
            Path(".runtime") / "collage_refresh_required.json",
            {
                "ts": time.time(),
                "reason": str(reason or ""),
                "expected_symbols": list(expected_symbols or []),
                "collage_path": str(collage_path) if collage_path else None,
            },
        )
    except Exception:
        return


def _norm_key_like_model(key: Any) -> str:
    """Normalize model-returned symbol keys (e.g. 'XRPUSDT.P' -> 'XRPUSDTP')."""
    try:
        return "".join(ch for ch in str(key or "").upper() if ch.isalnum())
    except Exception:
        return ""


def _load_collage_path_from_tv_state() -> Optional[Path]:
    try:
        meta_path = Path("ai_tv_screen.json")
        if not meta_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        rel = meta.get("path")
        if not rel:
            return None
        p = Path(rel)
        if p.exists():
            return p
        # fallback: resolve from repo root
        p2 = (Path.cwd() / rel).resolve()
        return p2 if p2.exists() else None
    except Exception:
        return None


def _collage_age_seconds() -> Optional[float]:
    """Best-effort age of the current collage based on ai_tv_screen.json timestamp or file mtime."""

    meta_path = Path("ai_tv_screen.json")
    if not meta_path.exists():
        return None

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        meta = {}

    collage_path = _load_collage_path_from_tv_state()
    now = datetime.now(timezone.utc)

    # 1) Prefer meta timestamp if parseable.
    ts_raw = meta.get("timestamp")
    if ts_raw:
        try:
            # Example: "2025-12-16T13:49:29.978267" (naive)
            # If no timezone, treat as local time and convert to UTC-ish by assuming it's already UTC.
            # (We only use this as a guardrail; file mtime is fallback.)
            dt = datetime.fromisoformat(str(ts_raw))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return max(0.0, (now - dt.astimezone(timezone.utc)).total_seconds())
        except Exception:
            pass

    # 2) Fallback: file modified time.
    if collage_path is not None and collage_path.exists():
        try:
            mtime = collage_path.stat().st_mtime
            dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
            return max(0.0, (now - dt).total_seconds())
        except Exception:
            return None

    return None


def _write_json_atomic(path: Path, data: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception as e:
        logger.warning(f"failed to write json: {path} | {e}")


def _append_jsonl_event(prefix: str, event: Dict[str, Any]) -> None:
    """Append a single JSON event line into .runtime/logs/<prefix>_YYYYMMDD.jsonl.

    Goal: persistent, human-auditable history of what the bot decided (or why it skipped).
    """

    try:
        ts = datetime.now(timezone.utc)
        ymd = ts.strftime("%Y%m%d")
        out_dir = Path(".runtime") / "logs"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{prefix}_{ymd}.jsonl"

        payload = dict(event or {})
        payload.setdefault("ts_utc", ts.strftime("%Y-%m-%dT%H:%M:%SZ"))

        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(payload, ensure_ascii=False))
            f.write("\n")
    except Exception as e:
        logger.warning(f"failed to append jsonl event: {e}")


def _decision_from_collage_symbol_result(sym_res: Dict[str, Any]) -> Dict[str, Any]:
    """Map collage vision per-symbol result to the tactical decision format."""

    action = str(sym_res.get("action") or "NO").strip().upper()
    direction = sym_res.get("direction")
    if direction is not None:
        direction = str(direction).strip().upper()
    if direction not in {"LONG", "SHORT"}:
        direction = None

    conf = sym_res.get("confidence_0_1")
    try:
        conf = float(conf) if conf is not None else 0.0
    except Exception:
        conf = 0.0
    conf = max(0.0, min(1.0, conf))

    entry_type = sym_res.get("entry_type")
    try:
        entry_type = str(entry_type or "market_now").strip().lower()
    except Exception:
        entry_type = "market_now"
    if entry_type not in {"market_now", "wait_for_price", "wait_for_zone"}:
        entry_type = "market_now"

    def _f(v: Any) -> Optional[float]:
        if v is None:
            return None
        try:
            return float(v)
        except Exception:
            return None

    # Prefer percent-based risk parameters for collage vision.
    sl_percent = _f(sym_res.get("sl_percent"))
    tp_percent = _f(sym_res.get("tp_percent"))
    # Backward/variant compatibility (in case the model returns alternate keys)
    if sl_percent is None:
        sl_percent = _f(sym_res.get("stop_loss_percent"))
    if tp_percent is None:
        tp_percent = _f(sym_res.get("take_profit_percent"))
    if tp_percent is None:
        tp_percent = _f(sym_res.get("take_profit_pct"))

    # Collage vision no longer uses absolute price levels.
    entry_price = None
    sl_price = None
    tp_price = None
    wait_for_price = None
    parsed_zone: List[float] = []

    note = str(sym_res.get("note") or "").strip()
    if len(note.split()) > 25:
        note = " ".join(note.split()[:25]) + "..."

    decision: Dict[str, Any] = {
        "decision": "GO" if action == "GO" else "NO",
        "confidence_score": conf,
        "reason": note,
        # Percent-based risk parameters (preferred)
        "sl_percent": sl_percent,
        "tp_percent": tp_percent,
        # Keep price fields empty so trade_planner uses percent-based path.
        "entry_price": entry_price,
        "sl_price": sl_price,
        "tp_price": tp_price,
        "entry_zone": parsed_zone,
        "wait_for_price": wait_for_price,
        # Execution hints
        "entry_type": (
            "market" if entry_type == "market_now" else ("wait_for_price" if entry_type == "wait_for_price" else "market")
        ),
        # planner compatibility
        "chosen_strategy": "trend_follow",
        "entry_hint": {"type": entry_type, "preferred_price_zone": parsed_zone},
    }

    # Basic GO validation: if key prices missing, downgrade to NO.
    if decision["decision"] == "GO":
        if direction is None or sl_percent is None or tp_percent is None:
            decision["decision"] = "NO"
            decision["reason"] = (decision["reason"] or "") + " (missing direction/sl_percent/tp_percent)"
        else:
            # If the model tried to output a waiting entry without targets, force market_now.
            if entry_type in {"wait_for_price", "wait_for_zone"}:
                decision["entry_type"] = "market"
                decision["entry_hint"] = {"type": "market_now", "preferred_price_zone": []}

    if direction is not None:
        decision["direction"] = direction

    return decision


def _process_symbol_collage(exchange, symbol: str, collage_decision: Dict[str, Any], collage_path: Path) -> None:
    tf = _timeframe_for_symbol(symbol)
    symbol_norm = symbol.split(":")[0]

    # Safety gating before spending execution work
    if _has_open_position(exchange, symbol_norm):
        logger.info(f"[{symbol}] open position exists – skip")
        if commentary_logger is not None:
            commentary_logger.info(f"[{symbol}] POMINIECIE: jest już otwarta pozycja")
        return
    if _has_pending_entry(symbol_norm):
        logger.info(f"[{symbol}] pending entry exists – skip")
        if commentary_logger is not None:
            commentary_logger.info(f"[{symbol}] POMINIECIE: jest już oczekujące wejście (pending)")
        return
    if ENABLE_LIVE_TRADING:
        if _count_open_positions(exchange) >= MAX_OPEN_TRADES:
            logger.warning(f"[{symbol}] max open trades reached ({MAX_OPEN_TRADES}) – skip")
            return

    chosen_direction = str(collage_decision.get("direction") or "").strip().upper() or None
    if chosen_direction not in {"LONG", "SHORT"}:
        chosen_direction = None

    if str(collage_decision.get("decision") or "").upper() != "GO":
        reason = (collage_decision.get("reason") or "").strip()
        conf = float(collage_decision.get("confidence_score") or 0.0)
        logger.info(f"[{symbol}] collage decision=NO | conf={conf:.2f} | reason={reason} – no trade")
        if commentary_logger is not None:
            commentary_logger.info(
                f"\n[{symbol}] DECYZJA AI (COLLAGE VISION): NO (brak wejscia)\n"
                f"- Kolaż: {collage_path}\n"
                f"- TF layout: 15m(left) + 5m(right)\n"
                f"- Kierunek: {chosen_direction}\n"
                f"- Pewnosc: {conf:.2f} | powod: {reason}\n"
            )
        return

    if chosen_direction is None:
        logger.info(f"[{symbol}] collage decision GO but missing direction – skip")
        return

    payload = build_tactical_payload(
        symbol_norm,
        chosen_direction,
        tf,
        skip_strategic_context=True,
        skip_bias_filter=True,
    )
    if payload is None:
        logger.info(f"[{symbol}] execution payload not built (missing candles) – skip")
        return

    trade_plan = build_trade_plan(payload, collage_decision)
    if trade_plan.get("status") != "ok":
        logger.warning(f"[{symbol}] trade_plan invalid: {trade_plan.get('reason')}")
        if commentary_logger is not None:
            commentary_logger.info(f"[{symbol}] PLAN ODRZUCONY: {trade_plan.get('reason')}")
        return

    # Mirror existing logging from the standard path
    try:
        logger.info(
            f"[{symbol}] plan | mode={trade_plan.get('entry_mode')} | entry={trade_plan.get('entry_price')} | "
            f"sl={trade_plan.get('sl_price')} ({float(trade_plan.get('sl_percent') or 0):.2f}%) | "
            f"tp={trade_plan.get('tp_price')} ({float(trade_plan.get('tp_percent') or 0):.2f}%) | "
            f"zone={trade_plan.get('entry_zone')} | wait_for={trade_plan.get('wait_for_price')} | "
            f"ttl={trade_plan.get('ttl_minutes')}m | chase={trade_plan.get('max_chase_pct')}% | "
            f"qty={trade_plan.get('qty')} | risk_usdt={trade_plan.get('risk_usdt')} | margin_usdt={trade_plan.get('margin_usdt')}"
        )
    except Exception:
        pass

    # Spec: after GO, entry can happen only after 5m Heiken Ashi confirmation.
    # Also, GO signal is valid for 60 minutes.
    try:
        trade_plan = dict(trade_plan)
        trade_plan["ttl_minutes"] = int(ENTRY_SIGNAL_TTL_MINUTES)
        trade_plan["ha_confirm_required"] = True
        trade_plan["ha_timeframe"] = "5m"
        trade_plan["ha_confirm_after_ts"] = int(time.time())
    except Exception:
        pass

    entry_mode = str(trade_plan.get("entry_mode") or "market_now")

    # If HA confirmation is required, we always queue (including market_now)
    # and let the entry watcher trigger execution.
    if bool(trade_plan.get("ha_confirm_required")):
        if entry_mode == "market_now":
            trade_plan = dict(trade_plan)
            trade_plan["entry_mode"] = "wait_for_ha"
            entry_mode = "wait_for_ha"

        ttl = trade_plan.get("ttl_minutes")
        if ttl is None:
            ttl = ENTRY_SIGNAL_TTL_MINUTES
        try:
            ttl = max(1, min(240, int(ttl)))
        except Exception:
            ttl = ENTRY_SIGNAL_TTL_MINUTES

        queued = enqueue_trade_plan(
            trade_plan=trade_plan,
            symbol=symbol_norm,
            direction=str(chosen_direction or ""),
            max_wait_minutes=ttl,
        )
        logger.info(
            f"[{symbol}] queued (HA confirm) | id={queued.get('id')} | mode={entry_mode} | ttl={ttl}m | "
            f"zone={trade_plan.get('entry_zone')} | wait_for={trade_plan.get('wait_for_price')}"
        )
        if commentary_logger is not None:
            commentary_logger.info(
                f"[{symbol}] GO -> KOLEJKA (HA 5m confirm) | id={queued.get('id')} | mode={entry_mode} | ttl={ttl}m"
            )
        return

    if entry_mode == "market_now":
        desired_entry = None
        try:
            desired_entry = float(trade_plan.get("entry_price") or 0.0)
        except Exception:
            desired_entry = None

        max_chase_pct = trade_plan.get("max_chase_pct")
        if max_chase_pct is None:
            try:
                max_chase_pct = float(os.getenv("AI_MAX_CHASE_PCT", "0.35"))
            except Exception:
                max_chase_pct = 0.35
        try:
            max_chase_pct = float(max_chase_pct)
        except Exception:
            max_chase_pct = 0.35

        bybit_sym = _to_bybit_linear_symbol(symbol_norm)
        last = _fetch_last_price(exchange, bybit_sym)

        if last is not None and desired_entry is not None and desired_entry > 0 and max_chase_pct > 0:
            delta_pct = abs(last - desired_entry) / desired_entry * 100.0
            if delta_pct <= max_chase_pct:
                trade_plan = _reprice_plan_for_market_entry(trade_plan, last)
            else:
                trade_plan = dict(trade_plan)
                trade_plan["entry_mode"] = "wait_for_price"
                trade_plan["wait_for_price"] = desired_entry
                entry_mode = "wait_for_price"

    if entry_mode in {"wait_for_zone", "wait_for_price"}:
        try:
            bybit_sym = _to_bybit_linear_symbol(symbol_norm)
            last = _fetch_last_price(exchange, bybit_sym)
            if last is not None and _trigger_condition_met(
                entry_mode=entry_mode,
                direction=str(chosen_direction or ""),
                entry_zone=trade_plan.get("entry_zone"),
                wait_for_price=trade_plan.get("wait_for_price"),
                last=float(last),
            ):
                try:
                    trade_plan = _reprice_plan_for_market_entry(trade_plan, float(last))
                except Exception:
                    pass

                result = send_order_from_plan(
                    symbol_ccxt=symbol_norm,
                    direction=str(chosen_direction or ""),
                    trade_plan=trade_plan,
                    dry_run=(not ENABLE_LIVE_TRADING),
                )
                logger.info(
                    f"[{symbol}] entry condition met NOW -> market execution | last={last} | result={result.get('status')}"
                )
                if commentary_logger is not None:
                    commentary_logger.info(
                        f"[{symbol}] WEJSCIE NATYCHMIAST (bylo {entry_mode}) | last={last} | {result}"
                    )
                return
        except Exception as e:
            logger.warning(f"[{symbol}] immediate entry check failed: {e}")

        ttl = trade_plan.get("ttl_minutes")
        if ttl is None:
            ttl = int(os.getenv("ENTRY_MAX_WAIT_MINUTES", "30"))
        try:
            ttl = max(1, min(240, int(ttl)))
        except Exception:
            ttl = 30
        queued = enqueue_trade_plan(
            trade_plan=trade_plan,
            symbol=symbol_norm,
            direction=str(chosen_direction or ""),
            max_wait_minutes=ttl,
        )
        logger.info(
            f"[{symbol}] queued entry | id={queued.get('id')} | mode={entry_mode} | zone={trade_plan.get('entry_zone')} | "
            f"wait_for={trade_plan.get('wait_for_price')} | ttl={ttl}m"
        )
        if commentary_logger is not None:
            commentary_logger.info(
                f"[{symbol}] GO, ale wejscie w kolejce ({entry_mode}) | id={queued.get('id')} | strefa={trade_plan.get('entry_zone')} | czekaj_na={trade_plan.get('wait_for_price')}"
            )
        return

    try:
        bybit_sym = _to_bybit_linear_symbol(symbol_norm)
        last = _fetch_last_price(exchange, bybit_sym)
        if last is not None:
            trade_plan = _reprice_plan_for_market_entry(trade_plan, last)
    except Exception:
        pass

    result = send_order_from_plan(
        symbol_ccxt=symbol_norm,
        direction=str(chosen_direction or ""),
        trade_plan=trade_plan,
        dry_run=(not ENABLE_LIVE_TRADING),
    )
    logger.info(f"[{symbol}] execution result: {result.get('status')} | {result}")
    if commentary_logger is not None:
        commentary_logger.info(
            f"[{symbol}] WYKONANIE: {result.get('status')} | live={ENABLE_LIVE_TRADING} | {result}"
        )


def _parse_symbols() -> List[str]:
    # Prefer dynamic slots produced by Gatekeeper.
    # This keeps Vision + trading aligned to the same TOP2 instruments.
    root = Path(__file__).resolve().parents[1]
    slots_path = root / "active_slots.json"
    if slots_path.exists():
        try:
            data = json.loads(slots_path.read_text(encoding="utf-8"))
        except Exception as e:
            # Safety: if slots file exists but is temporarily unreadable (mid-write/IO error),
            # do not fall back to defaults. Idle instead.
            logger.warning(f"active_slots.json unreadable -> idling (no fallback): {e}")
            return []

        slots = data.get("slots") if isinstance(data, dict) else None
        if not isinstance(slots, dict):
            logger.warning("active_slots.json invalid format -> idling (no fallback)")
            return []

        out: List[str] = []
        for k in ("A", "B"):
            slot = slots.get(k)
            if not isinstance(slot, dict):
                continue
            sym = slot.get("symbol")
            status = str(slot.get("status") or "").strip().upper()
            # Trade only ACTIVE slots. PENDING means we are waiting for fresh TV+briefs.
            if isinstance(sym, str) and sym.strip() and status == "ACTIVE":
                out.append(sym.strip())
        # If the slots file exists but none are ACTIVE, do NOT fall back to defaults.
        # This prevents trading on unrelated coins during a pending rotation.
        return out

    raw = os.getenv("AI_SYMBOLS", "")
    if not raw.strip():
        return DEFAULT_SYMBOLS
    out = []
    for part in raw.split(","):
        s = part.strip()
        if s:
            out.append(s)
    return out or DEFAULT_SYMBOLS


def _count_open_positions(exchange) -> int:
    try:
        if not hasattr(exchange, "fetch_positions"):
            return 0
        positions = exchange.fetch_positions()
    except Exception as e:
        logger.warning(f"Unable to fetch positions for max-open-trades check: {e}")
        return 0

    open_count = 0
    for p in positions or []:
        try:
            contracts = abs(float(p.get("contracts") or 0.0))
            if contracts <= 0:
                continue
            open_count += 1
        except Exception:
            continue
    return open_count


def _has_open_position(exchange, symbol_norm: str) -> bool:
    try:
        if not hasattr(exchange, "fetch_positions"):
            return False
        positions = exchange.fetch_positions([symbol_norm + ":USDT" if ":USDT" not in symbol_norm else symbol_norm])
    except Exception:
        return False

    for p in positions or []:
        try:
            contracts = abs(float(p.get("contracts") or 0.0))
            if contracts <= 0:
                continue
            sym = (p.get("symbol") or "").split(":")[0]
            if sym == symbol_norm.split(":")[0]:
                return True
        except Exception:
            continue
    return False


def _has_pending_entry(symbol_norm: str) -> bool:
    try:
        for it in list_pending() or []:
            sym = str(it.get("symbol") or "")
            if sym.split(":")[0] == symbol_norm.split(":")[0]:
                return True
    except Exception:
        return False
    return False


def _direction_from_bias(strategic_context: Dict[str, Any]) -> Optional[str]:
    tactical = strategic_context.get("tactical_perspective", {})
    bias = str(tactical.get("bias") or "NEUTRAL").strip().upper()
    if bias == "BULLISH":
        return "LONG"
    if bias == "BEARISH":
        return "SHORT"
    return None


def _direction_candidates(strategic_context: Dict[str, Any]) -> List[str]:
    """Return directions to try, ordered by current tactical bias."""
    tactical = strategic_context.get("tactical_perspective", {}) or {}
    bias = str(tactical.get("bias") or "NEUTRAL").strip().upper()

    if not AI_ALLOW_BOTH_DIRECTIONS:
        d = _direction_from_bias(strategic_context)
        return [d] if d else []

    if bias == "BEARISH":
        return ["SHORT", "LONG"]
    if bias == "BULLISH":
        return ["LONG", "SHORT"]
    return ["LONG", "SHORT"]


def _process_symbol(exchange, symbol: str) -> None:
    tf = _timeframe_for_symbol(symbol)
    symbol_norm = symbol.split(":")[0]
    strategic_context = get_combined_strategic_context(symbol_norm, tactical_timeframe=tf)
    if not strategic_context:
        logger.warning(f"[{symbol}] missing strategic context (screens/briefs) – skip")
        if commentary_logger is not None:
            commentary_logger.info(f"[{symbol}] BRAK KONTEKSTU: brak świeżych screenshotów / briefów.")
        return

    directions = _direction_candidates(strategic_context)
    if not directions:
        logger.info(f"[{symbol}] tactical bias NEUTRAL – skip")
        if commentary_logger is not None:
            tp = strategic_context.get("tactical_perspective", {}) or {}
            commentary_logger.info(
                f"[{symbol}] POMINIECIE: bias=NEUTRAL | pewnosc={tp.get('confidence')} | opis={tp.get('summary')}"
            )
        return

    # Safety gating before spending AI calls
    if _has_open_position(exchange, symbol_norm):
        logger.info(f"[{symbol}] open position exists – skip")
        if commentary_logger is not None:
            commentary_logger.info(f"[{symbol}] POMINIECIE: jest już otwarta pozycja")
        return
    if _has_pending_entry(symbol_norm):
        logger.info(f"[{symbol}] pending entry exists – skip")
        if commentary_logger is not None:
            commentary_logger.info(f"[{symbol}] POMINIECIE: jest już oczekujące wejście (pending)")
        return
    if ENABLE_LIVE_TRADING:
        if _count_open_positions(exchange) >= MAX_OPEN_TRADES:
            logger.warning(f"[{symbol}] max open trades reached ({MAX_OPEN_TRADES}) – skip")
            return

    chosen_direction: Optional[str] = None
    payload = None
    payload_direction = None
    decision = None

    # Try one (default) or both directions (optional) and take the first GO.
    last_non_go = None
    last_non_go_dir = None
    last_non_go_payload_dir = None
    for direction in directions:
        chosen_direction = direction

        cand_payload = build_tactical_payload(symbol_norm, direction, tf)
        if cand_payload is None:
            continue

        cand_payload_direction = None
        try:
            cand_payload_direction = ((cand_payload.get("signal") or {}).get("direction") or "").strip().upper() or None
        except Exception:
            cand_payload_direction = None

        cand_decision = call_tactical_ai(cand_payload)

        if str(cand_decision.get("decision", "")).upper() == "GO":
            payload = cand_payload
            payload_direction = cand_payload_direction
            decision = cand_decision
            break

        # Remember the last non-GO (for logging)
        last_non_go = cand_decision
        last_non_go_dir = direction
        last_non_go_payload_dir = cand_payload_direction

    if decision is None:
        # No GO found; use the last non-GO decision for logging (if any)
        if last_non_go is None:
            logger.info(f"[{symbol}] payload not built (missing data) – skip")
            if commentary_logger is not None:
                tp = strategic_context.get("tactical_perspective", {}) or {}
                t_bias = str(tp.get("bias") or "NEUTRAL").strip().upper()
                commentary_logger.info(
                    f"[{symbol}] POMINIECIE: nie zbudowano payloadu (brak danych / mismatch) | "
                    f"tactical_bias={t_bias} | tried={','.join(directions)}"
                )
            return

        decision = last_non_go
        chosen_direction = last_non_go_dir
        payload_direction = last_non_go_payload_dir

    # At this point, decision is set; payload is only guaranteed for GO.

    if str(decision.get("decision", "")).upper() != "GO":
        reason = (decision.get("reason") or "").strip()
        conf = decision.get("confidence_score", 0.0)
        logger.info(f"[{symbol}] decision={decision.get('decision')} | conf={conf:.2f} | reason={reason} – no trade")

        _append_jsonl_event(
            "decision_events",
            {
                "event": "tactical_decision",
                "decision_source": "tactical_ai",
                "symbol": str(symbol_norm),
                "timeframe": str(tf),
                "decision": str(decision.get("decision") or "").upper(),
                "direction_from_bias": chosen_direction,
                "payload_direction": payload_direction,
                "confidence": float(conf) if conf is not None else 0.0,
                "reason": reason,
            },
        )

        if commentary_logger is not None:
            dp = strategic_context.get("daily_perspective", {}) or {}
            tp = strategic_context.get("tactical_perspective", {}) or {}
            t_bias = str(tp.get("bias") or "NEUTRAL").strip().upper()
            t_tf = str(strategic_context.get("tactical_timeframe") or tf)
            dfile = strategic_context.get("daily_screenshot_file")
            tfile = strategic_context.get("tactical_screenshot_file")
            commentary_logger.info(
                f"\n[{symbol}] DECYZJA AI: {str(decision.get('decision')).upper()} (brak wejscia)\n"
                f"- Bias {t_tf} (tactical): {t_bias} => preferowany_kierunek_z_biasu={chosen_direction}\n"
                f"- Kierunek w payloadzie (dla AI): {payload_direction}\n"
                f"- Screenshoty: daily={dfile} | tactical({t_tf})={tfile}\n"
                f"- Daily: bias={dp.get('bias')} pewnosc={dp.get('confidence')} trend={dp.get('trend')} | {dp.get('summary')}\n"
                f"- {t_tf}:  bias={tp.get('bias')} pewnosc={tp.get('confidence')} setup={((tp.get('entry_setup') or {}).get('type'))} | {tp.get('summary')}\n"
                f"- Tactical: pewnosc={conf:.2f} powod={reason}\n"
            )
        return

    # GO path: log the same diagnostics to avoid confusion between bias vs. action.
    if commentary_logger is not None:
        dp = strategic_context.get("daily_perspective", {}) or {}
        tp = strategic_context.get("tactical_perspective", {}) or {}
        t_bias = str(tp.get("bias") or "NEUTRAL").strip().upper()
        t_tf = str(strategic_context.get("tactical_timeframe") or tf)
        dfile = strategic_context.get("daily_screenshot_file")
        tfile = strategic_context.get("tactical_screenshot_file")
        reason = (decision.get("reason") or "").strip()
        conf = decision.get("confidence_score", 0.0)
        commentary_logger.info(
            f"\n[{symbol}] DECYZJA AI: GO (proba wejscia)\n"
            f"- Bias {t_tf} (tactical): {t_bias} => preferowany_kierunek_z_biasu={chosen_direction}\n"
            f"- Kierunek w payloadzie (dla AI): {payload_direction}\n"
            f"- Screenshoty: daily={dfile} | tactical({t_tf})={tfile}\n"
            f"- Daily: bias={dp.get('bias')} pewnosc={dp.get('confidence')} trend={dp.get('trend')} | {dp.get('summary')}\n"
            f"- {t_tf}:  bias={tp.get('bias')} pewnosc={tp.get('confidence')} setup={((tp.get('entry_setup') or {}).get('type'))} | {tp.get('summary')}\n"
            f"- Tactical: pewnosc={conf:.2f} powod={reason}\n"
        )

    if payload is None:
        logger.error(f"[{symbol}] internal error: GO decision but payload missing")
        return

    trade_plan = build_trade_plan(payload, decision)
    if trade_plan.get("status") != "ok":
        logger.warning(f"[{symbol}] trade_plan invalid: {trade_plan.get('reason')}")
        if commentary_logger is not None:
            commentary_logger.info(f"[{symbol}] PLAN ODRZUCONY: {trade_plan.get('reason')}")
        return

    try:
        _append_jsonl_event(
            "decision_events",
            {
                "event": "tactical_go_plan",
                "decision_source": "tactical_ai",
                "symbol": str(symbol_norm),
                "timeframe": str(tf),
                "direction": str(trade_plan.get("direction") or chosen_direction or "").upper(),
                "entry_mode": trade_plan.get("entry_mode"),
                "entry_zone": trade_plan.get("entry_zone"),
                "wait_for_price": trade_plan.get("wait_for_price"),
                "sl_percent": trade_plan.get("sl_percent"),
                "tp_percent": trade_plan.get("tp_percent"),
                "risk_usdt": trade_plan.get("risk_usdt"),
                "leverage": trade_plan.get("leverage"),
                "live_trading": bool(ENABLE_LIVE_TRADING),
            },
        )
    except Exception:
        pass

    # Log a compact, explicit summary of the actionable plan (helps debug GO→queue→order flow).
    try:
        logger.info(
            f"[{symbol}] plan | mode={trade_plan.get('entry_mode')} | entry={trade_plan.get('entry_price')} | "
            f"sl={trade_plan.get('sl_price')} ({float(trade_plan.get('sl_percent') or 0):.2f}%) | "
            f"tp={trade_plan.get('tp_price')} ({float(trade_plan.get('tp_percent') or 0):.2f}%) | "
            f"zone={trade_plan.get('entry_zone')} | wait_for={trade_plan.get('wait_for_price')} | "
            f"ttl={trade_plan.get('ttl_minutes')}m | chase={trade_plan.get('max_chase_pct')}% | "
            f"qty={trade_plan.get('qty')} | risk_usdt={trade_plan.get('risk_usdt')} | margin_usdt={trade_plan.get('margin_usdt')}"
        )
    except Exception:
        pass

    entry_mode = str(trade_plan.get("entry_mode") or "market_now")

    # If this is a market entry, optionally allow a small chase; otherwise convert to waiting entry.
    if entry_mode == "market_now":
        desired_entry = None
        try:
            desired_entry = float(trade_plan.get("entry_price") or 0.0)
        except Exception:
            desired_entry = None

        max_chase_pct = trade_plan.get("max_chase_pct")
        if max_chase_pct is None:
            try:
                max_chase_pct = float(os.getenv("AI_MAX_CHASE_PCT", "0.35"))
            except Exception:
                max_chase_pct = 0.35
        try:
            max_chase_pct = float(max_chase_pct)
        except Exception:
            max_chase_pct = 0.35

        # Fetch current price and align the plan to the actual market fill.
        bybit_sym = _to_bybit_linear_symbol(symbol_norm)
        last = _fetch_last_price(exchange, bybit_sym)

        if last is not None and desired_entry is not None and desired_entry > 0 and max_chase_pct > 0:
            delta_pct = abs(last - desired_entry) / desired_entry * 100.0
            if delta_pct <= max_chase_pct:
                trade_plan = _reprice_plan_for_market_entry(trade_plan, last)
            else:
                # Too far to chase: queue as wait_for_price instead of skipping the setup.
                trade_plan = dict(trade_plan)
                trade_plan["entry_mode"] = "wait_for_price"
                trade_plan["wait_for_price"] = desired_entry
                entry_mode = "wait_for_price"
    if entry_mode in {"wait_for_zone", "wait_for_price"}:
        # If the current price already meets the waiting condition, execute immediately.
        # This prevents missing entries due to capture/poll timing gaps.
        try:
            bybit_sym = _to_bybit_linear_symbol(symbol_norm)
            last = _fetch_last_price(exchange, bybit_sym)
            if last is not None and _trigger_condition_met(
                entry_mode=entry_mode,
                direction=str(chosen_direction or ""),
                entry_zone=trade_plan.get("entry_zone"),
                wait_for_price=trade_plan.get("wait_for_price"),
                last=float(last),
            ):
                try:
                    trade_plan = _reprice_plan_for_market_entry(trade_plan, float(last))
                except Exception:
                    pass

                result = send_order_from_plan(
                    symbol_ccxt=symbol_norm,
                    direction=str(chosen_direction or ""),
                    trade_plan=trade_plan,
                    dry_run=(not ENABLE_LIVE_TRADING),
                )
                logger.info(
                    f"[{symbol}] entry condition met NOW -> market execution | last={last} | result={result.get('status')}"
                )
                if commentary_logger is not None:
                    commentary_logger.info(
                        f"[{symbol}] WEJSCIE NATYCHMIAST (bylo {entry_mode}) | last={last} | {result}"
                    )
                return
        except Exception as e:
            logger.warning(f"[{symbol}] immediate entry check failed: {e}")

        ttl = trade_plan.get("ttl_minutes")
        if ttl is None:
            ttl = int(os.getenv("ENTRY_MAX_WAIT_MINUTES", "30"))
        try:
            ttl = max(1, min(240, int(ttl)))
        except Exception:
            ttl = 30
        queued = enqueue_trade_plan(
            trade_plan=trade_plan,
            symbol=symbol_norm,
            direction=str(chosen_direction or ""),
            max_wait_minutes=ttl,
        )
        logger.info(
            f"[{symbol}] queued entry | id={queued.get('id')} | mode={entry_mode} | zone={trade_plan.get('entry_zone')} | "
            f"wait_for={trade_plan.get('wait_for_price')} | ttl={ttl}m"
        )
        if commentary_logger is not None:
            commentary_logger.info(
                f"[{symbol}] GO, ale wejscie w kolejce ({entry_mode}) | id={queued.get('id')} | strefa={trade_plan.get('entry_zone')} | czekaj_na={trade_plan.get('wait_for_price')}"
            )
        return

    # Ensure market execution plan matches latest price if we have it.
    try:
        bybit_sym = _to_bybit_linear_symbol(symbol_norm)
        last = _fetch_last_price(exchange, bybit_sym)
        if last is not None:
            trade_plan = _reprice_plan_for_market_entry(trade_plan, last)
    except Exception:
        pass

    result = send_order_from_plan(
        symbol_ccxt=symbol_norm,
        direction=str(chosen_direction or ""),
        trade_plan=trade_plan,
        dry_run=(not ENABLE_LIVE_TRADING),
    )
    logger.info(f"[{symbol}] execution result: {result.get('status')} | {result}")
    if commentary_logger is not None:
        commentary_logger.info(
            f"[{symbol}] WYKONANIE: {result.get('status')} | live={ENABLE_LIVE_TRADING} | {result}"
        )


def main():
    interval = max(10, int(INTERVAL_SECONDS))

    logger.info(
        f"AI-only loop start | live={ENABLE_LIVE_TRADING} | tf_default={AI_TIMEFRAME} | tf_overrides={AI_TIMEFRAME_OVERRIDES} | symbols=ACTIVE slots from active_slots.json (no fallback) | interval={interval}s"
    )

    exchange = create_bybit_client()

    i = 0
    while True:
        i += 1
        symbols = _parse_symbols()

        if AI_DECISION_SOURCE == "collage_vision":
            if len(symbols) != 2:
                logger.warning(
                    f"collage_vision expects exactly 2 ACTIVE symbols (2x2 collage). Got {len(symbols)}: {symbols} – skipping iteration"
                )
            else:
                # Spec: if both slots already have open positions, do not spend a Vision call.
                if ENABLE_LIVE_TRADING:
                    try:
                        open_count = _count_open_positions(exchange)
                    except Exception:
                        open_count = 0
                    if open_count >= MAX_OPEN_TRADES:
                        logger.warning(
                            f"collage_vision: max open trades reached ({open_count}/{MAX_OPEN_TRADES}) – skipping vision call"
                        )
                        _append_jsonl_event(
                            "vision_events",
                            {
                                "event": "vision_skip_max_open_trades",
                                "open_positions": int(open_count),
                                "max_open_trades": int(MAX_OPEN_TRADES),
                                "active_symbols": list(symbols or []),
                            },
                        )
                        time.sleep(interval)
                        continue

                collage_path = _load_collage_path_from_tv_state()
                if collage_path is None:
                    logger.warning("collage_vision: missing ai_tv_screen.json or collage file – skipping iteration")
                    _mark_collage_refresh_required("missing_collage", symbols, None)
                    _append_jsonl_event(
                        "vision_events",
                        {
                            "event": "vision_skip_missing_collage",
                            "expected_symbols": list(symbols or []),
                        },
                    )
                else:
                    if not _is_collage_image(collage_path):
                        logger.warning(
                            f"collage_vision: ai_tv_screen.json points to non-collage image: {collage_path} – skipping iteration"
                        )
                        if commentary_logger is not None:
                            commentary_logger.info(
                                f"[COLLAGE] ERROR: ai_tv_screen.json wskazuje nie-kolaż: {collage_path} (oczekuję TV_COLLAGE*)"
                            )
                        _mark_collage_refresh_required("non_collage_image", symbols, collage_path)
                        _append_jsonl_event(
                            "vision_events",
                            {
                                "event": "vision_skip_non_collage_image",
                                "expected_symbols": list(symbols or []),
                                "collage_path": str(collage_path),
                            },
                        )
                        collage_path = None

                    if AI_COLLAGE_MAX_AGE_SECONDS and AI_COLLAGE_MAX_AGE_SECONDS > 0:
                        age = _collage_age_seconds()
                        if age is not None and age > float(AI_COLLAGE_MAX_AGE_SECONDS):
                            logger.warning(
                                f"collage_vision: stale collage detected (age={age:.1f}s > {AI_COLLAGE_MAX_AGE_SECONDS}s) – skipping iteration"
                            )
                            if commentary_logger is not None:
                                commentary_logger.info(
                                    f"[COLLAGE] POMINIECIE: stary kolaż (age={age:.1f}s > {AI_COLLAGE_MAX_AGE_SECONDS}s) | {collage_path}"
                                )
                            _mark_collage_refresh_required(f"stale_collage_age_{age:.1f}s", symbols, collage_path)
                            _append_jsonl_event(
                                "vision_events",
                                {
                                    "event": "vision_skip_stale_collage",
                                    "expected_symbols": list(symbols or []),
                                    "collage_path": str(collage_path),
                                    "collage_age_s": float(age),
                                    "max_age_s": int(AI_COLLAGE_MAX_AGE_SECONDS),
                                },
                            )
                            collage_path = None

                if collage_path is not None:
                    try:
                        # One Vision call for the whole collage (2 symbols).
                        vision_raw = call_collage_vision_decisions(collage_path, symbols, timeframes=["15m", "5m"])

                        # Append-only audit log for later analysis (no raw image, no huge payload).
                        try:
                            _append_jsonl_event(
                                "vision_events",
                                {
                                    "event": "vision_call_ok",
                                    "decision_source": "collage_vision",
                                    "collage_path": str(collage_path),
                                    "collage_age_s": _collage_age_seconds(),
                                    "active_symbols": list(symbols or []),
                                    "vision_timestamp_utc": (vision_raw or {}).get("timestamp_utc"),
                                    "vision_layout": (vision_raw or {}).get("layout"),
                                },
                            )
                        except Exception:
                            pass

                        # Persist the raw Vision output for audit/debug (single rotating 'last' file).
                        try:
                            _write_json_atomic(
                                Path(".runtime") / "vision_collage_last.json",
                                {
                                    "collage_path": str(collage_path),
                                    "active_symbols": symbols,
                                    "vision_raw": vision_raw,
                                },
                            )
                        except Exception:
                            pass

                        sym_map = (vision_raw or {}).get("symbols") or {}

                        expected_keys = [_symbol_key(s) for s in symbols]
                        decisions_by_symbol_norm: Dict[str, Dict[str, Any]] = {}

                        # Hard anti-mixing validation: ensure the model output matches the expected 2x2 layout.
                        # If not, force decisions=NO and skip planner/execution for this iteration.
                        valid = True
                        try:
                            layout = (vision_raw or {}).get("layout") or {}
                            rows = layout.get("rows")
                            cols = layout.get("cols")

                            norm_rows = [_norm_key_like_model(x) for x in (rows or [])] if isinstance(rows, list) else []
                            norm_cols = [str(x or "").strip().lower() for x in (cols or [])] if isinstance(cols, list) else []

                            if norm_cols != ["15m", "5m"]:
                                valid = False

                            # Model rows are expected to match our requested order (top/bottom).
                            if norm_rows and norm_rows != expected_keys:
                                valid = False

                            if not isinstance(sym_map, dict):
                                valid = False
                            else:
                                norm_out_keys = {_norm_key_like_model(k) for k in sym_map.keys()}
                                # Allow only the expected two keys (after normalization).
                                if norm_out_keys != set(expected_keys):
                                    valid = False
                        except Exception:
                            valid = False

                        if not valid:
                            logger.warning(
                                f"collage_vision output mismatch – expected={expected_keys} | got_keys="
                                f"{list(sym_map.keys()) if isinstance(sym_map, dict) else type(sym_map)} | collage={collage_path}"
                            )
                            if commentary_logger is not None:
                                commentary_logger.info(
                                    f"[COLLAGE] ERROR: mismatch outputu Vision vs sloty. Oczekiwane={expected_keys} | kolaż={collage_path}"
                                )

                            _mark_collage_refresh_required("vision_output_mismatch", symbols, collage_path)

                            for sym in symbols:
                                decisions_by_symbol_norm[sym.split(":")[0]] = {
                                    "decision": "NO",
                                    "confidence_score": 0.0,
                                    "reason": "collage vision output mismatch (anti-mixing)",
                                }

                            _append_jsonl_event(
                                "vision_events",
                                {
                                    "event": "vision_output_mismatch_forced_no",
                                    "collage_path": str(collage_path),
                                    "expected_keys": list(expected_keys),
                                    "model_symbol_keys": list(sym_map.keys()) if isinstance(sym_map, dict) else None,
                                    "decisions": decisions_by_symbol_norm,
                                },
                            )

                            # Still log which collage was used for audit, then skip execution.
                            if commentary_logger is not None:
                                commentary_logger.info(
                                    f"[COLLAGE] decyzje wymuszone: NO dla obu symboli (anti-mixing guard)"
                                )

                            # Skip planner/execution entirely.
                            time.sleep(interval)
                            continue

                        # Soft guard: if model output contains unknown symbol keys, log it (anti-mixing signal).
                        try:
                            if isinstance(sym_map, dict):
                                extra = [k for k in sym_map.keys() if k not in expected_keys]
                                if extra:
                                    logger.warning(f"collage_vision returned unexpected symbol keys: {extra}")
                        except Exception:
                            pass

                        for idx, sym in enumerate(symbols):
                            k = expected_keys[idx]
                            sym_res = None
                            if isinstance(sym_map, dict):
                                sym_res = sym_map.get(k)
                                if sym_res is None:
                                    sym_res = sym_map.get(k + ".P")
                                if sym_res is None:
                                    # Tolerate minor key variants like "XRPUSDT.P" -> "XRPUSDT".
                                    try:
                                        want = str(k).upper()
                                        want2 = want + "P"
                                        for mk, mv in sym_map.items():
                                            nk = "".join(ch for ch in str(mk).upper() if ch.isalnum())
                                            if nk == want or nk == want2:
                                                sym_res = mv
                                                break
                                    except Exception:
                                        sym_res = None
                            if not isinstance(sym_res, dict):
                                # Missing/invalid output for this symbol => force NO
                                decisions_by_symbol_norm[sym.split(":")[0]] = {
                                    "decision": "NO",
                                    "confidence_score": 0.0,
                                    "reason": "collage vision missing symbol output",
                                }
                                continue
                            decisions_by_symbol_norm[sym.split(":")[0]] = _decision_from_collage_symbol_result(sym_res)

                        _append_jsonl_event(
                            "vision_events",
                            {
                                "event": "vision_decisions",
                                "collage_path": str(collage_path),
                                "active_symbols": list(symbols or []),
                                "expected_keys": list(expected_keys),
                                "decisions": decisions_by_symbol_norm,
                            },
                        )

                        if commentary_logger is not None:
                            commentary_logger.info(
                                f"\n[COLLAGE] użyty kolaż: {collage_path}\n"
                                f"[COLLAGE] rows={expected_keys} | cols=['15m','5m']\n"
                            )

                        if AI_COLLAGE_DECISIONS_ONLY:
                            # Log decisions only (no planner, no queue, no orders) for safe validation.
                            logger.info("collage_vision: AI_COLLAGE_DECISIONS_ONLY=1 -> skipping planner/execution")
                            if commentary_logger is not None:
                                for sym in symbols:
                                    sym_norm = sym.split(":")[0]
                                    d = decisions_by_symbol_norm.get(sym_norm, {}) or {}
                                    commentary_logger.info(
                                        f"[{sym}] COLLAGE_DECISION_ONLY | decision={d.get('decision')} | "
                                        f"dir={d.get('direction')} | conf={float(d.get('confidence_score') or 0.0):.2f} | "
                                        f"sl%={d.get('sl_percent')} | tp%={d.get('tp_percent')} | "
                                        f"zone={d.get('entry_zone')} | wait_for={d.get('wait_for_price')} | reason={d.get('reason')}"
                                    )
                        else:
                            for sym in symbols:
                                try:
                                    sym_norm = sym.split(":")[0]
                                    _process_symbol_collage(exchange, sym, decisions_by_symbol_norm.get(sym_norm, {}), collage_path)
                                except Exception as e:
                                    logger.error(f"[{sym}] processing error (collage_vision): {e}", exc_info=True)

                    except Exception as e:
                        logger.error(f"collage_vision: vision call failed: {e}", exc_info=True)
                        _append_jsonl_event(
                            "vision_events",
                            {
                                "event": "vision_call_error",
                                "collage_path": str(collage_path) if collage_path is not None else None,
                                "active_symbols": list(symbols or []),
                                "error": str(e),
                            },
                        )
        else:
            for sym in symbols:
                try:
                    _process_symbol(exchange, sym)
                except Exception as e:
                    logger.error(f"[{sym}] processing error: {e}", exc_info=True)

        if i % 10 == 0:
            logger.info("AI-only loop heartbeat")

        if MAX_ITERATIONS > 0 and i >= MAX_ITERATIONS:
            logger.info(f"AI-only loop exiting after max iterations: {MAX_ITERATIONS}")
            return
        time.sleep(interval)


if __name__ == "__main__":
    main()
