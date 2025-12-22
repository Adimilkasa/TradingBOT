import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional


_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QUEUE_PATH = os.path.join(_BASE_DIR, "ai_pending_entries.json")
_LOCK_PATH = os.path.join(_BASE_DIR, "ai_pending_entries.lock")


class _FileLock:
    def __init__(self, lock_path: str, timeout_seconds: float = 10.0, poll_seconds: float = 0.1):
        self.lock_path = lock_path
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds
        self._fd = None

    def __enter__(self):
        start = time.time()
        while True:
            try:
                self._fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
                os.write(self._fd, str(os.getpid()).encode("utf-8"))
                return self
            except FileExistsError:
                if (time.time() - start) >= self.timeout_seconds:
                    raise TimeoutError(f"Timed out waiting for lock: {self.lock_path}")
                time.sleep(self.poll_seconds)

    def __exit__(self, exc_type, exc, tb):
        try:
            if self._fd is not None:
                os.close(self._fd)
        finally:
            self._fd = None
            try:
                os.unlink(self.lock_path)
            except FileNotFoundError:
                pass


def _load_unlocked() -> List[Dict[str, Any]]:
    if not os.path.exists(QUEUE_PATH):
        return []
    try:
        with open(QUEUE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return []
    except Exception:
        return []


def _save_unlocked(items: List[Dict[str, Any]]) -> None:
    tmp_path = QUEUE_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, QUEUE_PATH)


def enqueue_trade_plan(
    trade_plan: Dict[str, Any],
    symbol: str,
    direction: str,
    max_wait_minutes: int = 30,
) -> Dict[str, Any]:
    """Persist a pending entry for the watcher."""
    now = time.time()
    item_id = str(uuid.uuid4())
    expires_at = now + max(1, int(max_wait_minutes)) * 60

    item = {
        "id": item_id,
        "created_at": now,
        "expires_at": expires_at,
        "symbol": symbol,
        "direction": direction,
        "trade_plan": trade_plan,
    }

    with _FileLock(_LOCK_PATH):
        items = _load_unlocked()
        items.append(item)
        _save_unlocked(items)

    return item


def list_pending() -> List[Dict[str, Any]]:
    with _FileLock(_LOCK_PATH):
        return list(_load_unlocked())


def remove_item(item_id: str) -> Optional[Dict[str, Any]]:
    removed = None
    with _FileLock(_LOCK_PATH):
        items = _load_unlocked()
        kept = []
        for it in items:
            if str(it.get("id")) == str(item_id) and removed is None:
                removed = it
                continue
            kept.append(it)
        _save_unlocked(kept)
    return removed


def prune_expired(now_ts: Optional[float] = None) -> int:
    now = float(now_ts) if now_ts is not None else time.time()
    pruned = 0
    with _FileLock(_LOCK_PATH):
        items = _load_unlocked()
        kept = []
        for it in items:
            try:
                if float(it.get("expires_at", 0)) <= now:
                    pruned += 1
                    continue
            except Exception:
                pruned += 1
                continue
            kept.append(it)
        _save_unlocked(kept)
    return pruned
