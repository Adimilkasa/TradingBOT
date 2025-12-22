r"""Create a TradingView collage from the newest already-captured screenshots.

Why:
- Selenium capture can be slow/flaky; for quality checks we often just want to re-stitch
  the latest screenshots at a higher resolution.

Inputs (env vars):
- TV_SCREENSHOTS_DIR (default: .runtime/screenshots)
- TV_SYMBOLS (default: SUIUSDT)
- TV_INTERVALS (default: 1,5,15,60)
- TV_COLLAGE_WIDTH (default: 1920)
- TV_COLLAGE_FORMAT (default: jpg)  # jpg|png
- TV_COLLAGE_QUALITY (default: 95)  # for jpg

Output:
- Writes a new TV_COLLAGE_ONLY_YYYYMMDD_HHMMSS.<ext> into TV_SCREENSHOTS_DIR
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path


def _tf_label(interval: str) -> str:
    iu = (interval or "").upper().strip()
    if iu in ("1D", "D"):
        return "daily"
    if iu in ("4H", "240"):
        return "4h"
    if iu in ("15", "15M"):
        return "15m"
    if iu in ("5", "5M"):
        return "5m"
    if iu in ("1", "1M"):
        return "1m"
    return (interval or "").lower().strip() or "15m"


def _latest_matching(dir_path: Path, symbol: str, tf: str) -> Path | None:
    sym = symbol.upper().strip()
    tf_l = tf.lower().strip()
    candidates = list(dir_path.glob(f"{sym}_{tf_l}_*.png"))
    if not candidates:
        # fallback: any png containing both pieces
        candidates = [p for p in dir_path.glob("*.png") if sym in p.name.upper() and f"_{tf_l}_" in p.name.lower()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def main() -> int:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as e:
        print(f"ERROR: Pillow (PIL) not available: {e}")
        return 2

    out_dir = Path(os.getenv("TV_SCREENSHOTS_DIR", ".runtime/screenshots"))
    symbols = [s.strip().upper() for s in os.getenv("TV_SYMBOLS", "SUIUSDT").split(",") if s.strip()]
    intervals = [s.strip() for s in os.getenv("TV_INTERVALS", "1,5,15,60").split(",") if s.strip()]

    width = int(os.getenv("TV_COLLAGE_WIDTH", "1920"))
    fmt = os.getenv("TV_COLLAGE_FORMAT", "jpg").strip().lower()
    quality = int(os.getenv("TV_COLLAGE_QUALITY", "95"))

    out_dir.mkdir(parents=True, exist_ok=True)

    # Collect newest images
    captured: dict[tuple[str, str], Path] = {}
    for sym in symbols:
        for iv in intervals:
            tf = _tf_label(iv)
            p = _latest_matching(out_dir, sym, tf)
            if p:
                captured[(sym, iv)] = p

    if not captured:
        print(f"No screenshots found in: {out_dir}")
        return 1

    # Use first available image as reference sizing
    ref_path = next(iter(captured.values()))
    with Image.open(ref_path) as ref:
        ref = ref.convert("RGB")
        ref_w, ref_h = ref.size

    cols = max(1, len(intervals))
    rows = max(1, len(symbols))

    target_w = max(640, width)
    tile_w = max(1, target_w // cols)
    tile_h = max(1, int(tile_w * (ref_h / max(1, ref_w))))

    canvas = Image.new("RGB", (tile_w * cols, tile_h * rows), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    try:
        font = ImageFont.load_default()
    except Exception:
        font = None

    for r, sym in enumerate(symbols):
        for c, iv in enumerate(intervals):
            p = captured.get((sym, iv))
            x = c * tile_w
            y = r * tile_h
            if p and p.exists():
                try:
                    with Image.open(p) as im:
                        im = im.convert("RGB")
                        # Resize down if needed; never upscale.
                        im.thumbnail((tile_w, tile_h))
                        ox = x + (tile_w - im.size[0]) // 2
                        oy = y + (tile_h - im.size[1]) // 2
                        canvas.paste(im, (ox, oy))
                except Exception:
                    pass

            # Label each tile
            if font is not None:
                label = f"{sym} {_tf_label(iv)}"
                pad = 6
                tx = x + pad
                ty = y + pad
                bbox = draw.textbbox((tx, ty), label, font=font)
                bg = (bbox[0] - 3, bbox[1] - 2, bbox[2] + 3, bbox[3] + 2)
                draw.rectangle(bg, fill=(0, 0, 0))
                draw.text((tx, ty), label, fill=(255, 255, 255), font=font)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = out_dir / f"TV_COLLAGE_ONLY_{ts}.{fmt}"

    if fmt == "png":
        canvas.save(out, format="PNG", optimize=True)
    else:
        canvas.save(out, format="JPEG", quality=max(30, min(95, quality)), optimize=True, progressive=True)

    print(f"Saved collage-only: {out}")
    for (sym, iv), p in sorted(captured.items()):
        print(f"  {sym} {iv} -> {p.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
