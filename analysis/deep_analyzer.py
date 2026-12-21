"""
analysis/deep_analyzer.py
Fetches full channel metrics using yt-dlp with fallback extraction.

KEY FINDING: yt-dlp flat-playlist mode no longer returns view_count for YouTube
channels. This module uses a hybrid strategy:
  1. Fast flat-playlist to get video IDs and titles
  2. Enrich view_count via non-flat extraction (parallel) if needed
  3. Fall back to InnerTube API for upload dates
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from analysis.metrics import (
    avg_duration_minutes,
    calculate_spike_ratio,
    channel_age_days,
    detect_has_shorts,
    is_active,
    view_per_sub_ratio,
)
from config import COOKIES_FILE, INACTIVE_THRESHOLD_DAYS, RECENT_VIDEO_COUNT, ENRICH_VIEW_COUNT, FETCH_VIDEO_LIMIT
from models import ChannelInfo


def _build_cookie_header(cookie_path: str = COOKIES_FILE) -> str:
    """Build Cookie header string from the cookies file."""
    parts = []
    try:
        with open(cookie_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                cols = line.split("\t")
                if len(cols) >= 7:
                    parts.append(f"{cols[5]}={cols[6]}")
    except OSError:
        pass
    return "; ".join(parts)


class DeepAnalyzer:
    """
    Performs a deep analysis of a YouTube channel using yt-dlp.

    Strategy:
    1. Fetch up to 50 newest videos (flat) for view ID, durations, shorts.
    2. Enrich view_count via non-flat extraction if flat mode returns 0s.
    3. Try to fetch oldest video ID via YouTube channel page + InnerTube.
    4. Fetch newest/oldest video dates via non-flat single-video extraction.
    5. Aggregate metrics.
    """

    def __init__(self, cookie_path: str | None = None) -> None:
        self.cookie_path = cookie_path or COOKIES_FILE

    def analyze_channel(
        self,
        channel_id: str,
        channel_name: str = "",
        progress_callback=None,
    ) -> ChannelInfo:
        """Return a fully-populated ChannelInfo for the given channel_id."""
        from web.logging import log

        log.info(f"[DeepAnalyzer] Deep analysis: {channel_name or channel_id}")

        info = ChannelInfo(
            channel_id=channel_id,
            channel_name=channel_name,
            channel_url=f"https://www.youtube.com/channel/{channel_id}",
            scan_status="scanning",
        )

        try:
            log.debug("[DeepAnalyzer] Step 1: Fetching newest videos + metadata")
            data_newest = self._fetch_videos_data(channel_id, limit=FETCH_VIDEO_LIMIT)
            newest_videos = data_newest.get("entries", [])
            log.debug(f"[DeepAnalyzer] Step 1 done: entries={len(newest_videos)}")

            if not newest_videos:
                log.error(f"No videos returned from yt-dlp for {channel_name or channel_id}")
                info.scan_status = "error"
                info.error_message = "yt-dlp returned no videos"
                return info

            sample_views = [v.get("view_count") for v in newest_videos[:3]]
            log.info(f"Sample raw view_counts: {sample_views}")

            has_view_count = any(v is not None for v in sample_views)
            if not has_view_count:
                log.warning("view_count missing in flat mode! Enriching via HTML scraping...")
                newest_videos = self._enrich_view_counts(newest_videos, ENRICH_VIEW_COUNT)
                enriched = sum(1 for v in newest_videos[:ENRICH_VIEW_COUNT] if v.get("view_count") is not None)
                log.info(f"Enriched {enriched}/{ENRICH_VIEW_COUNT} videos with view_count")
                sample_views = [v.get("view_count") for v in newest_videos[:3]]
                log.info(f"After enrichment, sample views: {sample_views}")

            if progress_callback:
                progress_callback(30)

            about = self._fetch_about_metadata(channel_id)
            log.debug(
                f"[DeepAnalyzer] About metadata: subscribers={about.get('subscriber_count', 0)} "
                f"videos={about.get('video_count', 0)} total_views={about.get('total_view', 0)} "
                f"joined={about.get('joined_date')}"
            )

            log.debug("[DeepAnalyzer] Step 2: Locating oldest video ID")
            oldest_id, oldest_published_text, newest_published_text = self._fetch_videos_tab_info(channel_id)
            if not oldest_id:
                log.warning("      Oldest tab not found. Falling back to last entry.")
                if newest_videos:
                    oldest_id = (
                        newest_videos[-1].get("id")
                        or newest_videos[-1].get("url", "").split("v=")[-1].split("&")[0]
                    )
            log.debug(
                f"[DeepAnalyzer] Step 2 done: oldest_id={oldest_id} "
                f"oldest_published_text={oldest_published_text} "
                f"newest_published_text={newest_published_text}"
            )

            if progress_callback:
                progress_callback(50)

            log.debug("[DeepAnalyzer] Step 3: Fetching actual upload dates")
            newest_id: Optional[str] = None
            if newest_videos:
                newest_id = (
                    newest_videos[0].get("id")
                    or newest_videos[0].get("url", "").split("v=")[-1].split("&")[0]
                )

            first_date = self._fetch_video_date(oldest_id)
            last_date = self._fetch_video_date(newest_id)
            if not first_date and about.get("joined_date"):
                first_date = about["joined_date"]
                log.debug(
                    f"[DeepAnalyzer] Step 3 fallback: first_date={first_date} "
                    f"from about join date"
                )
            if not first_date and oldest_published_text:
                first_date = self._estimate_date_from_relative_text(oldest_published_text)
                log.debug(
                    f"[DeepAnalyzer] Step 3 fallback: estimated first_date={first_date} "
                    f"from '{oldest_published_text}'"
                )
            if not last_date and newest_published_text:
                last_date = self._estimate_date_from_relative_text(newest_published_text)
                log.debug(
                    f"[DeepAnalyzer] Step 3 fallback: estimated last_date={last_date} "
                    f"from '{newest_published_text}'"
                )
            log.debug(f"[DeepAnalyzer] Step 3 done: first_date={first_date} last_date={last_date}")

            if progress_callback:
                progress_callback(90)

            info.channel_name = data_newest.get("channel", channel_name) or channel_name
            info.subscriber_count = int(
                about.get("subscriber_count")
                or data_newest.get("channel_follower_count")
                or 0
            )
            channel_video_count = int(about.get("video_count") or 0)
            if channel_video_count <= 0:
                channel_video_count = self._fetch_channel_video_count(channel_id)
            info.total_videos = channel_video_count if channel_video_count > len(newest_videos) else len(newest_videos)

            info.first_video_date = first_date
            info.channel_age_days = channel_age_days(first_date)

            info.last_video_date = last_date
            info.is_active = is_active(last_date, INACTIVE_THRESHOLD_DAYS)

            all_views_raw = [v.get("view_count") for v in newest_videos]
            all_views_valid = [int(v) for v in all_views_raw if v is not None and isinstance(v, (int, float))]
            all_views = all_views_valid if all_views_valid else [0] * len(newest_videos)
            if not all_views_valid and newest_videos:
                log.error(f"ALL view_counts are None/missing for {channel_name}! metrics will be 0")

            recent_views = all_views[:RECENT_VIDEO_COUNT]

            info.recent_views = list(reversed(all_views))
            info.total_view = sum(all_views)
            channel_total_view = int(about.get("total_view") or 0)
            if channel_total_view <= 0:
                channel_total_view = self._fetch_channel_total_view(channel_id)
            if channel_total_view > info.total_view:
                log.info(f"Using channel-about total view ({channel_total_view:,}) instead of sum ({info.total_view:,})")
                info.total_view = channel_total_view
            info.avg_view_recent10 = sum(recent_views) / len(recent_views) if recent_views else 0.0

            recent_vids = newest_videos[:RECENT_VIDEO_COUNT]
            recent_long = []
            for video in recent_vids:
                dur = int(video.get("duration") or 0)
                vc = int(video.get("view_count") or 0)
                if dur > 61 or dur == 0:
                    recent_long.append(vc)

            info.recent_views_long = list(reversed(recent_long))
            info.avg_view_long = sum(recent_long) / len(recent_long) if recent_long else 0.0

            durations = [int(v.get("duration") or 0) for v in newest_videos]
            info.avg_video_length_min = avg_duration_minutes(durations)
            info.has_shorts = detect_has_shorts(newest_videos)

            avg_all = sum(all_views) / len(all_views) if all_views else 0.0
            base_recent_view = info.avg_view_long if info.avg_view_long > 0 else info.avg_view_recent10
            info.spike_ratio = calculate_spike_ratio(base_recent_view, avg_all)
            info.view_per_sub = view_per_sub_ratio(base_recent_view, info.subscriber_count)

            info.scan_status = "done"
            if progress_callback:
                progress_callback(100)

        except Exception as exc:
            log.error(f"[DeepAnalyzer] Unhandled error for {channel_name}: {exc}")
            import traceback
            traceback.print_exc()
            info.scan_status = "error"
            info.error_message = str(exc)

        return info

    _MONTHS = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }

    def fetch_about_metadata(self, channel_id: str) -> dict:
        """Public wrapper for the /about metadata lookup (used by the web app
        to add an arbitrary channel ID to the watchlist without a deep scan)."""
        return self._fetch_about_metadata(channel_id)

    def _fetch_about_metadata(self, channel_id: str) -> dict:
        """Fetch subscriber/video/view/join metadata from the /about page.

        The about page embeds an `aboutChannelViewModel` inside ytInitialData
        with subscriberCountText, videoCountText, viewCountText and
        joinedDateText, plus the channel title in channelMetadataRenderer.
        One request replaces the fragile subscribers-from-yt-dlp lookup and
        the broken video-count regex.
        """
        from web.logging import log

        url = f"https://www.youtube.com/channel/{channel_id}/about"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        cookie_str = _build_cookie_header(self.cookie_path)
        if cookie_str:
            headers["Cookie"] = cookie_str
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            log.debug(f"About metadata fetch failed for {channel_id}: {e}")
            return {}

        data = self._parse_yt_initial_data(html)
        if not data:
            log.debug(f"About metadata: ytInitialData not parseable for {channel_id}")
            return {}
        view_model = self._find_first_key(data, "aboutChannelViewModel")
        if not isinstance(view_model, dict):
            log.debug(f"About metadata: aboutChannelViewModel not found for {channel_id}")
            return {}

        channel_meta = data.get("metadata", {}).get("channelMetadataRenderer", {})
        channel_name = str(channel_meta.get("title") or "").strip()

        return {
            "channel_name": channel_name or None,
            "subscriber_count": self._parse_count_text(
                self._node_text(view_model.get("subscriberCountText"))
            ),
            "total_view": self._parse_count_text(
                self._node_text(view_model.get("viewCountText"))
            ),
            "video_count": self._parse_count_text(
                self._node_text(view_model.get("videoCountText"))
            ),
            "joined_date": self._parse_joined_date(view_model.get("joinedDateText")),
        }

    @staticmethod
    def _parse_yt_initial_data(html: str) -> Optional[dict]:
        """Extract and decode ytInitialData JSON from a YouTube page."""
        match = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", html, re.DOTALL)
        if not match:
            match = re.search(r"ytInitialData\s*=\s*(\{.*?\});", html, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(1))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _find_first_key(obj: object, key: str) -> object:
        """Depth-first search for the first value stored under `key`."""
        stack = [obj]
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                if key in current:
                    return current[key]
                stack.extend(current.values())
            elif isinstance(current, list):
                stack.extend(current)
        return None

    @staticmethod
    def _node_text(value: object) -> str:
        """Return display text from a plain string or renderer text node."""
        if value is None:
            return ""
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            content = value.get("content")
            if isinstance(content, str):
                return content
            return DeepAnalyzer._extract_text(value)
        return str(value)

    @staticmethod
    def _parse_count_text(text: object) -> int:
        """Parse labels like '4.36M subscribers', '80.9K', '1,234 videos'."""
        if text is None:
            return 0
        if isinstance(text, (int, float)):
            return int(text)
        s = str(text).replace("\xa0", " ").strip()
        match = re.search(r"\d[\d.,]*", s)
        if not match:
            return 0
        token = match.group(0).rstrip(".,")
        rest = s[match.end():].lstrip()
        rest_lower = rest.lower()

        multiplier = 1
        if rest_lower[:1] in ("k", "m", "b", "t") and (
            len(rest_lower) == 1 or not rest_lower[1].isalpha()
        ):
            multiplier = {"k": 10**3, "m": 10**6, "b": 10**9, "t": 10**12}[rest_lower[0]]
        elif rest_lower.startswith(("thousand", "nghìn", "nghin")):
            multiplier = 10**3
        elif rest_lower.startswith(("million", "triệu", "trieu")):
            multiplier = 10**6
        elif rest_lower.startswith(("billion", "tỷ", "tỉ", "ty", "ti")):
            multiplier = 10**9

        if "," in token and "." in token:
            token = token.replace(",", "")
        elif "," in token:
            parts = token.split(",")
            if len(parts) == 2 and len(parts[1]) != 3:
                token = token.replace(",", ".")
            else:
                token = token.replace(",", "")
        try:
            return int(round(float(token) * multiplier))
        except ValueError:
            return 0

    @staticmethod
    def _parse_joined_date(value: object) -> Optional[str]:
        """Parse 'Joined Apr 7, 2017' (string or {content: ...}) to YYYYMMDD."""
        text = DeepAnalyzer._node_text(value).strip()
        match = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})", text)
        if not match:
            return None
        month = DeepAnalyzer._MONTHS.get(match.group(1)[:3].lower())
        if not month:
            return None
        try:
            return date(int(match.group(3)), month, int(match.group(2))).strftime("%Y%m%d")
        except ValueError:
            return None

    def _fetch_channel_total_view(self, channel_id: str) -> int:
        """Fetch the channel's total view count from the /about page."""
        from web.logging import log

        url = f"https://www.youtube.com/channel/{channel_id}/about"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        cookie_str = _build_cookie_header(self.cookie_path)
        if cookie_str:
            headers["Cookie"] = cookie_str
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            log.debug(f"Channel total view fetch failed: {e}")
            return 0

        m = re.search(r'"viewCountText"\s*:\s*"([^"]+)"', html)
        if not m:
            log.debug("Channel total view: viewCountText not found in about page")
            return 0
        text = m.group(1)
        log.debug(f"Channel total view raw text: {text}")
        cleaned = re.sub(r'[^\d]', '', text.split()[0] if text else '')
        if cleaned:
            try:
                return int(cleaned)
            except ValueError:
                pass
        return 0

    def _fetch_channel_video_count(self, channel_id: str) -> int:
        """Fetch the channel's total video count from the channel page."""
        from web.logging import log

        url = f"https://www.youtube.com/channel/{channel_id}/videos"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        cookie_str = _build_cookie_header(self.cookie_path)
        if cookie_str:
            headers["Cookie"] = cookie_str
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            log.debug(f"Channel video count fetch failed: {e}")
            return 0

        m = re.search(r'"content"\s*:\s*"(\d+)\s*videos?"', html)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                pass
        log.debug("Channel video count not found in page")
        return 0

    def _enrich_view_counts(self, videos: list, limit: int = 10) -> list:
        """
        Fallback: fetch view_count for first N videos via HTML scraping of
        YouTube watch pages. Uses rate-limiting + backoff to avoid 429 blocks.
        """
        from web.logging import log
        import random
        import time as time_module

        target_ids = []
        for i, v in enumerate(videos):
            if i >= limit:
                break
            vid = v.get("id") or v.get("url", "").split("v=")[-1].split("&")[0]
            if vid:
                target_ids.append((i, vid))

        if not target_ids:
            return videos

        cookie_str = _build_cookie_header(self.cookie_path)

        def _scrape_one(video_id: str) -> tuple[Optional[str], Optional[int]]:
            time_module.sleep(random.uniform(0.2, 0.8))
            url = f"https://www.youtube.com/watch?v={video_id}"
            for attempt in range(3):
                try:
                    headers = {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                        "Accept-Language": "en-US,en;q=0.9",
                    }
                    if cookie_str:
                        headers["Cookie"] = cookie_str
                    req = urllib.request.Request(url, headers=headers)

                    with urllib.request.urlopen(req, timeout=15) as resp:
                        html = resp.read().decode("utf-8", errors="ignore")

                    patterns = [
                        r'"viewCount":"(\d+)"',
                        r'itemprop="interactionCount"\s+content="(\d+)"',
                    ]
                    for pat in patterns:
                        m = re.search(pat, html)
                        if m:
                            return video_id, int(m.group(1))
                    log.debug(f"No viewCount pattern found in HTML for {video_id}")
                    return video_id, None

                except urllib.error.HTTPError as e:
                    if e.code == 429:
                        wait = 5 * (2 ** attempt)
                        log.debug(f"Rate limited for {video_id}, waiting {wait}s (attempt {attempt+1})")
                        time_module.sleep(wait)
                        continue
                    log.debug(f"HTTP {e.code} for {video_id}: {e.reason}")
                    return video_id, None
                except (urllib.error.URLError, OSError, ValueError) as e:
                    log.debug(f"Scrape failed for {video_id}: {type(e).__name__}")
                    return video_id, None
            return video_id, None

        enriched = {}
        log.info(f"Enriching {len(target_ids)} videos via HTML scraping...")
        with ThreadPoolExecutor(max_workers=3) as ex:
            futs = {ex.submit(_scrape_one, vid): idx for idx, vid in target_ids}
            for fut in as_completed(futs):
                vid, vc = fut.result()
                if vc is not None:
                    enriched[vid] = vc

        updated = list(videos)
        for i, vid in target_ids:
            if vid in enriched:
                updated[i] = dict(videos[i])
                updated[i]["view_count"] = enriched[vid]

        enriched_count = sum(1 for v in updated[:limit] if v.get("view_count") is not None)
        log.info(f"Enriched {enriched_count}/{limit} videos with view_count")
        return updated

    def _fetch_oldest_video_info_innertube(self, channel_id: str) -> tuple[Optional[str], Optional[str]]:
        oldest_id, published_text, _ = self._fetch_videos_tab_info(channel_id)
        return oldest_id, published_text

    def _fetch_videos_tab_info(
        self, channel_id: str
    ) -> tuple[Optional[str], Optional[str], Optional[str]]:
        """
        Fetch the oldest video ID by finding the 'Oldest' chip continuation token
        and querying the InnerTube /browse endpoint.

        Returns (oldest_video_id, oldest_published_text, newest_published_text),
        where published texts are relative labels like '6 years ago' / '2d ago'
        extracted from the channel's /videos page lockups.
        """
        from web.logging import log
        import time as ttime

        ttime.sleep(1.0)

        url = f"https://www.youtube.com/channel/{channel_id}/videos"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }
        cookie_str = _build_cookie_header(self.cookie_path)
        if cookie_str:
            headers["Cookie"] = cookie_str

        html = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=15) as resp:
                    html = resp.read().decode("utf-8", errors="ignore")
                break
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    wait = 5 * (attempt + 1)
                    log.debug(f"[OldestLookup:{channel_id}] 429, retry in {wait}s")
                    ttime.sleep(wait)
                    continue
                log.debug(f"[OldestLookup:{channel_id}] HTTP {e.code}")
                return None, None, None
            except urllib.error.URLError as e:
                log.debug(f"[OldestLookup:{channel_id}] URLError: {e}")
                return None, None, None
        if not html:
            return None, None, None

        log.debug(f"[OldestLookup:{channel_id}] page fetched html_len={len(html)}")

        match = re.search(r"var ytInitialData\s*=\s*(\{.*?\});", html)
        if not match:
            match = re.search(r"ytInitialData\s*=\s*(\{.*?\});", html)
        if not match:
            log.debug(f"[OldestLookup:{channel_id}] FAIL regex ytInitialData not found")
            return None, None, None

        try:
            data = json.loads(match.group(1))
        except Exception as exc:
            log.debug(f"[OldestLookup:{channel_id}] FAIL json parse {type(exc).__name__}: {exc}")
            return None, None, None

        newest_published_text = DeepAnalyzer._extract_newest_published_text(data)
        log.debug(
            f"[OldestLookup:{channel_id}] newest_published_text='{newest_published_text}'"
        )

        tabs = (
            data.get("contents", {})
            .get("twoColumnBrowseResultsRenderer", {})
            .get("tabs", [])
        )
        log.debug(f"[OldestLookup:{channel_id}] tabs_found={len(tabs)}")

        token = None
        video_tab_found = False
        chip_candidates = []
        video_tab_titles = {
            "videos",
            "video",
            "video clips",
            "tat ca video",
            "all videos",
            "uploads",
        }
        oldest_keywords = (
            "oldest",
            "oldes",
            "cu nhat",
            "cũ nhất",
            "ancien",
            "antiguos",
            "alteste",
            "älteste",
        )

        for tab in tabs:
            renderer = tab.get("tabRenderer", {})
            raw_title = renderer.get("title", "")
            title = (
                raw_title.lower()
                .replace("áº¥", "a")
                .replace("á»§", "u")
                .replace("Ä©", "i")
            )
            if title in video_tab_titles or "video" in title:
                video_tab_found = True

                content = renderer.get("content", {})
                grid = content.get("richGridRenderer", {})
                header = grid.get("header", {})
                chip_bar = header.get("chipBarViewModel", {})
                chips = chip_bar.get("chips", [])
                log.debug(
                    f"[OldestLookup:{channel_id}] video_tab='{raw_title}' chip_count={len(chips)}"
                )

                for chip in chips:
                    chip_vm = chip.get("chipViewModel", {})
                    text = str(chip_vm.get("text") or "").lower()
                    chip_candidates.append(text)
                    if any(keyword in text for keyword in oldest_keywords):
                        token = (
                            chip_vm.get("tapCommand", {})
                            .get("innertubeCommand", {})
                            .get("continuationCommand", {})
                            .get("token")
                        )
                        log.debug(
                            f"[OldestLookup:{channel_id}] oldest_chip='{text}' token_found={bool(token)}"
                        )
                        break

                    submenu_token = DeepAnalyzer._extract_oldest_token_from_chip(
                        chip_vm,
                        oldest_keywords,
                    )
                    if submenu_token:
                        token = submenu_token
                        log.debug(
                            f"[OldestLookup:{channel_id}] oldest found in dropdown "
                            f"parent_chip='{text}' token_found=True"
                        )
                        break
                if token:
                    break

        if not video_tab_found:
            log.debug(f"[OldestLookup:{channel_id}] FAIL video tab not found")
            return None, None, newest_published_text

        if not token:
            preview = chip_candidates[:8]
            log.debug(
                f"[OldestLookup:{channel_id}] FAIL oldest chip/token not found "
                f"chip_candidates={preview}"
            )
            return None, None, newest_published_text

        client = {
            "clientName": "WEB",
            "clientVersion": "2.20240101.00.00",
            "hl": "en",
            "gl": "US",
        }
        # Preserve the desktop's public YouTube WEB client default. No personal key is required.
        innertube_key = os.environ.get("INNERTUBE_API_KEY") or "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
        body = {"context": {"client": client}, "continuation": token}
        req2 = urllib.request.Request(
            f"https://www.youtube.com/youtubei/v1/browse?key={innertube_key}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req2, timeout=15) as resp2:
            browse_data = json.loads(resp2.read())
        log.debug(f"[OldestLookup:{channel_id}] browse response received")

        actions = browse_data.get("onResponseReceivedActions", [])
        log.debug(f"[OldestLookup:{channel_id}] browse_actions={len(actions)}")
        for action in actions:
            if "reloadContinuationItemsCommand" in action:
                items = action["reloadContinuationItemsCommand"].get("continuationItems", [])
                log.debug(f"[OldestLookup:{channel_id}] continuation_items={len(items)}")
                for item in items:
                    content = item.get("richItemRenderer", {}).get("content", {})

                    # Format 1 (classic): videoRenderer
                    vr = content.get("videoRenderer", {})
                    if vr and "videoId" in vr:
                        video_id = vr["videoId"]
                        published_text = DeepAnalyzer._extract_text(vr.get("publishedTimeText"))
                        log.debug(
                            f"[OldestLookup:{channel_id}] SUCCESS (videoRenderer) "
                            f"oldest_video_id={video_id} published='{published_text}'"
                        )
                        return video_id, published_text, newest_published_text

                    # Format 2 (new lockupViewModel): YouTube returns this for large channels
                    lockup = content.get("lockupViewModel", {})
                    if lockup:
                        video_id = lockup.get("contentId", "")
                        if video_id:
                            published_text = DeepAnalyzer._extract_lockup_published_text(lockup)
                            log.debug(
                                f"[OldestLookup:{channel_id}] SUCCESS (lockupViewModel) "
                                f"oldest_video_id={video_id} published='{published_text}'"
                            )
                            return video_id, published_text, newest_published_text

        log.debug(f"[OldestLookup:{channel_id}] FAIL browse parse no videoId found")
        return None, None, newest_published_text

    def _fetch_oldest_video_id_innertube(self, channel_id: str) -> Optional[str]:
        oldest_id, _ = self._fetch_oldest_video_info_innertube(channel_id)
        return oldest_id

    @staticmethod
    def _extract_lockup_published_text(lockup: dict) -> str:
        """Read the relative upload date from a lockupViewModel's metadata rows.

        Newer YouTube lockups put views + date in one metadata row
        ([views, '2d ago' / '2 days ago']), so scan every row/part for a
        relative-date label and prefer the long accessibility label.
        """
        md_rows = (
            lockup.get("metadata", {})
            .get("lockupMetadataViewModel", {})
            .get("metadata", {})
            .get("contentMetadataViewModel", {})
            .get("metadataRows", [])
        )
        date_tokens = ("ago", "trước", "truoc", "today", "hôm nay", "hom nay", "yesterday", "hôm qua", "hom qua")
        candidates = []
        for row in md_rows:
            for part in row.get("metadataParts", []):
                label = str(part.get("accessibilityLabel") or "").strip()
                text = str((part.get("text") or {}).get("content") or "").strip()
                for value in (label, text):
                    if value and any(token in value.lower() for token in date_tokens):
                        candidates.append(value)
        for candidate in candidates:
            if " " in candidate:
                return candidate
        return candidates[0] if candidates else ""

    @staticmethod
    def _extract_newest_published_text(data: dict) -> Optional[str]:
        """Return the relative upload date of the first video on the Videos tab."""
        tabs = (
            data.get("contents", {})
            .get("twoColumnBrowseResultsRenderer", {})
            .get("tabs", [])
        )
        for tab in tabs:
            renderer = tab.get("tabRenderer", {})
            title = str(renderer.get("title") or "").lower()
            if "video" not in title:
                continue
            grid = renderer.get("content", {}).get("richGridRenderer", {})
            for item in grid.get("contents", []):
                content = item.get("richItemRenderer", {}).get("content", {})
                vr = content.get("videoRenderer", {})
                if vr and "videoId" in vr:
                    text = DeepAnalyzer._extract_text(vr.get("publishedTimeText"))
                    if text:
                        return text
                lockup = content.get("lockupViewModel", {})
                if lockup:
                    text = DeepAnalyzer._extract_lockup_published_text(lockup)
                    if text:
                        return text
        return None

    @staticmethod
    def _extract_oldest_token_from_chip(chip_vm: dict, oldest_keywords: tuple[str, ...]) -> Optional[str]:
        """
        Some channels expose sort options like 'Oldest' inside a dropdown sheet
        rather than as top-level chips. This extracts the continuation token from
        that submenu structure when present.
        """
        innertube = chip_vm.get("tapCommand", {}).get("innertubeCommand", {})
        sheet = (
            innertube.get("showSheetCommand", {})
            .get("panelLoadingStrategy", {})
            .get("inlineContent", {})
            .get("sheetViewModel", {})
        )
        list_items = (
            sheet.get("content", {})
            .get("listViewModel", {})
            .get("listItems", [])
        )

        for item in list_items:
            item_vm = item.get("listItemViewModel", {})
            title = (
                item_vm.get("title", {})
                .get("content", "")
            )
            title_l = str(title).lower()
            if not any(keyword in title_l for keyword in oldest_keywords):
                continue

            commands = (
                item_vm.get("rendererContext", {})
                .get("commandContext", {})
                .get("onTap", {})
                .get("innertubeCommand", {})
                .get("commandExecutorCommand", {})
                .get("commands", [])
            )
            for command in commands:
                token = command.get("continuationCommand", {}).get("token")
                if token:
                    return token
        return None

    @staticmethod
    def _extract_text(node: object) -> str:
        if isinstance(node, dict):
            simple_text = node.get("simpleText")
            if simple_text:
                return str(simple_text)
            runs = node.get("runs", [])
            if runs:
                return "".join(str(run.get("text", "")) for run in runs).strip()
        return str(node or "").strip()

    @staticmethod
    def _estimate_date_from_relative_text(relative_text: Optional[str]) -> Optional[str]:
        """
        Convert relative labels like '1 year ago', '2d ago' or '1 năm trước'
        into an approximate YYYYMMDD date string. Used only as a fallback
        when direct upload_date extraction is unavailable.
        """
        if not relative_text:
            return None

        text = str(relative_text).strip().lower()
        text = re.sub(r"\s+", " ", text)

        if any(token in text for token in ("today", "hôm nay")):
            return date.today().strftime("%Y%m%d")
        if any(token in text for token in ("yesterday", "hôm qua")):
            return (date.today() - timedelta(days=1)).strftime("%Y%m%d")

        patterns = [
            (r"(\d+)\s*(?:years?|yrs?|y)\s+ago", 365),
            (r"(\d+)\s*(?:months?|mos?|mo)\s+ago", 30),
            (r"(\d+)\s*(?:weeks?|wks?|w)\s+ago", 7),
            (r"(\d+)\s*(?:days?|d)\s+ago", 1),
            (r"(\d+)\s*(?:hours?|hrs?|h)\s+ago", 0),
            (r"(\d+)\s*(?:minutes?|mins?|min)\s+ago", 0),
            (r"(\d+)\s*(?:seconds?|secs?|s)\s+ago", 0),
            (r"(\d+)\s*năm\s+trước", 365),
            (r"(\d+)\s*tháng\s+trước", 30),
            (r"(\d+)\s*tuần\s+trước", 7),
            (r"(\d+)\s*ngày\s+trước", 1),
            (r"(\d+)\s*giờ\s+trước", 0),
            (r"(\d+)\s*phút\s+trước", 0),
        ]

        for pattern, unit_days in patterns:
            match = re.search(pattern, text)
            if match:
                amount = int(match.group(1))
                return (date.today() - timedelta(days=amount * unit_days)).strftime("%Y%m%d")

        return None

    def _fetch_video_date(self, video_id: Optional[str]) -> Optional[str]:
        """
        Fetch upload_date for a single video via HTML scraping.
        yt-dlp non-flat extraction is skipped because it fails with
        "Requested format is not available" on many channels.
        Returns YYYYMMDD or None.
        """
        if not video_id:
            return None
        return self._fetch_video_date_from_html(video_id)

    def _fetch_videos_data(self, channel_id: str, limit: int = 50) -> dict:
        """
        Use yt-dlp to retrieve flat playlist data.
        Entries will have view_count and duration but not upload_date.
        """
        from web.logging import log

        url = f"https://www.youtube.com/channel/{channel_id}/videos"
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--flat-playlist",
            "--dump-single-json",
            "--playlist-end",
            str(limit),
            "--no-warnings",
            "--quiet",
            url,
        ]
        if os.path.isfile(self.cookie_path):
            cmd[3:3] = ["--cookies", self.cookie_path]

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60,
            )
            if result.returncode != 0:
                log.error(f"yt-dlp failed (rc={result.returncode}) for {channel_id}: {result.stderr[:300]}")
                return {}
            data = json.loads(result.stdout) or {}
            entries = data.get("entries", [])
            if entries:
                log.debug(f"yt-dlp entries: {len(entries)}, "
                         f"has view_count: {entries[0].get('view_count') is not None}")
            return data
        except subprocess.TimeoutExpired:
            log.error(f"yt-dlp timed out (60s) for {channel_id}")
            return {}
        except json.JSONDecodeError as e:
            log.error(f"yt-dlp JSON parse error for {channel_id}: {e}")
            stderr = result.stderr[:500] if result else "N/A"
            log.error(f"stderr: {stderr}")
            return {}
        except Exception as e:
            log.error(f"yt-dlp unexpected error for {channel_id}: {type(e).__name__}: {e}")
            return {}

    def _fetch_video_date_from_html(self, video_id: Optional[str]) -> Optional[str]:
        """Parse upload date from watch page HTML (ytInitialPlayerResponse or regex fallback)."""
        from web.logging import log

        if not video_id:
            return None

        import time as ttime
        ttime.sleep(0.5)

        url = f"https://www.youtube.com/watch?v={video_id}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }
        cookie_str = _build_cookie_header(self.cookie_path)
        if cookie_str:
            headers["Cookie"] = cookie_str

        req = urllib.request.Request(url, headers=headers)
        html = None

        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    html = resp.read().decode("utf-8", errors="ignore")
                    break
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    wait = 5 * (attempt + 1)
                    log.debug(f"HTML date 429 for {video_id}, retrying in {wait}s")
                    ttime.sleep(wait)
                    continue
                log.debug(f"HTML date HTTP {e.code} for {video_id}")
                return None
            except urllib.error.URLError as e:
                log.debug(f"HTML date URLError for {video_id}: {e}")
                return None
            except Exception as e:
                log.debug(f"HTML date error for {video_id}: {type(e).__name__}: {e}")
                return None

        if not html:
            return None

        m = re.search(r'ytInitialPlayerResponse\s*=\s*({.*?});', html)
        if m:
            try:
                pr = json.loads(m.group(1))
                mf = pr.get("microformat", {}).get("playerMicroformatRenderer", {})
                ud = mf.get("uploadDate") or mf.get("publishDate")
                if ud and len(ud) >= 10:
                    return ud[:10].replace("-", "")
            except (json.JSONDecodeError, LookupError):
                pass

        patterns = [
            r'itemprop="uploadDate"\s+content="(\d{4}-\d{2}-\d{2})',
            r'itemprop="datePublished"\s+content="(\d{4}-\d{2}-\d{2})',
            r'"uploadDate":"(\d{4}-\d{2}-\d{2})',
        ]
        for pattern in patterns:
            match = re.search(pattern, html)
            if match:
                return match.group(1).replace("-", "")

        log.debug(f"No date pattern found in HTML for {video_id}")
        return None
