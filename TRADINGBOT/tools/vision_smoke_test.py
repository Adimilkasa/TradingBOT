r"""Vision smoke test: send the latest collage/screenshot to OpenAI and print the response.

Reads:
- ai_tv_screen.json (expects {path: "screenshots/..."})

Usage (PowerShell):
  Set-Location "...\TRADINGBOT"
  & ".venv\Scripts\python.exe" tools\vision_smoke_test.py

Env vars:
- OPENAI_API_KEY (required)
- OPENAI_VISION_MODEL (default: gpt-4o-mini)
- VISION_IMAGE_WIDTH (default: 1024)
- VISION_IMAGE_QUALITY (default: 80)
- VISION_DOTENV_PATH (optional; default tries C:\Users\mm\Documents\secret\.env then local .env)

Outputs:
- ai_response_vision_smoke.json
"""

import base64
import json
import os
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from datetime import datetime, timezone

from dotenv import load_dotenv
from openai import OpenAI
from PIL import Image


def _try_load_env() -> None:
    dotenv_path = os.getenv("VISION_DOTENV_PATH")
    candidates = [
        dotenv_path,
        r"C:\Users\mm\Documents\secret\.env",
        str(Path(".env").resolve()),
    ]
    for p in candidates:
        if not p:
            continue
        try:
            if Path(p).exists():
                load_dotenv(p)
                return
        except Exception:
            continue


