# ai_call_tactical.py
"""
Tactical AI caller - używa uproszczonego promptu z ai_brain_tactical.py
"""

import json
import logging
import os

from dotenv import load_dotenv
from openai import OpenAI

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("ai_call_tactical")

from ai_brain_tactical import TACTICAL_SYSTEM_PROMPT, FALLBACK_DECISION


# OpenAI client
load_dotenv(r"C:\Users\mm\Documents\secret\.env")
api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    raise RuntimeError("Brak OPENAI_API_KEY w .env")

client = OpenAI(api_key=api_key)


def call_tactical_ai(payload: dict) -> dict:
    """
    Wysyła tactical payload do AI i zwraca decyzję.
    
    Różnice vs. call_ai_module():
    - Używa TACTICAL_SYSTEM_PROMPT (krótszy)
    - max_tokens=250 (output MUSI być krótki)
    - Strict validation reason length
    - Minimalne zależności: AI bazuje na Vision briefs + minimal OHLCV
    """

    # User content: strict JSON payload
    user_content = json.dumps(payload, ensure_ascii=False)
    
    try:
        completion = client.chat.completions.create(
            model="gpt-4o-mini",  # Używamy gpt-4o-mini (lepszy niż 4.1-mini dla structured output)
            messages=[
                {"role": "system", "content": TACTICAL_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            response_format={"type": "json_object"},
            temperature=0.1,
            max_tokens=250,  # KRÓTKI output
        )
        
        # Parse response
        choices = getattr(completion, "choices", None)
        if not choices or len(choices) == 0:
            logger.error("AI completion has no choices")
            return FALLBACK_DECISION
        
        content = choices[0].message.content
        
        if not content:
            logger.error("AI response content is empty")
            return FALLBACK_DECISION
        
        # Parse JSON
        try:
            decision = json.loads(content)
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse AI JSON: {e}")
            # Try cleaning
            cleaned = content.strip().strip('```json').strip('```').strip()
            try:
                decision = json.loads(cleaned)
            except Exception:
                return FALLBACK_DECISION
        
        # Validate structure
        if not isinstance(decision, dict):
            logger.error("Decision is not a dict")
            return FALLBACK_DECISION
        
        # Validate decision field
        dec = str(decision.get("decision", "") or "").upper()
        if dec == "DELAY":
            # W tym systemie nie wspieramy DELAY (bez follow-up logiki). Traktujemy to jak NO.
            decision["decision"] = "NO"
            decision["reason"] = (str(decision.get("reason") or "").strip() or "Delay treated as NO")
            dec = "NO"

        if dec not in {"GO", "NO"}:
            logger.warning(f"Invalid decision value: {dec}, defaulting to NO")
            return FALLBACK_DECISION
        
        # Parse prices (konkretne ceny zamiast procentów)
        entry_price = decision.get("entry_price")
        sl_price = decision.get("sl_price")
        tp_price = decision.get("tp_price")
        tp1_price = decision.get("tp1_price")
        tp2_price = decision.get("tp2_price")
        tp3_price = decision.get("tp3_price")
        tp1_close_percent = decision.get("tp1_close_percent")
        sl_after_tp1_price = decision.get("sl_after_tp1_price")
        tp2_close_percent = decision.get("tp2_close_percent")
        sl_after_tp2_price = decision.get("sl_after_tp2_price")

        entry_zone = decision.get("entry_zone")
        wait_for_price = decision.get("wait_for_price")
        entry_type = (decision.get("entry_type") or "market")

        trade_style = decision.get("trade_style")
        ttl_minutes = decision.get("ttl_minutes")
        max_chase_pct = decision.get("max_chase_pct")
        
        # Convert to floats if present
        try:
            if entry_price is not None:
                entry_price = float(entry_price)
            if sl_price is not None:
                sl_price = float(sl_price)
            if tp_price is not None:
                tp_price = float(tp_price)
            if tp1_price is not None:
                tp1_price = float(tp1_price)
            if tp2_price is not None:
                tp2_price = float(tp2_price)
            if tp3_price is not None:
                tp3_price = float(tp3_price)
            if tp1_close_percent is not None:
                tp1_close_percent = float(tp1_close_percent)
            if sl_after_tp1_price is not None:
                sl_after_tp1_price = float(sl_after_tp1_price)
            if tp2_close_percent is not None:
                tp2_close_percent = float(tp2_close_percent)
            if sl_after_tp2_price is not None:
                sl_after_tp2_price = float(sl_after_tp2_price)
            if wait_for_price is not None:
                wait_for_price = float(wait_for_price)
            if ttl_minutes is not None:
                ttl_minutes = int(float(ttl_minutes))
            if max_chase_pct is not None:
                max_chase_pct = float(max_chase_pct)
        except (TypeError, ValueError) as e:
            logger.warning(f"Failed to parse prices: {e}")
            # Jeśli parsing nie udał się, zwracamy fallback
            if dec == "GO":
                logger.error("GO decision but invalid prices - rejecting")
                return FALLBACK_DECISION

        # Normalize optional execution hints
        try:
            trade_style_norm = str(trade_style or "").strip().lower()
        except Exception:
            trade_style_norm = ""
        if trade_style_norm not in {"trend", "range", ""}:
            trade_style_norm = ""

        if ttl_minutes is not None:
            ttl_minutes = max(1, min(240, int(ttl_minutes)))

        if max_chase_pct is not None:
            # Keep this conservative by default.
            max_chase_pct = max(0.0, min(2.0, float(max_chase_pct)))

        # Parse entry_zone if present
        parsed_entry_zone = []
        try:
            if isinstance(entry_zone, (list, tuple)) and len(entry_zone) == 2:
                z0 = float(entry_zone[0])
                z1 = float(entry_zone[1])
                if z0 > z1:
                    z0, z1 = z1, z0
                parsed_entry_zone = [z0, z1]
        except Exception as e:
            logger.warning(f"Failed to parse entry_zone: {e}")
            parsed_entry_zone = []
        
        # Validate GO decision has required prices
        if dec == "GO":
            if entry_price is None or sl_price is None or tp_price is None:
                logger.error(f"GO decision missing required prices: entry={entry_price}, sl={sl_price}, tp={tp_price}")
                return FALLBACK_DECISION
            
            # Sanity check: SL and TP must be on correct sides of entry
            # (sprawdzimy kierunek w trade_planner, tutaj tylko podstawowa walidacja)
            if entry_price == sl_price or entry_price == tp_price:
                logger.error(f"Invalid prices: entry={entry_price} overlaps with SL={sl_price} or TP={tp_price}")
                return FALLBACK_DECISION
        
        # Store parsed prices
        decision["entry_price"] = entry_price
        decision["sl_price"] = sl_price
        decision["tp_price"] = tp_price
        decision["tp1_price"] = tp1_price
        decision["tp2_price"] = tp2_price
        decision["tp3_price"] = tp3_price
        decision["tp1_close_percent"] = tp1_close_percent
        decision["sl_after_tp1_price"] = sl_after_tp1_price
        decision["tp2_close_percent"] = tp2_close_percent
        decision["sl_after_tp2_price"] = sl_after_tp2_price
        decision["entry_zone"] = parsed_entry_zone
        decision["wait_for_price"] = wait_for_price
        # Normalize entry_type
        try:
            entry_type_norm = str(entry_type or "market").strip().lower()
        except Exception:
            entry_type_norm = "market"
        if entry_type_norm not in {"market", "limit", "wait_for_price"}:
            entry_type_norm = "market"

        decision["entry_type"] = entry_type_norm
        decision["trade_style"] = trade_style_norm or None
        decision["ttl_minutes"] = ttl_minutes
        decision["max_chase_pct"] = max_chase_pct
        
        # Validate reason length (max 20 words)
        reason = str(decision.get("reason", "") or "").strip()
        word_count = len(reason.split())
        if word_count > 20:
            logger.warning(f"Reason too long ({word_count} words), truncating")
            reason = " ".join(reason.split()[:20]) + "..."
            decision["reason"] = reason
        else:
            decision["reason"] = reason
        
        # ADD MISSING FIELDS FOR trade_planner compatibility
        if "chosen_strategy" not in decision:
            # Infer strategy from tactical setup type; MUST match trade_planner.MIN_RR_BY_STRATEGY keys
            setup_type = (
                payload.get("strategic_context", {})
                .get("tactical_perspective", {})
                .get("entry_setup", {})
                .get("type", "")
            )
            if setup_type == "pullback":
                decision["chosen_strategy"] = "trend_follow"
            elif setup_type == "breakout":
                decision["chosen_strategy"] = "breakout_scalp"
            elif setup_type == "rejection":
                decision["chosen_strategy"] = "mean_reversion"
            else:
                decision["chosen_strategy"] = "trend_follow"  # default
        
        if "entry_hint" not in decision:
            # Default entry hint
            decision["entry_hint"] = {
                "type": "market_now",
                "preferred_price_zone": []
            }
        
        reason_preview = (reason[:160] + ("" if len(reason) <= 160 else "..."))
        logger.info(
            f"Tactical AI decision | {dec} | "
            f"Entry: {entry_price} | SL: {sl_price} | TP: {tp_price} | "
            f"TP1: {tp1_price} | TP2: {tp2_price} | TP3: {tp3_price} | Zone: {parsed_entry_zone if parsed_entry_zone else None} | "
            f"Type: {entry_type} | Wait: {wait_for_price} | Style: {decision.get('trade_style')} | TTL: {ttl_minutes} | Chase: {max_chase_pct} | "
            f"Confidence: {decision.get('confidence_score', 0.0):.2f} | "
            f"Reason: {reason_preview}"
        )
        
        return decision
        
    except Exception as e:
        logger.error(f"Tactical AI call failed: {e}", exc_info=True)
        return FALLBACK_DECISION


if __name__ == "__main__":
    """
    Test tactical AI z przykładowym payloadem.
    """
    # Przykładowy tactical payload (mocno uproszczony)
    test_payload = {
        "symbol": "BTC/USDT",
        "signal": {
            "direction": "SHORT",
            "timeframe": "15m"
        },
        "strategic_context": {
            "daily_perspective": {
                "bias": "BEARISH",
                "confidence": 0.8,
                "trend": "downtrend",
                "key_levels": {
                    "support": [94200, 93800],
                    "resistance": [95500, 96000]
                },
                "summary": "Strong downtrend, lower highs forming"
            },
            "tactical_perspective": {
                "bias": "BEARISH",
                "confidence": 0.75,
                "entry_setup": {
                    "type": "pullback",
                    "direction": "SHORT",
                    "trigger_zone": [95000, 95200],
                    "invalidation": 95600
                },
                "immediate_levels": {
                    "resistance": 95200,
                    "support": 94800
                }
            }
        },
        "candles": {
            "1m": [[1733443200000, 95100, 95150, 95080, 95120, 1.5]] * 30,
            "5m": [[1733443200000, 95100, 95150, 95080, 95120, 7.2]] * 12
        },
        "indicators": {
            "last_close": 95110,
            "ema20_5m": 95300,
            "ema50_5m": 95500,
            "rsi14_1m": 42.5
        },
        "capital_profile": {
            "total_equity": 1000.0,
            "risk_per_trade_pct": 2.0
        }
    }
    
    print("=" * 70)
    print("TACTICAL AI TEST")
    print("=" * 70)
    print("\nSending tactical payload...")
    
    decision = call_tactical_ai(test_payload)
    
    print("\n✅ Decision received:")
    print(json.dumps(decision, indent=2, ensure_ascii=False))
    
    # Optional token estimate removed to keep dependencies minimal.
