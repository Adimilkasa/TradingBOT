"""
Select the newest screenshot in screenshots/ and write ai_tv_screen.json
with minimal metadata consumed by ai_strategy_runner.
Run after screenshot_automation.py finishes.
"""
import json
import os
from datetime import datetime
from pathlib import Path

SCREENSHOTS_DIR = Path(os.getenv("TV_SCREENSHOTS_DIR", ".runtime/screenshots"))
OUTPUT_JSON = Path("ai_tv_screen.json")


def find_latest_image(directory: Path) -> Path | None:
    if not directory.exists():
        return None
    images: list[Path] = []
    for pat in ("*.png", "*.jpg", "*.jpeg"):
        images.extend(list(directory.glob(pat)))

    # Prefer collages when present (safer for collage_vision).
    def is_collage(p: Path) -> bool:
        try:
            return p.name.upper().startswith("TV_COLLAGE")
        except Exception:
            return False

    collages = [p for p in images if is_collage(p)]
    if collages:
        collages = sorted(collages, key=lambda p: p.stat().st_mtime, reverse=True)
        return collages[0]

    images = sorted(images, key=lambda p: p.stat().st_mtime, reverse=True)
    return images[0] if images else None


def main():
    latest = find_latest_image(SCREENSHOTS_DIR)
    if not latest:
        print(f"No screenshots found in {SCREENSHOTS_DIR}.")
        return

    mtime = datetime.fromtimestamp(latest.stat().st_mtime)
    payload = {
        "timestamp": mtime.isoformat(),
        "path": str(latest.as_posix()),
        "note": "auto-selected latest screenshot",
    }

    OUTPUT_JSON.write_text(json.dumps(payload, indent=2))
    print(f"Saved {OUTPUT_JSON} -> {payload['path']} (mtime {payload['timestamp']})")


if __name__ == "__main__":
    main()
