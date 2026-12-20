"""
scrapers/youtube_search.py
Custom YouTube search using the InnerTube API directly.

Why not scrapetube:
  scrapetube.get_search() does NOT support duration or upload_date filters
  at the API level. The filters were applied post-fetch in KeywordScraper,
  but that means you had to consume many more raw results to fill a batch.
  More importantly, the result ORDER won't match YouTube's web search because
  the filter changes the ranking on YouTube's server side.

This module calls YouTube's InnerTube search API with the exact 'params'
field (same as YouTube's `sp` URL parameter) so that the server-side
filtering and ranking matches exactly what you see in the browser.

Filter protobuf encoding (reverse-engineered from YouTube URLs):
  Outer field 1 (varint) = sort order:
      0 = Relevance (default)
      1 = Rating
      2 = Upload Date
      3 = View Count
  Outer field 2 (length-delimited) = filter block:
      sub-field 1 = type:       1=video, 2=channel, 3=playlist, 4=movie
      sub-field 2 = duration:   1=short(<4min), 2=long(>20min), 3=medium(4-20min)
      sub-field 3 = upload date:1=hour, 2=today, 3=week, 4=month, 5=year

IMPORTANT NOTE ON SORT ORDER:
  Even with matching filters, results may differ slightly from a logged-in
  browser because YouTube personalises rank by watch history, location, and
  A/B test cohort. The result set and order will be very close but not
  guaranteed identical.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.request
from typing import Iterator, List, Optional

from models import VideoInfo


# ── InnerTube client config ───────────────────────────────────────────────────

_INNERTUBE_URL = "https://www.youtube.com/youtubei/v1/search"
_REQUEST_TIMEOUT = 15
_MAX_RETRIES = 3

_CLIENT = {
    "clientName":    "WEB",
    "clientVersion": "2.20240101.00.00",
    "hl":            "vi",
    "gl":            "VN",
}

# ── Filter encoding ───────────────────────────────────────────────────────────

_SORT_MAP = {
    "relevance":   0,
    "rating":      1,
    "upload_date": 2,
    "view_count":  3,
}

# duration key → sub-field-3 value
_DURATION_MAP = {
    "short":  4,   # < 4 min (YouTube UI says Under 3 mins)
    "medium": 5,   # 4-20 min
    "long":   2,   # > 20 min
}

# date key → sub-field-1 value
_DATE_MAP = {
    "hour":  1,
    "today": 2,
    "week":  3,
    "month": 4,
    "year":  5,
}


def _encode_varint(n: int) -> bytes:
    """Encode a non-negative integer as a protobuf varint."""
    result = b""
    while True:
        bits = n & 0x7F
        n >>= 7
        if n:
            result += bytes([bits | 0x80])
        else:
            result += bytes([bits])
            break
    return result


def build_search_params(
    sort_by:     str = "relevance",
    duration:    Optional[str] = None,   # 'short'|'long'|'medium'
    upload_date: Optional[str] = None,   # 'hour'|'today'|'week'|'month'|'year'
    features:    Optional[List[str]] = None,
) -> str:
    """
    Return a base64-encoded protobuf params string for YouTube's InnerTube API.
    This is the same value as YouTube's `sp` URL parameter.
    """
    sort_val = _SORT_MAP.get(sort_by, 0)

    # Build inner filter block (sub-fields for the nested message)
    inner = b""
    
    # 1. Upload date (Field 1)
    if upload_date and upload_date in _DATE_MAP:
        inner += bytes([0x08]) + _encode_varint(_DATE_MAP[upload_date])

    # 2. Type (Field 2)
    inner += bytes([0x10]) + _encode_varint(1)  # type=video

    # 3. Duration (Field 3)
    if duration and duration in _DURATION_MAP:
        inner += bytes([0x18]) + _encode_varint(_DURATION_MAP[duration])

    # Build outer protobuf
    outer = b""
    if sort_val != 0:
        outer += bytes([0x08]) + _encode_varint(sort_val)   # field 1 = sort
    
    # Only append the filter block if we actually added something
    if inner:
        outer += bytes([0x12]) + _encode_varint(len(inner)) + inner  # field 2 = filter

    if not outer:
        # Default relevance search with no filters requires NO params string
        return ""

    return base64.b64encode(outer).decode()


# ── InnerTube search iterator ─────────────────────────────────────────────────

def search_videos(
    query:       str,
    sort_by:     str = "relevance",
    duration:    Optional[str] = None,
    upload_date: Optional[str] = None,
    features:    Optional[List[str]] = None,
    gl:          str = "VN",
    hl:          str = "vi",
    max_results: int = 200,
    sleep:       float = 0.5,
) -> Iterator[VideoInfo]:
    from web.logging import log
    log.info(f"🚀 Starting YouTube deep search: '{query}' (limit={max_results})")
    
    params = build_search_params(
        sort_by=sort_by,
        duration=duration,
        upload_date=upload_date,
        features=features,
    )

    yielded = 0
    continuation_token: Optional[str] = None
    is_first_page = True
    client_ctx = {**_CLIENT, "gl": gl, "hl": hl}

    while yielded < max_results:
        if is_first_page:
            body = {
                "context": {"client": client_ctx},
                "query":   query,
                "params":  params,
            }
            log.debug(f"📡 Requesting page 1 (params: {params or 'default'})")
            data = _post_innertube(body)
            # Do NOT set is_first_page = False here yet, _parse_response needs it
        else:
            if not continuation_token:
                break
            body = {
                "context":           {"client": client_ctx},
                "continuation":      continuation_token,
            }
            log.debug(f"🔄 Requesting next page (token ending in ...{continuation_token[-10:]})")
            data = _post_innertube(body)
            continuation_token = None

        # Parse response
        if not data:
            break

        videos, continuation_token = _parse_response(data, is_continuation=(not is_first_page))
        is_first_page = False

        for v in videos:
            if yielded >= max_results:
                log.info(f"⏹ Reached max_results limit ({max_results}). Stopping.")
                return
            yield v
            yielded += 1
        
        log.debug(f"✅ Page processed. Total yielded: {yielded}")

        if not continuation_token:
            break

        if sleep > 0:
            time.sleep(sleep)


# ── Response parsing ──────────────────────────────────────────────────────────

def _post_innertube(body: dict, max_retries: int = _MAX_RETRIES) -> dict:
    """POST to InnerTube search and return the parsed JSON. Includes robust Exponential Backoff Retry."""
    import time
    from web.logging import log

    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    
    last_error = ""
    for attempt in range(max_retries):
        req = urllib.request.Request(
            _INNERTUBE_URL,
            data=payload,
            headers={
                "Content-Type":  "application/json",
                "User-Agent":    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "en-US,en;q=0.9",
                "X-YouTube-Client-Name":    "1",
                "X-YouTube-Client-Version": "2.20240101.00.00",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_error = f"HTTP {e.code}: {e.reason}"
            log.warning(f"🌐 YouTube HTTP error (attempt {attempt+1}/{max_retries}): {last_error}")
            if e.code in (403, 429):
                wait_time = 2 ** (attempt + 2)
            else:
                wait_time = 2 ** attempt
            if attempt < max_retries - 1:
                time.sleep(wait_time)
                continue
        except urllib.error.URLError as e:
            last_error = f"Connection error: {e.reason}"
            log.warning(f"🌐 YouTube connection error (attempt {attempt+1}/{max_retries}): {e.reason}")
            if attempt < max_retries - 1:
                time.sleep(2 ** attempt)
                continue
        except json.JSONDecodeError as e:
            last_error = f"Invalid JSON: {e}"
            log.error(f"🌐 YouTube returned invalid JSON: {e}")
            return {}
        except OSError as e:
            last_error = f"OS error: {e}"
            log.warning(f"🌐 OS error (attempt {attempt+1}/{max_retries}): {e}")
            if attempt < max_retries - 1:
                time.sleep(2 ** attempt)
                continue
        
    log.error(f"🌐 InnerTube API failed after {max_retries} retries: {last_error}")
    return {}


def _parse_response(data: dict, is_continuation: bool = False):
    """
    Extract VideoInfo list and next continuation token from InnerTube response.
    Returns (videos, continuation_token).
    """
    videos: List[VideoInfo] = []
    continuation_token: Optional[str] = None

    # Navigate the response tree
    if is_continuation:
        sections = (
            data.get("onResponseReceivedCommands", [{}])[0]
                .get("appendContinuationItemsAction", {})
                .get("continuationItems", [])
        )
    else:
        sections = (
            data.get("contents", {})
                .get("twoColumnSearchResultsRenderer", {})
                .get("primaryContents", {})
                .get("sectionListRenderer", {})
                .get("contents", [])
        )

    for section in sections:
        # Video items
        contents = (
            section.get("itemSectionRenderer", {}).get("contents", [])
            or section.get("continuationItemRenderer") and []  # skip continuation items here
            or []
        )
        for item in contents:
            vr = item.get("videoRenderer", {})
            if not vr:
                continue
            v = _parse_video_renderer(vr)
            if v:
                videos.append(v)

        # Continuation token
        cr = section.get("continuationItemRenderer", {})
        token = (
            cr.get("continuationEndpoint", {})
              .get("continuationCommand", {})
              .get("token")
        )
        if token:
            continuation_token = token

    return videos, continuation_token


def _parse_video_renderer(vr: dict) -> Optional[VideoInfo]:
    """Convert a videoRenderer dict from InnerTube to VideoInfo."""
    try:
        video_id = vr.get("videoId", "")
        if not video_id:
            return None

        # Title
        title = ""
        title_runs = vr.get("title", {}).get("runs", [])
        if title_runs:
            title = "".join(r.get("text", "") for r in title_runs)

        # Channel
        channel_name = ""
        channel_id   = ""
        owner_text   = vr.get("ownerText", {}).get("runs", [])
        if not owner_text:
            owner_text = vr.get("longBylineText", {}).get("runs", [])
        if owner_text:
            channel_name = owner_text[0].get("text", "")
            ep = owner_text[0].get("navigationEndpoint", {})
            channel_id = ep.get("browseEndpoint", {}).get("browseId", "")

        # View count
        view_str = (
            vr.get("viewCountText", {}).get("simpleText", "")
            or vr.get("viewCountText", {}).get("runs", [{}])[0].get("text", "0")
        )
        view_count = _parse_view_count(view_str)

        # Duration
        dur_text = (
            vr.get("lengthText", {}).get("simpleText", "")
            or next(
                (
                    ov.get("thumbnailOverlayTimeStatusRenderer", {})
                       .get("text", {})
                       .get("simpleText", "")
                    for ov in vr.get("thumbnailOverlays", [])
                    if "thumbnailOverlayTimeStatusRenderer" in ov
                ),
                "0:00",
            )
        )
        duration_sec = _parse_duration(dur_text)

        # Published
        published = vr.get("publishedTimeText", {}).get("simpleText", "")

        # Thumbnail
        thumbnail_url = ""
        thumbs = vr.get("thumbnail", {}).get("thumbnails", [])
        if thumbs:
            # Get highest resolution thumbnail
            thumbnail_url = sorted(thumbs, key=lambda t: t.get("width", 0), reverse=True)[0].get("url", "")
            if thumbnail_url.startswith("//"):
                thumbnail_url = "https:" + thumbnail_url

        return VideoInfo(
            video_id       = video_id,
            title          = title,
            channel_id     = channel_id,
            channel_name   = channel_name,
            view_count     = view_count,
            upload_date    = published,
            duration_seconds = duration_sec,
            thumbnail_url  = thumbnail_url,
        )
    except (KeyError, ValueError, AttributeError, TypeError) as e:
        from web.logging import log
        log.debug(f"_parse_video_renderer error: {type(e).__name__}: {e}")
        return None


# ── Text helpers ──────────────────────────────────────────────────────────────

def _parse_view_count(text: str) -> int:
    import re
    text = text.lower().replace(" views", "").replace(" view", "").replace(" lượt xem", "").strip()
    if not text or text in ("no views", "không có lượt xem"):
        return 0

    multiplier = 1
    if text.endswith("b") or text.endswith("tỉ"):
        multiplier = 1_000_000_000
    elif text.endswith("m") or text.endswith("tr"):
        multiplier = 1_000_000
    elif text.endswith("k") or text.endswith("n"):
        multiplier = 1_000
    else:
        # It's an exact number like 2.714.787 or 1,349,972
        digits = re.sub(r"\D", "", text)
        return int(digits) if digits else 0

    # It's an abbreviated number like "2.7m", "2,7 tr"
    text = re.sub(r"[^\d,\.]", "", text)
    text = text.replace(",", ".")
    try:
        return int(float(text) * multiplier)
    except (ValueError, TypeError):
        return 0


def _parse_duration(text: str) -> int:
    try:
        parts = [int(p) for p in text.strip().split(":")]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        return 0
    except (ValueError, AttributeError):
        return 0
