"""
scrapers/outlier_scraper.py
Detects "Outlier Videos" — videos from small/mid channels whose views
are abnormally high compared to the channel's own average.

The web app scans recent videos from explicitly provided seed channels.
"""
from __future__ import annotations

import re
import os
import urllib.request
import urllib.error
from dataclasses import dataclass
from typing import List, Optional, Callable

import requests

from config import COOKIES_FILE


# ─── Data Model ────────────────────────────────────────────────────────────────

@dataclass
class OutlierVideo:
    """A video that has abnormally high views vs. channel average."""
    video_id: str
    title: str
    channel_id: str
    channel_name: str
    subscriber_count: int
    video_views: int
    channel_avg_views: float   # average of the channel's recent videos
    outlier_ratio: float        # video_views / channel_avg_views
    upload_date_text: str       # "3 days ago", "2 weeks ago", ...
    video_url: str
    channel_url: str
    thumbnail_url: str = ""     # Video thumbnail URL for preview

    @property
    def score_label(self) -> str:
        if self.outlier_ratio >= 10:
            return "🔥🔥 Cực Đột Biến"
        elif self.outlier_ratio >= 5:
            return "🔥 Siêu Đột Biến"
        elif self.outlier_ratio >= 3:
            return "⚡ Đột Biến"
        else:
            return "📈 Tiềm Năng"


# ─── Constants ──────────────────────────────────────────────────────────────────

# YouTube's public WEB client identifier, not an operator's private API key.
INNERTUBE_KEY = os.environ.get("INNERTUBE_API_KEY") or "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
INNERTUBE_BROWSE_URL = "https://www.youtube.com/youtubei/v1/browse"
INNERTUBE_SEARCH_URL = "https://www.youtube.com/youtubei/v1/search"
CLIENT_CONTEXT = {
    "client": {
        "clientName": "WEB",
        "clientVersion": "2.20240101.00.00",
        "hl": "en",
        "gl": "US",
    }
}

# Channels with more than this will be ignored (already too big to be outliers)
MAX_SUB_FOR_OUTLIER = 500_000
# Minimum video views to care about
MIN_VIDEO_VIEWS = 5_000
# Minimum outlier ratio to flag
MIN_OUTLIER_RATIO = 2.0


# ─── Helper: Cookie Loading ─────────────────────────────────────────────────────

