"""Pure, Streamlit-free domain logic for the YouTube Niche Hunter web app.

Moved out of the Streamlit pages (`web/pages/*`, `web/ui_common.py`) so the
FastAPI server and the transitional Streamlit UI share one source of truth.
No function here may import Streamlit, PyQt, or touch session state directly.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from typing import Any, Mapping

import pandas as pd

from analysis.niche_score import compute_niche_score
from models import ChannelInfo
from scrapers.keyword_scraper import KeywordScraper


def build_search_params(values: Mapping[str, Any]) -> dict[str, Any]:
    sort_map = {
        "Relevance": KeywordScraper.SORT_RELEVANCE,
        "Popularity (Views)": KeywordScraper.SORT_VIEW_COUNT,
        "Upload Date": KeywordScraper.SORT_UPLOAD_DATE,
        "Rating": KeywordScraper.SORT_RATING,
    }
    date_map = KeywordScraper.DATE_FILTERS
    duration_map = KeywordScraper.DURATION_FILTERS
    gl, hl = {
        "Vietnam (vi)": ("VN", "vi"), "United States (en)": ("US", "en"),
        "United Kingdom (en)": ("GB", "en"), "Australia (en)": ("AU", "en"),
        "Canada (en)": ("CA", "en"), "France (fr)": ("FR", "fr"),
        "Germany (de)": ("DE", "de"), "Japan (ja)": ("JP", "ja"),
        "South Korea (ko)": ("KR", "ko"),
    }.get(values.get("locale"), ("VN", "vi"))
    return {
        "sort_by": sort_map.get(values.get("sort"), KeywordScraper.SORT_RELEVANCE),
        "upload_date": date_map.get(values.get("date")),
        "duration": duration_map.get(values.get("duration")),
        "features": [],
        "gl": gl,
        "hl": hl,
    }


def dict_to_channel(data: dict[str, Any]) -> ChannelInfo:
    return ChannelInfo(
        channel_id=str(data.get("channel_id") or data.get("Channel ID") or ""),
        channel_name=str(data.get("channel_name") or data.get("Channel") or ""),
        channel_url=str(data.get("channel_url") or data.get("Channel URL") or ""),
        subscriber_count=int(data.get("subscriber_count", data.get("Subscribers", 0)) or 0),
        total_videos=int(data.get("total_videos", data.get("Total Videos", 0)) or 0),
        total_view=int(data.get("total_view", data.get("Total View", 0)) or 0),
        avg_view_recent10=float(data.get("avg_view_recent10", data.get("Avg View (Top 10)", 0)) or 0),
        avg_view_long=float(data.get("avg_view_long", data.get("Avg View (Long)", 0)) or 0),
        first_video_date=data.get("first_video_date"), last_video_date=data.get("last_video_date"),
        avg_video_length_min=float(data.get("avg_video_length_min", data.get("Avg Length (min)", 0)) or 0),
        has_shorts=str(data.get("has_shorts", data.get("Has Shorts", "No"))).lower() in {"yes", "true", "1"},
        spike_ratio=float(data.get("spike_ratio", data.get("Spike Ratio", 0)) or 0),
        view_per_sub=float(data.get("view_per_sub", data.get("View/Sub", 0)) or 0),
        channel_age_days=int(data.get("channel_age_days", data.get("Age (days)", 0)) or 0),
        is_active=bool(data.get("is_active", data.get("Is Active", True))),
        scan_status=str(data.get("scan_status", "done")), error_message=str(data.get("error_message", "")),
        trigger_video_title=str(data.get("trigger_video_title", data.get("Video Title", ""))),
        trigger_video_id=str(data.get("trigger_video_id", "")), trigger_video_thumb=str(data.get("trigger_video_thumb", "")),
        recent_views=data.get("recent_views", []) or [], recent_views_long=data.get("recent_views_long", []) or [],
        recent_views_shorts=data.get("recent_views_shorts", []) or [],
    )


def merge_keyword_videos(channel_map: "OrderedDict[str, ChannelInfo]", videos: list) -> None:
    """Add unseen channels from keyword search results as pending stub rows."""
    for video in videos:
        if not video.channel_id or video.channel_id in channel_map:
            continue
        channel_map[video.channel_id] = ChannelInfo(
            channel_id=video.channel_id,
            channel_name=video.channel_name,
            channel_url=f"https://www.youtube.com/channel/{video.channel_id}",
            scan_status="pending",
            trigger_video_title=video.title or "",
            trigger_video_id=video.video_id or "",
            trigger_video_thumb=video.thumbnail_url or "",
        )


def merge_deep_scan_results(channel_map: "OrderedDict[str, ChannelInfo]", results: dict[str, Any]) -> None:
    """Replace pending entries with deep-scan results, keeping trigger fields."""
    for info in results.get("channels", []):
        previous = channel_map.get(info.channel_id)
        if previous:
            info.trigger_video_title = previous.trigger_video_title
            info.trigger_video_id = previous.trigger_video_id
            info.trigger_video_thumb = previous.trigger_video_thumb
        channel_map[info.channel_id] = info


_KEYWORD_STOP_WORDS = {
    "các", "và", "của", "cho", "với", "là", "trong", "để", "có", "không", "một", "những",
    "được", "này", "cũng", "đến", "khi", "người", "như", "ra", "về", "từ", "làm", "rằng",
    "the", "and", "to", "of", "in", "for", "is", "on", "that", "by", "this", "with", "i",
    "you", "it", "not", "or", "be", "are", "from", "at", "as", "your", "all", "have", "new",
    "how", "what", "we", "my", "so", "up", "out", "if", "about", "who", "get", "which",
}


def repeated_keywords(titles: list[str]) -> list[dict[str, Any]]:
    counter: Counter[str] = Counter()
    for title in titles:
        words = [word for word in re.findall(r"\b\w+\b", title.lower()) if not word.isdigit() and len(word) > 2]
        valid = [word for word in words if word not in _KEYWORD_STOP_WORDS]
        for word in set(valid):
            counter[word] += 1
        for index in range(len(valid) - 1):
            counter[f"{valid[index]} {valid[index + 1]}"] += 1
    return [
        {"Keyword / phrase": word, "Videos": count}
        for word, count in counter.most_common(100)
        if count > 1
    ]


def channel_frame(channel_map) -> pd.DataFrame:
    """Build the export/display frame. Accepts a mapping (snapshot taken with
    list() so a concurrent merge cannot mutate the dict mid-iteration) or an
    already-snapshotted sequence of ChannelInfo."""
    values = list(channel_map.values()) if hasattr(channel_map, "values") else list(channel_map)
    rows = []
    for index, info in enumerate(values, start=1):
        row = info.to_dict()
        row["STT"] = index
        row["Thumb"] = info.trigger_video_thumb
        row["Niche Score"] = compute_niche_score(info) if info.scan_status == "done" else None
        row["Status"] = info.scan_status
        row["Error"] = info.error_message
        rows.append(row)
    return pd.DataFrame(rows)


def filter_channel_frame(frame: pd.DataFrame, filters: Mapping[str, Any]) -> pd.DataFrame:
    filtered = frame.copy()
    if filtered.empty:
        return filtered
    max_subs = filters.get("max_subs")
    if max_subs:
        filtered = filtered[(filtered["Subscribers"].fillna(0) <= int(max_subs)) | (filtered["Status"] != "done")]
    min_spike = filters.get("min_spike")
    if min_spike:
        filtered = filtered[(filtered["Spike Ratio"].fillna(0) >= float(min_spike)) | (filtered["Status"] != "done")]
    if filters.get("no_shorts"):
        filtered = filtered[(filtered["Has Shorts"] != "Yes") | (filtered["Status"] != "done")]
    if filters.get("active_only"):
        filtered = filtered[(filtered["Is Active"] == True) | (filtered["Status"] != "done")]  # noqa: E712
    return filtered


def channel_dto(info: ChannelInfo) -> dict[str, Any]:
    """Serialize a ChannelInfo for the JSON API (spec §5.4 DTO notes)."""
    return {
        "channel_id": info.channel_id,
        "channel_name": info.channel_name,
        "channel_url": info.channel_url,
        "subscriber_count": info.subscriber_count,
        "total_videos": info.total_videos,
        "total_view": info.total_view,
        "avg_view_recent10": info.avg_view_recent10,
        "avg_view_long": info.avg_view_long,
        "first_video_date": info.first_video_date,
        "last_video_date": info.last_video_date,
        "avg_video_length_min": info.avg_video_length_min,
        "has_shorts": info.has_shorts,
        "spike_ratio": info.spike_ratio,
        "view_per_sub": info.view_per_sub,
        "channel_age_days": info.channel_age_days,
        "is_active": info.is_active,
        "scan_status": info.scan_status,
        "error_message": info.error_message,
        "trigger_video_title": info.trigger_video_title,
        "trigger_video_id": info.trigger_video_id,
        "trigger_video_thumb": info.trigger_video_thumb,
        "recent_views": list(info.recent_views or []),
        "niche_score": compute_niche_score(info) if info.scan_status == "done" else None,
    }


def job_dto(status) -> "dict[str, Any] | None":
    """Serialize a JobStatus for the JSON API; None passes through."""
    if status is None:
        return None
    return {
        "job_id": status.job_id,
        "kind": status.kind,
        "state": status.state,
        "progress": status.progress,
        "message": status.message,
        "error": status.error,
    }
