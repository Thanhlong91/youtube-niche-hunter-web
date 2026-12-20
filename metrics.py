"""
analysis/metrics.py
Pure utility functions for calculating channel performance metrics.
"""
from __future__ import annotations

from datetime import datetime, date
from typing import Optional


def calculate_spike_ratio(avg_recent: float, avg_all: float) -> float:
    """
    Spike Ratio = Avg. View (Recent 10) / Avg. View (Channel Wide)
    > 1.5  → channel is trending upward / in recommendation loop
    < 0.7  → channel declining
    """
    if avg_all <= 0:
        return 0.0
    return round(avg_recent / avg_all, 3)


def channel_age_days(first_video_date: Optional[str]) -> int:
    """
    Return channel age in days based on the upload date of its first video.
    Accepts 'YYYYMMDD' or 'YYYY-MM-DD' format strings.
    """
    if not first_video_date:
        return 0
    fmt = "%Y%m%d" if len(first_video_date) == 8 else "%Y-%m-%d"
    try:
        d = datetime.strptime(first_video_date, fmt).date()
        return (date.today() - d).days
    except (ValueError, TypeError):
        return 0


def days_since_last_upload(last_video_date: Optional[str]) -> int:
    """Return number of days since the channel last uploaded a video."""
    if not last_video_date:
        return 9999
    fmt = "%Y%m%d" if len(last_video_date) == 8 else "%Y-%m-%d"
    try:
        d = datetime.strptime(last_video_date, fmt).date()
        return (date.today() - d).days
    except (ValueError, TypeError):
        return 9999


def is_active(last_video_date: Optional[str], threshold_days: int = 30) -> bool:
    """True if the channel uploaded within the past `threshold_days` days."""
    return days_since_last_upload(last_video_date) <= threshold_days


def view_per_sub_ratio(avg_views: float, subscribers: int) -> float:
    """Views-per-subscriber ratio for a single average view figure."""
    if subscribers <= 0:
        return 0.0
    return round(avg_views / subscribers, 4)


def avg_duration_minutes(durations_seconds: list[int]) -> float:
    """Average duration in minutes from a list of second-values."""
    if not durations_seconds:
        return 0.0
    return round(sum(durations_seconds) / len(durations_seconds) / 60, 1)


def detect_has_shorts(videos: list[dict]) -> bool:
    """
    Return True if any video in the list is a YouTube Short.
    A Short is a video shorter than 181 seconds whose title/URL may contain '#Shorts'.
    We use duration ≤ 180 seconds as a reliable proxy (YouTube Shorts up to 3 min).
    """
    for v in videos:
        dur = v.get("duration") or v.get("duration_seconds", 0)
        try:
            dur = int(dur)
        except (TypeError, ValueError):
            dur = 0
        if 0 < dur <= 180:
            return True
    return False
