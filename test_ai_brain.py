# test_ai_brain.py

import json

from ai_payload import build_ai_payload
from ai_call import call_ai_module


def run_single_test(symbol: str, direction: str, timeframe: str):
    print("=" * 80)
    print(f"TEST: {symbol} | direction={direction} | timeframe={timeframe}")
    print("=" * 80)

    # 1) Budujemy payload tak jak robi to bot przy realnym sygnale
    payload = build_ai_payload(symbol, direction=direction, timeframe=timeframe)

    trend_ctx = payload.get("market", {}).get("trend_context", {})
    print("\n[INFO] trend_context z payloadu:")
    print(json.dumps(trend_ctx, indent=2, ensure_ascii=False))

    # 2) Wołamy moduł AI z nowym SYSTEM_PROMPT
    decision = call_ai_module(payload)

    print("\n[AI DECISION]")
    print(json.dumps(decision, indent=2, ensure_ascii=False))
    print("\n")


if __name__ == "__main__":
    # Możesz tu dowolnie zmieniać parametry testów
    # Przykład: sygnał SHORT na 5m dla XRP
    run_single_test("XRP/USDT", direction="SHORT", timeframe="5m")

    # Jak chcesz, możesz dorzucić inne ręczne testy, np.:
    # run_single_test("BTC/USDT", direction="SHORT", timeframe="5m")
    # run_single_test("XRP/USDT", direction="SHORT", timeframe="1h")
