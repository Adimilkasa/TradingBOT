# tv_webhook.py

import json
import logging
from datetime import datetime
from flask import Flask, request, jsonify

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("webhook")

from utils.normalization import normalize_symbol, normalize_timeframe
from tactical_executor import build_tactical_payload
from ai_call_tactical import call_tactical_ai
from trade_planner import build_trade_plan
from bybit_trade_executor import send_order_from_plan
from delay_followup_manager import run_delay_followup


app = Flask(__name__)

# 🔧 Przełącznik:
# True  → realne zlecenia na Bybit
# False → test/dry-run (bez wysyłania)
ENABLE_LIVE_TRADING = False

# 📊 Metrics: webhook event counters with stale data tracking
METRICS = {
    "webhooks_received": 0,
    "webhooks_ignored_1m": 0,
    "webhooks_ignored_stale_data": 0,
    "webhooks_ignored_invalid_symbol": 0,
    "webhooks_ignored_unsupported_symbol": 0,
    "webhooks_processed": 0,
    "trades_attempted": 0,
    "trades_successful": 0,
    "trades_failed": 0,
    "stale_data_events": [],  # Track detailed stale data events
}

# 📋 Supported symbols
SUPPORTED_SYMBOLS = {
    "BTC/USDT",
    "XRP/USDT",
    "SOL/USDT",
}


def log_metrics():
    """Log current metrics with stale data summary."""
    stale_count = METRICS["webhooks_ignored_stale_data"]
    stale_symbols = {}
    
    # Aggregate stale events by symbol
    for event in METRICS["stale_data_events"]:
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
        f"trades_attempted={METRICS['trades_attempted']} | "
        f"trades_successful={METRICS['trades_successful']} | "
        f"trades_failed={METRICS['trades_failed']}"
    )


def record_stale_event(symbol: str, reason: str = "stale_candles"):
    """Record stale data event with timestamp and symbol for analysis."""
    import time
    event = {
        "timestamp": time.time(),
        "timestamp_readable": datetime.now().isoformat(),
        "symbol": symbol,
        "reason": reason,
    }
    METRICS["stale_data_events"].append(event)
    
    # Keep only last 100 stale events to prevent memory bloat
    if len(METRICS["stale_data_events"]) > 100:
        METRICS["stale_data_events"] = METRICS["stale_data_events"][-100:]
    
    logger.debug(f"[STALE_EVENT] {symbol} at {event['timestamp_readable']} — {reason}")

# =========================================================
#   GŁÓWNY WEBHOOK OD TRADINGVIEW
# =========================================================

