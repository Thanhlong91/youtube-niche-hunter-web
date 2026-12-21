"""Video / audio download support for every site yt-dlp handles.

One process-wide `DownloadManager` bounds concurrent downloads (server is a
free 4 GiB container) and keeps finished files only until the browser fetches
them or a short TTL expires. ffmpeg comes from the `imageio-ffmpeg` wheel so
merging/conversion works without a system ffmpeg install.
"""

from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from config import DOWNLOAD_DIR
from web.logging import log

MAX_DURATION_SECONDS = 60 * 60
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_ACTIVE_JOBS = 2
MAX_DOWNLOAD_ATTEMPTS = 5
JOB_TTL_SECONDS = 10 * 60
MAX_URL_LENGTH = 2048
AUDIO_QUALITIES = ("128", "192", "320", "m4a")

PROBE_UPSTREAM_MESSAGE = (
    "Không lấy được thông tin video. Link có thể sai, video bị xoá/private "
    "hoặc nền tảng đang chặn server — thử lại sau ít phút."
)
LOGIN_REQUIRED_MESSAGE = (
    "Video này yêu cầu đăng nhập hoặc cookie của nền tảng (private, giới hạn tuổi "
    "hoặc thành viên). Bấm Cookie trên thanh công cụ → Upload cookie trình duyệt "
    "(cookies.txt) rồi thử lại."
)
UNSUPPORTED_URL_MESSAGE = (
    "Link này không được hỗ trợ hoặc không phải trang video. "
    "Kiểm tra lại link hoặc thử nền tảng khác."
)
DRM_MESSAGE = "Video có DRM (như Netflix/Disney+) nên không thể tải."
PRIVATE_HOST_MESSAGE = "Không hỗ trợ link trỏ tới địa chỉ mạng nội bộ."
PORT_MESSAGE = "Chỉ hỗ trợ link http/https cổng 80 hoặc 443."
YT_BOT_CHECK_PROBE_MESSAGE = (
    "Không lấy được thông tin video từ YouTube — YouTube đang yêu cầu xác minh "
    "trình duyệt với IP server này (Sign in to confirm you're not a bot). Hãy thử "
    "lại sau ít phút, hoặc bấm Cookie trên thanh công cụ → Upload cookie YouTube "
    "từ trình duyệt của bạn."
)
YT_BOT_CHECK_DOWNLOAD_MESSAGE = (
    "YouTube đang yêu cầu xác minh với IP server (Sign in to confirm you're not a bot). "
    "Thử lại sau ít phút hoặc bấm Cookie trên thanh công cụ → Upload cookie trình duyệt."
)

PLATFORM_LABELS = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "dailymotion": "Dailymotion",
    "facebook": "Facebook",
    "facebookreel": "Facebook",
    "instagram": "Instagram",
    "twitter": "X (Twitter)",
    "vimeo": "Vimeo",
    "bilibili": "Bilibili",
    "douyin": "Douyin",
    "reddit": "Reddit",
    "twitch": "Twitch",
    "soundcloud": "SoundCloud",
}

_LOGIN_REQUIRED_TOKENS = (
    "logged-in",
    "logged in",
    "login required",
    "--cookies",
    "cookies-from-browser",
    "use cookies",
    "requires authentication",
    "authentication is required",
    "please sign in",
    "private video",
    "members-only",
    "members only",
    "join this channel",
    "confirm your age",
    "age-restricted",
    "age restricted",
    "this video is only available",
)

ProgressCallback = Callable[[int, str, str], None]
LogCallback = Callable[[str, str], None]


class DownloadError(Exception):
    """User-facing failure with an HTTP status and stable error code."""

    def __init__(self, message: str, status_code: int = 422, code: str = "validation") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class DownloadCancelled(Exception):
    """Raised by yt-dlp hooks / job checks when the user cancels."""


def _private_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return bool(
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        or ip.is_multicast or ip.is_unspecified
    )


def _host_is_internal(host: str) -> bool:
    host = (host or "").strip("[]").lower().rstrip(".")
    if not host:
        return True
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return True
    if host.startswith("0x") or re.fullmatch(r"[0-9.]+", host):
        return True
    if _private_ip(host):
        return True
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        try:
            address = str(info[4][0])
        except (IndexError, TypeError):
            continue
        if _private_ip(address):
            return True
    return False


