# tv_webhook.py

import json
import logging
import os
import re
import threading
import uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from flask import Flask, jsonify, request

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("webhook")

_WEBHOOK_LOCK_FH = None
_WEBHOOK_MUTEX_HANDLE = None


def _acquire_single_instance_lock(lock_name: str) -> bool:
    """Ensure only one tv_webhook process is running."""
    global _WEBHOOK_LOCK_FH
    global _WEBHOOK_MUTEX_HANDLE
    try:
        if os.name == "nt":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            CreateMutexW = kernel32.CreateMutexW
            CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            CreateMutexW.restype = ctypes.c_void_p

            CloseHandle = kernel32.CloseHandle
            CloseHandle.argtypes = [ctypes.c_void_p]
            CloseHandle.restype = ctypes.c_bool

            name = "Local\\TRADINGBOT_TV_WEBHOOK_LOCK"
            handle = CreateMutexW(None, True, name)
            if not handle:
                return False
            already_exists = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
            if already_exists:
                try:
                    CloseHandle(handle)
                except Exception:
                    pass
                return False
            _WEBHOOK_MUTEX_HANDLE = handle
            return True

        # Non-Windows fallback: file lock
        bot_dir = Path(__file__).resolve().parent
        logs_dir = bot_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        lock_path = logs_dir / lock_name

        fh = open(lock_path, "a+", encoding="utf-8")
        import fcntl  # type: ignore

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write(f"pid={os.getpid()} start={datetime.utcnow().isoformat()}Z\n")
        fh.flush()
        _WEBHOOK_LOCK_FH = fh
        return True
    except Exception:
        try:
            if _WEBHOOK_LOCK_FH:
                _WEBHOOK_LOCK_FH.close()
        except Exception:
            pass
        _WEBHOOK_LOCK_FH = None
        _WEBHOOK_MUTEX_HANDLE = None
        return False

from utils.normalization import normalize_symbol, normalize_timeframe
from tactical_executor import build_tactical_payload
from ai_call_tactical import call_tactical_ai
from trade_planner import build_trade_plan
from bybit_trade_executor import send_order_from_plan
from delay_followup_manager import run_delay_followup
from account_info import create_bybit_client
from pending_entry_queue import enqueue_trade_plan

# New: Heikin-Ashi alignment strategy driven by TradingView webhooks
from tv_ha_aligned_trader import handle_tv_ha_webhook


app = Flask(__name__)

# 🔧 Przełącznik:
# True  → realne zlecenia na Bybit
# False → test/dry-run (bez wysyłania)
# Sterowanie przez env var: ENABLE_LIVE_TRADING=1
ENABLE_LIVE_TRADING = str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip() in {"1", "true", "True", "YES", "yes"}

# If enabled, webhook is disabled to avoid mixing old trigger logic with AI-only screenshot trading.
AI_ONLY_MODE = str(os.getenv("AI_ONLY_MODE", "0")).strip() in {"1", "true", "True", "YES", "yes"}

# 🔑 Optional shared secret for webhook verification (set WEBHOOK_SECRET env or edit here)
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "changeme")

# ⏱️ Response mode:
# - WEBHOOK_ASYNC=1 (default): accept quickly, process in background (TradingView-friendly)
# - WEBHOOK_ASYNC=0: process synchronously and return full decision/plan in response
WEBHOOK_ASYNC = str(os.getenv("WEBHOOK_ASYNC", "1")).strip() in {"1", "true", "True", "YES", "yes"}
WEBHOOK_WORKERS = int(os.getenv("WEBHOOK_WORKERS", "2"))
_EXECUTOR = ThreadPoolExecutor(max_workers=max(1, WEBHOOK_WORKERS))
_METRICS_LOCK = threading.Lock()

