"""
Integration test for the complete trading bot pipeline.

Tests:
1. Webhook payload normalization (symbol, timeframe, direction)
2. Market data building (candles, indicators, trend context)
3. AI decision making (with fallback)
4. Trade plan building (SL/TP validation, qty calculation)
5. Full flow without sending to Bybit (dry-run)

Run with:
    cd TRADINGBOT
    pytest -v tests/test_integration.py
    
or as standalone:
    python tests/test_integration.py
"""

import sys
import json
import logging
from pathlib import Path
from datetime import datetime, timedelta

# Setup path to import from parent
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("test_integration")

from utils.normalization import normalize_symbol, normalize_timeframe
from ai_payload import build_ai_payload
from ai_call import call_ai_module
from trade_planner import build_trade_plan


def test_normalization():
    """Test symbol and timeframe normalization."""
    logger.info("\n=== TEST 1: Normalization ===")
    
    # Test symbol normalization
    assert normalize_symbol("btc/usdt") == "BTC/USDT"
    assert normalize_symbol("XRP/USDT") == "XRP/USDT"
    assert normalize_symbol("btcusdt") == "BTC/USDT"  # fallback for missing /
    assert normalize_symbol("invalid") is None
    logger.info("[OK] Symbol normalization works")
    
    # Test timeframe normalization
    assert normalize_timeframe("5") == "5m"
    assert normalize_timeframe("5m") == "5m"
    assert normalize_timeframe("1h") == "1h"
    assert normalize_timeframe("invalid") is None
    logger.info("[OK] Timeframe normalization works")
    
    return True


def test_payload_building():
    """Test AI payload building from market data."""
    logger.info("\n=== TEST 2: Payload Building ===")
    
    symbol = "BTC/USDT"
    direction = "LONG"
    timeframe = "5m"
    
    try:
        payload = build_ai_payload(symbol, direction=direction, timeframe=timeframe)
        
        if payload is None:
            logger.warning("[SKIP] Payload is None (likely stale/missing market data — expected for offline test)")
            return True
        
        # Check structure
        assert "symbol" in payload
        assert "signal" in payload
        assert "market" in payload
        
        signal = payload["signal"]
        assert signal["direction"] == direction
        assert signal["timeframe"] == timeframe
        
        market = payload["market"]
        assert "candles" in market or "timeframes" in market
        assert "indicators" in market
        
        logger.info("[OK] Payload structure is valid")
        logger.info(f"    Symbol: {payload['symbol']}")
        logger.info(f"    Direction: {signal['direction']}, TF: {signal['timeframe']}")
        
        return True
    except Exception as e:
        logger.error(f"[FAIL] Error building payload: {e}")
        return False


def test_ai_call():
    """Test AI module with fallback behavior."""
    logger.info("\n=== TEST 3: AI Call ===")
    
    symbol = "BTC/USDT"
    direction = "LONG"
    timeframe = "5m"
    
    try:
        payload = build_ai_payload(symbol, direction=direction, timeframe=timeframe)
        
        if payload is None:
            logger.warning("[SKIP] Payload is None (stale/missing market data)")
            return True
        
        decision = call_ai_module(payload)
        
        # Check decision structure
        assert isinstance(decision, dict), "Decision must be dict"
        assert "decision" in decision, "Missing 'decision' field"
        assert decision["decision"] in {"GO", "NO", "DELAY"}, \
            f"Invalid decision value: {decision.get('decision')}"
        
        assert "chosen_strategy" in decision
        assert "sl_percent" in decision
        assert "tp_percent" in decision
        
        # Validate types
        assert isinstance(decision["sl_percent"], (int, float)), "sl_percent must be numeric"
        assert isinstance(decision["tp_percent"], (int, float)), "tp_percent must be numeric"
        
        logger.info("[OK] AI decision structure is valid")
        logger.info(f"    Decision: {decision['decision']}")
        logger.info(f"    Strategy: {decision['chosen_strategy']}")
        logger.info(f"    SL: {decision['sl_percent']:.2f}% | TP: {decision['tp_percent']:.2f}%")
        
        return True
    except Exception as e:
        logger.error(f"[FAIL] Error calling AI module: {e}")
        logger.exception(e)
        return False