def normalize_video_url(url: str) -> str:
    """Validate a video page link and return the URL handed to yt-dlp.

    YouTube links are canonicalised to a single-video watch URL (playlists,
    tracking params and Shorts/embed wrappers dropped). Links to any other
    http/https host are accepted so yt-dlp can try every extractor it ships.
    Local/private hosts and non-standard ports are rejected so the public
    server can never be pointed at its own internal network.
    """
    raw = (url or "").strip()
    if not raw:
        raise DownloadError("Hãy dán link video.")
    if len(raw) > MAX_URL_LENGTH:
        raise DownloadError(f"Link quá dài (tối đa {MAX_URL_LENGTH} ký tự).")
    absolute = raw if "://" in raw else f"https://{raw}"
    parts = urlsplit(absolute)
    if parts.scheme.lower() not in ("http", "https"):
        raise DownloadError("Chỉ hỗ trợ link http/https.")
    try:
        port = parts.port
        port_valid = True
    except ValueError:
        port = None
        port_valid = False
    host = (parts.hostname or "").lower()
    if not host:
        raise DownloadError("Link không hợp lệ.")
    if host.startswith("www.") or host.startswith("m.") or host.startswith("music."):
        host = host.split(".", 1)[1]
    path = parts.path or ""
    is_youtube = host == "youtu.be" or host in ("youtube.com", "youtube-nocookie.com")
    if not is_youtube:
        if _host_is_internal(parts.hostname or ""):
            raise DownloadError(PRIVATE_HOST_MESSAGE)
        if not port_valid:
            raise DownloadError("Chỉ hỗ trợ link http/https.")
        if port not in (None, 80, 443):
            raise DownloadError(PORT_MESSAGE)
        return absolute.split("#", 1)[0]
    if not port_valid:
        raise DownloadError("Chỉ hỗ trợ link http/https.")
    if port not in (None, 80, 443):
        raise DownloadError(PORT_MESSAGE)
    if host == "youtu.be":
        video_id = path.strip("/").split("/", 1)[0]
    elif host in ("youtube.com", "youtube-nocookie.com"):
        video_id = ""
        segments = [segment for segment in path.split("/") if segment]
        if segments[:1] == ["watch"]:
            video_id = (parse_qs(parts.query).get("v") or [""])[0]
        elif len(segments) >= 2 and segments[0] in ("shorts", "live", "embed", "v"):
            video_id = segments[1]
        if not video_id:
            raise DownloadError(
                "Không tìm thấy ID video trong link YouTube. Hãy dán link video cụ thể."
            )
    else:
        raise DownloadError(
            "Không tìm thấy ID video trong link YouTube. Hãy dán link video cụ thể."
        )
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id or ""):
        raise DownloadError(
            "Không tìm thấy ID video trong link YouTube. Hãy dán link video cụ thể."
        )
    return f"https://www.youtube.com/watch?v={video_id}"


def ffmpeg_exe() -> Optional[str]:
    """Locate an ffmpeg binary: bundled imageio-ffmpeg first, then PATH."""
    try:
        import imageio_ffmpeg  # noqa: PLC0415 - optional dependency at import time

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return str(exe)
    except Exception:  # noqa: BLE001 - fall back to system ffmpeg
        pass
    return shutil.which("ffmpeg")


def ffmpeg_available() -> bool:
    return bool(ffmpeg_exe())


def _sanitize_title(title: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', " ", str(title or ""))
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:100].rstrip(" .") or "video"


def build_filename(title: str, kind: str, quality: str, ext: str = ".mp4") -> str:
    suffix_ext = ext if ext.startswith(".") else f".{ext}"
    clean = _sanitize_title(title)
    if kind == "video":
        return f"{clean} [{quality}p]{suffix_ext}"
    if quality == "m4a":
        return f"{clean} [M4A]{suffix_ext}"
    return f"{clean} [MP3 {quality}kbps]{suffix_ext}"


def media_type_for(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".mov": "video/quicktime",
        ".flv": "video/x-flv",
        ".ts": "video/mp2t",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".opus": "audio/ogg",
        ".ogg": "audio/ogg",
        ".wav": "audio/wav",
        ".aac": "audio/aac",
    }.get(suffix, "application/octet-stream")


# --- format probing -------------------------------------------------------

def _est_format_size(fmt: dict[str, Any], duration: int) -> int:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size:
        return int(size)
    tbr = fmt.get("tbr")
    if tbr and duration:
        return int(float(tbr) * 1000 / 8 * duration)
    return 0


def _extract_info(url: str, opts: dict[str, Any]) -> dict[str, Any]:
    import yt_dlp  # noqa: PLC0415 - imported lazily so tests can patch _extract_info

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if isinstance(info, dict) and info.get("entries"):
        entries = [entry for entry in info["entries"] if entry]
        if entries:
            return entries[0]
    return info if isinstance(info, dict) else {}