# 📊 Metrics: webhook event counters with stale data tracking
METRICS = {
    "webhooks_received": 0,
    "webhooks_ignored_1m": 0,
    "webhooks_ignored_stale_data": 0,
    "webhooks_ignored_invalid_symbol": 0,
    "webhooks_ignored_unsupported_symbol": 0,
    "webhooks_invalid_secret": 0,
    "webhooks_processed": 0,
    "trades_attempted": 0,
    "trades_successful": 0,
    "trades_failed": 0,
    "stale_data_events": [],  # Track detailed stale data events
}


def _parse_tradingview_payload() -> Tuple[Optional[Dict[str, Any]], str, str]:
    """Parse TradingView webhook body.

    TradingView can send either application/json OR text/plain where the body is
    multiple lines like:
      "symbol": "BTCUSDT",
      "timeframe": "15",
      "direction": "buy",
    (without wrapping braces).

    Returns: (data, mode, error)
      - data: dict when parsed, else None
      - mode: one of json|kv_lines|raw_json_substring|none
      - error: empty string on success
    """

    # 1) Normal JSON path
    try:
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            return data, "json", ""
    except Exception:
        pass

    raw = request.get_data(as_text=True) or ""
    raw = raw.lstrip("\ufeff").strip()
    if not raw:
        return None, "none", "empty body"

    # 2) Try full raw JSON (if caller sent braces but wrong content-type)
    try:
        j = json.loads(raw)
        if isinstance(j, dict):
            return j, "json", ""
    except Exception:
        pass

    # 3) Try extracting a JSON object substring
    try:
        start = raw.find("{")
        end = raw.rfind("}")
        if 0 <= start < end:
            j = json.loads(raw[start : end + 1])
            if isinstance(j, dict):
                return j, "raw_json_substring", ""
    except Exception:
        pass

    # 4) Parse KV lines that look like JSON members (no surrounding braces)
    lines: list[str] = []
    for ln in raw.splitlines():
        s = (ln or "").strip()
        if not s:
            continue
        # Common TV placeholder accidentally included in Alert Message
        if s.startswith("{{") and s.endswith("}}"):
            continue
        if s in {"{", "}"}:
            continue
        if s.startswith("//") or s.startswith("#"):
            continue
        # Strip trailing commas (TradingView often sends each line with a comma)
        if s.endswith(","):
            s = s[:-1].rstrip()
        lines.append(s)

    if not lines:
        return None, "none", "no parsable lines"

    candidate = "{" + ",".join(lines) + "}"
    # Clean up a potential dangling comma before closing brace
    candidate = re.sub(r",\s*}", "}", candidate)
    candidate = re.sub(r"{\s*,", "{", candidate)

    try:
        j = json.loads(candidate)
        if isinstance(j, dict):
            return j, "kv_lines", ""
    except Exception as e:
        return None, "kv_lines", f"failed to parse kv_lines as json: {e}"

    return None, "none", "unrecognized payload"


def _metric_inc(key: str, delta: int = 1) -> None:
    with _METRICS_LOCK:
        METRICS[key] = int(METRICS.get(key, 0)) + delta

# 📋 Supported symbols
SUPPORTED_SYMBOLS = {
    "BTC/USDT",
    "ETH/USDT",
    "DOGE/USDT",
    "SUI/USDT",
}


def _count_open_positions(max_symbols: Optional[set] = None) -> int:
    """Count open Bybit USDT-perp positions (best-effort)."""
    try:
        ex = create_bybit_client()
        if not hasattr(ex, "fetch_positions"):
            return 0
        positions = ex.fetch_positions()
    except Exception as e:
        logger.warning(f"Unable to fetch positions for max-open-trades check: {e}")
        return 0

    open_count = 0
    for p in positions or []:
        try:
            contracts = abs(float(p.get("contracts") or 0.0))
            if contracts <= 0:
                continue
            sym = p.get("symbol") or ""
            sym_norm = sym.split(":")[0]  # BTC/USDT:USDT -> BTC/USDT
            if max_symbols and sym_norm not in max_symbols:
                continue
            open_count += 1
        except Exception:
            continue
    return open_count


