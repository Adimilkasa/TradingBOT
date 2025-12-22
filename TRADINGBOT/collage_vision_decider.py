# -*- coding: utf-8 -*-
"""Collage Vision decider.

One OpenAI Vision call for a 2x2 TradingView collage:
- rows = symbols (top/bottom)
- cols = timeframes (left/right)

Used to produce per-symbol tactical decisions based directly on the image.
"""

from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from openai import OpenAI

try:
    from dotenv import load_dotenv  # type: ignore
except Exception:  # pragma: no cover
    load_dotenv = None


BOT_DIR = Path(__file__).parent


def _load_env_file_fallback(env_path: str) -> None:
    """Load KEY=VALUE pairs into process env (minimal fallback for python-dotenv)."""
    try:
        p = Path(env_path)
        if not p.exists():
            return
        for raw_line in p.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and (key not in os.environ):
                os.environ[key] = value
    except Exception:
        return


def _ensure_env_loaded() -> None:
    env_path = os.getenv("OPENAI_ENV_PATH", r"C:\Users\mm\Documents\secret\.env")
    if load_dotenv is not None:
        try:
            load_dotenv(env_path)
            return
        except Exception:
            pass
    _load_env_file_fallback(env_path)


def _symbol_key(symbol: str) -> str:
    s = str(symbol or "").strip().upper()
    s = s.split(":", 1)[0]
    s = s.replace("/", "")
    s = "".join(ch for ch in s if ch.isalnum())
    return s


def _image_to_data_url(path: Path, width: int, quality: int) -> str:
    """Best-effort JPEG shrink+compress to keep tokens/cost down."""
    try:
        from PIL import Image  # type: ignore

        with Image.open(path) as im:
            im = im.convert("RGB")
            if width and im.width > width:
                new_h = int(im.height * (width / im.width))
                im = im.resize((width, max(1, new_h)))

            buf = BytesIO()
            q = min(95, max(30, int(quality)))
            im.save(buf, format="JPEG", quality=q, optimize=True)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
    except Exception:
        raw = path.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        # We assume JPG collage.
        return f"data:image/jpeg;base64,{b64}"


def call_collage_vision_decisions(
    collage_path: Path,
    symbols: List[str],
    *,
    timeframes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Return decisions for the provided symbols from a 2x2 collage.

    Output is a JSON object parsed into dict.
    """

    _ensure_env_loaded()

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("Missing OPENAI_API_KEY in environment/.env")

    model = os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini")
    detail = os.getenv("OPENAI_VISION_DETAIL", "low")
    width = int(os.getenv("VISION_IMAGE_WIDTH", "1024"))
    quality = int(os.getenv("VISION_IMAGE_QUALITY", "80"))
    max_tokens = int(os.getenv("VISION_MAX_TOKENS", "900"))

    tf_cols = ["15m", "5m"] if not timeframes else list(timeframes)

    if len(symbols) != 2:
        raise ValueError(f"collage vision expects exactly 2 symbols, got {len(symbols)}")
    if tf_cols != ["15m", "5m"]:
        # Keep it explicit for anti-mixing.
        raise ValueError(f"collage vision expects cols ['15m','5m'], got {tf_cols}")

    row_keys = [_symbol_key(s) for s in symbols]
    if any(not k for k in row_keys):
        raise ValueError(f"invalid symbols for collage rows: {symbols}")

    collage_path = Path(collage_path)
    if not collage_path.exists():
        raise FileNotFoundError(f"collage image not found: {collage_path}")

    timeout_total_s = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "90"))
    timeout_connect_s = float(os.getenv("OPENAI_TIMEOUT_CONNECT_SECONDS", str(min(10.0, timeout_total_s))))
    timeout_read_s = float(os.getenv("OPENAI_TIMEOUT_READ_SECONDS", str(timeout_total_s)))
    timeout_write_s = float(os.getenv("OPENAI_TIMEOUT_WRITE_SECONDS", str(timeout_total_s)))
    timeout_pool_s = float(os.getenv("OPENAI_TIMEOUT_POOL_SECONDS", str(timeout_total_s)))

    client = OpenAI(
        api_key=api_key,
        timeout=httpx.Timeout(
            connect=timeout_connect_s,
            read=timeout_read_s,
            write=timeout_write_s,
            pool=timeout_pool_s,
        ),
    )

    data_url = _image_to_data_url(collage_path, width=width, quality=quality)

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    prompt = (
        "You are an expert crypto technical analyst. This output will be consumed by an automated bot. "
        "Return ONLY valid JSON (no markdown, no commentary).\n\n"
        "IMAGE CONTEXT:\n"
        "- The image is a TradingView COLLAGE with labels in the TOP-LEFT of each tile.\n"
        "- Layout is FIXED: rows = symbols, cols = timeframes.\n"
        f"- Symbols (rows, in order): {row_keys[0]} (top row), {row_keys[1]} (bottom row).\n"
        "- Timeframes (cols, in order): 15m (left col), 5m (right col).\n"
        "- You must NOT invent or guess other symbols/timeframes.\n\n"
        "TASK:\n"
        "For EACH symbol, analyze BOTH tiles (15m + 5m) and output exactly ONE most probable decision.\n"
        "IMPORTANT: Do NOT output absolute prices (entry/SL/TP). You may not be able to read price precisely from the image.\n"
        "Instead, output SL/TP as PERCENT distances from the entry (market_now). The bot will use its own last 1m close as entry_price.\n\n"
        "OUTPUT SCHEMA (STRICT):\n"
        "{\n"
        "  \"timestamp_utc\": \"YYYY-MM-DDTHH:MM:SSZ\",\n"
        "  \"layout\": {\"rows\": [\"SYMBOL1\",\"SYMBOL2\"], \"cols\": [\"15m\",\"5m\"]},\n"
        "  \"symbols\": {\n"
        "    \"SYMBOL1\": {\n"
        "      \"action\": \"GO\"|\"NO\",\n"
        "      \"direction\": \"LONG\"|\"SHORT\"|null,\n"
        "      \"confidence_0_1\": 0.0,\n"
        "      \"entry_type\": \"market_now\"|null,\n"
        "      \"sl_percent\": number|null,\n"
        "      \"tp_percent\": number|null,\n"
        "      \"note\": string\n"
        "    },\n"
        "    \"SYMBOL2\": { ... same fields ... }\n"
        "  }\n"
        "}\n\n"
        "CONSTRAINTS:\n"
        "- Output EXACTLY these two symbol keys and no others.\n"
        "- If action=GO: direction, sl_percent and tp_percent MUST be provided.\n"
        "- sl_percent and tp_percent are percent distances from entry, e.g. 1.2 means 1.2%.\n"
        "- For intraday (15m-based execution): aim SL in [0.6, 3.5] and TP in [1.0, 6.0].\n"
        "- Keep risk:reward reasonable: prefer tp_percent >= 1.2 * sl_percent.\n"
        "- confidence_0_1 must be between 0 and 1.\n"
        "- Keep note short (<= 25 words).\n\n"
        f"timestamp_utc to use: {ts}\n"
    )

    messages: Any = [
        {"role": "system", "content": "Return only JSON."},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url, "detail": detail}},
            ],
        },
    ]

    completion = client.chat.completions.create(
        model=model,
        messages=messages,
        response_format={"type": "json_object"},
        temperature=0.0,
        max_tokens=max_tokens,
    )

    content = (completion.choices[0].message.content if completion.choices else None) or "{}"
    try:
        return json.loads(content)
    except Exception:
        # Best-effort cleanup
        cleaned = str(content or "").strip().strip("`")
        return json.loads(cleaned)