def _cookie_opts(cookie_path: Optional[str]) -> dict[str, Any]:
    if cookie_path and Path(cookie_path).is_file():
        return {"cookiefile": cookie_path}
    return {}


def _pick_audio_format(formats: list[dict[str, Any]], duration: int) -> Optional[dict[str, Any]]:
    audio_only = [
        fmt for fmt in formats
        if fmt.get("acodec") not in (None, "none") and fmt.get("vcodec") in (None, "none")
    ]
    if not audio_only:
        audio_only = [fmt for fmt in formats if fmt.get("acodec") not in (None, "none")]
    if not audio_only:
        return None
    return max(
        audio_only,
        key=lambda fmt: (
            1 if fmt.get("ext") == "m4a" else 0,
            fmt.get("abr") or fmt.get("tbr") or 0,
            _est_format_size(fmt, duration),
        ),
    )


def _platform_label(info: dict[str, Any], url: str) -> str:
    raw = str(info.get("extractor_key") or info.get("extractor") or "").strip()
    key = raw.lower().split(":", 1)[0]
    if key in PLATFORM_LABELS:
        return PLATFORM_LABELS[key]
    if key and key != "generic":
        return raw
    host = (urlsplit(url).hostname or "").lower()
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix):
            host = host.split(".", 1)[1]
            break
    if host == "youtu.be":
        return PLATFORM_LABELS["youtube"]
    base = host.split(".", 1)[0]
    if base in PLATFORM_LABELS:
        return PLATFORM_LABELS[base]
    return host or "Video"


def _error_kind(detail: str) -> Optional[str]:
    lowered = detail.lower()
    if any(token in lowered for token in (
        "not a bot", "sign in to confirm", "confirm you're not a bot", "po token",
    )):
        return "bot_check"
    if "drm" in lowered:
        return "drm"
    if "unsupported url" in lowered:
        return "unsupported"
    if any(token in lowered for token in _LOGIN_REQUIRED_TOKENS):
        return "login_required"
    return None


def _upstream_error(exc: Exception, *, youtube_bot_message: str) -> DownloadError:
    kind = _error_kind(str(exc))
    if kind == "bot_check":
        return DownloadError(youtube_bot_message, 502, "upstream")
    if kind == "drm":
        return DownloadError(DRM_MESSAGE, 422, "drm")
    if kind == "unsupported":
        return DownloadError(UNSUPPORTED_URL_MESSAGE, 422, "unsupported")
    if kind == "login_required":
        return DownloadError(LOGIN_REQUIRED_MESSAGE, 422, "login_required")
    return DownloadError(PROBE_UPSTREAM_MESSAGE, 502, "upstream")


