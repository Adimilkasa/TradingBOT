r"""AI system self-check.

Checks:
- Bybit connectivity (ccxt client + tickers)
- OpenAI connectivity (text ping)
- TradingView screenshot/collage availability (ai_tv_screen.json -> file exists)
- Price monitor freshness (ai_state.json -> price_monitor within max age)

Env vars:
- SELFTEST_SYMBOLS: comma-separated (default: BTC/USDT:USDT,ETH/USDT:USDT,DOGE/USDT:USDT,SUI/USDT:USDT)
- SELFTEST_USE_ACTIVE_SLOTS: if enabled and SELFTEST_SYMBOLS is empty, use symbols from active_slots.json (default: 1)
- SELFTEST_AUTO_CAPTURE_5M: if enabled, try to auto-capture missing/invalid 5m screenshots during self-check (default: 0)
- SELFTEST_AUTO_REFRESH_PRICE_MONITOR: if enabled, try to refresh ai_state.json->price_monitor by running price_monitor_30s.py once when stale/missing (default: 1)
- SELFTEST_PRICE_MONITOR_TIMEOUT_SECONDS: subprocess timeout for the one-off price monitor refresh (default: 25)
- SELFTEST_TV_CAPTURE_TIMEOUT_SECONDS: subprocess timeout for the one-off capture (default: 120)
- SELFTEST_TV_EXCHANGE: TradingView exchange for the capture (default: BYBIT)
- SELFTEST_MAX_PRICE_AGE_SECONDS: default 120
- OPENAI_VISION_MODEL: used for ping model (default: gpt-4o-mini)

Usage:
  Set-Location "...\\TRADINGBOT"
  & "..\\.venv\\Scripts\\python.exe" tools\\ai_system_selfcheck.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import multiprocessing as mp
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Ensure repo root importable when running from tools/
sys.path.append(str(Path(__file__).resolve().parents[1]))

from account_info import create_bybit_client


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _parse_symbols(raw: str) -> List[str]:
    symbols = [s.strip() for s in (raw or "").split(",") if s.strip()]
    if symbols:
        return symbols
    return ["BTC/USDT:USDT", "ETH/USDT:USDT", "DOGE/USDT:USDT", "SUI/USDT:USDT"]


def _truthy_env(name: str, default: str = "0") -> bool:
    return str(os.getenv(name, default)).strip().lower() in {"1", "true", "yes", "y", "on"}


def _is_tcp_port_open(host: str, port: int, timeout_s: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=float(timeout_s)):
            return True
    except Exception:
        return False


def _symbols_from_active_slots() -> List[str]:
    """Best-effort: read current slot symbols from active_slots.json."""
    # Try cwd first (when launched from TRADINGBOT/), then repo root relative.
    candidates = [Path("active_slots.json"), Path(__file__).resolve().parents[1] / "active_slots.json"]
    for p in candidates:
        meta = _read_json(p)
        if not meta:
            continue
        slots = meta.get("slots")
        if not isinstance(slots, dict):
            continue
        out: List[str] = []
        for key in ("A", "B"):
            s = slots.get(key)
            if not isinstance(s, dict):
                continue
            sym = s.get("symbol")
            if isinstance(sym, str) and sym.strip():
                out.append(sym.strip())
        if out:
            return out
    return []


def _worker_fetch_ticker(symbol: str, q: "mp.Queue") -> None:
    try:
        ex = create_bybit_client()
        t = ex.fetch_ticker(symbol)
        last = t.get("last") or t.get("close")
        q.put((symbol, True, last))
    except Exception as e:
        q.put((symbol, False, str(e)))


def check_bybit(symbols: List[str]) -> Tuple[bool, str]:
    try:
        # Validate that we can create a client (API keys loaded, ccxt import OK, etc.)
        create_bybit_client()
    except Exception as e:
        return False, f"Bybit: nie moge utworzyc klienta: {e}"

    # On Windows, multiprocessing-based checks can hang in some environments.
    # Default to a sequential mode; enable MP explicitly if desired.
    use_mp = _truthy_env("SELFTEST_BYBIT_MULTIPROCESS", "0")
    timeout_s = float(os.getenv("SELFTEST_BYBIT_TIMEOUT_SECONDS", "8"))

    errors = []
    if not use_mp:
        ex = create_bybit_client()
        for sym in symbols:
            try:
                t = ex.fetch_ticker(sym)
                last = t.get("last") or t.get("close")
                if last is None:
                    errors.append(f"{sym}: ticker bez last/close")
            except Exception as e:
                errors.append(f"{sym}: {e}")
    else:
        # Hard timeout per ticker to avoid hanging the whole system on a stuck request.
        ctx = mp.get_context("spawn")
        for sym in symbols:
            q: "mp.Queue" = ctx.Queue()
            p = ctx.Process(target=_worker_fetch_ticker, args=(sym, q), daemon=True)
            p.start()

            p.join(timeout=timeout_s)
            if p.is_alive():
                p.terminate()
                p.join(timeout=2)
                errors.append(f"{sym}: timeout after {timeout_s:.0f}s")
                continue

            try:
                symbol, ok, last = q.get_nowait()
            except Exception:
                errors.append(f"{sym}: no result returned")
                continue

            if not ok:
                errors.append(f"{symbol}: {last}")
                continue

            if last is None:
                errors.append(f"{symbol}: ticker bez last/close")

    if errors:
        return False, "Bybit: bledy tickera: " + "; ".join(errors)

    return True, "Bybit: OK (tickery dzialaja)"


def check_openai() -> Tuple[bool, str]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return False, "OpenAI: brak OPENAI_API_KEY (sprawdz .env)"

    try:
        from openai import OpenAI

        model = os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini")
        client = OpenAI(api_key=api_key, timeout=float(os.getenv("OPENAI_TIMEOUT_SECONDS", "30")))
        r = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "Reply with: OK"}],
            max_tokens=5,
            temperature=0.0,
        )
        txt = r.choices[0].message.content if r.choices else ""
        if "OK" not in (txt or ""):
            return False, f"OpenAI: nieoczekiwana odpowiedz ping: {txt!r}"
        return True, f"OpenAI: OK (model={model})"
    except Exception as e:
        return False, f"OpenAI: blad polaczenia: {e}"


def check_tv_screen() -> Tuple[bool, str]:
    meta = _read_json(Path("ai_tv_screen.json"))
    if not meta:
        return False, "TV screen: brak ai_tv_screen.json lub niepoprawny JSON"

    rel = meta.get("path")
    if not rel:
        return False, "TV screen: ai_tv_screen.json nie ma pola 'path'"

    p = Path(rel)
    if not p.exists():
        p = (Path.cwd() / rel).resolve()
    if not p.exists():
        return False, f"TV screen: plik nie istnieje: {rel}"

    size = p.stat().st_size
    return True, f"TV screen: OK ({p} | {size} bytes)"


def _tv_symbol_from_ccxt(symbol: str) -> str:
    s = str(symbol or "").strip().upper()
    if s.endswith(".P"):
        return s
    if ":" in s:
        s = s.split(":", 1)[0]
    if "/" in s:
        base = s.split("/", 1)[0]
        return f"{base}USDT.P"
    return s


def _is_valid_vision_5m_screenshot(path: Path, right_energy_min_ratio: float = 0.25) -> bool:
    """Best-effort gate for 5m screenshots: require right-edge action dominance.

    If Pillow isn't available, return True (don't block self-check).
    """
    try:
        from PIL import Image
    except Exception:
        return True

    try:
        with Image.open(path) as im:
            im = im.convert("L")
            w, h = im.size
            if w < 300 or h < 200:
                return True

            left = 0
            right = int(w * 0.93)
            top = int(h * 0.10)
            bottom = int(h * 0.78)
            if right <= left + 50 or bottom <= top + 50:
                roi = im
            else:
                roi = im.crop((left, top, right, bottom))

            roi.thumbnail((360, 220))
            rw, rh = roi.size
            if rw < 60 or rh < 40:
                return True

            data = roi.tobytes()  # grayscale
            if not data:
                return True

            energies = [0] * rw
            for y in range(rh):
                row_start = y * rw
                prev = data[row_start]
                for x in range(1, rw):
                    cur = data[row_start + x]
                    energies[x] += abs(int(cur) - int(prev))
                    prev = cur

            total = sum(energies)
            if total <= 0:
                return True

            right_start = int(rw * 0.80)
            right_energy = sum(energies[right_start:])
            ratio = right_energy / total
            thr = max(0.0, min(1.0, float(right_energy_min_ratio)))
            return ratio >= thr
    except Exception:
        return True


def check_tv_5m_valid(symbols: List[str]) -> Tuple[bool, str]:
    ok, msg, _, _ = check_tv_5m_valid_details(symbols)
    return ok, msg


def check_tv_5m_valid_details(symbols: List[str]) -> Tuple[bool, str, List[str], List[str]]:
    """Return (ok, message, missing_tv_symbols, invalid_tv_symbols)."""
    strict = str(os.getenv("VISION_5M_STRICT_SCREENSHOT", "1")).strip().lower() not in {"0", "false", "no", "off"}
    if not strict:
        return True, "TV 5m framing: strict gate disabled", [], []

    shots_dir = Path(os.getenv("TV_SCREENSHOTS_DIR", ".runtime/screenshots"))
    if not shots_dir.is_absolute():
        shots_dir = (Path.cwd() / shots_dir).resolve()
    if not shots_dir.exists():
        return False, f"TV 5m framing: screenshots dir missing: {shots_dir}", [], []

    try:
        ratio_thr = float(os.getenv("VISION_5M_RIGHT_ENERGY_MIN_RATIO", "0.25"))
    except Exception:
        ratio_thr = 0.25

    missing: List[str] = []
    invalid: List[str] = []
    for sym in symbols:
        tv_sym = _tv_symbol_from_ccxt(sym)
        candidates = list(shots_dir.glob(f"{tv_sym}_5m_*.png"))
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        candidates = candidates[:5]
        if not candidates:
            missing.append(tv_sym)
            continue

        ok_any = False
        for p in candidates:
            if _is_valid_vision_5m_screenshot(p, right_energy_min_ratio=ratio_thr):
                ok_any = True
                break
        if not ok_any:
            invalid.append(tv_sym)

    if missing or invalid:
        parts = []
        if missing:
            parts.append("missing=" + ",".join(missing))
        if invalid:
            parts.append("left-dominant=" + ",".join(invalid))
        return False, "TV 5m framing: no valid 5m screenshot for: " + " | ".join(parts), missing, invalid

    return True, "TV 5m framing: OK (valid 5m screenshots found)", [], []


def _run_tv_capture_5m(tv_symbols: List[str]) -> Tuple[bool, str]:
    """One-off capture for the provided TV symbols on 5m.

    Requires Chrome running with --remote-debugging-port and a logged-in TradingView session.
    """
    if not tv_symbols:
        return True, "TV 5m capture: nothing to capture"

    try:
        timeout_s = float(os.getenv("SELFTEST_TV_CAPTURE_TIMEOUT_SECONDS", "120"))
    except Exception:
        timeout_s = 120.0

    exchange = (os.getenv("SELFTEST_TV_EXCHANGE", "BYBIT") or "BYBIT").strip()

    shots_dir = Path(os.getenv("TV_SCREENSHOTS_DIR", ".runtime/screenshots"))
    if not shots_dir.is_absolute():
        shots_dir = (Path.cwd() / shots_dir).resolve()

    before: dict[str, set[str]] = {}
    try:
        for s in tv_symbols:
            before[s] = {p.name for p in shots_dir.glob(f"{s}_5m_*.png")}
    except Exception:
        before = {s: set() for s in tv_symbols}

    env = dict(os.environ)
    env["TV_EXCHANGE"] = exchange
    env["TV_SYMBOLS"] = ",".join(tv_symbols)
    env["TV_INTERVALS"] = "5"
    env["TV_MAKE_COLLAGE"] = "0"
    # Ensure capture doesn't hang indefinitely.
    env.setdefault("TV_PAGELOAD_TIMEOUT_SECONDS", "25")
    env.setdefault("TV_SCRIPT_TIMEOUT_SECONDS", "25")
    env.setdefault("TV_CAPTURE_RETRIES", "2")

    script_path = (Path(__file__).resolve().parents[0] / "tv_capture_batch.py").resolve()
    cmd = [sys.executable, str(script_path)]
    try:
        r = subprocess.run(cmd, env=env, cwd=str(Path.cwd()), timeout=timeout_s, capture_output=True, text=True)
        out_tail = ((r.stdout or "") + "\n" + (r.stderr or ""))[-4000:]

        if r.returncode != 0:
            return False, f"TV 5m capture: failed (code={r.returncode}) tail=\n{out_tail}"

        # Verify that new files were actually produced for at least one requested symbol.
        produced_any = False
        try:
            for s in tv_symbols:
                after = {p.name for p in shots_dir.glob(f"{s}_5m_*.png")}
                if len(after - before.get(s, set())) > 0:
                    produced_any = True
                    break
        except Exception:
            produced_any = True

        if not produced_any:
            return False, f"TV 5m capture: finished but no new 5m screenshots were created. tail=\n{out_tail}"

        return True, "TV 5m capture: OK"
    except subprocess.TimeoutExpired:
        return False, f"TV 5m capture: timeout after {timeout_s:.0f}s"
    except Exception as e:
        return False, f"TV 5m capture: error: {e}"


def _run_price_monitor_once(symbols: List[str], force_symbols: bool) -> Tuple[bool, str]:
    """Best-effort: run price_monitor_30s.py once to refresh ai_state.json."""
    try:
        timeout_s = float(os.getenv("SELFTEST_PRICE_MONITOR_TIMEOUT_SECONDS", "25"))
    except Exception:
        timeout_s = 25.0

    env = dict(os.environ)
    env["PRICE_MONITOR_ONCE"] = "1"

    if force_symbols and symbols:
        env["PRICE_MONITOR_SYMBOLS"] = ",".join(symbols)
        # Force the monitor to ignore active_slots.json even if it exists.
        env["PRICE_MONITOR_ACTIVE_SLOTS_PATH"] = str((Path.cwd() / "__no_active_slots__.json").resolve())

    script_path = (Path(__file__).resolve().parents[0] / "price_monitor_30s.py").resolve()
    cmd = [sys.executable, str(script_path)]

    try:
        r = subprocess.run(cmd, env=env, cwd=str(Path.cwd()), timeout=timeout_s, capture_output=True, text=True)
        out_tail = ((r.stdout or "") + "\n" + (r.stderr or ""))[-2000:]
        if r.returncode != 0:
            return False, f"Price monitor refresh: failed (code={r.returncode}) tail=\n{out_tail}"
        return True, "Price monitor refresh: OK"
    except subprocess.TimeoutExpired:
        return False, f"Price monitor refresh: timeout after {timeout_s:.0f}s"
    except Exception as e:
        return False, f"Price monitor refresh: error: {e}"


def check_price_monitor(max_age_s: float) -> Tuple[bool, str]:
    st = _read_json(Path("ai_state.json"))
    if not st:
        return False, "State: brak ai_state.json"

    pm = st.get("price_monitor")
    if not isinstance(pm, dict):
        return False, "State: brak price_monitor (uruchom price_monitor_30s.py)"

    ts = pm.get("timestamp_utc")
    if not ts:
        return False, "State: price_monitor bez timestamp_utc"

    try:
        # Example: 2025-12-13T21:23:05Z
        parsed = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        age_s = (datetime.now(timezone.utc) - parsed).total_seconds()
        if age_s > max_age_s:
            return False, f"State: price_monitor za stary ({int(age_s)}s > {int(max_age_s)}s)"
        return True, f"State: OK (age={int(age_s)}s, timestamp_utc={ts})"
    except Exception:
        # If parsing fails, still report presence.
        return True, f"State: OK (timestamp_utc={ts}, age=unknown)"


def main() -> None:
    print("=" * 80)
    print("AI SYSTEM SELF-CHECK")
    print("=" * 80)
    print(f"UTC now: {_utc_now()}")

    # Output control: hide warnings if desired.
    # Default ON to keep startup logs clean.
    hide_warnings = _truthy_env("SELFTEST_HIDE_WARNINGS", "1")

    raw_syms = os.getenv("SELFTEST_SYMBOLS", "")
    use_slots = str(os.getenv("SELFTEST_USE_ACTIVE_SLOTS", "1")).strip().lower() not in {"0", "false", "no", "off"}
    if raw_syms.strip():
        symbols = _parse_symbols(raw_syms)
    elif use_slots:
        symbols = _symbols_from_active_slots() or _parse_symbols("")
    else:
        symbols = _parse_symbols("")
    max_age_s = float(os.getenv("SELFTEST_MAX_PRICE_AGE_SECONDS", "120"))
    live = str(os.getenv("ENABLE_LIVE_TRADING", "0")).strip().lower() in {"1", "true", "yes"}

    checks = []

    ok, msg = check_bybit(symbols)
    checks.append((ok, msg, "required"))

    ok, msg = check_openai()
    checks.append((ok, msg, "required"))

    ok, msg = check_tv_screen()
    checks.append((ok, msg, "required"))

    auto_capture = str(os.getenv("SELFTEST_AUTO_CAPTURE_5M", "0")).strip().lower() in {"1", "true", "yes"}
    ok_5m, msg_5m, missing_tv, invalid_tv = check_tv_5m_valid_details(symbols)
    if (not ok_5m) and auto_capture:
        to_capture = sorted(set(missing_tv + invalid_tv))
        tv_host = (os.getenv("TV_DEBUG_HOST", "127.0.0.1") or "127.0.0.1").strip()
        try:
            tv_port = int(os.getenv("TV_DEBUG_PORT", "9222"))
        except Exception:
            tv_port = 9222

        if not _is_tcp_port_open(tv_host, tv_port):
            checks.append(
                (
                    False,
                    f"TV 5m capture: skipped (Chrome remote debugging not reachable at {tv_host}:{tv_port}). Start Chrome with --remote-debugging-port={tv_port} and login to TradingView.",
                    "warn",
                )
            )
        else:
            cap_ok, cap_msg = _run_tv_capture_5m(to_capture)
            checks.append((cap_ok, cap_msg, "warn"))
            ok_5m, msg_5m, _, _ = check_tv_5m_valid_details(symbols)

    checks.append((ok_5m, msg_5m, "warn"))

    ok, msg = check_price_monitor(max_age_s)
    auto_refresh_pm = _truthy_env("SELFTEST_AUTO_REFRESH_PRICE_MONITOR", "1")
    if (not ok) and auto_refresh_pm:
        # If SELFTEST_SYMBOLS is explicitly provided, prefer those over active slots.
        refresh_ok, refresh_msg = _run_price_monitor_once(symbols, force_symbols=bool(raw_syms.strip()))
        checks.append((refresh_ok, refresh_msg, "warn"))
        ok, msg = check_price_monitor(max_age_s)

    # Price monitor is used for scale-sanity and better safety, but the system can still run without it.
    # In LIVE mode we require it to be fresh; in DRY-RUN we only warn.
    checks.append((ok, msg, "required" if live else "warn"))

    print()
    all_ok = True
    had_warnings = False
    for item in checks:
        if len(item) == 2:
            ok, msg = item  # type: ignore[misc]
            severity = "required"
        else:
            ok, msg, severity = item  # type: ignore[misc]

        if ok:
            print(f"[OK] {msg}")
            continue

        if severity == "warn":
            had_warnings = True
            if not hide_warnings:
                print(f"[WARN] {msg}")
            continue

        print(f"[FAIL] {msg}")
        all_ok = False

    print()
    if all_ok:
        if live:
            print("Wynik: OK — LIVE readiness wygląda dobrze.")
        else:
            if hide_warnings:
                print("Wynik: OK — DRY-RUN readiness wygląda dobrze.")
            else:
                if had_warnings:
                    print("Wynik: OK — DRY-RUN readiness wygląda dobrze (ostrzeżenia nie blokują).")
                else:
                    print("Wynik: OK — DRY-RUN readiness wygląda dobrze.")
    else:
        print("Wynik: FAIL — napraw powyzsze problemy przed uruchomieniem transakcji AI.")


if __name__ == "__main__":
    main()
