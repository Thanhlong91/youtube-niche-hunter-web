"""
Utilities for exporting the top-viewed channel transcripts from a source video URL.
"""
from __future__ import annotations

from dataclasses import dataclass
from html import unescape
import os
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET

from typing import Callable, Iterable

from yt_dlp import YoutubeDL

from config import COOKIES_FILE


CancelCallback = Callable[[], bool] | None
ProgressCallback = Callable[[int], None] | None
StatusCallback = Callable[[str], None] | None


class TranscriptExportError(Exception):
    """Raised when transcript export cannot continue."""


class TranscriptExportCookieExpired(TranscriptExportError):
    """Raised when YouTube cookies are missing or expired."""


class TranscriptExportCancelled(Exception):
    """Raised when the running export is cancelled by the user."""


@dataclass(slots=True)
class TranscriptFileResult:
    rank: int
    video_id: str
    title: str
    view_count: int
    transcript_source: str
    language: str
    output_path: str
    status: str
    video_type: str = "video"  # "short" | "video"

    def to_dict(self) -> dict:
        return {
            "rank": self.rank,
            "video_id": self.video_id,
            "title": self.title,
            "view_count": self.view_count,
            "transcript_source": self.transcript_source,
            "language": self.language,
            "output_path": self.output_path,
            "status": self.status,
            "video_type": self.video_type,
        }