def probe_video(url: str, cookie_path: Optional[str] = None) -> dict[str, Any]:
    """Fetch metadata and build selectable video/audio quality options."""
    normalized = normalize_video_url(url)
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 1,
        "extractor_retries": 1,
        **_cookie_opts(cookie_path),
    }
    try:
        info = _extract_info(normalized, opts)
    except DownloadError:
        raise
    except Exception as exc:  # noqa: BLE001 - mapped to a friendly error
        log.warning(f"[Download] probe failed: {type(exc).__name__}: {exc}")
        raise _upstream_error(
            exc, youtube_bot_message=YT_BOT_CHECK_PROBE_MESSAGE
        ) from exc
    if not info:
        raise DownloadError(PROBE_UPSTREAM_MESSAGE, 502, "upstream")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise DownloadError("Không hỗ trợ livestream đang phát hoặc video chưa ra mắt.")
    duration = int(info.get("duration") or 0)
    if duration <= 0:
        raise DownloadError(
            "Không xác định được thời lượng video nên không thể kiểm tra giới hạn "
            "60 phút. Hãy thử video khác."
        )
    if duration > MAX_DURATION_SECONDS:
        raise DownloadError(
            f"Video dài hơn {MAX_DURATION_SECONDS // 60} phút — giới hạn của bản public "
            "để bảo vệ server."
        )

    formats = [fmt for fmt in (info.get("formats") or []) if isinstance(fmt, dict)]
    audio_fmt = _pick_audio_format(formats, duration)
    audio_only = bool(
        audio_fmt
        and audio_fmt.get("vcodec") in (None, "none")
        and audio_fmt.get("acodec") not in (None, "none")
    )
    if audio_fmt is None:
        audio_size = 0
    elif audio_only:
        audio_size = _est_format_size(audio_fmt, duration)
    else:
        abr = float(audio_fmt.get("abr") or 128)
        audio_size = int(abr * 1000 / 8 * duration)

    video_options: list[dict[str, Any]] = []
    heights = sorted({
        int(fmt["height"])
        for fmt in formats
        if fmt.get("vcodec") not in (None, "none")
        and isinstance(fmt.get("height"), (int, float)) and float(fmt["height"]) > 0
    })
    for height in heights:
        candidates = [
            fmt for fmt in formats
            if fmt.get("vcodec") not in (None, "none") and int(fmt.get("height") or 0) == height
        ]

        def _candidate_key(fmt: dict[str, Any]) -> tuple:
            protocol = str(fmt.get("protocol") or "")
            vcodec = str(fmt.get("vcodec") or "")
            return (
                1 if protocol in ("", "http", "https") else 0,
                1 if fmt.get("ext") == "mp4" else 0,
                1 if vcodec.startswith("avc1") else 0,
                fmt.get("tbr") or 0,
                _est_format_size(fmt, duration),
            )

        best = max(candidates, key=_candidate_key)
        size = _est_format_size(best, duration)
        # Separate video-only stream: add the audio track size. Muxed streams
        # already contain audio, so adding it would double-count.
        if best.get("acodec") in (None, "none"):
            size += audio_size
        video_options.append({
            "height": height,
            "size_bytes": int(size),
            "too_large": bool(size and size > MAX_FILE_BYTES),
        })
    audio_options: list[dict[str, Any]] = []
    if audio_fmt is not None:
        for kbps in ("128", "192", "320"):
            size = int(duration * int(kbps) * 1000 / 8)
            audio_options.append({
                "quality": kbps,
                "size_bytes": size,
                "too_large": bool(size > MAX_FILE_BYTES),
            })
        audio_options.append({
            "quality": "m4a",
            "size_bytes": int(audio_size),
            "too_large": bool(audio_size and audio_size > MAX_FILE_BYTES),
        })
    if not video_options and not audio_options:
        raise DownloadError("Link này không có video hoặc âm thanh để tải.")

    aspect = "16:9"
    width = info.get("width")
    height = info.get("height")
    if not (isinstance(width, (int, float)) and isinstance(height, (int, float))):
        for fmt in formats:
            fmt_w, fmt_h = fmt.get("width"), fmt.get("height")
            if isinstance(fmt_w, (int, float)) and isinstance(fmt_h, (int, float)) and fmt_w > 0 and fmt_h > 0:
                width, height = fmt_w, fmt_h
                break
    if isinstance(width, (int, float)) and isinstance(height, (int, float)) and width > 0 and height > 0:
        ratio = float(width) / float(height)
        if ratio < 0.8:
            aspect = "9:16"
        elif ratio < 1.2:
            aspect = "1:1"
        elif ratio < 1.5:
            aspect = "4:3"
        elif ratio > 2.0:
            aspect = "21:9"
    thumbnail = str(info.get("thumbnail") or "")
    if not thumbnail:
        thumbs = [
            str(item.get("url")) for item in (info.get("thumbnails") or [])
            if isinstance(item, dict) and item.get("url")
        ]
        thumbnail = thumbs[-1] if thumbs else ""
    return {
        "url": normalized,
        "platform": _platform_label(info, normalized),
        "video_id": str(info.get("id") or ""),
        "title": str(info.get("title") or "Video"),
        "channel_name": str(
            info.get("channel") or info.get("uploader") or info.get("creator") or ""
        ),
        "subscriber_count": int(info.get("channel_follower_count") or 0),
        "duration_seconds": duration,
        "thumbnail_url": thumbnail,
        "view_count": int(info.get("view_count") or 0),
        "upload_date": str(info.get("upload_date") or ""),
        "aspect_ratio": aspect,
        "video_options": video_options,
        "audio_options": audio_options,
        "max_duration_seconds": MAX_DURATION_SECONDS,
        "max_file_bytes": MAX_FILE_BYTES,
    }


# --- download execution ---------------------------------------------------

def _video_format_selector(height: str) -> str:
    # Prefer H.264 + AAC in MP4 (widest player support), skip DRC audio
    # variants, then fall back to any MP4-compatible stream yt-dlp can mux.
    # The trailing /best[height<=…] also covers sites that only offer a single
    # muxed stream (TikTok, Dailymotion HLS, most generic extractors).
    return (
        f"bestvideo[height<={height}][ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a][format_id!*=drc]"
        f"/bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a][format_id!*=drc]"
        f"/bestvideo[height<={height}]+bestaudio[ext=m4a]"
        f"/bestvideo[height<={height}]+bestaudio"
        f"/best[height<={height}][ext=mp4]"
        f"/best[height<={height}]"
    )


