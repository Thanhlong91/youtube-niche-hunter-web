"""
workers/saturation_cache.py
Disk-based JSON cache for saturation analysis results (24-hour TTL).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from config import SAT_CACHE_DIR

_CACHE_DIR = SAT_CACHE_DIR
_TTL_SECONDS = 60 * 60 * 24  # 24 hours


def _cache_path(channel_id: str, video_count: int, similarity_threshold: int = 50) -> Path:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_id = channel_id.replace("/", "_").replace(":", "_")
    return _CACHE_DIR / f"{safe_id}_{video_count}_{similarity_threshold}.json"


def load_cached(channel_id: str, video_count: int, similarity_threshold: int = 50) -> dict | None:
    """Return cached report if it exists and is fresh, else None."""
    p = _cache_path(channel_id, video_count, similarity_threshold)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if time.time() - data.get("_cached_at", 0) < _TTL_SECONDS:
            return data
    except Exception:
        pass
    return None


def save_cache(channel_id: str, video_count: int, report: dict, similarity_threshold: int = 50) -> None:
    """Write report to disk cache with current timestamp."""
    p = _cache_path(channel_id, video_count, similarity_threshold)
    try:
        data = dict(report)
        data["_cached_at"] = time.time()
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def load_history() -> list[dict]:
    """Return list of all cached reports sorted by newest first."""
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    items = []
    for p in _CACHE_DIR.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            items.append(data)
        except Exception:
            pass
    items.sort(key=lambda x: x.get("_cached_at", 0), reverse=True)
    return items


def clear_stale_cache() -> None:
    """Remove cache entries older than TTL."""
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    for p in _CACHE_DIR.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if time.time() - data.get("_cached_at", 0) > _TTL_SECONDS:
                p.unlink()
        except Exception:
            p.unlink()
