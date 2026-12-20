"""
scrapers/keyword_scraper.py
Uses the custom InnerTube-based youtube_search module for real filter support.

YouTube server-side filters (passed as protobuf params to InnerTube API):
  - Duration: long(>20min), short(<4min), medium(4-20min)
  - Upload date: hour, today, week, month, year
  - Sort: relevance, upload_date, view_count, rating

This gives results that closely match the YouTube web browser search with
the same filters applied, since we use the same filter encoding (same
`sp` parameter seen in YouTube search URLs).
"""
from __future__ import annotations

import itertools
from typing import List, Optional

from models import VideoInfo
from config import BATCH_SIZE
from scrapers.youtube_search import search_videos


class KeywordScraper:
    """
    Fetch videos from YouTube search using the InnerTube API with real filters.

    Filters are applied server-side (not post-fetch), so the order and content
    of results closely mirrors what you'd see in a browser with the same filters.
    """

    # sort_by values
    SORT_RELEVANCE   = "relevance"
    SORT_UPLOAD_DATE = "upload_date"
    SORT_VIEW_COUNT  = "view_count"
    SORT_RATING      = "rating"

    # Duration filter labels for UI → API key
    DURATION_FILTERS = {
        "Any":              None,
        "> 20 min (long)":  "long",
        "< 4 min (short)":  "short",
        "4-20 min (medium)": "medium",
    }

    # Upload date filter labels for UI → API key
    DATE_FILTERS = {
        "Any time":   None,
        "This hour":  "hour",
        "Today":      "today",
        "This week":  "week",
        "This month": "month",
        "This year":  "year",
    }

    def __init__(self) -> None:
        self._iterator = None
        self._keyword: str = ""
        self._exhausted = False

    # ── Public API ────────────────────────────────────────────────────────────

    def setup(
        self,
        keyword: str,
        sort_by: str = SORT_RELEVANCE,
        upload_date: Optional[str] = None,
        duration: Optional[str] = None,
        features: Optional[List[str]] = None,
        gl: str = "VN",
        hl: str = "vi",
    ) -> None:
        """Configure a new search. Call before fetch_batch()."""
        self._keyword = keyword
        self._exhausted = False

        # Pre-fetch up to 500 videos from InnerTube (with server-side filters)
        # stored as a lazy iterator for batched delivery
        try:
            self._iterator = search_videos(
                query=keyword,
                sort_by=sort_by,
                duration=duration,
                upload_date=upload_date,
                features=features,
                gl=gl,
                hl=hl,
                max_results=500,
                sleep=0.3,
            )
        except Exception as exc:
            raise RuntimeError(f"Failed to init YouTube InnerTube search: {exc}") from exc

    def fetch_batch(self) -> List[VideoInfo]:
        """Return the next BATCH_SIZE videos from the search iterator."""
        if self._iterator is None:
            raise RuntimeError("Call setup() before fetch_batch().")
        if self._exhausted:
            return []

        results: List[VideoInfo] = []
        try:
            for video in itertools.islice(self._iterator, BATCH_SIZE):
                results.append(video)
        except StopIteration:
            self._exhausted = True

        if len(results) < BATCH_SIZE:
            self._exhausted = True

        return results

    @property
    def has_more(self) -> bool:
        return not self._exhausted