def _pick_output(job_dir: Path) -> Optional[Path]:
    allowed = {
        ".mp4", ".webm", ".mkv", ".mov", ".flv", ".ts",
        ".mp3", ".m4a", ".opus", ".ogg", ".wav", ".aac",
    }
    candidates = [
        path for path in job_dir.iterdir()
        if path.is_file() and path.suffix.lower() in allowed
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_size)


def _friendly_download_error(exc: Exception, job: "DownloadJob") -> DownloadError:
    if isinstance(exc, DownloadError):
        return exc
    detail = str(exc)
    lowered = detail.lower()
    kind = _error_kind(detail)
    if kind == "bot_check":
        return DownloadError(YT_BOT_CHECK_DOWNLOAD_MESSAGE, 502, "upstream")
    if kind == "drm":
        return DownloadError(DRM_MESSAGE, 422, "drm")
    if kind == "unsupported":
        return DownloadError(UNSUPPORTED_URL_MESSAGE, 422, "unsupported")
    if kind == "login_required":
        return DownloadError(LOGIN_REQUIRED_MESSAGE, 422, "login_required")
    if any(token in lowered for token in (
        "requested format not available", "requested format is not available",
        "no video formats found",
    )):
        if job.kind == "audio":
            if job.quality == "m4a":
                return DownloadError("Video này không có âm thanh để tách M4A. Chọn MP3.")
            return DownloadError("Video này không có âm thanh để chuyển MP3.")
        return DownloadError("Không tìm thấy định dạng phù hợp cho video này. Chọn mức chất lượng khác.")
    if "http error 403" in lowered or "403: forbidden" in lowered:
        return DownloadError(
            "Nền tảng tạm thời từ chối tải từ server (403). Thử lại sau ít phút "
            "hoặc upload cookie trình duyệt.",
            502,
            "upstream",
        )
    if any(token in lowered for token in (
        "private video", "video unavailable", "removed by the uploader", "this video is not available",
        "video is unavailable", "not available in your country",
    )):
        return DownloadError("Video không khả dụng (private, đã xoá hoặc bị chặn).", 422, "unavailable")
    if "age" in lowered and ("restrict" in lowered or "confirm your age" in lowered):
        return DownloadError("Video giới hạn độ tuổi — cần cookie tài khoản để tải.", 422, "login_required")
    return DownloadError(f"Tải thất bại: {detail[:160]}", 502, "upstream")