def log_metrics():
    """Log current metrics with stale data summary."""
    with _METRICS_LOCK:
        stale_count = METRICS["webhooks_ignored_stale_data"]
        stale_events = list(METRICS["stale_data_events"])

    stale_symbols = {}
    for event in stale_events:
        sym = event.get("symbol", "UNKNOWN")
        stale_symbols[sym] = stale_symbols.get(sym, 0) + 1
    
    stale_summary = ", ".join([f"{sym}:{cnt}" for sym, cnt in stale_symbols.items()]) if stale_symbols else "none"
    
    logger.info(
        f"[METRICS] received={METRICS['webhooks_received']} | "
        f"processed={METRICS['webhooks_processed']} | "
        f"ignored_1m={METRICS['webhooks_ignored_1m']} | "
        f"ignored_stale={stale_count} (by symbol: {stale_summary}) | "
        f"ignored_invalid_symbol={METRICS['webhooks_ignored_invalid_symbol']} | "
        f"ignored_unsupported={METRICS['webhooks_ignored_unsupported_symbol']} | "
        f"invalid_secret={METRICS['webhooks_invalid_secret']} | "
        f"trades_attempted={METRICS['trades_attempted']} | "
        f"trades_successful={METRICS['trades_successful']} | "
        f"trades_failed={METRICS['trades_failed']}"
    )


def _check_secret(data: dict) -> bool:
    """Validate webhook shared secret if configured."""
    if not WEBHOOK_SECRET or WEBHOOK_SECRET.lower() == "none":
        return True  # Secret disabled
    # If WEBHOOK_SECRET is empty or left as the default placeholder, treat secret checking as disabled.
    # This is useful for initial TradingView payload debugging.
    if str(WEBHOOK_SECRET or "").strip() in {"", "changeme"}:
        return True

    supplied = data.get("secret") or request.args.get("secret")
    if supplied != WEBHOOK_SECRET:
        _metric_inc("webhooks_invalid_secret")
        logger.warning("Invalid webhook secret provided")
        return False
    return True


# =========================================================
#   DEBUG WEBHOOK: Echo payload from TradingView
#   Use this to inspect what TradingView actually sends.
#   Never places orders.
# =========================================================


@app.route("/tv-debug-webhook", methods=["POST"])
def tv_debug_webhook():
    if AI_ONLY_MODE:
        _metric_inc("webhooks_received")
        return jsonify({
            "status": "ignored",
            "reason": "AI_ONLY_MODE enabled (webhook disabled)",
        }), 200

    _metric_inc("webhooks_received")

    raw_body = request.data.decode("utf-8", errors="ignore")
    logger.info(f"[TV_DEBUG] Raw body (first 1000 chars): {raw_body[:1000]}")

    data, parse_mode, parse_error = _parse_tradingview_payload()

    # Optional secret validation (disabled when WEBHOOK_SECRET is empty or 'changeme').
    if isinstance(data, dict) and not _check_secret(data):
        return jsonify({"status": "ignored", "reason": "invalid_secret"}), 401

    resp = {
        "status": "ok",
        "remote_addr": request.remote_addr,
        "content_type": request.content_type,
        "headers": {
            "User-Agent": request.headers.get("User-Agent"),
            "X-Forwarded-For": request.headers.get("X-Forwarded-For"),
            "X-Forwarded-Proto": request.headers.get("X-Forwarded-Proto"),
        },
        "raw": raw_body,
        "parsed": data,
        "parse_mode": parse_mode,
        "parse_error": parse_error,
        "received_at": datetime.now().isoformat(),
    }

    logger.info(
        f"[TV_DEBUG] parse_mode={parse_mode} parsed_keys={list(data.keys()) if isinstance(data, dict) else type(data).__name__}"
    )
    _metric_inc("webhooks_processed")
    return jsonify(resp), 200


