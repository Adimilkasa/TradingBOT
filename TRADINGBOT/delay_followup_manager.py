# delay_followup_manager.py

"""
Ujednolicona wersja follow-up dla decyzji DELAY:

- wykorzystuje utils.candles (świece, wskaźniki, trend)
- buduje payload przez build_ai_payload (a nie ręcznie)
- follow-up działa identycznie jak pierwotna decyzja AI
"""

import time
import json
from typing import Dict, Any
import logging
from logging_config import setup_logging

# Configure logging for this module
setup_logging()
logger = logging.getLogger(__name__)

from ai_payload import build_ai_payload
from ai_call import call_ai_module


def run_delay_followup(
    symbol: str,
    direction: str,
    timeframe: str,
    initial_decision: Dict[str, Any],
    dev_mode: bool = False
) -> Dict[str, Any]:
    """
    Follow-up dla decyzji DELAY.

    W trybie realnym:
      - robi kolejne próby co X minut (zależnie od TF)
      - zatrzymuje się po kilku iteracjach lub przy GO/NO

    W dev_mode:
      - skrócone do sekund (dla testów)
    """

    logger.info("[FOLLOW-UP] Start follow-up...")

    # Ile podejść follow-up?
    max_rounds = 3 if not dev_mode else 2

    # Opóźnienia
    delay_seconds = {
        "1m": 60,
        "5m": 120,
        "15m": 300,
        "1h": 900,
        "4h": 1800,
    }

    wait_time = delay_seconds.get(timeframe, 120)
    if dev_mode:
        wait_time = 6  # szybkie testy

    last_decision = initial_decision

    for round_idx in range(max_rounds):
        logger.info(f"[FOLLOW-UP] Próba {round_idx + 1}/{max_rounds} — czekam {wait_time}s")
        time.sleep(wait_time)

        # budujemy NOWY payload – świeczki i trend są zawsze aktualne
        try:
            payload = build_ai_payload(symbol, direction, timeframe)
        except Exception as e:
            logger.exception("[FOLLOW-UP] ERROR build_ai_payload:")
            return {
                "status": "error",
                "error": str(e),
                "last_decision": last_decision,
            }

        # wołamy AI ponownie
        try:
            new_decision = call_ai_module(payload)
        except Exception as e:
            logger.exception("[FOLLOW-UP] ERROR call_ai_module:")
            # AI padło → zostajemy przy DELAY
            new_decision = {
                "decision": "DELAY",
                "chosen_strategy": "safety_block",
                "reason": f"AI failure during follow-up: {e}",
                "entry_hint": {"type": "market_now", "preferred_price_zone": []},
                "sl_percent": 0.0,
                "tp_percent": 0.0,
            }

        logger.info("[FOLLOW-UP] Nowa decyzja AI:")
        logger.info(json.dumps(new_decision, indent=2, ensure_ascii=False))

        last_decision = new_decision
        dec = new_decision.get("decision", "").upper()

        # 1) GO → kończymy sukcesem
        if dec == "GO":
            return {
                "status": "go",
                "last_decision": new_decision,
            }

        # 2) NO → kończymy odrzuceniem
        if dec == "NO":
            return {
                "status": "no",
                "last_decision": new_decision,
            }

        # 3) DELAY → próbujemy dalej (kolejna iteracja)
        logger.info("[FOLLOW-UP] Jeszcze DELAY — kontynuuję...\n")

    # Jeśli dotarliśmy do końca — nie ma GO
    return {
        "status": "timeout",
        "last_decision": last_decision,
    }