class YouTubeTranscriptExporter:
    """
    Resolve a channel from a source video URL, find the top-viewed videos, and
    export manual or automatic subtitles to text files.
    """

    LANGUAGE_PRIORITY = ("vi", "en")
    SUBTITLE_EXT_PRIORITY = ("json3", "vtt", "ttml", "srv3", "srv2", "srv1")
    CHANNEL_MARKERS = ("/channel/", "/@", "/c/", "/user/")
    POPULAR_SUFFIX = "/videos?view=0&sort=p&flow=grid"
    LATEST_SUFFIX = "/videos?view=0&sort=dd&flow=grid"
    SHORTS_SUFFIX = "/shorts"
    # YouTube Shorts are typically ≤ 180 seconds (3 minutes).
    SHORTS_MAX_DURATION = 180

    def __init__(self, cookie_path: str | Path | None = None) -> None:
        self.cookie_path = str(cookie_path or COOKIES_FILE)

    def export_from_video(
        self,
        source_video_url: str,
        output_dir: str | Path,
        *,
        top_n: int = 10,
        single_video: bool = False,
        mode: str = "popular",
        content_filter: str = "all",   # "all" | "shorts" | "long"
        target_lang: str = "orig",     # "orig" | "en" | "vi" | ...
        cancel_cb: CancelCallback = None,
        progress_cb: ProgressCallback = None,
        status_cb: StatusCallback = None,
    ) -> list[dict]:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # Normalise content_filter
        content_filter = (content_filter or "all").lower()

        if single_video or mode == "single":
            self._emit_status(status_cb, "Resolving single video URL...")
            self._emit_progress(progress_cb, 10)
            
            # Pre-flight: check cookie validity if many videos may be auth-gated
            if not os.path.isfile(self.cookie_path):
                self._emit_status(status_cb, "⚠️  Cookie file not found – the video may be unavailable.")
                
            try:
                info = self._extract_info(source_video_url)
            except Exception as e:
                raise TranscriptExportError(f"Khong the lay metadata cho video da cung cap: {e}")
            
            if not info or info.get("_type") == "playlist" or info.get("is_live"):
                raise TranscriptExportError("URL khong phai la video hop le hoac dang live.")
                
            info.setdefault("view_count", info.get("view_count") or 0)
            info.setdefault("title", info.get("title") or "Unknown Title")
            
            top_videos = [info]
        elif mode == "latest":
            self._emit_status(status_cb, "Resolving input URL for latest videos...")
            self._emit_progress(progress_cb, 5)
            channel_url = self._resolve_channel_latest_url_from_input(source_video_url)

            # For latest videos, YouTube lists them chronologically (newest first).
            # When filtering for shorts-only we also pull from the /shorts tab so
            # that candidates are pre-qualified; for long-only we stay on /videos.
            if content_filter == "shorts":
                shorts_url = self._resolve_channel_shorts_url_from_input(source_video_url)
                candidate_limit = max(top_n + 20, int(top_n * 2))
                entries = self._fetch_channel_entries(shorts_url, playlist_end=candidate_limit)
            else:
                candidate_limit = max(top_n + 20, int(top_n * 2))
                entries = self._fetch_channel_entries(channel_url, playlist_end=candidate_limit)

            if not entries:
                raise TranscriptExportError("Khong tim thay video nao tren kenh cua URL da nhap.")

            candidate_entries = [e for e in entries if isinstance(e, dict) and self._entry_url(e)]
            if not candidate_entries:
                raise TranscriptExportError("Khong tim thay video hop le tren kenh.")

            # Pre-flight: check cookie validity if many videos may be auth-gated
            if not os.path.isfile(self.cookie_path):
                self._emit_status(status_cb, "⚠️  Cookie file not found – some videos may be unavailable.")

            detailed_videos = []
            scanned = 0
            for entry in candidate_entries:
                self._check_cancel(cancel_cb)
                if len(detailed_videos) >= top_n:
                    break

                url = self._entry_url(entry)
                if not url:
                    continue

                scanned += 1
                self._emit_status(
                    status_cb,
                    f"Scanning latest video metadata {len(detailed_videos) + 1}/{top_n} (scanned {scanned})...",
                )
                try:
                    info = self._extract_info(url)
                except Exception:
                    continue
                if not info or info.get("_type") == "playlist":
                    continue
                if info.get("is_live"):
                    continue
                if not self._passes_content_filter(info, content_filter):
                    continue
                info.setdefault("view_count", self._entry_view_count(entry))
                info.setdefault("title", self._entry_title(entry))
                detailed_videos.append(info)
                progress = 10 + int(len(detailed_videos) / max(top_n, 1) * 55)
                self._emit_progress(progress_cb, progress)

            if not detailed_videos:
                if os.path.isfile(self.cookie_path):
                    raise TranscriptExportCookieExpired(
                        "Tat ca video moi nhat cua kenh nay khong the truy cap.\n"
                        "Cookie YouTube co the da het han. Vui long refresh cookie va thu lai."
                    )
                raise TranscriptExportError(
                    "Khong lay duoc metadata chi tiet cua cac video moi nhat. "
                    "Hay dam bao ban da dang nhap va cookie hop le."
                )

            top_videos = detailed_videos[:top_n]
        else:
            # --- popular mode ---
            self._emit_status(status_cb, "Resolving input URL...")
            self._emit_progress(progress_cb, 5)

            if content_filter == "shorts":
                # Pull directly from the /shorts tab for the channel
                shorts_url = self._resolve_channel_shorts_url_from_input(source_video_url)
                candidate_limit = max(top_n * 10, 500)
                entries = self._fetch_channel_entries(shorts_url, playlist_end=candidate_limit)
            else:
                channel_url = self._resolve_channel_popular_url_from_input(source_video_url)
                # YouTube may ignore sort parameters, so we fetch up to 2000 recent
                # videos to guarantee we find the true all-time top videos.
                candidate_limit = max(top_n * 50, 2000)
                entries = self._fetch_channel_entries(channel_url, playlist_end=candidate_limit)

            if not entries:
                raise TranscriptExportError("Khong tim thay video nao tren kenh cua URL da nhap.")

            ranked_entries = self._rank_entries(entries)
            if not ranked_entries:
                raise TranscriptExportError("Khong tim thay video top hop le tren kenh.")

            # Pre-flight: check cookie validity if many videos may be auth-gated
            if not os.path.isfile(self.cookie_path):
                self._emit_status(status_cb, "⚠️  Cookie file not found – some videos may be unavailable.")

            detailed_videos = []
            scanned = 0
            for entry in ranked_entries:
                self._check_cancel(cancel_cb)
                if len(detailed_videos) >= top_n:
                    break

                url = self._entry_url(entry)
                if not url:
                    continue

                scanned += 1
                self._emit_status(status_cb, f"Scanning video metadata {len(detailed_videos)+1}/{top_n} (scanned {scanned})...")
                try:
                    info = self._extract_info(url)
                except Exception:
                    continue
                if not info or info.get("_type") == "playlist":
                    continue
                if info.get("is_live"):
                    continue
                if not self._passes_content_filter(info, content_filter):
                    continue
                info.setdefault("view_count", self._entry_view_count(entry))
                info.setdefault("title", self._entry_title(entry))
                detailed_videos.append(info)
                progress = 10 + int(len(detailed_videos) / max(top_n, 1) * 55)
                self._emit_progress(progress_cb, progress)

            if not detailed_videos:
                # If cookies exist but all videos failed, cookies are likely expired.
                if os.path.isfile(self.cookie_path):
                    raise TranscriptExportCookieExpired(
                        "Tat ca video top cua kenh nay khong the truy cap.\n"
                        "Cookie YouTube co the da het han. Vui long refresh cookie va thu lai."
                    )
                raise TranscriptExportError(
                    "Khong lay duoc metadata chi tiet. "
                    "Hay dam bao ban da dang nhap va cookie hop le."
                )

            top_videos = detailed_videos[:top_n]

        self._emit_status(status_cb, f"Exporting transcripts for {len(top_videos)} videos...")
        results: list[TranscriptFileResult] = []
        for rank, video_info in enumerate(top_videos, start=1):
            self._check_cancel(cancel_cb)
            transcript_text, source_label, language = self._extract_transcript(
                video_info, target_lang=target_lang
            )
            if not transcript_text.strip():
                transcript_text = "No transcript available"
                source_label = "none"
                language = "-"

            is_short = self._is_short(video_info)
            vtype = "short" if is_short else "video"

            file_path = output_path / self._build_filename(rank, video_info, is_short)
            file_path.write_text(
                self._build_text_file(video_info, source_label, language, transcript_text, vtype),
                encoding="utf-8",
            )

            results.append(
                TranscriptFileResult(
                    rank=rank,
                    video_id=str(video_info.get("id") or ""),
                    title=self._safe_title(video_info),
                    view_count=int(video_info.get("view_count") or 0),
                    transcript_source=source_label,
                    language=language,
                    output_path=str(file_path),
                    status="exported" if source_label != "none" else "no transcript",
                    video_type=vtype,
                )
            )
            progress = 70 + int(rank / max(len(top_videos), 1) * 30)
            self._emit_progress(progress_cb, progress)

        self._emit_status(status_cb, f"Done. Exported {len(results)} files.")
        self._emit_progress(progress_cb, 100)
        return [item.to_dict() for item in results]

    def _fetch_channel_entries(self, channel_videos_url: str, playlist_end: int | None = None) -> list[dict]:
        extra_opts: dict = {"extract_flat": "in_playlist"}
        if playlist_end is not None:
            extra_opts["playlistend"] = playlist_end
        self._inject_cookies(extra_opts)
        info = self._extract_info(channel_videos_url, extra_opts)
        entries = info.get("entries") or []
        return [entry for entry in entries if isinstance(entry, dict)]

    def _extract_info(self, url: str, extra_opts: dict | None = None) -> dict:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "ignoreerrors": True,
            "ignore_no_formats_error": True,
            "socket_timeout": 20,
            "retries": 1,
        }
        self._inject_cookies(opts)
        if extra_opts:
            opts.update(extra_opts)

        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            raise TranscriptExportError(f"Khong the lay du lieu tu URL: {url}")
        return info

    def _inject_cookies(self, opts: dict) -> None:
        """Add cookiefile to yt-dlp opts if the cookie file exists."""
        if os.path.isfile(self.cookie_path):
            opts["cookiefile"] = self.cookie_path

    def _normalize_channel_url(self, url: str, suffix: str) -> str:
        normalized = url.strip()
        if "?" in normalized:
            normalized = normalized.split("?", 1)[0]
        normalized = normalized.rstrip("/")
        # Strip any existing content-type suffixes so we can append the right one
        for strip_suffix in ("/shorts", "/videos", "/streams", "/community"):
            if normalized.endswith(strip_suffix):
                normalized = normalized[: -len(strip_suffix)]
        # Also strip mid-URL shorts path (e.g. .../shorts/VIDEO_ID)
        if "/shorts/" in normalized:
            normalized = normalized.split("/shorts/")[0]
        return f"{normalized}{suffix}"

    def _resolve_channel_url_from_input(self, source_url: str, suffix: str) -> str:
        normalized_input = source_url.strip()
        lowered = normalized_input.lower()
        if any(marker in lowered for marker in self.CHANNEL_MARKERS):
            return self._normalize_channel_url(normalized_input, suffix)

        source_info = self._extract_info(normalized_input)
        return self._resolve_channel_url(source_info, suffix)

    def _resolve_channel_url(self, source_info: dict, suffix: str) -> str:
        candidates = [
            source_info.get("channel_url"),
            source_info.get("uploader_url"),
        ]
        for candidate in candidates:
            if candidate:
                return self._normalize_channel_url(str(candidate), suffix)

        channel_id = source_info.get("channel_id")
        if channel_id:
            return f"https://www.youtube.com/channel/{channel_id}{suffix}"

        uploader_id = str(source_info.get("uploader_id") or "").strip()
        if uploader_id:
            if not uploader_id.startswith("@"):
                uploader_id = f"@{uploader_id.lstrip('@')}"
            return f"https://www.youtube.com/{uploader_id}{suffix}"

        raise TranscriptExportError("Khong xac dinh duoc kenh tu link video da nhap.")

    def _resolve_channel_popular_url_from_input(self, source_url: str) -> str:
        return self._resolve_channel_url_from_input(source_url, self.POPULAR_SUFFIX)

    def _resolve_channel_popular_url(self, source_info: dict) -> str:
        return self._resolve_channel_url(source_info, self.POPULAR_SUFFIX)

    def _normalize_channel_popular_url(self, url: str) -> str:
        return self._normalize_channel_url(url, self.POPULAR_SUFFIX)

    def _resolve_channel_latest_url_from_input(self, source_url: str) -> str:
        return self._resolve_channel_url_from_input(source_url, self.LATEST_SUFFIX)

    def _resolve_channel_latest_url(self, source_info: dict) -> str:
        return self._resolve_channel_url(source_info, self.LATEST_SUFFIX)

    def _normalize_channel_latest_url(self, url: str) -> str:
        return self._normalize_channel_url(url, self.LATEST_SUFFIX)

    @staticmethod
    def _entry_url(entry: dict) -> str:
        for key in ("webpage_url", "original_url", "url"):
            if entry.get(key):
                url = str(entry[key]).strip()
                if not url:
                    continue
                if url.startswith("http"):
                    return url
                if url.startswith("/watch"):
                    return f"https://www.youtube.com{url}"
                if "watch?v=" in url:
                    return url if url.startswith("http") else f"https://www.youtube.com/{url.lstrip('/')}"
                if re.fullmatch(r"[\w-]{11}", url):
                    return f"https://www.youtube.com/watch?v={url}"

        video_id = entry.get("id")
        if video_id:
            return f"https://www.youtube.com/watch?v={video_id}"
        return ""

    @staticmethod
    def _entry_view_count(entry: dict) -> int:
        try:
            return int(entry.get("view_count") or 0)
        except Exception:
            return 0

    @staticmethod
    def _entry_title(entry: dict) -> str:
        return str(entry.get("title") or "").strip()

    def _rank_entries(self, entries: list[dict]) -> list[dict]:
        ranked = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if not self._entry_url(entry):
                continue
            ranked.append(entry)
        ranked.sort(key=self._entry_view_count, reverse=True)
        return ranked

    # ------------------------------------------------------------------
    # Content-type helpers (Shorts vs Long video)
    # ------------------------------------------------------------------

    def _is_short(self, video_info: dict) -> bool:
        """Return True if the resolved video metadata belongs to a YouTube Short.

        Heuristics (checked in order):
        1. Explicit media_type == 'short'.
        2. The webpage_url or original_url contains '/shorts/'.
        3. Aspect ratio ≤ 1.05 (vertical or square) AND duration ≤ SHORTS_MAX_DURATION (180s).
        """
        if str(video_info.get("media_type") or "").lower() == "short":
            return True

        url = str(video_info.get("webpage_url") or video_info.get("original_url") or "")
        if "/shorts/" in url:
            return True

        duration = video_info.get("duration")
        aspect_ratio = video_info.get("aspect_ratio")
        width = video_info.get("width")
        height = video_info.get("height")

        is_vertical = False
        if aspect_ratio is not None:
            try:
                is_vertical = float(aspect_ratio) <= 1.05
            except (TypeError, ValueError):
                pass
        elif width is not None and height is not None:
            try:
                is_vertical = int(width) <= int(height)
            except (TypeError, ValueError):
                pass

        if is_vertical and duration is not None:
            try:
                return float(duration) <= self.SHORTS_MAX_DURATION
            except (TypeError, ValueError):
                pass

        return False

    def _passes_content_filter(self, video_info: dict, content_filter: str) -> bool:
        """Return True if *video_info* satisfies the requested content_filter."""
        if content_filter == "shorts":
            return self._is_short(video_info)
        if content_filter == "long":
            return not self._is_short(video_info)
        return True  # "all"

    def _resolve_channel_shorts_url_from_input(self, source_url: str) -> str:
        return self._resolve_channel_url_from_input(source_url, self.SHORTS_SUFFIX)

    def _normalize_channel_shorts_url(self, url: str) -> str:
        return self._normalize_channel_url(url, self.SHORTS_SUFFIX)

    def _extract_transcript(self, video_info: dict, target_lang: str = "orig") -> tuple[str, str, str]:
        manual = video_info.get("subtitles") or {}
        automatic = video_info.get("automatic_captions") or {}

        video_url = str(video_info.get("webpage_url") or "")

        # 1. Try manual subtitles for the target language
        track = self._pick_subtitle_track(manual, target_lang=target_lang, video_info=video_info)
        if track:
            try:
                text, actual_language = self._download_subtitle_text(
                    video_url,
                    track["language"],
                    prefer_auto=False,
                )
                if text.strip():
                    return text, "manual", actual_language
            except Exception:
                pass

        # 2. Try automatic captions for the target language
        track = self._pick_subtitle_track(automatic, target_lang=target_lang, video_info=video_info)
        if track:
            try:
                text, actual_language = self._download_subtitle_text(
                    video_url,
                    track["language"],
                    prefer_auto=True,
                )
                if text.strip():
                    return text, "auto", actual_language
            except Exception:
                pass

        # 3. Fallback: if user specified a non-orig language that isn't available,
        # fallback to the original transcript track
        if target_lang not in ("orig", "original"):
            track = self._pick_subtitle_track(manual, target_lang="orig", video_info=video_info)
            if track:
                try:
                    text, actual_language = self._download_subtitle_text(
                        video_url, track["language"], prefer_auto=False
                    )
                    if text.strip():
                        return text, "manual", actual_language
                except Exception:
                    pass

            track = self._pick_subtitle_track(automatic, target_lang="orig", video_info=video_info)
            if track:
                try:
                    text, actual_language = self._download_subtitle_text(
                        video_url, track["language"], prefer_auto=True
                    )
                    if text.strip():
                        return text, "auto", actual_language
                except Exception:
                    pass

        return "", "none", "-"

    def _pick_subtitle_track(
        self,
        subtitle_map: dict,
        target_lang: str = "orig",
        video_info: dict | None = None,
    ) -> dict | None:
        if not subtitle_map:
            return None

        valid_langs = [lang for lang in subtitle_map.keys() if "live_chat" not in lang.lower()]
        if not valid_langs:
            return None

        for language in self._preferred_languages(valid_langs, target_lang=target_lang, video_info=video_info):
            formats = subtitle_map.get(language) or []
            selected = self._pick_best_format(formats)
            if selected:
                return {
                    "language": language,
                    "ext": selected.get("ext") or "",
                    "url": selected.get("url") or "",
                }
        return None

    def _preferred_languages(
        self,
        languages: Iterable[str],
        target_lang: str = "orig",
        video_info: dict | None = None,
    ) -> list[str]:
        available = list(languages)
        ordered: list[str] = []

        def _add_if_matches(predicate):
            for lang in available:
                if lang not in ordered and predicate(lang):
                    ordered.append(lang)

        target = (target_lang or "orig").strip().lower()

        if target in ("orig", "original"):
            # 1. Explicit original tracks generated by YouTube (e.g. 'en-orig', 'vi-orig')
            _add_if_matches(lambda l: l.endswith("-orig") or "-orig" in l.lower())
            # 2. Metadata video language
            if video_info:
                v_lang = str(video_info.get("language") or "").strip().lower()
                if v_lang:
                    _add_if_matches(lambda l: l == v_lang or l.startswith(f"{v_lang}-"))
            # 3. Standard fallbacks: en, vi
            _add_if_matches(lambda l: l == "en" or l.startswith("en-"))
            _add_if_matches(lambda l: l == "vi" or l.startswith("vi-"))
        else:
            # User specified a particular language code (e.g. 'en', 'vi', 'ja')
            _add_if_matches(lambda l: l == f"{target}-orig")
            _add_if_matches(lambda l: l == target)
            _add_if_matches(lambda l: l.startswith(f"{target}-"))
            # If the exact target isn't found, try original tracks as safe alternative
            _add_if_matches(lambda l: l.endswith("-orig"))

        for lang in available:
            if lang not in ordered:
                ordered.append(lang)

        return ordered

    def _pick_best_format(self, formats: list[dict]) -> dict | None:
        best_format = None
        best_score = len(self.SUBTITLE_EXT_PRIORITY) + 1
        for item in formats:
            url = item.get("url")
            if not url:
                continue
            ext = str(item.get("ext") or "").lower()
            try:
                score = self.SUBTITLE_EXT_PRIORITY.index(ext)
            except ValueError:
                score = len(self.SUBTITLE_EXT_PRIORITY)
            if best_format is None or score < best_score:
                best_format = item
                best_score = score
        return best_format

    def _download_subtitle_text(self, video_url: str, language: str, prefer_auto: bool) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as tmp_dir:
            outtmpl = str(Path(tmp_dir) / "%(id)s.%(ext)s")
            subtitle_langs = [language]
            opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "ignoreerrors": True,
                "ignore_no_formats_error": True,
                "socket_timeout": 20,
                "retries": 1,
                "writesubtitles": not prefer_auto,
                "writeautomaticsub": prefer_auto,
                "subtitleslangs": subtitle_langs,
                "subtitlesformat": "/".join(self.SUBTITLE_EXT_PRIORITY),
                "outtmpl": outtmpl,
            }
            self._inject_cookies(opts)
            with YoutubeDL(opts) as ydl:
                ydl.download([video_url])

            subtitle_files = sorted(Path(tmp_dir).glob(f"*.{language}.*"))
            if not subtitle_files:
                subtitle_files = sorted(Path(tmp_dir).glob("*.*.*"))
            if not subtitle_files:
                return "", "-"

            subtitle_path = subtitle_files[0]
            text = subtitle_path.read_text(encoding="utf-8", errors="ignore")
            actual_language = self._subtitle_language_from_path(subtitle_path)
            ext = subtitle_path.suffix.lstrip(".").lower()
            if ext == "json3":
                return self._parse_json3(text), actual_language
            if ext == "vtt":
                return self._parse_vtt(text), actual_language
            if ext in {"ttml", "srv1", "srv2", "srv3"}:
                return self._parse_xml_captions(text), actual_language
            return text.strip(), actual_language

    @staticmethod
    def _subtitle_language_from_path(subtitle_path: Path) -> str:
        suffixes = subtitle_path.suffixes
        if len(suffixes) >= 2:
            return suffixes[-2].lstrip(".")
        return "-"

    @staticmethod
    def _parse_json3(raw_text: str) -> str:
        import json

        data = json.loads(raw_text)
        lines = []
        for event in data.get("events", []):
            segs = event.get("segs") or []
            line = "".join(str(seg.get("utf8", "")) for seg in segs).strip()
            if line:
                lines.append(unescape(line))
        return "\n".join(lines).strip()

    @staticmethod
    def _parse_vtt(raw_text: str) -> str:
        lines = []
        for line in raw_text.splitlines():
            stripped = line.strip()
            if not stripped:
                lines.append("")
                continue
            if stripped == "WEBVTT":
                continue
            if stripped.startswith(("NOTE", "STYLE", "REGION")):
                continue
            if "-->" in stripped:
                continue
            if stripped.isdigit():
                continue
            lines.append(unescape(stripped))

        cleaned = "\n".join(lines)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()

    @staticmethod
    def _parse_xml_captions(raw_text: str) -> str:
        root = ET.fromstring(raw_text)
        lines = []
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag in {"p", "text"}:
                text = "".join(node.itertext()).strip()
                if text:
                    lines.append(unescape(text))
        return "\n".join(lines).strip()

    @staticmethod
    def _safe_title(video_info: dict) -> str:
        title = str(video_info.get("title") or "untitled").strip()
        return re.sub(r"\s+", " ", title)

    def _build_filename(self, rank: int, video_info: dict, is_short: bool = False) -> str:
        title = self._safe_title(video_info)
        video_id = str(video_info.get("id") or "unknown")
        safe_title = re.sub(r'[<>:"/\\|?*]+', "_", title).strip(" ._")
        safe_title = safe_title[:120] or "untitled"
        prefix = "short" if is_short else "video"
        return f"{rank:02d}_{prefix}_{safe_title}_{video_id}.txt"

    def _build_text_file(
        self,
        video_info: dict,
        transcript_source: str,
        language: str,
        transcript_text: str,
        video_type: str = "video",
    ) -> str:
        title = self._safe_title(video_info)
        video_id = str(video_info.get("id") or "")
        view_count = int(video_info.get("view_count") or 0)
        duration = video_info.get("duration")
        duration_str = f"{int(duration)}s" if duration is not None else "unknown"
        webpage_url = str(video_info.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}")
        return (
            f"Title: {title}\n"
            f"Video ID: {video_id}\n"
            f"Type: {video_type}\n"
            f"Duration: {duration_str}\n"
            f"Views: {view_count}\n"
            f"URL: {webpage_url}\n"
            f"Transcript Source: {transcript_source}\n"
            f"Language: {language}\n"
            "\n"
            "Transcript\n"
            "==========\n"
            f"{transcript_text.strip()}\n"
        )

    @staticmethod
    def _check_cancel(cancel_cb: CancelCallback) -> None:
        if cancel_cb and cancel_cb():
            raise TranscriptExportCancelled("Da dung tac vu export transcript.")

    @staticmethod
    def _emit_progress(progress_cb: ProgressCallback, value: int) -> None:
        if progress_cb:
            progress_cb(max(0, min(100, value)))

    @staticmethod
    def _emit_status(status_cb: StatusCallback, message: str) -> None:
        if status_cb:
            status_cb(message)