def download_to_file(
    job: "DownloadJob",
    cookie_path: Optional[str],
    progress: ProgressCallback,
    log_event: LogCallback,
) -> tuple[Path, str]:
    """Run yt-dlp (download + ffmpeg merge/convert) and return (path, title)."""
    import yt_dlp  # noqa: PLC0415 - lazily imported; tests patch download_to_file

    needs_ffmpeg = job.kind == "video" or job.quality != "m4a"
    ffmpeg = ffmpeg_exe()
    if needs_ffmpeg and not ffmpeg:
        raise DownloadError("Server chưa có ffmpeg nên không thể ghép/chuyển file.", 503, "ffmpeg_missing")

    job_dir = Path(job.work_dir)
    job_dir.mkdir(parents=True, exist_ok=True)
    state = {"last_pct": -1, "last_time": 0.0}
    quality = job.quality

    def report(pct: int, message: str, phase: str) -> None:
        now = time.monotonic()
        if pct == state["last_pct"] and now - state["last_time"] < 0.25:
            return
        state["last_pct"] = pct
        state["last_time"] = now
        progress(pct, message, phase)

    label = f"video {quality}p" if job.kind == "video" else "âm thanh"
    process_message = {
        "video": "Đang ghép video + audio thành MP4 bằng ffmpeg…",
        "mp3": f"Đang chuyển MP3 {quality} kbps bằng ffmpeg…",
        "m4a": "Đang tách / chuyển âm thanh sang M4A (AAC) bằng ffmpeg…",
    }
    mode = "video" if job.kind == "video" else ("m4a" if quality == "m4a" else "mp3")
    logged_process = {"value": False}

    def note_process() -> None:
        if logged_process["value"]:
            return
        logged_process["value"] = True
        if mode == "video":
            log_event("info", f"Đang ghép / hoàn tất video {quality}p thành MP4 bằng ffmpeg…")
        elif mode == "mp3":
            log_event("info", f"Đang chuyển MP3 {quality} kbps bằng ffmpeg (libmp3lame)…")
        else:
            log_event("info", "Đang tách / chuyển âm thanh sang M4A (AAC)…")

    def progress_hook(data: dict[str, Any]) -> None:
        if job.cancel_event.is_set():
            raise DownloadCancelled("Đã hủy tải.")
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            got = data.get("downloaded_bytes") or 0
            ratio = min(max(got / total, 0.0), 1.0) if total else 0.0
            pct = int(ratio * 82)
            report(pct, f"Đang tải {label}… {int(ratio * 100)}%", "download")
        elif status == "finished":
            note_process()
            report(86, process_message[mode], "process")

    def postprocessor_hook(data: dict[str, Any]) -> None:
        if job.cancel_event.is_set():
            raise DownloadCancelled("Đã hủy tải.")
        pp = str(data.get("postprocessor") or "")
        if pp not in ("Merger", "ExtractAudio"):
            return
        if data.get("status") == "started":
            note_process()
            report(88, process_message[mode], "process")
        elif data.get("status") == "finished":
            report(96, process_message[mode], "process")

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "outtmpl": {"default": str(job_dir / "source.%(ext)s")},
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 1,
        "overwrites": True,
        "continuedl": False,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        **_cookie_opts(cookie_path),
    }
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg
    if job.kind == "video":
        opts["format"] = _video_format_selector(quality)
        opts["merge_output_format"] = "mp4"
        log_event("info", f"Bắt đầu tải video {quality}p + audio tốt nhất…")
    else:
        opts["format"] = (
            "bestaudio[ext=m4a][format_id!*=drc]/bestaudio[ext=m4a]"
            "/bestaudio[format_id!*=drc]/bestaudio/best"
        )
        if quality == "m4a":
            if ffmpeg:
                opts["postprocessors"] = [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "m4a",
                }]
            log_event("info", "Bắt đầu tải âm thanh → M4A (AAC)…")
        else:
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": str(quality),
            }]
            log_event("info", f"Bắt đầu tải âm thanh → chuyển MP3 {quality} kbps…")

    info: Any = None
    last_error: Optional[Exception] = None
    for attempt in range(1, MAX_DOWNLOAD_ATTEMPTS + 1):
        if job.cancel_event.is_set():
            raise DownloadCancelled("Đã hủy tải.")
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(job.url, download=True)
            last_error = None
            break
        except DownloadCancelled:
            raise
        except DownloadError:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped to a friendly error
            last_error = exc
            text = str(exc).lower()
            transient_403 = "http error 403" in text or "403: forbidden" in text
            if not transient_403 or attempt >= MAX_DOWNLOAD_ATTEMPTS:
                break
            log.warning(
                f"[Download:{job.job_id}] attempt {attempt} got 403; retrying with fresh URLs"
            )
            log_event(
                "warning",
                f"Nền tảng trả 403 tạm thời — thử lại lần {attempt + 1}/{MAX_DOWNLOAD_ATTEMPTS}…",
            )
            try:
                for leftover in job_dir.iterdir():
                    if leftover.is_file():
                        leftover.unlink(missing_ok=True)
            except OSError:
                pass
            report(0, f"Thử lại tải (lần {attempt + 1}/{MAX_DOWNLOAD_ATTEMPTS})…", "download")
            delay = 0.8 * attempt
            step = 0.1
            while delay > 0 and not job.cancel_event.is_set():
                time.sleep(min(step, delay))
                delay -= step
    if last_error is not None:
        log.warning(f"[Download:{job.job_id}] yt-dlp failed: {type(last_error).__name__}: {last_error}")
        raise _friendly_download_error(last_error, job) from last_error
    if job.cancel_event.is_set():
        raise DownloadCancelled("Đã hủy tải.")
    path = _pick_output(job_dir)
    if path is None:
        raise DownloadError("Không tìm thấy file sau khi tải. Vui lòng thử lại.", 502, "upstream")
    title = ""
    if isinstance(info, dict):
        title = str(info.get("title") or "")
    return path, title or job.title or "Video"


# --- job manager ----------------------------------------------------------

@dataclass
class DownloadJob:
    job_id: str
    session_id: str
    url: str
    kind: str
    quality: str
    work_dir: str
    title: str = ""
    expected_bytes: int = 0
    state: str = "queued"
    progress: int = 0
    message: str = "Đang xếp hàng…"
    phase: str = "download"
    filename: Optional[str] = None
    file_path: Optional[str] = None
    size_bytes: int = 0
    error: Optional[str] = None
    log: list[dict[str, str]] = field(default_factory=list)
    created_epoch: float = field(default_factory=time.time)
    updated_epoch: float = field(default_factory=time.time)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: Optional[threading.Thread] = None

    def to_dto(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "url": self.url,
            "kind": self.kind,
            "quality": self.quality,
            "title": self.title,
            "expected_bytes": self.expected_bytes,
            "state": self.state,
            "progress": self.progress,
            "message": self.message,
            "phase": self.phase,
            "filename": self.filename,
            "size_bytes": self.size_bytes,
            "error": self.error,
            "log": [dict(entry) for entry in self.log],
        }


