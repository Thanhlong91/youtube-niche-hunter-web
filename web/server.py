"""FastAPI server for the YouTube Niche Hunter web app.

Replaces the Streamlit presentation layer: JSON + SSE endpoints over the
existing engine (`web/adapters.py`, `web/jobs.py`, `web/exports.py`, `db/*`),
per-browser in-memory sessions (`web/sessions.py`), and the vanilla SPA in
`frontend/`. Route sections are added by plan Tasks 6–11.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

import web.adapters as adapters  # noqa: F401 - imported so tests can monkeypatch web.adapters.*
import pandas as pd

from config import APP_VERSION, UPLOAD_DIR, cleanup_orphan_uploads
from db.outlier_store import list_outlier_scans, load_outlier_scan
from web.exports import csv_bytes, dataframe_xlsx_bytes, html_bytes, xlsx_bytes
from db.blacklist_store import get_blacklist
from db.session_store import (
    add_keyword_history, delete_session, get_keyword_history, list_sessions,
    load_session, save_session,
)
from db.watchlist import load_watchlist, remove_from_watchlist, save_to_watchlist
from scrapers.keyword_scraper import KeywordScraper
from web import domain
from web import downloader
from web.events import EventHub
from web.jobs import JobBusyError, get_job_manager
from web.logging import get_log_buffer, log
from web.sessions import SESSION_COOKIE, SESSION_MAX_AGE_SECONDS, SessionManager

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

PUBLIC_WARNING = (
    "Đây là app công khai. Không nhập API key hoặc upload cookie nếu bạn chia sẻ URL này. "
    "Cookie chỉ dùng trong phiên hiện tại và không có tự động đăng nhập/refresh."
)

SORT_LABELS = ["Relevance", "Popularity (Views)", "Upload Date", "Rating"]
LOCALE_LABELS = [
    "Vietnam (vi)", "United States (en)", "United Kingdom (en)", "Australia (en)",
    "Canada (en)", "France (fr)", "Germany (de)", "Japan (ja)", "South Korea (ko)",
]
DEFAULT_SEARCH = {
    "duration": "> 20 min (long)",
    "upload_date": "This year",
    "sort_by": "Relevance",
    "locale": "Vietnam (vi)",
}


def _active_job_owner() -> Optional[str]:
    status = get_job_manager().active_snapshot()
    return status.owner_session_id if status is not None else None


def _validation_error(message: str, code: str = "validation") -> JSONResponse:
    return JSONResponse(status_code=422, content={"error": {"code": code, "message": message}})


# Request body models live at module level: with `from __future__ import
# annotations`, FastAPI cannot resolve classes defined inside create_app().
class KeywordSearchBody(BaseModel):
    keywords: str = ""
    duration: str = DEFAULT_SEARCH["duration"]
    upload_date: str = DEFAULT_SEARCH["upload_date"]
    sort_by: str = "Relevance"
    locale: str = "Vietnam (vi)"


class DeepScanBody(BaseModel):
    workers: int = 2


class RestoreBody(BaseModel):
    session_id: int = 0


class WatchlistBody(BaseModel):
    channel_id: str = ""


class SaturationBody(BaseModel):
    target: str = ""
    video_count: int = 5
    similarity: int = 50


class XRayBody(BaseModel):
    target: str = ""
    video_count: int = 50
    api_key: str = ""


class MonetizationBody(BaseModel):
    target: str = ""


class TranscriptBody(BaseModel):
    url: str = ""
    mode: str = "popular"
    content: str = "all"
    top_n: int = 10
    target_lang: str = "orig"


class OutlierBody(BaseModel):
    seeds: list = []
    ratio: float = 3
    max_subscribers: int = 500_000
    language: str = "all"


class DownloadInfoBody(BaseModel):
    url: str = ""


class DownloadBody(BaseModel):
    url: str = ""
    kind: str = ""
    quality: str = ""
    expected_bytes: int = 0
    title: str = ""


def _download_error(exc: "downloader.DownloadError") -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": str(exc)}},
    )


TRANSCRIPT_LANGUAGES = ("orig", "en", "vi", "ja", "ko", "zh", "fr", "es", "de", "ru")
OUTLIER_SUBSCRIBER_CHOICES = (100_000, 500_000, 1_000_000, 99_999_999)


def _busy_error(exc: JobBusyError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"error": {"code": "busy", "message": str(exc)}})


def _replay_terminal_if_finished(app: FastAPI, job_id: str) -> None:
    """If a just-submitted job already reached a terminal state while the route
    was committing session state (instant jobs), re-apply the terminal
    bookkeeping. _handle_job_terminal is idempotent (merge dedupes by
    channel_id), so replaying is safe."""
    status = get_job_manager().snapshot(job_id)
    if status is not None and status.state in {"done", "failed", "cancelled"}:
        _handle_job_terminal(app, status)


_OUTLIER_FIELDS = (
    "video_id", "title", "channel_id", "channel_name", "subscriber_count",
    "video_views", "channel_avg_views", "outlier_ratio", "upload_date_text",
    "video_url", "channel_url", "thumbnail_url",
)


def _outlier_row(video) -> dict[str, Any]:
    return {field: getattr(video, field, None) for field in _OUTLIER_FIELDS}


def _busy_precheck_response(manager) -> Optional[JSONResponse]:
    if manager.is_busy():
        active = manager.active_snapshot()
        kind = active.kind if active is not None else "keyword"
        return _busy_error(JobBusyError(f"Job '{kind}' đang chạy. Hãy chờ hoặc bấm Dừng trước."))
    return None


def _handle_job_terminal(app: FastAPI, status) -> None:
    """Apply a job status update to its owner session (spec §5.3).

    Runs under the JobManager lock (listener contract): merges results on
    completion when the generation still matches, cleans up bound cookie
    files, and tracks last/active job ids. Task 10 extends this for tool
    results; Task 11 adds the SSE broadcast.
    """
    sessions: SessionManager = app.state.sessions
    session = sessions.get(status.owner_session_id)
    if session is None:
        return
    result = status.result if isinstance(status.result, dict) else {}
    if status.state == "done":
        if status.generation_id == session.generation_id and status.kind == "keyword":
            domain.merge_keyword_videos(session.channel_map, result.get("videos", []))
            session.current_scraper = result.get("scraper")
            session.current_scraper_keyword = result.get("keyword")
        elif status.generation_id == session.generation_id and status.kind == "deep_scan":
            domain.merge_deep_scan_results(session.channel_map, result)
            try:
                save_session(session.current_keyword, "Keyword Search", list(session.channel_map.values()))
            except Exception as exc:  # noqa: BLE001 - auto-save must never fail the job
                log.warning(f"Auto-save after deep scan failed: {exc}")
        elif status.kind in {"saturation", "xray", "monetization"}:
            # Tool results are stored per kind regardless of generation: tool
            # jobs run with generation 0 and cannot interleave with search
            # generations (the busy guard serialises them).
            session.tool_results[status.kind] = result
        elif status.kind == "outlier":
            rows = [_outlier_row(video) for video in result.get("results", [])]
            session.tool_results["outlier"] = {
                "results": rows,
                "count": len(rows),
                "repeated_keywords": domain.repeated_keywords([row["title"] for row in rows]),
            }
        elif status.kind == "transcript":
            payload = dict(result)
            zip_bytes = payload.pop("zip_bytes", None)
            if zip_bytes is not None:
                session.tool_raw["transcript"] = {
                    "bytes": zip_bytes,
                    "filename": payload.get("filename", "youtube_transcripts.zip"),
                }
            session.tool_results["transcript"] = payload
    if status.state in {"done", "failed", "cancelled"}:
        if session.cookie_job_id == status.job_id:
            session.clear_cookie()
        session.last_job_id = status.job_id
        session.last_job_kind = status.kind
        if session.active_job_id == status.job_id:
            session.active_job_id = None
    # Broadcast AFTER session state is updated: the frontend refetches
    # /api/session on terminal status events and must see merged results.
    try:
        app.state.hub.publish_status(status.owner_session_id, domain.job_dto(status))
    except Exception:  # noqa: BLE001 - broadcasting must never break job handling
        pass


def session_snapshot(session) -> dict[str, Any]:
    """Full per-session state for GET /api/session (spec §5.4).

    Transcript zip bytes are never embedded: they live in `session.tool_raw`
    and are served by the download route; the snapshot exposes the filename.
    """
    manager = get_job_manager()
    tools: dict[str, Any] = {}
    for kind, job_id in session.tool_jobs.items():
        tools[kind] = {
            "job": domain.job_dto(manager.snapshot(job_id)),
            "result": session.tool_results.get(kind),
        }
    transcript_raw = session.tool_raw.get("transcript")
    # list() takes an atomic snapshot of the dict: a job worker may merge into
    # channel_map concurrently (under the JobManager lock) while we serialize.
    channels = [domain.channel_dto(info) for info in list(session.channel_map.values())]
    return {
        "session_id": session.session_id,
        "generation_id": session.generation_id,
        "current_keyword": session.current_keyword,
        "has_more": bool(
            session.current_scraper is not None
            and getattr(session.current_scraper, "has_more", False)
        ),
        "keyword_history": get_keyword_history(15),
        "active_job": domain.job_dto(manager.snapshot(session.active_job_id)),
        "last_job": domain.job_dto(manager.snapshot(session.last_job_id)),
        "channels": channels,
        "cookie_uploaded": bool(session.cookie_path),
        "tools": tools,
        "tool_raw_files": {"transcript": transcript_raw.get("filename") if transcript_raw else None},
        "download": downloader.get_download_manager().latest_for_session(session.session_id),
    }


def _content_disposition(filename: str) -> str:
    """Attachment header with an ASCII fallback plus RFC 5987 UTF-8 name."""
    plain = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in filename).strip()
    plain = plain or "download"
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(filename, safe='')}"


def _stream_file_and_release(path: str, media_type: str, filename: str, release: Callable[[], None]):
    """Stream a file in chunks without buffering it in memory, then clean up.

    The final chunk is yielded only after the file handle is closed and the
    job released, so once the browser has the last byte the temp file is gone.
    """
    import os  # noqa: PLC0415 - tiny local import keeps module header lean

    chunk_size = 256 * 1024

    async def generator():
        remaining = max(0, os.path.getsize(path))
        released = False

        def cleanup() -> None:
            nonlocal released
            if released:
                return
            released = True
            try:
                release()
            except Exception:  # noqa: BLE001 - cleanup must never break the response
                log.warning("[Download] cleanup after send failed")

        try:
            if remaining == 0:
                cleanup()
                return
            with open(path, "rb") as handle:
                pending = handle.read(min(chunk_size, remaining))
                remaining -= len(pending)
                while remaining > 0:
                    nxt = handle.read(min(chunk_size, remaining))
                    remaining -= len(nxt)
                    yield pending
                    pending = nxt
            cleanup()
            if pending:
                yield pending
        except Exception:  # noqa: BLE001 - client may abort mid-stream
            cleanup()
        finally:
            cleanup()

    return StreamingResponse(
        generator(),
        media_type=media_type,
        headers={
            "Content-Disposition": _content_disposition(filename),
            "Content-Length": str(os.path.getsize(path)),
            "Cache-Control": "no-store",
        },
    )


def _sse_frame(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        hub: EventHub = app.state.hub
        hub.attach_loop(asyncio.get_running_loop())
        get_log_buffer().subscribe(
            lambda entry: hub.publish_log(
                {"seq": entry.seq, "timestamp": entry.timestamp, "level": entry.level, "message": entry.message}
            )
        )

        async def cleanup_loop() -> None:
            while True:
                await asyncio.sleep(600)
                try:
                    app.state.sessions.evict_expired()
                    app.state.sessions.evict_for_cap()
                    cleanup_orphan_uploads()
                    downloader.get_download_manager().cleanup_expired()
                except Exception:  # noqa: BLE001 - the cleanup task must survive
                    log.warning("Session cleanup task failed")

        task = asyncio.create_task(cleanup_loop())
        try:
            yield
        finally:
            task.cancel()

    app = FastAPI(title="YouTube Niche Hunter Web", lifespan=lifespan)
    app.state.sessions = SessionManager(active_job_owner=_active_job_owner)
    app.state.hub = EventHub()
    downloader.get_download_manager().set_publisher(
        lambda session_id, dto: app.state.hub.publish_download(session_id, dto)
    )

    # --- middleware: session cookie + same-origin guard ---
    @app.middleware("http")
    async def session_middleware(request: Request, call_next):
        raw_cookie = request.cookies.get(SESSION_COOKIE)
        session_id, session = app.state.sessions.get_or_create(raw_cookie)
        request.state.session_id = session_id
        request.state.session = session
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin:
                scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
                # Altare's edge replaces Host with its internal origin host and
                # keeps the public hostname in X-Forwarded-Host. Accept the
                # browser's public Origin when it matches either the forwarded
                # host or Host, so a proxy that rewrites one but not the other
                # still works. Direct/local access keeps using Host.
                hosts: list[str] = []
                host_header = request.headers.get("host")
                if host_header:
                    hosts.append(host_header)
                forwarded_host = request.headers.get("x-forwarded-host")
                if forwarded_host:
                    for item in forwarded_host.split(","):
                        candidate = item.strip()
                        if candidate and candidate not in hosts:
                            hosts.append(candidate)
                if not hosts:
                    hosts.append(request.url.netloc)
                expected = {f"{scheme}://{host}".rstrip("/") for host in hosts}
                if origin.rstrip("/") not in expected:
                    return JSONResponse(
                        status_code=403,
                        content={"error": {"code": "origin_denied", "message": "Origin không hợp lệ."}},
                    )
        response = await call_next(request)
        if session_id != raw_cookie:
            parts = [
                f"{SESSION_COOKIE}={session_id}", "Path=/", "HttpOnly",
                "SameSite=Lax", f"Max-Age={SESSION_MAX_AGE_SECONDS}",
            ]
            scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
            if scheme == "https":
                parts.append("Secure")
            response.headers.append("Set-Cookie", "; ".join(parts))
        return response

    # --- error shapes: {"error": {"code", "message"}} everywhere ---
    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": str(exc.status_code), "message": str(exc.detail)}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "validation", "message": "Dữ liệu không hợp lệ."}},
        )

    # --- system / session ---
    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/bootstrap")
    async def bootstrap() -> dict[str, Any]:
        return {
            "keyword_options": {
                "duration": list(KeywordScraper.DURATION_FILTERS.keys()),
                "upload_date": list(KeywordScraper.DATE_FILTERS.keys()),
                "sort_by": SORT_LABELS,
                "locales": LOCALE_LABELS,
            },
            "defaults": DEFAULT_SEARCH,
            "app": {"version": APP_VERSION},
            "public_warning": PUBLIC_WARNING,
            "download": {
                "ffmpeg_available": downloader.ffmpeg_available(),
                "max_duration_seconds": downloader.MAX_DURATION_SECONDS,
                "max_file_bytes": downloader.MAX_FILE_BYTES,
            },
        }

    @app.get("/api/session")
    async def get_session(request: Request) -> dict[str, Any]:
        return session_snapshot(request.state.session)

    # --- job terminal listener (sessions state + cleanup; SSE broadcast in Task 11) ---
    def _on_job_status(status) -> None:
        try:
            _handle_job_terminal(app, status)
        except Exception as exc:  # noqa: BLE001 - a broken listener must never break jobs
            log.error(f"Job terminal handler failed: {exc}")

    get_job_manager().add_listener(_on_job_status)

    # --- SSE live updates + dashboard ---
    @app.get("/api/events")
    async def events(request: Request):
        session_id = request.state.session_id
        sessions: SessionManager = request.app.state.sessions
        hub: EventHub = request.app.state.hub

        async def generator():
            queue = hub.subscribe(session_id)
            try:
                session = sessions.get(session_id)
                manager = get_job_manager()
                entries = get_log_buffer().snapshot()
                hello = {
                    "active_job": domain.job_dto(manager.snapshot(session.active_job_id)) if session else None,
                    "tool_jobs": {
                        kind: domain.job_dto(manager.snapshot(job_id))
                        for kind, job_id in (session.tool_jobs.items() if session else [])
                    },
                    "download": downloader.get_download_manager().latest_for_session(session_id),
                    "logs": [
                        {"seq": entry.seq, "timestamp": entry.timestamp, "level": entry.level, "message": entry.message}
                        for entry in entries
                    ],
                    "last_seq": entries[-1].seq if entries else 0,
                }
                yield _sse_frame("hello", hello)
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=15)
                    except asyncio.TimeoutError:
                        # Named event (not just an SSE comment) so the browser
                        # can detect a silently dead stream and reconnect.
                        yield _sse_frame("ping", {})
                        continue
                    yield _sse_frame(item["event"], item["data"])
            finally:
                hub.unsubscribe(session_id, queue)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.get("/api/dashboard")
    async def dashboard() -> dict[str, Any]:
        sessions = list_sessions(limit=1000)
        outlier_scans = list_outlier_scans(limit=1000)
        return {
            "sessions": len(sessions),
            "outlier_scans": len(outlier_scans),
            "blacklist": len(get_blacklist()),
            "recent_sessions": sessions[:5],
            "recent_outlier_scans": outlier_scans[:5],
        }

    # --- Trend Hunter: keyword search / load more / deep scan ---
    @app.post("/api/keyword/search")
    async def keyword_search(body: KeywordSearchBody, request: Request):
        clean = [item.strip() for item in (body.keywords or "").split(",") if item.strip()]
        if not clean:
            return _validation_error("Nhập ít nhất một keyword.")
        session = request.state.session
        params = domain.build_search_params({
            "duration": body.duration,
            "date": body.upload_date,
            "sort": body.sort_by,
            "locale": body.locale,
        })
        keywords = list(clean)
        new_generation = session.generation_id + 1

        def job(token, progress):
            videos: list = []
            scraper = None
            last = ""
            total = len(keywords)
            for index, keyword in enumerate(keywords, start=1):
                result = adapters.run_keyword_search(
                    token,
                    lambda value, msg, index=index: progress(int(((index - 1) * 100 + value) / total), msg),
                    keyword,
                    params,
                )
                videos.extend(result.get("videos", []))
                scraper = result.get("scraper")
                last = result.get("keyword", keyword)
            return {
                "videos": videos,
                "keyword": last,
                "scraper": scraper,
                "has_more": bool(scraper is not None and getattr(scraper, "has_more", False)),
            }

        precheck = _busy_precheck_response(get_job_manager())
        if precheck is not None:
            return precheck
        # Commit generation + cleared state BEFORE submit: an instant job can
        # reach its terminal status while submit() is still running, and the
        # terminal handler compares the job's generation against the session's.
        session.generation_id = new_generation
        session.clear_search_state()
        session.current_keyword = keywords[-1]
        try:
            job_id = get_job_manager().submit("keyword", session.session_id, new_generation, job)
        except JobBusyError as exc:  # TOCTOU backstop for a concurrent submit
            return _busy_error(exc)
        session.active_job_id = job_id
        _replay_terminal_if_finished(app, job_id)
        add_keyword_history(", ".join(keywords))
        return {"job_id": job_id}

    @app.post("/api/keyword/load-more")
    async def keyword_load_more(request: Request):
        session = request.state.session
        scraper = session.current_scraper
        if scraper is None or not getattr(scraper, "has_more", False):
            return _validation_error("Không còn trang nào để tải thêm.", code="no_more")
        keyword = session.current_scraper_keyword or ""

        def job(token, progress):
            return adapters.run_keyword_search(token, progress, keyword, {}, scraper=scraper)

        try:
            job_id = get_job_manager().submit("keyword", session.session_id, session.generation_id, job)
        except JobBusyError as exc:
            return _busy_error(exc)
        session.active_job_id = job_id
        _replay_terminal_if_finished(app, job_id)
        return {"job_id": job_id}

    @app.post("/api/deep-scan")
    async def deep_scan(body: DeepScanBody, request: Request):
        session = request.state.session
        workers = int(body.workers)
        if not 1 <= workers <= 4:
            return _validation_error("Workers phải từ 1 đến 4.")
        pending = [
            (channel_id, info.channel_name)
            for channel_id, info in session.channel_map.items()
            if info.scan_status != "done"
        ]
        if not pending:
            return _validation_error("Không có kênh nào chờ quét.", code="no_pending")
        cookie_path = session.cookie_path
        new_generation = session.generation_id + 1

        def job(token, progress):
            return adapters.run_deep_scan(token, progress, pending, workers, cookie_path)

        precheck = _busy_precheck_response(get_job_manager())
        if precheck is not None:
            return precheck
        # Commit generation before submit (see keyword_search above).
        session.generation_id = new_generation
        try:
            job_id = get_job_manager().submit("deep_scan", session.session_id, new_generation, job)
        except JobBusyError as exc:  # TOCTOU backstop for a concurrent submit
            return _busy_error(exc)
        session.active_job_id = job_id
        if cookie_path:
            session.cookie_job_id = job_id
        _replay_terminal_if_finished(app, job_id)
        return {"job_id": job_id}

    # --- analysis tools ---
    def _submit_tool(session, kind: str, fn, uses_cookie: bool = False):
        try:
            job_id = get_job_manager().submit(kind, session.session_id, 0, fn)
        except JobBusyError as exc:
            return _busy_error(exc)
        session.tool_jobs[kind] = job_id
        if uses_cookie and session.cookie_path:
            session.cookie_job_id = job_id
        _replay_terminal_if_finished(app, job_id)
        return {"job_id": job_id}

    @app.post("/api/tools/saturation")
    async def tool_saturation(body: SaturationBody, request: Request):
        session = request.state.session
        target = (body.target or "").strip()
        if not target:
            return _validation_error("Vui lòng nhập Channel hoặc URL video.")
        if not 1 <= body.video_count <= 20:
            return _validation_error("VIDEO KT phải từ 1 đến 20.")
        if not 30 <= body.similarity <= 95:
            return _validation_error("NGƯỠNG phải từ 30 đến 95.")

        def job(token, progress):
            return adapters.run_saturation(token, progress, target, body.video_count, body.similarity)

        return _submit_tool(session, "saturation", job)

    @app.post("/api/tools/xray")
    async def tool_xray(body: XRayBody, request: Request):
        session = request.state.session
        target = (body.target or "").strip()
        if not target:
            return _validation_error("Vui lòng nhập Channel URL hoặc ID.")
        if body.video_count not in (50, 100, 200):
            return _validation_error("Số video phải là 50, 100 hoặc 200.")

        def job(token, progress):
            result = adapters.run_xray(token, progress, target, body.video_count, body.api_key)
            # The API key lives only in this closure and the request body; the
            # stored result keeps the analysis and drops the raw video list.
            return {"keyword_stats": result.get("keyword_stats"), "ai": result.get("ai")}

        return _submit_tool(session, "xray", job)

    @app.post("/api/tools/monetization")
    async def tool_monetization(body: MonetizationBody, request: Request):
        session = request.state.session
        target = (body.target or "").strip()
        if not target:
            return _validation_error("Vui lòng nhập Channel ID hoặc URL kênh.")

        def job(token, progress):
            return adapters.run_monetization(token, progress, target)

        return _submit_tool(session, "monetization", job)

    @app.post("/api/tools/transcript")
    async def tool_transcript(body: TranscriptBody, request: Request):
        session = request.state.session
        url = (body.url or "").strip()
        if not url:
            return _validation_error("Vui lòng nhập URL video hoặc kênh.")
        if body.mode not in ("popular", "latest", "single"):
            return _validation_error("Chế độ không hợp lệ.")
        if body.content not in ("all", "long", "shorts"):
            return _validation_error("Bộ lọc nội dung không hợp lệ.")
        if not 1 <= body.top_n <= 500:
            return _validation_error("Số video phải từ 1 đến 500.")
        if body.target_lang not in TRANSCRIPT_LANGUAGES:
            return _validation_error("Ngôn ngữ không hợp lệ.")
        cookie_path = session.cookie_path
        options = {
            "url": url,
            "mode": body.mode,
            "single_video": body.mode == "single",
            "content_filter": body.content,
            "top_n": body.top_n,
            "target_lang": body.target_lang,
        }

        def job(token, progress):
            return adapters.run_transcript(token, progress, options, cookie_path)

        return _submit_tool(session, "transcript", job, uses_cookie=bool(cookie_path))

    @app.post("/api/tools/outlier")
    async def tool_outlier(body: OutlierBody, request: Request):
        session = request.state.session
        seeds = [line.strip() for line in (body.seeds or []) if str(line).strip()]
        if not seeds:
            return _validation_error("Vui lòng nhập ít nhất một seed channel.")
        if not 2 <= float(body.ratio) <= 20:
            return _validation_error("Ratio phải từ 2 đến 20.")
        if body.max_subscribers not in OUTLIER_SUBSCRIBER_CHOICES:
            return _validation_error("Mức subscriber tối đa không hợp lệ.")
        if body.language not in ("all", "vi", "en", "ja", "ko"):
            return _validation_error("Ngôn ngữ không hợp lệ.")
        cookie_path = session.cookie_path

        def job(token, progress):
            return adapters.run_outlier(
                token, progress, seeds, body.ratio, body.max_subscribers, body.language, cookie_path
            )

        return _submit_tool(session, "outlier", job, uses_cookie=bool(cookie_path))

    @app.get("/api/tools/transcript/download")
    async def transcript_download(request: Request):
        raw = request.state.session.tool_raw.get("transcript")
        if not raw:
            raise HTTPException(status_code=404, detail="Chưa có kết quả transcript nào.")
        return Response(
            content=raw["bytes"],
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{raw.get("filename", "youtube_transcripts.zip")}"'},
        )

    @app.get("/api/outlier/history")
    async def outlier_history() -> dict[str, Any]:
        return {"scans": list_outlier_scans()}

    @app.get("/api/outlier/history/{scan_id}")
    async def outlier_history_detail(scan_id: int) -> dict[str, Any]:
        return {"videos": load_outlier_scan(scan_id)}

    @app.get("/api/tools/outlier/export")
    async def outlier_export(request: Request):
        result = request.state.session.tool_results.get("outlier")
        if not result:
            raise HTTPException(status_code=404, detail="Chưa có kết quả outlier nào.")
        frame = pd.DataFrame(result.get("results", []))
        return Response(
            content=dataframe_xlsx_bytes(frame, "Outliers"),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="outliers.xlsx"'},
        )

    # --- exports ---
    _EXPORT_MEDIA = {
        "csv": ("text/csv; charset=utf-8", "niche_analysis.csv"),
        "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "niche_analysis.xlsx"),
        "html": ("text/html; charset=utf-8", "niche_analysis.html"),
    }

    @app.get("/api/export/{fmt}")
    async def export_channels(fmt: str, request: Request):
        if fmt not in _EXPORT_MEDIA:
            raise HTTPException(status_code=404, detail="Không tìm thấy định dạng export.")
        # Atomic snapshot: a deep-scan merge can insert into channel_map
        # concurrently (under the JobManager lock) while we serialize.
        frame = domain.channel_frame(list(request.state.session.channel_map.values()))
        if fmt == "csv":
            content = csv_bytes(frame)
        elif fmt == "xlsx":
            content = xlsx_bytes(frame)
        else:
            content = html_bytes(frame)
        media, filename = _EXPORT_MEDIA[fmt]
        return Response(
            content=content,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # --- session-scoped cookie upload ---
    @app.post("/api/cookies")
    async def upload_cookie_file(request: Request):
        # Reject oversized bodies on Content-Length BEFORE parsing: request.form()
        # would otherwise spool the entire (unauthenticated, unbounded) body.
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > 1_100_000:
            return _validation_error("Cookie tối đa 1 MB.")
        try:
            form = await request.form()
        except Exception:  # noqa: BLE001 - non-multipart body
            return _validation_error("Cookie phải là file TXT.")
        upload = form.get("file")
        if upload is None or not hasattr(upload, "filename"):
            return _validation_error("Thiếu file cookie.")
        filename = getattr(upload, "filename", "") or ""
        if not filename.lower().endswith(".txt"):
            return _validation_error("Cookie phải là file TXT.")
        content = await upload.read(1_000_001)
        if not content:
            return _validation_error("Cookie rỗng.")
        if len(content) > 1_000_000:
            return _validation_error("Cookie tối đa 1 MB.")
        session = request.state.session
        if session.cookie_path:
            try:
                Path(session.cookie_path).unlink(missing_ok=True)
            except OSError:
                pass
        path = UPLOAD_DIR / f"youtube-cookie-{uuid4().hex}.txt"
        path.write_bytes(content)
        session.cookie_path = str(path)
        session.cookie_digest = hashlib.sha256(content).hexdigest()
        session.cookie_job_id = None
        return {"uploaded": True}

    @app.delete("/api/cookies")
    async def delete_cookie_file(request: Request):
        request.state.session.clear_cookie()
        return {"ok": True}

    # --- saved sessions ---
    @app.get("/api/sessions")
    async def list_saved_sessions_route() -> dict[str, Any]:
        return {"sessions": list_sessions()}

    @app.get("/api/sessions/{session_id}")
    async def get_saved_session(session_id: int) -> dict[str, Any]:
        rows = load_session(session_id)
        if not rows:
            raise HTTPException(status_code=404, detail="Không tìm thấy session.")
        return {"channels": rows}

    @app.post("/api/sessions/restore")
    async def restore_saved_session(body: RestoreBody, request: Request):
        if get_job_manager().is_busy():
            return JSONResponse(
                status_code=409,
                content={"error": {
                    "code": "busy",
                    "message": "Không thể restore khi đang có job chạy. Hãy chờ hoặc dừng job trước.",
                }},
            )
        meta = next(
            (row for row in list_sessions(limit=1000) if row["id"] == body.session_id), None
        )
        if meta is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy session.")
        rows = load_session(body.session_id)
        session = request.state.session
        session.bump_generation()
        session.channel_map = OrderedDict(
            (row["channel_id"], domain.dict_to_channel(row)) for row in rows
        )
        session.current_keyword = meta.get("keyword") or ""
        session.current_scraper = None
        session.current_scraper_keyword = None
        return {"ok": True}

    @app.post("/api/sessions/save")
    async def save_current_session(request: Request):
        session = request.state.session
        if not session.channel_map:
            return _validation_error("Chưa có kênh nào để lưu.", code="no_channels")
        session_id = save_session(
            session.current_keyword, "Keyword Search", list(session.channel_map.values())
        )
        return {"session_id": session_id}

    @app.delete("/api/sessions/{session_id}")
    async def delete_saved_session_route(session_id: int) -> dict[str, bool]:
        delete_session(session_id)
        return {"ok": True}

    # --- watchlist ---
    @app.get("/api/watchlist")
    async def get_watchlist_route() -> dict[str, Any]:
        return {"channels": [domain.channel_dto(info) for info in load_watchlist()]}

    @app.post("/api/watchlist")
    async def add_watchlist_channel(body: WatchlistBody, request: Request):
        session = request.state.session
        channel_id = (body.channel_id or "").strip()
        info = session.channel_map.get(channel_id)
        if info is None:
            # Arbitrary IDs are resolved from the channel /about page (one cheap
            # request) so the Watchlist modal can add any channel, not only rows
            # that are currently in the scan results.
            if not re.fullmatch(r"UC[\w-]{22}", channel_id):
                return _validation_error(
                    "Channel ID không hợp lệ. Nhập ID dạng UC… hoặc dán URL kênh."
                )
            info = await run_in_threadpool(
                adapters.fetch_channel_profile, channel_id, session.cookie_path
            )
            if info is None:
                return _validation_error(
                    "Không lấy được thông tin kênh từ YouTube. Kiểm tra lại ID/URL."
                )
        save_to_watchlist(info)
        return {"ok": True, "channel_name": info.channel_name}

    @app.delete("/api/watchlist/{channel_id}")
    async def remove_watchlist_channel(channel_id: str) -> dict[str, bool]:
        remove_from_watchlist(channel_id)
        return {"ok": True}

    # --- video / MP3 download tab ---
    @app.post("/api/download/info")
    async def download_info(body: DownloadInfoBody, request: Request):
        try:
            normalized = downloader.normalize_video_url(body.url)
            payload = await run_in_threadpool(
                downloader.probe_video, normalized, request.state.session.cookie_path
            )
        except downloader.DownloadError as exc:
            return _download_error(exc)
        return payload

    @app.post("/api/download")
    async def download_start(body: DownloadBody, request: Request):
        try:
            dto = downloader.get_download_manager().start(
                request.state.session_id,
                body.url,
                body.kind,
                body.quality,
                request.state.session.cookie_path,
                expected_bytes=body.expected_bytes,
                title=body.title,
            )
        except downloader.DownloadError as exc:
            return _download_error(exc)
        return dto

    @app.get("/api/download/{job_id}")
    async def download_status(job_id: str, request: Request):
        dto = downloader.get_download_manager().snapshot(job_id, request.state.session_id)
        if dto is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job tải.")
        return dto

    @app.post("/api/download/{job_id}/cancel")
    async def download_cancel(job_id: str, request: Request):
        dto = downloader.get_download_manager().cancel(job_id, request.state.session_id)
        if dto is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job tải.")
        return {"ok": True}

    @app.get("/api/download/{job_id}/file")
    async def download_file(job_id: str, request: Request):
        manager = downloader.get_download_manager()
        info = manager.file_info(job_id, request.state.session_id)
        if info is None:
            raise HTTPException(status_code=404, detail="File không còn trên server (đã gửi hoặc hết hạn).")
        return _stream_file_and_release(
            info["path"],
            info["media_type"],
            info["filename"],
            lambda: manager.release(job_id),
        )

    # --- job control ---
    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str, request: Request):
        manager = get_job_manager()
        status = manager.snapshot(job_id)
        if status is None or status.owner_session_id != request.state.session_id:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        return {"ok": manager.cancel(job_id)}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request):
        status = get_job_manager().snapshot(job_id)
        if status is None or status.owner_session_id != request.state.session_id:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        return domain.job_dto(status)

    # --- static SPA (mounted last so API routes win) ---
    if FRONTEND_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
    else:
        @app.get("/")
        async def index_placeholder() -> Response:
            return Response("YouTube Niche Hunter Web API", media_type="text/plain")

    return app


# Module-level app for deployment: `uvicorn web.server:app`.
# Tests never use it — they build their own app via create_app().
app = create_app()
