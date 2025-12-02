import json
import os

from dotenv import load_dotenv
from openai import OpenAI

from ai_brain import SYSTEM_PROMPT
from ai_payload import build_ai_payload


# 1. Wczytujemy .env NA STARCIE TEGO MODUŁU
load_dotenv()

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

    completion = client.chat.completions.create(
        model="gpt-4.1-mini",   # tutaj możesz zmienić model, jeśli chcesz
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
    )

    content = completion.choices[0].message.content
    decision = json.loads(content)
    return decision


if __name__ == "__main__":
    # Prosty test lokalny: odpala payload i wypisuje decyzję
    test_symbol = "BTC/USDT"
    test_direction = "SHORT"   # "LONG" / "SHORT"
    test_timeframe = "5m"      # "1m", "5m", "15m", "1h", "4h"

    payload = build_ai_payload(test_symbol, direction=test_direction, timeframe=test_timeframe)
    decision = call_ai_module(payload)

    print("\nWejściowy payload (skrót): symbol / kierunek / TF:")
    print(test_symbol, test_direction, test_timeframe)

    print("\nDecyzja AI (surowy JSON):\n")
    print(json.dumps(decision, indent=2, ensure_ascii=False))