def record_stale_event(symbol: str, reason: str = "stale_candles"):
    """Record stale data event with timestamp and symbol for analysis."""
    import time
    event = {
        "timestamp": time.time(),
        "timestamp_readable": datetime.now().isoformat(),
        "symbol": symbol,
        "reason": reason,
    }
    with _METRICS_LOCK:
        METRICS["stale_data_events"].append(event)
        if len(METRICS["stale_data_events"]) > 100:
            METRICS["stale_data_events"] = METRICS["stale_data_events"][-100:]
    
    logger.debug(f"[STALE_EVENT] {symbol} at {event['timestamp_readable']} — {reason}")

# =========================================================
#   GŁÓWNY WEBHOOK OD TRADINGVIEW
# =========================================================

@app.route("/tv-webhook", methods=["POST"])
def tv_webhook():
    if AI_ONLY_MODE:
        _metric_inc("webhooks_received")
        return jsonify({
            "status": "ignored",
            "reason": "AI_ONLY_MODE enabled (webhook disabled)",
        }), 200

    _metric_inc("webhooks_received")
    
    # 1. Surowe body (log)
    raw_body = request.data.decode("utf-8", errors="ignore")
    logger.info(f"Received raw webhook body: {raw_body[:200]}...")

    # 2. Parsowanie JSON-a
    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({"status": "error", "message": "Invalid JSON"}), 400

    # 3. Walidacja sekretu
    if not _check_secret(data):
        return jsonify({"status": "ignored", "reason": "invalid_secret"}), 401

    # Optional gating: if caller provides an explicit event type, accept only entry.
    event_raw = data.get("event")
    if event_raw is not None:
        event = str(event_raw).strip().lower()
        if event and event != "entry":
            return jsonify({"status": "ignored", "reason": "non_entry_event", "event": event_raw}), 200

    # 4. Podstawowe pola
    symbol_raw = data.get("symbol", "")
    direction_raw = data.get("direction", "LONG")
    timeframe_raw = str(data.get("timeframe", "5"))
    label = data.get("label", "")
    note = data.get("note", "")

    # 5. Normalizacja
    symbol = normalize_symbol(symbol_raw)
    d0 = str(direction_raw).strip().lower()
    if d0 in {"buy", "long"}:
        direction = "LONG"
    elif d0 in {"sell", "short"}:
        direction = "SHORT"
    else:
        direction = str(direction_raw).upper()
    timeframe = normalize_timeframe(timeframe_raw)
    
    # 5b. Validate symbol not None/empty
    if not symbol or symbol is None:
        logger.warning(f"Invalid symbol: symbol_raw='{symbol_raw}' normalized to None/empty")
        _metric_inc("webhooks_ignored_invalid_symbol")
        return jsonify({"status": "ignored", "reason": "invalid symbol", "symbol_raw": symbol_raw}), 200
    
    # 5c. Validate symbol in supported list
    if symbol not in SUPPORTED_SYMBOLS:
        logger.warning(f"Unsupported symbol: symbol_raw='{symbol_raw}' → symbol='{symbol}' (supported: {SUPPORTED_SYMBOLS})")
        _metric_inc("webhooks_ignored_unsupported_symbol")
        return jsonify({"status": "ignored", "reason": "unsupported symbol", "symbol": symbol, "supported_symbols": list(SUPPORTED_SYMBOLS)}), 200
    
    # 5a. Block 1m timeframe
    if timeframe == "1m":
        logger.warning(f"Ignoring 1m signal for symbol={symbol}, raw_tf={timeframe_raw} (1m timeframe disabled)")
        _metric_inc("webhooks_ignored_1m")
        return jsonify({"status": "ignored", "reason": "1m timeframe disabled", "symbol": symbol, "timeframe": timeframe}), 200

    # 6. Log alertu
    logger.info(f"Alert received | symbol_raw={symbol_raw} → symbol={symbol} | direction={direction} | tf_raw={timeframe_raw} → tf={timeframe} | label={label} | note={note}")

    def _handle_alert() -> dict:
        # 7. Budowanie tactical payloadu (Vision + minimal candles)
        try:
            payload = build_tactical_payload(symbol, direction=direction, timeframe=timeframe)
        except Exception as e:
            logger.error(f"Failed to build_tactical_payload for symbol={symbol}: {e}", exc_info=True)
            return {"status": "error", "message": f"build_tactical_payload failed: {str(e)}"}

        if payload is None:
            logger.warning(f"Tactical payload build failed for symbol={symbol} — check screenshots and strategic briefs")
            _metric_inc("webhooks_ignored_stale_data")
            record_stale_event(symbol, "tactical_payload_failed")
            return {"status": "ignored", "reason": "tactical_payload_failed", "symbol": symbol}

        # 7. Wywołanie Tactical AI (Vision-enhanced decision)
        try:
            decision = call_tactical_ai(payload)
        except Exception as e:
            logger.error(f"Tactical AI call failed for symbol={symbol}: {e}", exc_info=True)
            decision = {
                "decision": "DELAY",
                "chosen_strategy": "safety_block",
                "reason": f"AI failure: {e}",
                "entry_hint": {"type": "market_now", "preferred_price_zone": []},
                "sl_percent": 0.0,
                "tp_percent": 0.0,
            }

        logger.info(
            f"AI decision received | symbol={symbol} | decision={decision.get('decision')} | strategy={decision.get('chosen_strategy')}"
        )
        logger.debug(f"AI response: {json.dumps(decision, indent=2, ensure_ascii=False)}")

        wait_for_price = decision.get("wait_for_price")
        if wait_for_price:
            logger.info(
                f"🎯 AI suggests waiting for better price: {wait_for_price} | Current: {payload.get('indicators', {}).get('last_close')}"
            )

        _metric_inc("webhooks_processed")

        # 8. Obsługa DELAY → follow-up
        if decision.get("decision", "").upper() == "DELAY":
            follow = run_delay_followup(
                symbol=symbol,
                direction=direction,
                timeframe=timeframe,
                initial_decision=decision,
                dev_mode=False,
            )

            logger.info(
                f"FOLLOW-UP result | symbol={symbol} | status={follow.get('status')} | final_decision={follow.get('last_decision', {}).get('decision')}"
            )
            logger.debug(f"Follow-up response: {json.dumps(follow, indent=2, ensure_ascii=False)}")

            last_decision = follow.get("last_decision", decision)
            status = follow.get("status")

            if status == "go" and last_decision.get("decision", "").upper() == "GO":
                decision = last_decision
                logger.info("[TV] FOLLOW-UP: Decision changed to GO")
            elif status in ("no", "timeout", "skipped") or last_decision.get("decision", "").upper() == "NO":
                return {
                    "status": "ok",
                    "symbol": symbol,
                    "direction": direction,
                    "timeframe": timeframe,
                    "decision": last_decision,
                    "trade_plan": {"status": "skipped", "reason": f"followup_{status}"},
                    "bybit": {"status": "skipped"},
                }

        # 9. Jeśli po follow-upie NIE mamy GO → koniec
        if decision.get("decision", "").upper() != "GO":
            return {
                "status": "ok",
                "symbol": symbol,
                "direction": direction,
                "timeframe": timeframe,
                "decision": decision,
                "trade_plan": {"status": "skipped", "reason": "not GO"},
                "bybit": {"status": "skipped"},
            }

        # 10. Budujemy plan transakcji
        trade_plan = build_trade_plan(payload, decision)

        logger.info(
            f"Trade plan built | symbol={symbol} | status={trade_plan.get('status')} | entry_mode={trade_plan.get('entry_mode')} | entry_type={trade_plan.get('entry_type')}"
        )
        logger.debug(f"Trade plan: {json.dumps(trade_plan, indent=2, ensure_ascii=False)}")

        # 11. Wysyłanie zlecenia (albo DRY-RUN)
        bybit_result = {
            "status": "skipped",
            "reason": f"trade_plan.status={trade_plan.get('status')}",
        }

        try:
            if trade_plan.get("status") == "ok":
                entry_mode = str(trade_plan.get("entry_mode") or "market_now")

                # If AI requests waiting for price/zone, enqueue for the watcher.
                if entry_mode in {"wait_for_zone", "wait_for_price"}:
                    max_wait_minutes = int(os.getenv("ENTRY_MAX_WAIT_MINUTES", "30"))
                    queued = enqueue_trade_plan(
                        trade_plan=trade_plan,
                        symbol=symbol,
                        direction=direction,
                        max_wait_minutes=max_wait_minutes,
                    )
                    bybit_result = {
                        "status": "queued",
                        "queue_id": queued.get("id"),
                        "expires_at": queued.get("expires_at"),
                        "entry_mode": entry_mode,
                        "entry_zone": trade_plan.get("entry_zone"),
                        "wait_for_price": trade_plan.get("wait_for_price"),
                    }
                    logger.info(f"Queued entry task | symbol={symbol} | id={queued.get('id')} | mode={entry_mode}")
                else:
                    if ENABLE_LIVE_TRADING:
                        max_open = int(os.getenv("MAX_OPEN_TRADES", "2"))
                        current_open = _count_open_positions(SUPPORTED_SYMBOLS)
                        if current_open >= max_open:
                            logger.warning(f"Max open trades reached ({current_open}/{max_open}). Skipping new order.")
                            return {
                                "status": "ok",
                                "symbol": symbol,
                                "direction": direction,
                                "timeframe": timeframe,
                                "decision": decision,
                                "trade_plan": {"status": "skipped", "reason": "max_open_trades"},
                                "bybit": {"status": "skipped", "reason": f"max_open_trades {current_open}/{max_open}"},
                            }

                    _metric_inc("trades_attempted")
                    bybit_result = send_order_from_plan(
                        symbol,
                        direction,
                        trade_plan,
                        dry_run=(not ENABLE_LIVE_TRADING),
                    )

                    if bybit_result.get("status") in {"sent", "dry_run"}:
                        _metric_inc("trades_successful")
                        logger.info(
                            f"Trade executed successfully | symbol={symbol} | direction={direction} | bybit_status={bybit_result.get('status')}"
                        )
                    else:
                        _metric_inc("trades_failed")
                        logger.warning(f"Trade execution failed | symbol={symbol} | reason={bybit_result.get('error')}")
        except Exception as e:
            logger.error(f"Exception during order send for symbol={symbol}: {e}", exc_info=True)
            _metric_inc("trades_failed")
            bybit_result = {"status": "error", "error": str(e)}

        logger.debug(f"Bybit result: {json.dumps(bybit_result, indent=2, ensure_ascii=False)}")

        return {
            "status": "ok",
            "symbol": symbol,
            "direction": direction,
            "timeframe": timeframe,
            "decision": decision,
            "trade_plan": trade_plan,
            "bybit": bybit_result,
        }

    if WEBHOOK_ASYNC:
        request_id = uuid.uuid4().hex[:12]

        def _runner() -> None:
            logger.info(
                f"[ASYNC] start request_id={request_id} symbol={symbol} direction={direction} timeframe={timeframe} live={ENABLE_LIVE_TRADING}"
            )
            try:
                _handle_alert()
            except Exception as e:
                logger.error(f"[ASYNC] request_id={request_id} crashed: {e}", exc_info=True)

        _EXECUTOR.submit(_runner)
        return jsonify({"status": "accepted", "request_id": request_id, "symbol": symbol, "timeframe": timeframe}), 200

    result = _handle_alert()
    http_code = 500 if result.get("status") == "error" else 200
    return jsonify(result), http_code


