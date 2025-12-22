"""
AIStrategy - niezalezna strategia sterowana przez AI (brak powiazan z Kameleon).
- Buduje master prompt na bazie danych z TradingView (co 1m) i opcjonalnych screenow (co 30m).
- Waliduje odpowiedz AI (SL, TP1/TP2/TP3, kierunek, interwal).
- Nie wykonuje zlecen; zwraca rekomendacje do runnera/egzekutora.
"""
import logging
from typing import Dict, Any, Optional
from datetime import datetime

logger = logging.getLogger("ai_strategy")


class AIStrategy:
    """Lekki wrapper na logike promptu i walidacje odpowiedzi AI."""

    def __init__(self):
        self.allowed_timeframes = ["1m", "5m", "15m"]
        self.min_target_pct = 1.0
        self.max_target_pct = 10.0

    def build_master_prompt(
        self,
        tv_payload: Dict[str, Any],
        screen_info: Optional[Dict[str, Any]] = None,
        state_info: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Tworzy master prompt do wyslania do modelu AI.
        tv_payload: dane z TradingView przekazane co 1m (wskaźniki, cena, wolumen, struktura).
        screen_info: opcjonalne metadane o ostatnim screenie (co 30m), np. url/plik i timestamp.
        """
        now_str = datetime.utcnow().isoformat()
        screen_line = "Brak screena (jeszcze nie dostarczono)."
        if screen_info:
            screen_line = f"Ostatni screen: {screen_info.get('timestamp','n/a')} {screen_info.get('note','')} {screen_info.get('path','')}"

        price_line = "Ceny live: brak (price_monitor nieaktywny lub brak danych)."
        if state_info and isinstance(state_info, dict):
            pm = state_info.get("price_monitor")
            if isinstance(pm, dict):
                pm_ts = pm.get("timestamp_utc") or "n/a"
                sym_map = pm.get("symbols") or {}
                if isinstance(sym_map, dict) and sym_map:
                    parts = []
                    for sym, data in sym_map.items():
                        if not isinstance(data, dict):
                            continue
                        last = data.get("last")
                        if last is None:
                            continue
                        parts.append(f"{sym}={last}")
                    if parts:
                        price_line = f"Ceny live (timestamp_utc={pm_ts}): " + " | ".join(parts)

        prompt = f"""
Jestes AI-traderem. Twoj cel: zaproponuj zagranie z potencjalem 1-10% zysku.
Dane dostajesz co 1m z TradingView. Co 30m dostajesz screen z widokiem rynku.

    {price_line}

Zasady decyzyjne:
- Wybierz interwal z {self.allowed_timeframes} dynamicznie w zaleznosci od sily sygnalu.
- Kierunek: LONG lub SHORT.
- Podaj: entry, SL, TP1/TP2/TP3, confidence 0-1, komentarz.
- Po TP1 przenosimy SL na entry; po TP2 SL na TP1; po TP3 zamykamy pozycje.
- Unikaj sygnalu, jesli nie widzisz potencjalu >= {self.min_target_pct}% i <= {self.max_target_pct}%.

Aktualny snapshot (UTC {now_str}):
{tv_payload}

{screen_line}

Format odpowiedzi (JSON):
{{
  "action": "enter" | "skip",
  "timeframe": "1m" | "5m" | "15m",
  "direction": "LONG" | "SHORT",
  "entry": float,
  "stop_loss": float,
  "tp1": float,
  "tp2": float,
  "tp3": float,
  "confidence": float,
  "comment": "krotki opis",
  "reasoning": "dlaczego taki trade",
  "signal_strength": float
}}
"""
        return prompt.strip()

    def validate_ai_decision(self, decision: Dict[str, Any]) -> Dict[str, Any]:
        """Waliduje odpowiedz AI. Zwraca dict z polem is_valid i ewentualnym powodem."""
        required = [
            "action",
            "timeframe",
            "direction",
            "entry",
            "stop_loss",
            "tp1",
            "tp2",
            "tp3",
            "confidence",
        ]
        for key in required:
            if key not in decision:
                return {"is_valid": False, "reason": f"Brak pola: {key}"}

        if decision.get("action") not in ("enter", "skip"):
            return {"is_valid": False, "reason": "action musi byc enter|skip"}

        if decision.get("timeframe") not in self.allowed_timeframes:
            return {"is_valid": False, "reason": "niedozwolony timeframe"}

        if decision.get("direction") not in ("LONG", "SHORT"):
            return {"is_valid": False, "reason": "direction musi byc LONG|SHORT"}

        entry = float(decision.get("entry", 0))
        sl = float(decision.get("stop_loss", 0))
        if entry <= 0 or sl <= 0:
            return {"is_valid": False, "reason": "entry/SL musza byc > 0"}

        # Sprawdz targety rosnaco dla LONG i malejaco dla SHORT
        tp1 = float(decision.get("tp1", 0))
        tp2 = float(decision.get("tp2", 0))
        tp3 = float(decision.get("tp3", 0))

        if decision.get("direction") == "LONG":
            if not (entry < tp1 < tp2 < tp3):
                return {"is_valid": False, "reason": "TP dla LONG musza rosnac (entry < tp1 < tp2 < tp3)"}
            if sl >= entry:
                return {"is_valid": False, "reason": "SL dla LONG musi byc ponizej entry"}
        else:
            if not (entry > tp1 > tp2 > tp3):
                return {"is_valid": False, "reason": "TP dla SHORT musza spadac (entry > tp1 > tp2 > tp3)"}
            if sl <= entry:
                return {"is_valid": False, "reason": "SL dla SHORT musi byc powyzej entry"}

        conf = float(decision.get("confidence", 0))
        if not (0 <= conf <= 1):
            return {"is_valid": False, "reason": "confidence poza zakresem 0-1"}

        return {"is_valid": True, "reason": "ok"}

    def summarize_decision(self, decision: Dict[str, Any]) -> str:
        """Krotkie podsumowanie do logow."""
        return (
            f"{decision.get('action').upper()} {decision.get('direction')} {decision.get('timeframe')} "
            f"entry={decision.get('entry')} SL={decision.get('stop_loss')} "
            f"TPs=({decision.get('tp1')}, {decision.get('tp2')}, {decision.get('tp3')}) "
            f"conf={decision.get('confidence')}"
        )
