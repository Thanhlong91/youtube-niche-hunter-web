"""Shared configuration for the YouTube Niche Hunter web app."""

from __future__ import annotations

import os
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("YOUTUBE_NICHE_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "channels.db"
COOKIE_PATH = DATA_DIR / "uploads" / "youtube_cookies.txt"
COOKIES_FILE = str(COOKIE_PATH)
SAT_CACHE_DIR = DATA_DIR / "sat_cache"
ARTIFACT_DIR = DATA_DIR / "artifacts"
UPLOAD_DIR = DATA_DIR / "uploads"
DOWNLOAD_DIR = DATA_DIR / "downloads"
for _path in (SAT_CACHE_DIR, ARTIFACT_DIR, UPLOAD_DIR, DOWNLOAD_DIR):
    _path.mkdir(parents=True, exist_ok=True)

def cleanup_orphan_uploads(max_age_seconds: int = 3600) -> None:
    """Remove abandoned session uploads left by a browser/app restart."""
    now = time.time()
    for path in UPLOAD_DIR.glob("youtube-cookie-*.txt"):
        try:
            if now - path.stat().st_mtime > max_age_seconds:
                path.unlink()
        except OSError:
            pass

cleanup_orphan_uploads()

BATCH_SIZE = 100
RECENT_VIDEO_COUNT = 10
ENRICH_VIEW_COUNT = 50
FETCH_VIDEO_LIMIT = 500
INACTIVE_THRESHOLD_DAYS = 30
SPIKE_RATIO_HIGH = 1.5

TABLE_COLUMNS = [
    "STT", "Thumb", "Channel", "Video Title", "Age (days)",
    "Subscribers", "Total View", "Avg View (Long)", "Spike Ratio",
    "Niche Score", "Has Shorts", "Last Upload", "Avg Length (min)",
    "View/Sub", "Channel URL",
]

YTDLP_COMMON_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "extract_flat": True,
    "skip_download": True,
}

APP_NAME = "YouTube Niche Hunter Web"
APP_VERSION = "1.0.0-web"