def _image_to_data_url(path: Path, width: int, quality: int) -> str:
    with Image.open(path) as im:
        im = im.convert("RGB")
        if width and im.width > width:
            new_h = int(im.height * (width / im.width))
            im = im.resize((width, max(1, new_h)))

        buf = BytesIO()
        q = min(95, max(30, quality))
        im.save(buf, format="JPEG", quality=q, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"


def main() -> None:
    _try_load_env()

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("Missing OPENAI_API_KEY in environment/.env")

    model = os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini")
    detail = os.getenv("OPENAI_VISION_DETAIL", "low")
    width = int(os.getenv("VISION_IMAGE_WIDTH", "1024"))
    quality = int(os.getenv("VISION_IMAGE_QUALITY", "80"))
    timeout_s = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "90"))
    max_tokens = int(os.getenv("VISION_MAX_TOKENS", "1200"))

    screen_json = Path("ai_tv_screen.json")
    if not screen_json.exists():
        raise RuntimeError("ai_tv_screen.json not found")

    meta = json.loads(screen_json.read_text(encoding="utf-8"))
    rel = meta.get("path")
    if not rel:
        raise RuntimeError("ai_tv_screen.json missing 'path'")

    img_path = Path(rel)
    if not img_path.exists():
        # Try relative to repo root
        img_path = (Path.cwd() / rel).resolve()

    if not img_path.exists():
        raise RuntimeError(f"Image not found: {rel}")

    client = OpenAI(api_key=api_key, timeout=timeout_s)

    # 1) Text-only ping (cheap) to verify connectivity
    ping = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": "Reply with: OK"}],
        max_tokens=5,
        temperature=0.0,
    )
    ping_text = ping.choices[0].message.content if ping.choices else ""
    print(f"Ping response: {ping_text}")

    # 2) Vision call with the current collage/screenshot
    img_size = img_path.stat().st_size
    print(f"Image: {img_path} ({img_size} bytes)")
    data_url = _image_to_data_url(img_path, width=width, quality=quality)
    print(f"Prepared data URL (detail={detail}, width={width}, quality={quality})")

    # NOTE: OpenAI API is stateless; if you want the model to "remember" trades/positions,
    # you must pass that state each call (e.g., open positions + recent closed trades summary).
    state_path = Path("ai_state.json")
    state_summary = ""
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            # keep it short (avoid expensive tokens in a smoke test)
            state_summary = json.dumps(state, ensure_ascii=False)[:2000]
        except Exception:
            state_summary = ""

    prompt = (
        "You are an expert crypto technical analyst. This output will be consumed by an automated bot. "
        "Return ONLY valid JSON (no markdown, no commentary).\n\n"
        "CONTEXT:\n"
        "- The image is a TradingView COLLAGE with labels in the top-left of each tile.\n"
        "- Layout is fixed: rows = symbols, cols = timeframes.\n"
        "- Symbols (rows, in order): BTCUSDT, ETHUSDT, DOGEUSDT, SUIUSDT.\n"
        "- Timeframes (cols, in order): daily, 15m.\n"
        "- We trade on 15m. Daily is context only.\n"
        "- Target profit preference: allow SMALL wins 1–2% often (up to ~4–6/day), but also look for bigger moves >6% when justified.\n"
        "- Bot executes on Bybit with x10 leverage. You MUST still propose a protective stop.\n"
        "- If a field cannot be inferred from the image, set it to null and explain briefly in 'note'.\n\n"
        "(Optional) CURRENT BOT STATE (if provided):\n"
        + (state_summary if state_summary else "<none>")
        + "\n\n"
        "TASK:\n"
        "For EACH of the 4 symbols, read BOTH tiles (daily + 15m) and produce a 15m trade recommendation: "
        "ENTER_LONG / ENTER_SHORT / HOLD / CLOSE (if state indicates an open position).\n"
        "Do NOT invent other symbols. Do NOT output fewer/more than these 4.\n\n"
        "OUTPUT SCHEMA (STRICT):\n"
        "{\n"
        "  \"timestamp_utc\": \"YYYY-MM-DDTHH:MM:SSZ\",\n"
        "  \"layout\": {\"rows\": [\"BTCUSDT\",\"ETHUSDT\",\"DOGEUSDT\",\"SUIUSDT\"], \"cols\": [\"daily\",\"15m\"]},\n"
        "  \"symbols\": {\n"
        "    \"BTCUSDT\": {\n"
        "      \"daily_bias\": \"BULLISH\"|\"BEARISH\"|\"NEUTRAL\"|null,\n"
        "      \"m15_bias\": \"BULLISH\"|\"BEARISH\"|\"NEUTRAL\"|null,\n"
        "      \"confidence_0_1\": 0.0,\n"
        "      \"key_levels\": {\"support\": [number], \"resistance\": [number]},\n"
        "      \"indicators_seen\": [string],\n"
        "      \"action\": \"ENTER_LONG\"|\"ENTER_SHORT\"|\"HOLD\"|\"CLOSE\",\n"
        "      \"order\": {\n"
        "        \"type\": \"market\"|\"limit\"|null,\n"
        "        \"entry_price\": number|null,\n"
        "        \"stop_loss\": number|null,\n"
        "        \"take_profit\": number|null,\n"
        "        \"take_profit_pct\": number|null\n"
        "      },\n"
        "      \"trailing\": {\"enabled\": boolean, \"trail_pct\": number|null} ,\n"
        "      \"note\": string\n"
        "    },\n"
        "    \"ETHUSDT\": { ... same fields ... },\n"
        "    \"DOGEUSDT\": { ... },\n"
        "    \"SUIUSDT\": { ... }\n"
        "  }\n"
        "}\n\n"
        "CONSTRAINTS:\n"
        "- take_profit_pct MUST be between 1 and 8 if action is ENTER_*.\n"
        "- Prefer take_profit_pct >= 6 only when structure supports it.\n"
        "- Always set stop_loss for ENTER_* (never null).\n"
        "- Keep key_levels realistic (use numbers visible on chart)."
    )

    print("Sending vision request...")
    completion = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": "Return only JSON."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url, "detail": detail}},
                ],
            },
        ],
        response_format={"type": "json_object"},
        temperature=0.0,
        max_tokens=max_tokens,
    )

    content = completion.choices[0].message.content if completion.choices else "{}"
    print("\nVision response:\n")
    print(content)

    out = Path("ai_response_vision_smoke.json")
    # Atomic-ish write to avoid leaving a partially-written JSON if interrupted.
    with NamedTemporaryFile("w", delete=False, encoding="utf-8", dir=str(out.parent), suffix=".tmp") as tf:
        tf.write(content)
        tmp_path = Path(tf.name)
    tmp_path.replace(out)

    try:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"\nSaved: {out} (at {ts})")
    except Exception:
        print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