def _now_time() -> str:
    return datetime.now().strftime("%H:%M:%S")


class DownloadManager:
    def __init__(self, root: Path | None = None) -> None:
        self._root = Path(root or DOWNLOAD_DIR)
        self._root.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, DownloadJob] = {}
        self._lock = threading.RLock()
        self._publisher: Optional[Callable[[str, dict[str, Any]], None]] = None

    def set_publisher(self, fn: Optional[Callable[[str, dict[str, Any]], None]]) -> None:
        self._publisher = fn

    def _publish(self, job: DownloadJob, dto: Optional[dict[str, Any]] = None) -> None:
        publisher = self._publisher
        if publisher is None:
            return
        try:
            publisher(job.session_id, dto or job.to_dto())
        except Exception:  # noqa: BLE001 - broadcasting must never break downloads
            pass

    def _append_log(self, job: DownloadJob, level: str, message: str) -> None:
        job.log.append({"time": _now_time(), "level": level, "message": str(message)[:400]})
        if len(job.log) > 40:
            del job.log[: len(job.log) - 40]

    def _update(self, job: DownloadJob, publish: bool = True, **changes: Any) -> None:
        with self._lock:
            for key, value in changes.items():
                setattr(job, key, value)
            job.updated_epoch = time.time()
            dto = job.to_dto()
        if publish:
            self._publish(job, dto)

    def _active_for_session_locked(self, session_id: str) -> Optional[DownloadJob]:
        for job in self._jobs.values():
            if job.session_id == session_id and job.state in ("queued", "running", "cancelling"):
                return job
        return None

    def start(
        self,
        session_id: str,
        url: str,
        kind: str,
        quality: str,
        cookie_path: Optional[str] = None,
        expected_bytes: int = 0,
        title: str = "",
    ) -> dict[str, Any]:
        normalized = normalize_video_url(url)
        kind = (kind or "").strip().lower()
        if kind not in ("video", "audio"):
            raise DownloadError("Loại tải không hợp lệ.")
        quality = str(quality or "").strip().lower()
        if kind == "video":
            if not re.fullmatch(r"[1-9]\d{1,3}", quality) or not 144 <= int(quality) <= 4320:
                raise DownloadError("Chất lượng video không hợp lệ.")
        elif quality not in AUDIO_QUALITIES:
            raise DownloadError("Chất lượng âm thanh không hợp lệ.")

        with self._lock:
            self._cleanup_locked()
            if self._active_for_session_locked(session_id) is not None:
                raise DownloadError(
                    "Bạn đang tải 1 file. Hãy chờ hoặc hủy trước khi tải file mới.",
                    409,
                    "busy",
                )
            active_total = sum(
                1 for job in self._jobs.values()
                if job.state in ("queued", "running", "cancelling")
            )
            if active_total >= MAX_ACTIVE_JOBS:
                raise DownloadError(
                    "Server đang tải nhiều file khác. Thử lại sau ít phút.", 409, "busy"
                )
            job_id = uuid4().hex
            work_dir = self._root / job_id
            work_dir.mkdir(parents=True, exist_ok=True)
            job = DownloadJob(
                job_id=job_id,
                session_id=session_id,
                url=normalized,
                kind=kind,
                quality=quality,
                work_dir=str(work_dir),
                expected_bytes=max(0, min(int(expected_bytes or 0), 10 * 1024 * 1024 * 1024)),
                title=str(title or "")[:240],
            )
            self._append_log(job, "info", "Đã nhận yêu cầu tải.")
            self._jobs[job_id] = job
            dto = job.to_dto()
            thread = threading.Thread(
                target=self._run, args=(job, cookie_path), name=f"ynh-download-{job_id[:8]}", daemon=True
            )
            job.thread = thread
        self._publish(job, dto)
        thread.start()
        return dto

    def _run(self, job: DownloadJob, cookie_path: Optional[str]) -> None:
        self._update(job, state="running", message="Đang chuẩn bị tải…")
        publish_lock = threading.Lock()

        def progress(value: int, message: str, phase: str) -> None:
            with publish_lock:
                self._update(
                    job,
                    progress=max(0, min(100, int(value))),
                    message=str(message)[:300],
                    phase=phase,
                )

        def log_event(level: str, message: str) -> None:
            with publish_lock:
                with self._lock:
                    self._append_log(job, level, message)
                    job.updated_epoch = time.time()
                self._publish(job)

        try:
            if job.cancel_event.is_set():
                raise DownloadCancelled("Đã hủy tải.")
            path, title = download_to_file(job, cookie_path, progress, log_event)
            if job.cancel_event.is_set():
                raise DownloadCancelled("Đã hủy tải.")
            size = path.stat().st_size
            if size > MAX_FILE_BYTES:
                raise DownloadError("File vượt giới hạn 2 GB. Chọn chất lượng thấp hơn.")
            filename = build_filename(title, job.kind, job.quality, path.suffix or ".mp4")
            self._update(
                job,
                title=title,
                filename=filename,
                file_path=str(path),
                size_bytes=size,
                state="done",
                progress=100,
                phase="done",
                message="Sẵn sàng — đang gửi file về máy…",
            )
            with publish_lock:
                with self._lock:
                    self._append_log(job, "success", f"Xong: {filename}")
                    job.updated_epoch = time.time()
                self._publish(job)
        except DownloadCancelled:
            self._cleanup_job_dir(job)
            self._update(job, state="cancelled", message="Đã hủy tải.", phase="done", file_path=None)
        except DownloadError as exc:
            self._cleanup_job_dir(job)
            log.warning(f"[Download:{job.job_id}] failed: {exc}")
            with publish_lock:
                with self._lock:
                    self._append_log(job, "error", str(exc))
                self._update(
                    job,
                    state="failed",
                    message=str(exc),
                    error=str(exc),
                    phase="done",
                    file_path=None,
                )
        except Exception as exc:  # noqa: BLE001 - job thread must never crash silently
            self._cleanup_job_dir(job)
            log.error(f"[Download:{job.job_id}] unexpected: {type(exc).__name__}: {exc}")
            with publish_lock:
                with self._lock:
                    self._append_log(job, "error", "Tải thất bại. Vui lòng thử lại.")
                self._update(
                    job,
                    state="failed",
                    message="Tải thất bại. Vui lòng thử lại.",
                    error=f"{type(exc).__name__}: {exc}",
                    phase="done",
                    file_path=None,
                )

    def _cleanup_job_dir(self, job: DownloadJob) -> None:
        shutil.rmtree(job.work_dir, ignore_errors=True)

    def snapshot(self, job_id: str, session_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if session_id is not None and job.session_id != session_id:
                return None
            return job.to_dto()

    def active_for_session(self, session_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            job = self._active_for_session_locked(session_id)
            return job.to_dto() if job is not None else None

    def latest_for_session(self, session_id: str) -> Optional[dict[str, Any]]:
        """Most recently updated job for a session (including finished ones)."""
        with self._lock:
            self._cleanup_locked()
            candidates = [job for job in self._jobs.values() if job.session_id == session_id]
            if not candidates:
                return None
            job = max(candidates, key=lambda item: item.updated_epoch)
            return job.to_dto()

    def cancel(self, job_id: str, session_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.session_id != session_id:
                return None
            if job.state in ("queued", "running"):
                job.cancel_event.set()
                job.state = "cancelling"
                job.message = "Đang hủy…"
                job.updated_epoch = time.time()
            dto = job.to_dto()
        self._publish(job, dto)
        return dto

    def file_info(self, job_id: str, session_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.session_id != session_id or job.state != "done":
                return None
            if not job.file_path or not Path(job.file_path).is_file():
                return None
            return {
                "path": job.file_path,
                "filename": job.filename or Path(job.file_path).name,
                "media_type": media_type_for(job.file_path),
            }

    def release(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.pop(job_id, None)
        if job is not None:
            self._cleanup_job_dir(job)

    def cleanup_expired(self) -> None:
        with self._lock:
            self._cleanup_locked()

    def _cleanup_locked(self) -> None:
        now = time.time()
        expired = [
            job_id for job_id, job in self._jobs.items()
            if job.state in ("done", "failed", "cancelled")
            and now - job.updated_epoch > JOB_TTL_SECONDS
        ]
        for job_id in expired:
            job = self._jobs.pop(job_id)
            self._cleanup_job_dir(job)
        active_dirs = {Path(job.work_dir).name for job in self._jobs.values()}
        try:
            children = list(self._root.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.name in active_dirs:
                continue
            try:
                if now - child.stat().st_mtime > JOB_TTL_SECONDS:
                    shutil.rmtree(child, ignore_errors=True)
            except OSError:
                pass


_MANAGER: Optional[DownloadManager] = None
_MANAGER_LOCK = threading.Lock()


def get_download_manager() -> DownloadManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = DownloadManager()
        return _MANAGER