def _load_cookies(cookie_path: str = COOKIES_FILE) -> dict:
    cookies = {}
    try:
        with open(cookie_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    cookies[parts[5]] = parts[6]
    except OSError:
        pass
    return cookies


def _build_headers(cookies: dict) -> dict:
    cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
    return {
        "Content-Type": "application/json",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/121.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": cookie_str,
        "Origin": "https://www.youtube.com",
        "Referer": "https://www.youtube.com/",
    }


def _parse_view_text(text: str) -> int:
    """Parse '1.2M views', '45K views', '12,345 views' to int."""
    text = re.sub(r"[, ]", "", text)
    text = re.sub(r"view[s]?", "", text, flags=re.IGNORECASE).strip()
    if not text:
        return 0
    try:
        if text.upper().endswith("M"):
            return int(float(text[:-1]) * 1_000_000)
        if text.upper().endswith("K"):
            return int(float(text[:-1]) * 1_000)
        return int(float(text))
    except (ValueError, TypeError):
        return 0


def _parse_sub_text(text: str) -> int:
    """Parse '1.2M subscribers', '45K' to int."""
    text = re.sub(r"[, ]", "", text)
    text = re.sub(r"subscriber[s]?", "", text, flags=re.IGNORECASE).strip()
    if not text:
        return 0
    try:
        if text.upper().endswith("M"):
            return int(float(text[:-1]) * 1_000_000)
        if text.upper().endswith("K"):
            return int(float(text[:-1]) * 1_000)
        return int(float(text))
    except (ValueError, TypeError):
        return 0


# ─── Channel Info Fetcher ───────────────────────────────────────────────────────

class OutlierScraper:
    """
    Detects outlier videos from a seed channel.
    """

    def __init__(self, cookie_path: str | None = None):
        self._cookie_path = cookie_path or COOKIES_FILE
        self._cookies = _load_cookies(self._cookie_path)
        self._session = requests.Session()
        self._headers = _build_headers(self._cookies)

    def _post_innertube(self, url: str, payload: dict) -> dict:
        resp = self._session.post(
            f"{url}?key={INNERTUBE_KEY}",
            headers=self._headers,
            json=payload,
            timeout=20,
        )
        resp.raise_for_status()
        return resp.json()

    # ── Seed Channel ────────────────────────────────────────────────────────────

    def scan_seed_channel(
        self,
        channel_url: str,
        progress_cb: Optional[Callable[[int], None]] = None,
        lang_filter: str = "all",
    ) -> List[OutlierVideo]:
        """
        Scan recent videos of a specific channel to detect outliers.
        """
        from web.logging import log

        log.info(f"[OutlierScraper] Scanning seed channel: {channel_url}")
        channel_id = self._resolve_channel_id(channel_url)
        if not channel_id:
            raise ValueError(f"Cannot resolve channel ID from: {channel_url}")

        log.info(f"[OutlierScraper] Resolved channel ID: {channel_id}")
        if progress_cb:
            progress_cb(20)

        outliers = self._analyze_channel_for_outliers(channel_id, "", lang_filter=lang_filter)
        if progress_cb:
            progress_cb(100)

        outliers.sort(key=lambda x: x.outlier_ratio, reverse=True)
        return outliers

    # ── Core: Analyze Channel ──────────────────────────────────────────────────

    def _analyze_channel_for_outliers(
        self, channel_id: str, channel_name: str, lang_filter: str = "all"
    ) -> List[OutlierVideo]:
        """
        Fetch recent videos of a channel, compute avg view, find outliers.
        """
        from web.logging import log

        payload = {
            "context": CLIENT_CONTEXT,
            "browseId": channel_id,
            "params": "EgZ2aWRlb3PyBgQKAjoA"  # "Videos" tab
        }
        data = self._post_innertube(INNERTUBE_BROWSE_URL, payload)

        videos = self._extract_channel_videos(data)
        if not videos:
            return []

        # Get channel info (sub count, name)
        sub_count = self._extract_sub_count(data)
        if not channel_name:
            channel_name = self._extract_channel_name(data)

        # Filter out massive channels
        if sub_count > MAX_SUB_FOR_OUTLIER:
            log.debug(f"[OutlierScraper] Skipping {channel_name} ({sub_count:,} subs) — too large")
            return []

        # Compute average views from recent videos (exclude potential outliers for baseline)
        view_list = [v["views"] for v in videos if v["views"] > 0]
        if not view_list:
            return []

        # Use median-ish: sort, drop top 20%, use rest for average (more robust baseline)
        view_list_sorted = sorted(view_list)
        cutoff = max(1, int(len(view_list_sorted) * 0.8))
        baseline_views = view_list_sorted[:cutoff]
        avg_views = sum(baseline_views) / len(baseline_views)

        if avg_views < 100:
            return []  # Channel is basically dead

        # Detect outliers
        outliers = []
        for v in videos:
            if v["views"] < MIN_VIDEO_VIEWS:
                continue
            if avg_views == 0:
                continue
            # Language filter
            if lang_filter != "all" and not self._detect_lang(v.get("title", ""), lang_filter):
                continue
            ratio = v["views"] / avg_views
            if ratio < MIN_OUTLIER_RATIO:
                continue

            outliers.append(OutlierVideo(
                video_id=v["video_id"],
                title=v["title"],
                channel_id=channel_id,
                channel_name=channel_name,
                subscriber_count=sub_count,
                video_views=v["views"],
                channel_avg_views=avg_views,
                outlier_ratio=round(ratio, 1),
                upload_date_text=v.get("date", ""),
                video_url=f"https://www.youtube.com/watch?v={v['video_id']}",
                channel_url=f"https://www.youtube.com/channel/{channel_id}",
                thumbnail_url=v.get("thumbnail_url", ""),
            ))

        return outliers

    @staticmethod
    def _detect_lang(title: str, lang: str) -> bool:
        """Detect if title matches a language based on Unicode ranges."""
        if lang == "vi":
            return bool(re.search(r'[\u00c0-\u024f\u1e00-\u1eff]', title))
        elif lang == "ja":
            return bool(re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', title))
        elif lang == "ko":
            return bool(re.search(r'[\uac00-\ud7af]', title))
        elif lang == "en":
            return bool(re.match(r'^[\x00-\x7f]+$', title))
        return True

    def _parse_lockup_simple(self, r: dict) -> Optional[dict]:
        try:
            video_id = r.get("contentId", "")
            if not video_id:
                return None
            metadata = r.get("metadata", {}).get("lockupMetadataViewModel", {})
            title = metadata.get("title", {}).get("content", "")
            md_rows = (
                metadata.get("metadata", {})
                        .get("contentMetadataViewModel", {})
                        .get("metadataRows", [])
            )
            
            channel_name = ""
            views = 0
            date_str = ""
            
            for row in md_rows:
                parts = row.get("metadataParts", [])
                if not parts:
                    continue
                first_text = parts[0].get("text", {}).get("content", "")
                first_text_lower = first_text.lower()
                
                # Check if it's the views/date row (usually has 2 parts, or explicitly mentions views)
                is_views_row = False
                if "view" in first_text_lower or "lượt xem" in first_text_lower:
                    is_views_row = True
                elif len(parts) >= 2 and any(char.isdigit() for char in first_text):
                    # Views typically have numbers and are followed by a date part
                    is_views_row = True
                    
                if is_views_row:
                    views = _parse_view_text(first_text)
                    if len(parts) > 1:
                        date_str = parts[1].get("text", {}).get("content", "")
                else:
                    channel_name = first_text.strip()
                    
            channel_id = ""
            browse_ep = (
                metadata.get("image", {})
                        .get("decoratedAvatarViewModel", {})
                        .get("rendererContext", {})
                        .get("commandContext", {})
                        .get("onTap", {})
                        .get("innertubeCommand", {})
                        .get("browseEndpoint", {})
            )
            if browse_ep:
                channel_id = browse_ep.get("browseId", "")
            # Extract thumbnail from contentImage
            thumb_url = ""
            sources = (
                r.get("contentImage", {})
                 .get("thumbnailViewModel", {})
                 .get("image", {})
                 .get("sources", [])
            )
            if sources:
                thumb_url = sources[-1].get("url", "")
            return {
                "video_id": video_id, "title": title,
                "channel_id": channel_id, "channel_name": channel_name,
                "views": views, "date": date_str, "thumbnail_url": thumb_url,
            }
        except Exception:
            return None

    # ── Channel Videos Extractor ───────────────────────────────────────────────

    def _extract_channel_videos(self, data: dict) -> List[dict]:
        """Extract list of {video_id, title, views, date} from channel browse response."""
        results = []

        def _walk(obj):
            if isinstance(obj, dict):
                # Check for standard videoRenderer
                if "videoId" in obj and "title" in obj:
                    video_id = obj.get("videoId", "")
                    title_runs = obj.get("title", {}).get("runs", [])
                    title = title_runs[0].get("text", "") if title_runs else ""
                    view_str = obj.get("viewCountText", {}).get("simpleText", "") or \
                               obj.get("viewCountText", {}).get("runs", [{}])[0].get("text", "0")
                    views = _parse_view_text(view_str)
                    date_str = obj.get("publishedTimeText", {}).get("simpleText", "")
                    if video_id and title:
                        results.append({
                            "video_id": video_id,
                            "title": title,
                            "views": views,
                            "date": date_str,
                        })
                    return
                # Check for lockupViewModel
                if "contentId" in obj and "metadata" in obj:
                    parsed = self._parse_lockup_simple(obj)
                    if parsed and parsed.get("video_id"):
                        results.append(parsed)
                    return
                for v in obj.values():
                    _walk(v)
            elif isinstance(obj, list):
                for item in obj:
                    _walk(item)

        # Only walk the tabs section to avoid going too deep
        tabs = data.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
        _walk(tabs)

        return results[:50]  # Limit to 50 recent videos

    def _extract_sub_count(self, data: dict) -> int:
        """Extract subscriber count from channel browse response."""
        try:
            header = data.get("header", {})
            # Try c4TabbedHeaderRenderer
            c4 = header.get("c4TabbedHeaderRenderer", {})
            sub_text = c4.get("subscriberCountText", {}).get("simpleText", "")
            if sub_text:
                return _parse_sub_text(sub_text)
            # Try pageHeaderRenderer
            ph = header.get("pageHeaderRenderer", {})
            metadata = ph.get("content", {}).get("pageHeaderViewModel", {}).get("metadata", {})
            content_vm = metadata.get("contentMetadataViewModel", {})
            for row in content_vm.get("metadataRows", []):
                for part in row.get("metadataParts", []):
                    txt = part.get("text", {}).get("content", "")
                    if "subscriber" in txt.lower():
                        return _parse_sub_text(txt)
        except Exception:
            pass
        return 0

    def _extract_channel_name(self, data: dict) -> str:
        try:
            header = data.get("header", {})
            c4 = header.get("c4TabbedHeaderRenderer", {})
            return c4.get("title", "")
        except Exception:
            return ""

    def _resolve_channel_id(self, url: str) -> Optional[str]:
        """Resolve a channel URL to a channel ID."""
        # Direct UC... ID
        m = re.search(r"(UC[a-zA-Z0-9_-]{22})", url)
        if m:
            return m.group(1)

        # @handle or /c/ — need to fetch page
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0",
                "Accept-Language": "en-US,en;q=0.9"
            })
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
                m = re.search(r'"channelId"\s*:\s*"(UC[a-zA-Z0-9_-]{22})"', html)
                if m:
                    return m.group(1)
                m = re.search(r'"externalId"\s*:\s*"(UC[a-zA-Z0-9_-]{22})"', html)
                if m:
                    return m.group(1)
        except Exception:
            pass
        return None
