import json
import logging
import os

from dotenv import load_dotenv
from openai import OpenAI

from logging_config import setup_logging
setup_logging()
logger = logging.getLogger("ai_call")

from ai_brain import SYSTEM_PROMPT
from ai_payload import build_ai_payload


# 1. Wczytujemy .env z KONKRETNEJ ŚCIEŻKI
# (zmiana względem poprzedniej wersji, gdzie było samo load_dotenv())
load_dotenv(r"C:\Users\mm\Documents\secret\.env")
# alternatywnie mogłoby być:
# load_dotenv("C:\\Users\\mm\\Documents\\secret\\.env")

# 2. Pobieramy klucz z env
api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    # Dzięki temu błąd będzie jasny: brak klucza, a nie "OpenAIError"
    raise RuntimeError(
        "Brak OPENAI_API_KEY w zmiennych środowiskowych / pliku .env. "
        "Dodaj go do .env jako: OPENAI_API_KEY=TWÓJ_KLUCZ"
    )

# 3. Tworzymy klienta OpenAI z kluczem z env
client = OpenAI(api_key=api_key)


def call_ai_module(payload: dict) -> dict:
    """
    Wysyła pakiet danych do modelu (mózgu strategii) i zwraca decyzję AI
    w postaci słownika (dict) zgodnie z naszym JSON-em decyzji.
    """

    user_content = json.dumps(payload, ensure_ascii=False)

    # Wysyłamy zapytanie do modelu
    completion = client.chat.completions.create(
        model="gpt-4o-mini",  # zmieniono z gpt-4.1-mini (może mieć safety checks)
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
        max_tokens=300,  # KRYTYCZNE: limit output (zapobieganie 10k+ token responses)
    )

    # Bezpieczne parsowanie odpowiedzi AI
    fallback = {
        "decision": "DELAY",
        "chosen_strategy": "safety_block",
        "reason": "ai_parse_error_or_invalid",
        "entry_hint": None,
        "sl_percent": 0.0,
        "tp_percent": 0.0,
    }

    try:
        # DEBUG: Logujemy pełny response
        logger.debug(f"OpenAI completion object: {completion}")
        logger.debug(f"completion.choices: {getattr(completion, 'choices', 'NO ATTR')}")
        
        # Upewniamy się, że istnieją choices
        choices = getattr(completion, "choices", None)
        if not choices:
            logger.error(f"AI completion has no choices; full response: {completion}")
            return fallback
        
        if len(choices) == 0:
            logger.error(f"AI completion.choices is empty list; full response: {completion}")
            return fallback

        # Pobieramy zawartość — obsłuż zarówno strukturę obiektową jak i string
        first = choices[0]
        # kompatybilność z biblioteką OpenAI: message.content
        content = None
        if isinstance(first, dict):
            msg = first.get("message") or first.get("text")
            if isinstance(msg, dict):
                content = msg.get("content")
            else:
                content = msg
        else:
            # obiekt może mieć atrybuty
            msg = getattr(first, "message", None)
            if msg is not None:
                content = getattr(msg, "content", None)

        if content is None:
            # Ostateczna próba: spróbuj pobrać .message.content bezpiecznie
            try:
                content = first.message.content
            except Exception:
                logger.error("Unable to extract content from AI choice; returning DELAY fallback")
                return fallback

        # Jeśli content jest już słownikiem, użyjemy go bez parsowania
        if isinstance(content, dict):
            decision = content
        else:
            # Spróbuj sparsować jako JSON
            try:
                decision = json.loads(content)
            except Exception:
                # Spróbuj jeszcze raz, usuwając niepotrzebne backticks lub tekst
                try:
                    cleaned = content.strip().strip('```').strip()
                    decision = json.loads(cleaned)
                except Exception as e:
                    logger.error(f"Failed to parse AI content as JSON: {e}; returning DELAY fallback")
                    return fallback

        # Walidacja pola decision
        if not isinstance(decision, dict):
            logger.error("Parsed decision is not a dict; returning DELAY fallback")
            return fallback

        dec = decision.get("decision") or decision.get("action")
        if dec is None or dec not in {"GO", "NO", "DELAY"}:
            logger.warning(
                f"Invalid or missing decision value: {dec}; returning DELAY fallback"
            )
            return fallback

        # Rzutowanie sl/tp na float z bezpiecznym fallbackem
        try:
            sl = float(decision.get("sl_percent", 0.0) or 0.0)
        except Exception:
            sl = 0.0
        try:
            tp = float(decision.get("tp_percent", 0.0) or 0.0)
        except Exception:
            tp = 0.0

        # Nadpisz wartości aby mieć pewność typów
        decision["sl_percent"] = sl
        decision["tp_percent"] = tp

        logger.info(
            f"AI decision parsed successfully | "
            f"decision={decision.get('decision')} | "
            f"strategy={decision.get('chosen_strategy')} | "
            f"sl={sl} | tp={tp}"
        )

        # Zwróć poprawioną decyzję
        return decision

    except Exception as e:
        logger.error(
            f"Unexpected error while parsing AI response: {e}; "
            f"returning DELAY fallback",
            exc_info=True
        )
        return fallback


if __name__ == "__main__":
    # Prosty test lokalny: odpala payload i wypisuje decyzję
    test_symbol = "BTC/USDT"
    test_direction = "SHORT"   # "LONG" / "SHORT"
    test_timeframe = "5m"      # "1m", "5m", "15m", "1h", "4h"

    payload = build_ai_payload(test_symbol, direction=test_direction, timeframe=test_timeframe)
    decision = call_ai_module(payload)

    logger.info("\nWejściowy payload (skrót): symbol / kierunek / TF:")
    logger.info(f"{test_symbol} {test_direction} {test_timeframe}")

    logger.info("\nDecyzja AI (surowy JSON):\n")
    logger.info(json.dumps(decision, indent=2, ensure_ascii=False))
