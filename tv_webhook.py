# tv_webhook.py

import json
from datetime import datetime
from flask import Flask, request, jsonify

from utils.normalization import normalize_symbol, normalize_timeframe
from ai_payload import build_ai_payload
from ai_call import call_ai_module
from trade_planner import build_trade_plan
from bybit_trade_executor import send_order_from_plan
from delay_followup_manager import run_delay_followup


app = Flask(__name__)

# 🔧 Przełącznik:
# True  → realne zlecenia na Bybit
# False → test/dry-run (bez wysyłania)
ENABLE_LIVE_TRADING = False


# =========================================================
#   GŁÓWNY WEBHOOK OD TRADINGVIEW
# =========================================================

@app.route("/tv-webhook", methods=["POST"])
def tv_webhook():
    # 1. Surowe body (log)
    raw_body = request.data.decode("utf-8", errors="ignore")
    print("============== RAW BODY (TV) ==============")
    print(raw_body)
    print("===========================================\n")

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

    # 5. Log alertu
    print("\n================= ALERT (Z TV) =================")
    print(f"Czas:            {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Symbol raw:      {symbol_raw}")
    print(f"Symbol CCXT:     {symbol}")
    print(f"Kierunek:        {direction}")
    print(f"TF raw:          {timeframe_raw}")
    print(f"TF norm:         {timeframe}")
    print(f"Label:           {label}")
    print(f"Note:            {note}")
    print("================================================\n")

    # 6. Budowanie payloadu
    try:
        payload = build_ai_payload(symbol, direction=direction, timeframe=timeframe)
    except Exception as e:
        print("BŁĄD build_ai_payload:", e)
        return jsonify({"status": "error", "message": f"build_ai_payload failed: {str(e)}"}), 500

    # 7. Wywołanie modułu AI (pierwsza decyzja)
    try:
        decision = call_ai_module(payload)
    except Exception as e:
        print("BŁĄD MODUŁU AI:", e)
        decision = {
            "decision": "DELAY",
            "chosen_strategy": "safety_block",
            "reason": f"AI failure: {e}",
            "entry_hint": { "type": "market_now", "preferred_price_zone": [] },
            "sl_percent": 0.0,
            "tp_percent": 0.0,
        }

    print("================= DECYZJA AI =================")
    print(json.dumps(decision, indent=2, ensure_ascii=False))
    print("================================================\n")

    # 8. Obsługa DELAY → follow-up
    if (decision.get("decision", "").upper() == "DELAY"):
        follow = run_delay_followup(
            symbol=symbol,
            direction=direction,
            timeframe=timeframe,
            initial_decision=decision,
            dev_mode=False
        )

        print("=========== FOLLOW-UP RESULT ===========")
        print(json.dumps(follow, indent=2, ensure_ascii=False))
        print("========================================\n")

        last_decision = follow.get("last_decision", decision)
        status = follow.get("status")

        # follow-up dał GO → jedziemy dalej
        if status == "go" and last_decision.get("decision", "").upper() == "GO":
            decision = last_decision
            print("[TV] FOLLOW-UP: zmiana decyzji na GO.")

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

    print("\n================= TRADE PLAN =================")
    print(json.dumps(trade_plan, indent=2, ensure_ascii=False))
    print("================================================\n")

    # 11. Wysyłanie zlecenia (albo DRY-RUN)
    bybit_result = {
        "status": "skipped",
        "reason": f"trade_plan.status={trade_plan.get('status')}",
    }

    try:
        if trade_plan.get("status") == "ok":
            bybit_result = send_order_from_plan(
                symbol,
                direction,
                trade_plan,
                dry_run=(not ENABLE_LIVE_TRADING),
            )
    except Exception as e:
        print("BŁĄD WYSYŁANIA ZLECENIA NA BYBIT:", e)
        bybit_result = {"status": "error", "error": str(e)}

    print("\n================= BYBIT RESULT =================")
    print(json.dumps(bybit_result, indent=2, ensure_ascii=False))
    print("==============================================\n")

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
if __name__ == "__main__":
    print("Starting Flask server on http://127.0.0.1:8000 ...")
    app.run(host="127.0.0.1", port=8000, debug=False)
