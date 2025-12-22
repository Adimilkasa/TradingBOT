r"""
Niezalezny runner dla AI Strategii (bez powiazan z Kameleon).
- Co 1m buduje prompt z danych TradingView (plik JSON dostarczany zewnetrznie) i loguje go.
- Oczekuje odpowiedzi AI z pliku JSON (ai_response.json) lub z integracji zewn.
- Nie wysyla zlecen; tylko pokazuje sygnaly i zatrzymuje feed danych gdy pozycja jest aktywna.
Jak uruchomic:  .venv\Scripts\python.exe ai_strategy_runner.py
"""
import json
import logging
import time
from pathlib import Path
from typing import Dict, Any, Optional
from tempfile import NamedTemporaryFile

from strategies.ai_strategy import AIStrategy

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ai_runner")

FEED_PATH = Path("ai_tv_feed.json")       # co 1m: dane z TradingView (price, wolumen, wskazniki)
SCREEN_PATH = Path("ai_tv_screen.json")   # co 30m: metadane screena (timestamp, path/url, note)
RESPONSE_PATH = Path("ai_response.json")  # odpowiedz AI w formacie z master promptu
STATE_PATH = Path("ai_state.json")        # prosty stan bota

POLL_SECONDS = 60


def load_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.error(f"Nie moge wczytac {path}: {exc}")
        return None


def save_state(state: Dict[str, Any]) -> None:
    try:
        # Merge with existing state so we don't wipe fields like price_monitor.
        existing = load_json(STATE_PATH) or {}
        merged = dict(existing)
        merged.update(state)

        data = json.dumps(merged, indent=2, ensure_ascii=False)
        with NamedTemporaryFile("w", delete=False, encoding="utf-8", dir=str(STATE_PATH.parent), suffix=".tmp") as tf:
            tf.write(data)
            tmp_path = Path(tf.name)
        tmp_path.replace(STATE_PATH)
    except Exception as exc:
        logger.error(f"Nie moge zapisac stanu: {exc}")


def main():
    strategy = AIStrategy()
    # Initialize state without wiping other keys (e.g., price_monitor)
    state = load_json(STATE_PATH) or {}
    state.setdefault("position_active", False)
    state.setdefault("last_decision", None)
    save_state({"position_active": state.get("position_active"), "last_decision": state.get("last_decision")})

    logger.info("AI Strategia: start (feed co 1m, screen co 30m, brak powiazan z Kameleon)")

    while True:
        if state.get("position_active"):
            logger.info("Pozycja aktywna -> pomijam wysylke promptow (czekam na zamkniecie)")
            time.sleep(POLL_SECONDS)
            # oczekuj na reczne wyzerowanie stanu
            new_state = load_json(STATE_PATH) or state
            state["position_active"] = new_state.get("position_active", False)
            continue

        tv_payload = load_json(FEED_PATH)
        screen_info = load_json(SCREEN_PATH)
        state_info = load_json(STATE_PATH)

        if not tv_payload:
            logger.warning("Brak ai_tv_feed.json – dostarcz snapshot z TradingView")
            time.sleep(POLL_SECONDS)
            continue

        prompt = strategy.build_master_prompt(tv_payload, screen_info, state_info)
        logger.info("===== MASTER PROMPT DLA AI (wklej do swojego klienta AI) =====")
        logger.info(prompt)
        logger.info("===== KONIEC PROMPTU =====")

        # Oczekuj na odpowiedz AI (w pliku ai_response.json)
        response = load_json(RESPONSE_PATH)
        if not response:
            logger.info("Brak ai_response.json – czekam 60s na odpowiedz AI")
            time.sleep(POLL_SECONDS)
            continue

        validation = strategy.validate_ai_decision(response)
        if not validation.get("is_valid"):
            logger.warning(f"Odpowiedz AI odrzucona: {validation.get('reason')}")
            time.sleep(POLL_SECONDS)
            continue

        logger.info(f"AI decyzja: {strategy.summarize_decision(response)}")
        # Flaga startu pozycji – od teraz feed wstrzymany, dopoki state.position_active nie bedzie False
        if response.get("action") == "enter":
            state["position_active"] = True
            state["last_decision"] = response
            save_state(state)
            logger.info("Ustawiam position_active=True (feed zatrzymany). Ustaw w ai_state.json position_active=false po zamknieciu pozycji.")
        else:
            logger.info("AI -> skip (brak wejscia). Kontynuuje polling.")

        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