@app.route("/tv-webhook", methods=["POST"])
def tv_webhook():
    # Increment received counter
    METRICS["webhooks_received"] += 1
    
    # 1. Surowe body (log)
    raw_body = request.data.decode("utf-8", errors="ignore")
    logger.info(f"Received raw webhook body: {raw_body[:200]}...")

    # 2. Parsowanie JSON-a
    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({"status": "error", "message": "Invalid JSON"}), 400

    # 3. Podstawowe pola
    symbol_raw = data.get("symbol", "")
    direction_raw = data.get("direction", "LONG")
    timeframe_raw = str(data.get("timeframe", "5"))
    label = data.get("label", "")
    note = data.get("note", "")

    # 4. Normalizacja
    symbol = normalize_symbol(symbol_raw)
    direction = str(direction_raw).upper()
    timeframe = normalize_timeframe(timeframe_raw)
    
    # 4b. Validate symbol not None/empty
    if not symbol or symbol is None:
        logger.warning(f"Invalid symbol: symbol_raw='{symbol_raw}' normalized to None/empty")
        METRICS["webhooks_ignored_invalid_symbol"] += 1
        return jsonify({"status": "ignored", "reason": "invalid symbol", "symbol_raw": symbol_raw}), 200
    
    # 4c. Validate symbol in supported list
    if symbol not in SUPPORTED_SYMBOLS:
        logger.warning(f"Unsupported symbol: symbol_raw='{symbol_raw}' → symbol='{symbol}' (supported: {SUPPORTED_SYMBOLS})")
        METRICS["webhooks_ignored_unsupported_symbol"] += 1
        return jsonify({"status": "ignored", "reason": "unsupported symbol", "symbol": symbol, "supported_symbols": list(SUPPORTED_SYMBOLS)}), 200
    
    # 4a. Block 1m timeframe
    if timeframe == "1m":
        logger.warning(f"Ignoring 1m signal for symbol={symbol}, raw_tf={timeframe_raw} (1m timeframe disabled)")
        METRICS["webhooks_ignored_1m"] += 1
        return jsonify({"status": "ignored", "reason": "1m timeframe disabled", "symbol": symbol, "timeframe": timeframe}), 200

    # 5. Log alertu
    logger.info(f"Alert received | symbol_raw={symbol_raw} → symbol={symbol} | direction={direction} | tf_raw={timeframe_raw} → tf={timeframe} | label={label} | note={note}")

    # 6. Budowanie tactical payloadu (Vision + minimal candles)
    try:
        payload = build_tactical_payload(symbol, direction=direction, timeframe=timeframe)
    except Exception as e:
        logger.error(f"Failed to build_tactical_payload for symbol={symbol}: {e}", exc_info=True)
        return jsonify({"status": "error", "message": f"build_tactical_payload failed: {str(e)}"}), 500

    # If payload build failed (missing screenshots, stale data, pre-filter reject)
    if payload is None:
        logger.warning(f"Tactical payload build failed for symbol={symbol} — check screenshots and strategic briefs")
        METRICS["webhooks_ignored_stale_data"] += 1
        record_stale_event(symbol, "tactical_payload_failed")
        return jsonify({"status": "ignored", "reason": "tactical_payload_failed", "symbol": symbol}), 200

    # 7. Wywołanie Tactical AI (Vision-enhanced decision)
    try:
        decision = call_tactical_ai(payload)
    except Exception as e:
        logger.error(f"Tactical AI call failed for symbol={symbol}: {e}", exc_info=True)
        decision = {
            "decision": "DELAY",
            "chosen_strategy": "safety_block",
            "reason": f"AI failure: {e}",
            "entry_hint": { "type": "market_now", "preferred_price_zone": [] },
            "sl_percent": 0.0,
            "tp_percent": 0.0,
        }

    logger.info(f"AI decision received | symbol={symbol} | decision={decision.get('decision')} | strategy={decision.get('chosen_strategy')}")
    logger.debug(f"AI response: {json.dumps(decision, indent=2, ensure_ascii=False)}")
    
    # Log wait_for_price if AI suggests waiting for better price
    wait_for_price = decision.get("wait_for_price")
    if wait_for_price:
        logger.info(f"🎯 AI suggests waiting for better price: {wait_for_price} | Current: {payload.get('indicators', {}).get('last_close')}")
    
    METRICS["webhooks_processed"] += 1

    # 8. Obsługa DELAY → follow-up
    if (decision.get("decision", "").upper() == "DELAY"):
        follow = run_delay_followup(
            symbol=symbol,
            direction=direction,
            timeframe=timeframe,
            initial_decision=decision,
            dev_mode=False
        )

        logger.info(f"FOLLOW-UP result | symbol={symbol} | status={follow.get('status')} | final_decision={follow.get('last_decision', {}).get('decision')}")
        logger.debug(f"Follow-up response: {json.dumps(follow, indent=2, ensure_ascii=False)}")

        last_decision = follow.get("last_decision", decision)
        status = follow.get("status")

        # follow-up dał GO → jedziemy dalej
        if status == "go" and last_decision.get("decision", "").upper() == "GO":
            decision = last_decision
            logger.info("[TV] FOLLOW-UP: Decision changed to GO")

        # follow-up dał NO lub timeout/skipped → kończymy
        elif status in ("no", "timeout", "skipped") or last_decision.get("decision", "").upper() == "NO":
            return jsonify({
                "status": "ok",
                "symbol": symbol,
                "direction": direction,
                "timeframe": timeframe,
                "decision": last_decision,
                "trade_plan": { "status": "skipped", "reason": f"followup_{status}" },
                "bybit": { "status": "skipped" }
            }), 200

    # 9. Jeśli po follow-upie NIE mamy GO → koniec
    if decision.get("decision", "").upper() != "GO":
        return jsonify({
            "status": "ok",
            "symbol": symbol,
            "direction": direction,
            "timeframe": timeframe,
            "decision": decision,
            "trade_plan": { "status": "skipped", "reason": "not GO" },
            "bybit": { "status": "skipped" }
        }), 200

    # 10. Budujemy plan transakcji
    trade_plan = build_trade_plan(payload, decision)

    logger.info(f"Trade plan built | symbol={symbol} | status={trade_plan.get('status')} | entry_type={trade_plan.get('entry', {}).get('type')}")
    logger.debug(f"Trade plan: {json.dumps(trade_plan, indent=2, ensure_ascii=False)}")

    # 11. Wysyłanie zlecenia (albo DRY-RUN)
    bybit_result = {
        "status": "skipped",
        "reason": f"trade_plan.status={trade_plan.get('status')}",
    }

    try:
        if trade_plan.get("status") == "ok":
            METRICS["trades_attempted"] += 1
            bybit_result = send_order_from_plan(
                symbol,
                direction,
                trade_plan,
                dry_run=(not ENABLE_LIVE_TRADING),
            )
            
            if bybit_result.get("status") == "ok":
                METRICS["trades_successful"] += 1
                logger.info(f"Trade executed successfully | symbol={symbol} | direction={direction} | bybit_status={bybit_result.get('status')}")
            else:
                METRICS["trades_failed"] += 1
                logger.warning(f"Trade execution failed | symbol={symbol} | reason={bybit_result.get('error')}")
    except Exception as e:
        logger.error(f"Exception during order send for symbol={symbol}: {e}", exc_info=True)
        METRICS["trades_failed"] += 1
        bybit_result = {"status": "error", "error": str(e)}

    logger.debug(f"Bybit result: {json.dumps(bybit_result, indent=2, ensure_ascii=False)}")

    # 12. Odpowiedź dla TradingView / testera
    return jsonify({
        "status": "ok",
        "symbol": symbol,
        "direction": direction,
        "timeframe": timeframe,
        "decision": decision,
        "trade_plan": trade_plan,
        "bybit": bybit_result,
    }), 200
# 📊 GET /metrics endpoint
@app.route("/metrics", methods=["GET"])
def metrics_endpoint():
    """Return metrics as JSON for monitoring."""
    return jsonify(METRICS), 200


if __name__ == "__main__":
    logger.info("Starting Flask server on http://127.0.0.1:8000 ...")
    logger.info("Metrics available at http://127.0.0.1:8000/metrics")
    app.run(host="127.0.0.1", port=8000, debug=False)