def test_trade_plan_building():
    """Test trade plan building from AI decision."""
    logger.info("\n=== TEST 4: Trade Plan Building ===")
    
    symbol = "BTC/USDT"
    direction = "LONG"
    timeframe = "5m"
    
    try:
        payload = build_ai_payload(symbol, direction=direction, timeframe=timeframe)
        
        if payload is None:
            logger.warning("[SKIP] Payload is None (stale/missing market data)")
            return True
        
        decision = call_ai_module(payload)
        
        # Only test plan building if decision is GO (to avoid testing DELAY/NO paths)
        if decision["decision"] != "GO":
            logger.info(f"[SKIP] Decision is {decision['decision']}, not GO — skipping plan building")
            return True
        
        trade_plan = build_trade_plan(payload, decision)
        
        # Check plan structure
        assert "status" in trade_plan, "Missing 'status' field"
        
        if trade_plan["status"] != "ok":
            logger.warning(f"[SKIP] Trade plan status is '{trade_plan['status']}' — reason: {trade_plan.get('reason')}")
            return True
        
        # Validate GO plan fields
        required_fields = ["symbol", "side", "qty", "entry_price", "sl_price", "tp_price", 
                          "sl_percent", "tp_percent", "soft_tp_armed", "soft_tp_exit_pct"]
        for field in required_fields:
            assert field in trade_plan, f"Missing required field: {field}"
        
        # Validate numeric fields
        qty = float(trade_plan["qty"])
        assert qty > 0, "qty must be positive"
        
        entry = float(trade_plan["entry_price"])
        sl = float(trade_plan["sl_price"])
        tp = float(trade_plan["tp_price"])
        
        assert entry > 0, "entry_price must be positive"
        assert sl > 0, "sl_price must be positive"
        assert tp > 0, "tp_price must be positive"
        
        # Validate SL/TP relationship
        if direction == "LONG":
            assert sl < entry, f"For LONG: SL {sl} must be < entry {entry}"
            assert tp > entry, f"For LONG: TP {tp} must be > entry {entry}"
        
        logger.info("[OK] Trade plan structure is valid")
        logger.info(f"    Side: {trade_plan['side']}, Qty: {qty:.4f}")
        logger.info(f"    Entry: {entry:.2f} | SL: {sl:.2f} | TP: {tp:.2f}")
        logger.info(f"    R:R = {(entry - sl) / (tp - entry):.2f}")
        
        return True
    except Exception as e:
        logger.error(f"[FAIL] Error building trade plan: {e}")
        logger.exception(e)
        return False


def test_full_pipeline():
    """Test the complete pipeline from webhook to trade plan."""
    logger.info("\n=== TEST 5: Full Pipeline ===")
    
    test_cases = [
        ("BTC/USDT", "LONG", "5m"),
        ("XRP/USDT", "SHORT", "15m"),
    ]
    
    for symbol, direction, timeframe in test_cases:
        logger.info(f"\nTesting: {symbol} {direction} {timeframe}")
        
        try:
            # Step 1: Normalize
            norm_symbol = normalize_symbol(symbol)
            norm_tf = normalize_timeframe(timeframe)
            
            if norm_symbol is None or norm_tf is None:
                logger.warning(f"  [SKIP] Normalization failed for {symbol} {timeframe}")
                continue
            
            # Step 2: Build payload
            payload = build_ai_payload(norm_symbol, direction=direction, timeframe=norm_tf)
            if payload is None:
                logger.warning(f"  [SKIP] Payload is None (stale market data)")
                continue
            
            # Step 3: Get AI decision
            decision = call_ai_module(payload)
            assert decision is not None
            
            # Step 4: Build trade plan (only if GO)
            if decision["decision"] == "GO":
                trade_plan = build_trade_plan(payload, decision)
                if trade_plan["status"] == "ok":
                    logger.info(f"  [OK] Full pipeline successful — GO trade ready")
                else:
                    logger.info(f"  [OK] Full pipeline complete — plan rejected: {trade_plan.get('reason')}")
            else:
                logger.info(f"  [OK] Full pipeline complete — {decision['decision']} decision")
        
        except Exception as e:
            logger.error(f"  [FAIL] Error in pipeline: {e}")
            logger.exception(e)
            return False
    
    return True


def run_all_tests():
    """Run all integration tests."""
    logger.info("\n" + "=" * 80)
    logger.info("INTEGRATION TEST SUITE")
    logger.info("=" * 80)
    
    tests = [
        ("Normalization", test_normalization),
        ("Payload Building", test_payload_building),
        ("AI Call", test_ai_call),
        ("Trade Plan Building", test_trade_plan_building),
        ("Full Pipeline", test_full_pipeline),
    ]
    
    results = {}
    for test_name, test_func in tests:
        try:
            result = test_func()
            results[test_name] = result
        except Exception as e:
            logger.error(f"\n[ERROR] Test '{test_name}' crashed: {e}")
            logger.exception(e)
            results[test_name] = False
    
    # Summary
    logger.info("\n" + "=" * 80)
    logger.info("SUMMARY")
    logger.info("=" * 80)
    
    passed = sum(1 for r in results.values() if r)
    total = len(results)
    
    for test_name, result in results.items():
        status = "✓ PASS" if result else "✗ FAIL"
        logger.info(f"{status}: {test_name}")
    
    logger.info(f"\nTotal: {passed}/{total} tests passed")
    
    return all(results.values())


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