# =========================================================
#   NOWY WEBHOOK: TV_HA_ALIGN (HA alignment + no TP)
#   Endpoint dla sygnałów LONG/SHORT na 15m/30m/45m/60m
# =========================================================


@app.route("/tv-ha-webhook", methods=["POST"])
def tv_ha_webhook():
    """TradingView webhook handler for HA alignment strategy.

    This endpoint is independent from the legacy /tv-webhook (tactical AI) flow.
    It supports:
    - direction: LONG / SHORT
    - timeframe: 15m / 30m / 45m / 60m
    - leverage: 3 / 5 / 8 / 10
    """

    if AI_ONLY_MODE:
        _metric_inc("webhooks_received")
        return jsonify({
            "status": "ignored",
            "reason": "AI_ONLY_MODE enabled (webhook disabled)",
        }), 200

    _metric_inc("webhooks_received")

    data, parse_mode, parse_error = _parse_tradingview_payload()
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "Invalid payload", "parse_mode": parse_mode, "error": parse_error}), 400

    if not _check_secret(data):
        return jsonify({"status": "ignored", "reason": "invalid_secret"}), 401

    # Optional gating: if caller provides an explicit event type, accept only entry.
    event_raw = data.get("event")
    if event_raw is not None:
        event = str(event_raw).strip().lower()
        if event and event != "entry":
            _metric_inc("webhooks_processed")
            return jsonify({"status": "ignored", "reason": "non_entry_event", "event": event_raw, "parse_mode": parse_mode}), 200

    def _handle() -> dict:
        try:
            res = handle_tv_ha_webhook(data, enable_live_trading=ENABLE_LIVE_TRADING)
            _metric_inc("webhooks_processed")
            # annotate response with payload parsing info
            if isinstance(res, dict) and "parse_mode" not in res:
                res["parse_mode"] = parse_mode

            # Operational audit line (makes it possible to answer: how many, executed?, why ignored?)
            try:
                status = res.get("status") if isinstance(res, dict) else None
                reason = res.get("reason") if isinstance(res, dict) else None
                signal_id = res.get("signal_id") if isinstance(res, dict) else None
                if isinstance(res, dict) and isinstance(res.get("signal"), dict) and not signal_id:
                    signal_id = res["signal"].get("signal_id")
                logger.info(
                    "[TV_HA] status=%s reason=%s symbol=%s tf=%s dir=%s payload_dir=%s inferred_dir=%s source=%s signal_id=%s parse_mode=%s",
                    status,
                    reason,
                    (res.get("bybit_symbol") if isinstance(res, dict) else None) or data.get("symbol"),
                    (res.get("signal", {}) if isinstance(res, dict) else {}).get("timeframe") if isinstance(res, dict) else None,
                    (res.get("signal", {}) if isinstance(res, dict) else {}).get("direction") if isinstance(res, dict) else None,
                    res.get("direction_payload") if isinstance(res, dict) else None,
                    res.get("direction_inferred") if isinstance(res, dict) else None,
                    res.get("direction_source_used") if isinstance(res, dict) else None,
                    signal_id,
                    parse_mode,
                )
            except Exception:
                pass
            return res
        except Exception as e:
            logger.error(f"tv_ha_webhook handler failed: {e}", exc_info=True)
            return {"status": "error", "error": str(e)}

    if WEBHOOK_ASYNC:
        job_id = str(uuid.uuid4())
        _EXECUTOR.submit(_handle)
        return jsonify({"status": "accepted", "job_id": job_id}), 200

    return jsonify(_handle()), 200
# 📊 GET /metrics endpoint
@app.route("/metrics", methods=["GET"])
def metrics_endpoint():
    """Return metrics as JSON for monitoring."""
    return jsonify(METRICS), 200


if __name__ == "__main__":
    logger.info("Starting Flask server on http://127.0.0.1:8000 ...")
    logger.info("Metrics available at http://127.0.0.1:8000/metrics")
    logger.info("Trading mode: %s (ENABLE_LIVE_TRADING=%s)", "LIVE" if ENABLE_LIVE_TRADING else "DRY_RUN", int(bool(ENABLE_LIVE_TRADING)))
    app.run(host="127.0.0.1", port=8000, debug=False)
