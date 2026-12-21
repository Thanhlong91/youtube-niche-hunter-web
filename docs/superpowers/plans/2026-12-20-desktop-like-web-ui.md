# Desktop-like Web UI (FastAPI + HTML/CSS/JS) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the Streamlit presentation layer of the deployed YouTube Niche Hunter web app with a FastAPI JSON+SSE backend and a dependency-free HTML/CSS/JS single-page app that mirrors the desktop PyQt6 look and updates live, reusing the existing Python engine.

**Architecture:** A FastAPI app (`web/server.py`) exposes the existing engine (`web/adapters.py`, `web/jobs.py`, `web/exports.py`, `db/*`, `scrapers/*`, `analysis/*`) through a small JSON + SSE API; per-browser in-memory sessions (`web/sessions.py`) replace `st.session_state`; an `EventHub` (`web/events.py`) fans worker-thread updates out to SSE queues. A vanilla ES-module SPA in `frontend/` renders the desktop layout. The Streamlit UI keeps working untouched until the cutover task (16).

**Tech Stack:** Python 3.12+ (Altare runs 3.14.10), FastAPI + uvicorn + python-multipart, vanilla HTML/CSS/JS (no build step), pandas/openpyxl exports (existing), SQLite stores (existing), stdlib `unittest` + `requests` for API tests.

**Spec:** `docs/superpowers/specs/2026-12-20-desktop-like-web-ui-design.md` (approved by the user 2026-12-20, incl. builder-check resolutions)

## Global Constraints

- Target project: `D:\Antigravity\Tool youtube keyword search-Web app`. NEVER modify the desktop source `D:\Antigravity\Tool youtube keyword search`.
- The target is NOT a git repo. Do not run git commands; record progress in `.superpowers/sdd/2026-12-20-desktop-like-web-ui/progress.md` (create it in Task 1, append one line per completed task).
- Altare direct-Python template always runs `/usr/local/bin/python /home/container/app.py`; port comes from `SERVER_PORT` (fallback `PORT`). `deploy/altare_bootstrap.py` is uploaded as `app.py`; the project ZIP lives at `/home/container/youtube-niche-hunter-web.zip`; `/home/container/requirements.txt` must stay absent; pip needs `TMPDIR=/home/container/tmp`. Runtime: Python 3.14.10, 4 GiB RAM, 125% CPU, 15 GiB disk.
- Public URL is plain HTTP (`http://sg-sgp11.altare.global:26074`): never persist Gemini keys, cookie contents, or secrets in server state/logs/DB/browser storage. Session cookie `yn_session`: `HttpOnly; SameSite=Lax; Path=/; Max-Age=28800`, `Secure` only when the request is HTTPS.
- One process-wide job at a time (`JobManager`, `ThreadPoolExecutor(max_workers=1)`); a second submission returns 409 with the existing busy message.
- `httpx` stays `<0.24` (pinned by `innertube<3.0`) → Starlette `TestClient` is unusable; API tests boot a real local uvicorn server and use `requests`.
- No Node.js build step at runtime; frontend is vanilla ES modules + CSS checked into `frontend/`.
- Runtime data stays under `data/` (`YOUTUBE_NICHE_DATA_DIR` override); DB/caches/uploads/exports are never committed.
- Keep `tests/test_innertube_defaults.py` passing. Suite command: `python -m unittest discover -s tests -v` (run from the project root).
- UI labels/messages in Vietnamese exactly as quoted in the spec; code comments and identifiers in English.
- The current Streamlit deployment must keep working until Task 16; keep a local backup of the current deploy ZIP + bootstrap for rollback.
- Do not change scraping logic, scraper filter encoding, DB schema, export formats, the public InnerTube WEB-client default, or existing dependency pins.

## Review Focus

The five failure modes a user is most likely to hit, each pinned by a test in the owning task:

1. A stale job finishing after a newer search must NOT merge into the newer results (generation guard). → Task 7: `test_trend_endpoints.py::test_stale_generation_does_not_merge`.
2. Two browsers (two cookie jars) must never see each other's channels or jobs; `GET /api/jobs/{id}` is owner-only. → Task 6: `test_server_core.py::test_sessions_isolated_between_cookie_jars`; Task 7: `test_job_endpoint_owner_only`.
3. An uploaded cookie file must be deleted when a cookie-bound job reaches a terminal state or the session is evicted, and the API must never return its path or content. → Task 7: `test_deep_scan_cookie_deleted_on_completion`; Task 9: `test_cookie_upload_never_returns_path`.
4. The Gemini key sent in an X-Ray request body must not appear in `/api/session`, job snapshots, logs, DB, or disk. → Task 10: `test_xray_key_never_persisted`.
5. Submitting while a job runs must return 409 with the existing Vietnamese busy message and must not start a second job. → Task 7: `test_busy_guard_returns_409`.

---

## File Map

### New files

- `web/domain.py` — pure Streamlit-free logic: `build_search_params`, `dict_to_channel`, merge helpers, `repeated_keywords`, `channel_dto`/`job_dto` serializers, `channel_frame`/`filter_channel_frame` (moved from `web/ui_common.py`).
- `web/sessions.py` — `SessionState` + `SessionManager` (in-memory, cookie-keyed, TTL + cap eviction).
- `web/events.py` — `EventHub` (thread-safe fan-out to asyncio queues for SSE).
- `web/server.py` — FastAPI app factory, middleware, routes, lifespan, static mount.
- `frontend/index.html`, `frontend/css/theme.css`, `frontend/js/*.js` — the SPA (structure pinned in Tasks 12–14; module split inside `js/` is the builder's call per spec §12).
- `tests/api_helpers.py` — live-uvicorn test harness (shared by Tasks 6–11).
- Tests: `tests/test_log_seq.py`, `test_jobs_listener.py`, `test_domain.py`, `test_streamlit_regression.py` (temporary — removed in Task 16), `test_sessions.py`, `test_events.py`, `test_server_core.py`, `test_trend_endpoints.py`, `test_session_endpoints.py`, `test_export_cookie_endpoints.py`, `test_tool_endpoints.py`, `test_sse_dashboard.py`.

### Modified files

- `web/logging.py` (Task 1: `seq` + subscribers), `web/jobs.py` (Task 2: listeners).
- `web/pages/trend_hunter.py`, `web/pages/analysis_tools.py`, `web/ui_common.py` (Task 3: import domain helpers during transition).
- `web/server.py` (Tasks 6–11: routes added incrementally).
- `requirements.txt`, `deploy/altare_bootstrap.py`, `Procfile`, `README.md`, `docs/ALTARE_DEPLOY.md` (Task 15).
- Deletions at cutover (Task 16): `app.py`, `web/pages/`, `web/state.py`, `web/ui_common.py`, `.streamlit/`, `tests/test_streamlit_regression.py`, `streamlit` from requirements.

### Test conventions (all API test modules)

- API test modules import ONLY stdlib + `requests` at module top. In `setUpClass`, set `os.environ["YOUTUBE_NICHE_DATA_DIR"]` to a fresh `tempfile.mkdtemp()` and ONLY THEN lazy-import project modules (`web.server`, `web.adapters`, `db.*`) — `config.py` freezes `DATA_DIR` at first import, so the env var must be set before ANY project import.
- Monkeypatch `web.adapters.run_*` functions — `web/server.py` must call them as `adapters.run_keyword_search(...)` (module attribute access) so monkeypatching works. No test may touch the network or real YouTube.
- Use `tests/api_helpers.py` (Task 6) for HTTP; direct unit tests for pure handlers.

---

### Task 1: Log sequence numbers + subscribers (`web/logging.py`)

**Files:**
- Modify: `web/logging.py`
- Test: `tests/test_log_seq.py`

**Interfaces:**
- Consumes: nothing.
- Produces (used by Tasks 5, 11):
  - `LogEntry(timestamp: str, level: str, message: str, seq: int)` — frozen dataclass, `seq` assigned by the buffer starting at 1, monotonically increasing for the process lifetime (survives `clear()`).
  - `LogBuffer.append(level: str, message: str) -> LogEntry`
  - `LogBuffer.snapshot() -> list[LogEntry]` (unchanged)
  - `LogBuffer.subscribe(fn: Callable[[LogEntry], None]) -> None` / `LogBuffer.unsubscribe(fn) -> None` — subscribers are called synchronously on append, OUTSIDE the buffer lock; a raising subscriber must not break `append` (swallow and report via stdlib `logging`, never via the buffer itself — no recursion).

- [ ] **Step 1: Write the failing test** `tests/test_log_seq.py`

```python
import unittest
from web.logging import LogBuffer

def _collector(entry):
    _collector.seen.append(entry)
_collector.seen = []

class TestLogSeq(unittest.TestCase):
    def test_seq_increases_and_subscribers_fire(self):
        buf = LogBuffer()
        _collector.seen.clear()
        buf.subscribe(_collector)
        e1 = buf.append("info", "one")
        e2 = buf.append("error", "two")
        self.assertEqual((e1.seq, e2.seq), (1, 2))
        self.assertEqual([e.message for e in buf.snapshot()], ["one", "two"])
        self.assertEqual([e.message for e in _collector.seen], ["one", "two"])
        buf.unsubscribe(_collector)
        buf.append("info", "three")
        self.assertEqual(len(_collector.seen), 2)

    def test_raising_subscriber_does_not_break_append(self):
        buf = LogBuffer()
        buf.subscribe(lambda entry: 1 / 0)
        entry = buf.append("info", "x")
        self.assertEqual(entry.message, "x")

    def test_seq_survives_clear(self):
        buf = LogBuffer()
        buf.append("info", "a")
        buf.clear()
        e = buf.append("info", "b")
        self.assertEqual(e.seq, 2)
        self.assertEqual(len(buf.snapshot()), 1)
```

- [ ] **Step 2: Run** `python -m unittest tests.test_log_seq -v` → Expected: FAIL (`LogEntry` has no `seq`).
- [ ] **Step 3: Implement** in `web/logging.py`: add `seq: int = 0` to `LogEntry`; add `self._seq = 0` and `self._subscribers: list` to `LogBuffer`; in `append`, under the lock assign `self._seq += 1`, build the entry with `seq`, append, snapshot the subscriber list; outside the lock call each subscriber in `try/except Exception` (report via `logging.getLogger(__name__).exception(...)`). Add `subscribe`/`unsubscribe` (idempotent).
- [ ] **Step 4: Run** `python -m unittest tests.test_log_seq -v` → PASS; then `python -m unittest discover -s tests -v` → all PASS.
- [ ] **Step 5: Ledger** — create `.superpowers/sdd/2026-12-20-desktop-like-web-ui/progress.md` (header: plan path, pre-flight note: non-git target, desktop source untouched) and append: `Task 1: complete (verification: <test output summary>).`

---

### Task 2: Job status listeners (`web/jobs.py`)

**Files:**
- Modify: `web/jobs.py`
- Test: `tests/test_jobs_listener.py`

**Interfaces:**
- Consumes: nothing.
- Produces (used by Tasks 7, 10, 11):
  - `JobManager.add_listener(fn: Callable[[JobStatus], None]) -> None`
  - `JobManager.remove_listener(fn) -> None`
  - Listener contract: called with a frozen `JobStatus` snapshot after EVERY status change (queued, running, each progress update, cancelling, done/failed/cancelled), OUTSIDE the manager lock; listener exceptions are swallowed (logged via stdlib logging); listeners added mid-job receive all subsequent updates.

- [ ] **Step 1: Write the failing test** `tests/test_jobs_listener.py`

```python
import threading, time, unittest
from web.jobs import JobManager

class TestJobsListener(unittest.TestCase):
    def test_listener_sees_state_transitions(self):
        mgr = JobManager()
        seen = []
        done = threading.Event()
        def fn(token, progress):
            progress(50, "half")
            time.sleep(0.05)
            return "ok"
        def listener(status):
            seen.append((status.state, status.progress))
            if status.state == "done":
                done.set()
        mgr.add_listener(listener)
        job_id = mgr.submit("t", "s1", 0, fn)
        self.assertTrue(done.wait(timeout=5))
        states = [s for s, _ in seen]
        self.assertIn("queued", states)
        self.assertIn("running", states)
        self.assertEqual(states[-1], "done")
        self.assertTrue(any(p == 50 for _, p in seen))

    def test_remove_listener_stops(self):
        mgr = JobManager()
        seen = []
        def fn(token, progress):
            time.sleep(0.1)
            return None
        def listener(status):
            seen.append(status.state)
        mgr.add_listener(listener)
        job_id = mgr.submit("t", "s1", 0, fn)
        mgr.remove_listener(listener)
        # wait for completion without the listener
        for _ in range(100):
            snap = mgr.snapshot(job_id)
            if snap and snap.state in {"done", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        before = len(seen)
        time.sleep(0.1)
        self.assertEqual(len(seen), before)
```

- [ ] **Step 2: Run** `python -m unittest tests.test_jobs_listener -v` → FAIL (`add_listener` missing).
- [ ] **Step 3: Implement** in `web/jobs.py`: add `self._listeners: list` in `__init__`; `add_listener`/`remove_listener` under `self._lock`; add `_notify_listeners(record)` that copies the list and calls each with `replace(record.status)` outside the lock inside `try/except`; call it at the end of every `_update_locked` invocation site — simplest: make `_update_locked` collect nothing and instead call `_notify_listeners` right after each `_update_locked` call inside `submit`/`_run`/`cancel` while still holding the lock is WRONG (listeners must run outside); therefore wrap: rename the existing internals minimally so every `_update_locked(...)` call site is followed by `self._notify_listeners(record)` after the `with self._lock:` block, or (preferred) keep `_update_locked` as-is and add a small helper `_update_and_notify` used by all call sites. Keep existing behavior/API identical.
- [ ] **Step 4: Run** the new test → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 2 line.

---

### Task 3: Pure domain layer (`web/domain.py`) + Streamlit transition

**Files:**
- Create: `web/domain.py`
- Modify: `web/pages/trend_hunter.py`, `web/pages/analysis_tools.py`, `web/ui_common.py`
- Test: `tests/test_domain.py`, `tests/test_streamlit_regression.py`

**Interfaces:**
- Consumes: `models.ChannelInfo`, `analysis.niche_score.compute_niche_score`, `scrapers.keyword_scraper.KeywordScraper` (constants only), `web.jobs.JobStatus`, `web.logging.LogEntry` (unchanged).
- Produces (exact signatures; used by Tasks 7–11):
  - `build_search_params(values: Mapping[str, Any]) -> dict[str, Any]` — moved verbatim from `web/pages/trend_hunter.py` (returns `sort_by`, `upload_date`, `duration`, `features`, `gl`, `hl`; locale map has the 9 entries; defaults `("VN","vi")`).
  - `dict_to_channel(data: dict[str, Any]) -> ChannelInfo` — moved verbatim from `_dict_to_channel` (accepts both snake_case and display keys).
  - `merge_keyword_videos(channel_map: "OrderedDict[str, ChannelInfo]", videos: list) -> None` — pure version of `_merge_videos`: skip videos without `channel_id` or already in the map; add stubs `scan_status="pending"` with `channel_url=f"https://www.youtube.com/channel/{id}"`, `trigger_video_title/id/thumb` from the video.
  - `merge_deep_scan_results(channel_map: "OrderedDict[str, ChannelInfo]", results: dict[str, Any]) -> None` — pure version of `_merge_deep_scan`: preserve `trigger_video_*` from the previous entry when replacing.
  - `repeated_keywords(titles: list[str]) -> list[dict[str, Any]]` — port of `_repeated_keywords` returning `[{"Keyword / phrase": word, "Videos": count}]`, `most_common(100)`, `count > 1`; `_KEYWORD_STOP_WORDS` moves here too.
  - `channel_frame(channel_map: Mapping[str, ChannelInfo]) -> pd.DataFrame` — moved from `web/ui_common.py` (adds `STT`, `Thumb`, `Niche Score` (done rows only, else None), `Status`, `Error`).
  - `filter_channel_frame(frame: pd.DataFrame, filters: Mapping[str, Any]) -> pd.DataFrame` — moved from `web/ui_common.py` unchanged.
  - `channel_dto(info: ChannelInfo) -> dict` — keys EXACTLY: `channel_id, channel_name, channel_url, subscriber_count, total_videos, total_view, avg_view_recent10, avg_view_long, first_video_date, last_video_date, avg_video_length_min, has_shorts, spike_ratio, view_per_sub, channel_age_days, is_active, scan_status, error_message, trigger_video_title, trigger_video_id, trigger_video_thumb, niche_score`; `niche_score = compute_niche_score(info)` only when `scan_status == "done"`, else `None`.
  - `job_dto(status: "JobStatus | None") -> dict | None` — `{job_id, kind, state, progress, message, error}`; `None` in → `None` out.

- [ ] **Step 1: Write the failing test** `tests/test_domain.py` — cover: `build_search_params` for locale `"Japan (ja)"` → `gl=="JP", hl=="ja"` and unknown locale → `("VN","vi")`; duration label `"> 20 min (long)"` → `"long"`; date label `"This year"` → `"year"`; `dict_to_channel` round-trip from a `ChannelInfo.to_dict()`-style row incl. `has_shorts` string `"Yes"` → `True`; `merge_keyword_videos` dedupes by `channel_id` and creates pending stubs with trigger fields; `merge_deep_scan_results` preserves trigger fields; `repeated_keywords(["ai tools", "ai agents", "the ai tools"])` counts `"ai"`/`"ai tools"` and skips stop words; `channel_dto` on a pending info has `niche_score is None`, on a done info it is an int 0–100; `job_dto(None) is None`.
- [ ] **Step 2: Run** `python -m unittest tests.test_domain -v` → FAIL (module missing).
- [ ] **Step 3: Implement** `web/domain.py` by MOVING the code above (no behavior changes). Then refactor: `web/pages/trend_hunter.py` imports `build_search_params`, `dict_to_channel`, `merge_keyword_videos`, `merge_deep_scan_results`, `channel_frame`, `filter_channel_frame` from `web.domain` (delete the local copies and `_KEYWORD_STOP_WORDS` usage moves with `repeated_keywords`); `web/pages/analysis_tools.py` builds its DataFrame via `pd.DataFrame(repeated_keywords(titles))` using `web.domain.repeated_keywords`; remove `channel_frame`/`filter_channel_frame` from `web/ui_common.py` (update its imports if anything there still needs them — nothing does).
- [ ] **Step 4: Write** `tests/test_streamlit_regression.py`: `streamlit.testing.v1.AppTest.from_file("app.py")` runs without exception, renders both `render_trend_hunter` and `render_analysis_tools` pages (switch via sidebar radio if needed); assert no exception and expected titles.
- [ ] **Step 5: Run** `python -m unittest discover -s tests -v` → all PASS (domain tests + regression + existing innertube defaults).
- [ ] **Step 6: Ledger** — append Task 3 line.

---

### Task 4: Session store (`web/sessions.py`)

**Files:**
- Create: `web/sessions.py`
- Test: `tests/test_sessions.py`

**Interfaces:**
- Consumes: `models.ChannelInfo` (type only).
- Produces (used by Tasks 6–11):
  - Constants: `SESSION_COOKIE = "yn_session"`, `SESSION_MAX_AGE_SECONDS = 28800` (8h), `SESSION_IDLE_TTL_SECONDS = 28800`, `MAX_SESSIONS = 200`.
  - `SessionState` (dataclass): `session_id: str`, `generation_id: int = 0`, `active_job_id: str | None = None`, `last_job_id: str | None = None`, `last_job_kind: str | None = None`, `current_keyword: str = ""`, `current_scraper: Any = None`, `current_scraper_keyword: str | None = None`, `channel_map: OrderedDict[str, ChannelInfo] = field(default_factory=OrderedDict)`, `cookie_path: str | None = None`, `cookie_digest: str | None = None`, `cookie_job_id: str | None = None`, `tool_jobs: dict[str, str] = field(default_factory=dict)`, `tool_results: dict[str, Any] = field(default_factory=dict)`, `tool_raw: dict[str, Any] = field(default_factory=dict)`, `last_seen: float = 0.0`. Methods: `bump_generation() -> int`, `clear_search_state() -> None` (clears `channel_map`, `current_scraper`, `current_scraper_keyword`, `active_job_id`, `last_job_id`, `last_job_kind`), `clear_cookie() -> None` (deletes the cookie file with `missing_ok=True`, clears `cookie_path/digest/job_id`).
  - `SessionManager(idle_ttl_seconds=SESSION_IDLE_TTL_SECONDS, max_sessions=MAX_SESSIONS, active_job_owner: Callable[[], str | None] = lambda: None)`:
    - `get_or_create(session_id: str | None) -> tuple[str, SessionState]` — unknown/missing id → new `uuid4().hex` session; touches `last_seen` on every call.
    - `get(session_id: str) -> SessionState | None`
    - `delete(session_id) -> None` (also `clear_cookie()`)
    - `lock(session_id) -> threading.RLock` (created on demand, kept for the session's lifetime)
    - `evict_expired() -> list[str]` — sessions idle > TTL; deletes cookie files; returns evicted ids.
    - `evict_for_cap() -> list[str]` — when over `max_sessions`, evict oldest-`last_seen` sessions that are NOT the `active_job_owner()` and not currently submitting; deletes cookie files.
    - `count() -> int`
  - Thread safety: all mutations under an internal manager `RLock`.

- [ ] **Step 1: Write the failing test** `tests/test_sessions.py` — cover: `get_or_create(None)` returns a new 32-hex id and a fresh state; same id → same object; `bump_generation` increments; `clear_search_state` empties map/scraper/ids; TTL eviction (set `last_seen` to `time.time() - 100000`, write a real temp cookie file into `cookie_path`, `evict_expired()` returns the id and the file is gone); cap eviction (create N+1 sessions with staggered `last_seen`, `active_job_owner=lambda: <one id>`, `evict_for_cap()` removes the oldest non-owner and keeps the owner); `delete` removes the cookie file.
- [ ] **Step 2: Run** → FAIL (module missing).
- [ ] **Step 3: Implement** `web/sessions.py` exactly per the interface above.
- [ ] **Step 4: Run** → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 4 line.

---

### Task 5: Event hub (`web/events.py`)

**Files:**
- Create: `web/events.py`
- Test: `tests/test_events.py`

**Interfaces:**
- Consumes: nothing (stdlib only).
- Produces (used by Tasks 7, 10, 11):
  - `EventHub`:
    - `attach_loop(loop: asyncio.AbstractEventLoop) -> None`
    - `subscribe(session_id: str) -> asyncio.Queue` (maxsize 256; on overflow drop the OLDEST item and enqueue the new one)
    - `unsubscribe(session_id: str, queue: asyncio.Queue) -> None`
    - `publish_status(session_id: str, dto: dict) -> None` — delivers ONLY to that session's queues.
    - `publish_log(entry: dict) -> None` — delivers to ALL subscribers.
    - Both `publish_*` are safe to call from ANY thread before/after the loop runs (use `loop.call_soon_threadsafe`); before `attach_loop` they are no-ops. Enqueue work must not block worker threads.

- [ ] **Step 1: Write the failing test** `tests/test_events.py` using `asyncio.run` scenarios: (a) two sessions subscribe; `publish_status("a", {...})` → only `a`'s queue gets the item; (b) `publish_log` reaches both; (c) publish from a `threading.Thread` still delivers (join the thread, then drain the queue with a short timeout); (d) overflow: enqueue 300 items into a maxsize-256 queue → size ≤ 256 and the newest item present; (e) `unsubscribe` stops delivery.
- [ ] **Step 2: Run** → FAIL (module missing).
- [ ] **Step 3: Implement** `web/events.py`: `self._queues: dict[str, list[asyncio.Queue]]`, `self._lock = threading.Lock()`, `self._loop = None`; `_deliver(fn)` uses `call_soon_threadsafe` when a loop is attached, else drops.
- [ ] **Step 4: Run** → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 5 line.

---

### Task 6: FastAPI skeleton + test harness (`web/server.py`, `tests/api_helpers.py`)

**Files:**
- Create: `web/server.py`, `tests/api_helpers.py`
- Test: `tests/test_server_core.py`

**Interfaces:**
- Consumes: Tasks 1–5 (`LogBuffer.subscribe`, `JobManager` singleton, `SessionManager`, `EventHub`), `web.domain.channel_dto/job_dto`, `web.exports` (not yet routed), `config` (`UPLOAD_DIR`, `cleanup_orphan_uploads`, `APP_VERSION`), `db.session_store.get_keyword_history/list_sessions`, `scrapers.keyword_scraper.KeywordScraper` (option lists).
- Produces:
  - `create_app() -> FastAPI` — factory; sets `app.state.sessions = SessionManager(active_job_owner=_active_job_owner)`, `app.state.hub = EventHub()`, `app.state.manager = get_job_manager()`. `_active_job_owner()` returns `get_job_manager().active_snapshot().owner_session_id` when a job is active, else `None`.
  - Lifespan (on startup): `hub.attach_loop(asyncio.get_running_loop())`; bridge `get_log_buffer().subscribe(lambda entry: hub.publish_log({"seq": entry.seq, "timestamp": entry.timestamp, "level": entry.level, "message": entry.message}))`; start a background task running every 600 s: `sessions.evict_expired(); sessions.evict_for_cap(); cleanup_orphan_uploads()`. On shutdown: cancel the task.
  - Middleware 1 — session cookie: resolve `yn_session` via `sessions.get_or_create`; when newly created, `Set-Cookie: yn_session=<hex>; Path=/; HttpOnly; SameSite=Lax; Max-Age=28800` plus `; Secure` only when `request.url.scheme == "https"` or `X-Forwarded-Proto == "https"`. Expose the resolved state to routes via `request.state.session` and `request.state.session_id`.
  - Middleware 2 — same-origin guard on POST/PUT/PATCH/DELETE: if an `Origin` header is present and `origin != f"{scheme}://{request.headers['host']}"` → 403 `{"error": {"code": "origin_denied", "message": "Origin không hợp lệ."}}`. No CORS headers anywhere.
  - `GET /health` → `{"status": "ok"}` (no cookie required).
  - `GET /api/bootstrap` → `{"keyword_options": {"duration": list(KeywordScraper.DURATION_FILTERS.keys()), "upload_date": list(KeywordScraper.DATE_FILTERS.keys()), "sort_by": ["Relevance", "Popularity (Views)", "Upload Date", "Rating"], "locales": ["Vietnam (vi)", "United States (en)", "United Kingdom (en)", "Australia (en)", "Canada (en)", "France (fr)", "Germany (de)", "Japan (ja)", "South Korea (ko)"]}, "defaults": {"duration": "> 20 min (long)", "upload_date": "This year", "sort_by": "Relevance", "locale": "Vietnam (vi)"}, "app": {"version": APP_VERSION}, "public_warning": "Đây là app công khai. Không nhập API key hoặc upload cookie nếu bạn chia sẻ URL này. Cookie chỉ dùng trong phiên hiện tại và không có tự động đăng nhập/refresh."}`
  - `GET /api/session` → full snapshot (built by `session_snapshot(session) -> dict` in `server.py`): `{"session_id", "generation_id", "current_keyword", "has_more" (bool: current_scraper and its has_more), "keyword_history" (get_keyword_history(15)), "active_job" (job_dto of active_job_id), "last_job" (job_dto of last_job_id), "channels" ([channel_dto(c) for c in channel_map.values()]), "cookie_uploaded" (bool), "tools": {kind: {"job": job_dto(tool_jobs[kind]), "result": tool_results.get(kind)} for kind in tool_jobs}, "tool_raw_files": {"transcript": filename or null}}` — transcript zip bytes are NEVER included.
  - Exception handlers: `HTTPException` and unhandled errors → `{"error": {"code": str(status), "message": ...}}`; validation errors → 422 with `code: "validation"`.
  - Static: mount `frontend/` at `/` via `StaticFiles(directory=..., html=True)` when `frontend/` exists; otherwise `GET /` returns 200 `"YouTube Niche Hunter Web API"` (so API tests run before the frontend exists).
  - `web/server.py` ends with a module-level `app = create_app()` — this exists solely for deployment (`uvicorn web.server:app`) and for manual local runs. Tests NEVER use it: `tests/api_helpers.py` provides:
    - `class ApiHarness`: context manager. In `__enter__`: create temp dir, set `YOUTUBE_NICHE_DATA_DIR`, lazy-import `web.server.create_app` and call `create_app()` to build a FRESH app bound to the temp dir (each harness gets its own app/session manager; the JobManager singleton is shared and tests must leave no busy job behind), run `uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))` in a daemon thread, poll `/health` up to 10 s, record the bound port, provide `.base` (str) and `.session` (`requests.Session` with a cookie jar). In `__exit__`: `server.should_exit = True`, join the thread (≤5 s), remove the temp dir. Helper `wait_for(predicate, timeout=5.0, interval=0.05)`.
  - Routes added by later tasks register on the same `create_app()` via small `register_*(app)` functions in `server.py` (or inline sections) — the file grows per task; keep route groups in clearly marked sections.

- [ ] **Step 1: Write** `tests/api_helpers.py` per the interface (real code, no tests needed for the harness itself beyond it working).
- [ ] **Step 2: Write the failing test** `tests/test_server_core.py`:
  - `test_health_no_cookie`: GET `/health` → 200 `{"status": "ok"}`.
  - `test_cookie_issued_and_stable`: GET `/api/bootstrap` → 200; response sets `yn_session` cookie with `HttpOnly` and `SameSite=Lax`; a second request from the same `requests.Session` gets the same session id in `/api/session` (`session_id` field), while a SECOND harness session (fresh `requests.Session`) gets a different id and an empty `channels` list.
  - `test_bootstrap_payload`: keys `keyword_options/defaults/app/public_warning` present; `defaults.duration == "> 20 min (long)"`; `"> 20 min (long)"` in `keyword_options.duration`; `"This year"` in `keyword_options.upload_date`.
  - `test_origin_check`: `session.post("/api/does-not-exist", headers={"Origin": "https://evil.example"})` → 403 with `error.code == "origin_denied"` (the middleware runs before routing, so the route's existence is irrelevant); the same POST without an `Origin` header → 404 (guard passed).
  - `test_app_factory_builds`: `create_app()` returns a FastAPI instance (this fails loudly if `python-multipart` is missing, because the Task 9 cookie route is NOT yet registered — add an explicit assertion in Task 9 instead; here just assert construction).
- [ ] **Step 3: Run** `python -m unittest tests.test_server_core -v` → FAIL (server missing).
- [ ] **Step 4: Implement** `web/server.py` + `tests/api_helpers.py` per the interfaces.
- [ ] **Step 5: Run** → PASS; full suite → PASS.
- [ ] **Step 6: Ledger** — append Task 6 line.

---

### Task 7: Trend Hunter job endpoints (keyword search, load more, deep scan, cancel)

**Files:**
- Modify: `web/server.py` (new route section + job-terminal handler)
- Test: `tests/test_trend_endpoints.py`

**Interfaces:**
- Consumes: Tasks 1–6; `web.domain` (build_search_params, merge_keyword_videos, merge_deep_scan_results, job_dto); `web.adapters` accessed as `adapters.run_keyword_search` / `adapters.run_deep_scan` (module attribute — monkeypatchable); `db.session_store` (add_keyword_history, save_session); `web.jobs.JobBusyError`.
- Produces (routes + the terminal handler reused by Tasks 10–11):
  - `POST /api/keyword/search` body `{keywords: str, duration: str, upload_date: str, sort_by: str, locale: str}` → `{"job_id"}`; empty/whitespace keywords → 422 `{"code": "validation", "message": "Nhập ít nhất một keyword."}`; busy → 409 `{"code": "busy", "message": <JobBusyError message>}`. On accept: split on commas + strip + drop empties; `add_keyword_history(", ".join(clean))`; `session.bump_generation()`; `session.clear_search_state()`; `current_keyword = clean[-1]`; submit kind `"keyword"` with generation = the new generation.
    Job function (exact result shape — ALL keywords accumulate):
    ```python
    def job(token, progress):
        videos, scraper, last = [], None, ""
        total = len(clean)
        for index, keyword in enumerate(clean, start=1):
            result = adapters.run_keyword_search(
                token,
                lambda value, msg, index=index: progress(int(((index - 1) * 100 + value) / total), msg),
                keyword, params,
            )
            videos.extend(result["videos"])
            scraper = result["scraper"]
            last = result["keyword"]
        return {"videos": videos, "keyword": last, "scraper": scraper,
                "has_more": bool(scraper and scraper.has_more)}
    ```
  - `POST /api/keyword/load-more` body `{}` → requires `session.current_scraper` with `has_more` truthy, else 422 `{"code": "no_more", "message": "Không còn trang nào để tải thêm."}`; busy → 409; submits kind `"keyword"` WITHOUT bumping generation: `adapters.run_keyword_search(token, progress, session.current_scraper_keyword, {}, scraper=scraper)`.
  - `POST /api/deep-scan` body `{workers: int = 2}` (clamp/validate 1..4, invalid → 422): pending = `[(cid, info.channel_name) for cid, info in session.channel_map.items() if info.scan_status != "done"]`; none → 422 `{"code": "no_pending", "message": "Không có kênh nào chờ quét."}`; busy → 409; `session.bump_generation()`; submit kind `"deep_scan"` with `adapters.run_deep_scan(token, progress, pending, workers, session.cookie_path)`; when `session.cookie_path` is set also set `session.cookie_job_id = job_id`.
  - `POST /api/jobs/{job_id}/cancel` → owner only (job's `owner_session_id` != session id → 404); returns `{"ok": <bool from JobManager.cancel>}`.
  - `GET /api/jobs/{job_id}` → `job_dto` only when the job belongs to the calling session, else 404 `{"code": "not_found"}`.
  - Terminal handler `_handle_job_terminal(status: JobStatus) -> None` (installed once via `manager.add_listener` at startup; also used by Tasks 10–11): on ANY state for the session owning the job: if `status.state == "done"` and `status.generation_id == session.generation_id`: kind `"keyword"` → `merge_keyword_videos(session.channel_map, status.result.get("videos", []))`, set `current_scraper = status.result.get("scraper")`, `current_scraper_keyword = status.result.get("keyword")`; kind `"deep_scan"` → `merge_deep_scan_results(session.channel_map, status.result)`, then auto-save `save_session(session.current_keyword, "Keyword Search", list(session.channel_map.values()))` inside `try/except Exception` with `log.warning` on failure. On terminal state: if `session.cookie_job_id == status.job_id` → `session.clear_cookie()`; set `session.last_job_id = status.job_id`, `session.last_job_kind = status.kind`; if `session.active_job_id == status.job_id` → clear it. (SSE broadcast of the snapshot is wired in Task 11.)
  - Submit helper `_submit_job(session, kind, generation, fn) -> str` raising `JobBusyError` through; routes convert it to 409.

- [ ] **Step 1: Write the failing test** `tests/test_trend_endpoints.py` with fake adapters:
  - `test_multi_keyword_accumulates`: fake `run_keyword_search` returns 2 videos per keyword (distinct `channel_id`s) and a fake scraper object (`has_more=True`); search `"alpha, beta"` → wait for job done (poll `/api/jobs/{id}` or `/api/session`); `/api/session.channels` has 4 entries (deduped), `current_keyword == "beta"`, `has_more is True`.
  - `test_busy_guard_returns_409`: fake keyword search blocks on a `threading.Event`; first search → 200; second search → 409 with `error.code == "busy"`; set the event; poll until idle; clean up.
  - `test_stale_generation_does_not_merge` (Review Focus #1): unit-test `_handle_job_terminal` directly — build a `JobStatus(kind="keyword", state="done", generation_id=5, result={"videos": [...], ...})`, a session whose `generation_id == 6`, run the handler, assert `channel_map` is still empty.
  - `test_load_more_requires_scraper`: no scraper → 422 `no_more`; after a completed search (fake scraper `has_more=True`) → 200 with a new job_id.
  - `test_deep_scan_validation`: no channels → 422 `no_pending`; after a search, pending count == number of stub rows; workers=0 → 422.
  - `test_deep_scan_cookie_deleted_on_completion` (Review Focus #3): write a temp file, set `session.cookie_path`, submit deep scan (fake, instant) with `cookie_job_id` bound → after completion the file no longer exists and `/api/session.cookie_uploaded is False`.
  - `test_job_endpoint_owner_only` (Review Focus #2): two harness sessions A and B; A starts a search; B `GET /api/jobs/{A's job}` → 404; B `POST /api/jobs/{A's job}/cancel` → 404.
- [ ] **Step 2: Run** → FAIL (routes missing).
- [ ] **Step 3: Implement** the routes + handler in `web/server.py` per the interfaces.
- [ ] **Step 4: Run** → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 7 line.

---

### Task 8: Saved-session + watchlist endpoints

**Files:**
- Modify: `web/server.py`
- Test: `tests/test_session_endpoints.py`

**Interfaces:**
- Consumes: Tasks 6–7; `db.session_store` (`list_sessions`, `load_session`, `save_session`, `delete_session`), `db.watchlist` (`load_watchlist`, `save_to_watchlist`, `remove_from_watchlist`), `web.domain.dict_to_channel/channel_dto`.
- Produces (routes):
  - `GET /api/sessions` → `{"sessions": [{"id", "keyword", "mode", "scanned_at", "row_count"}]}`.
  - `GET /api/sessions/{session_id}` → `{"channels": [row dicts from load_session]}`; invalid id → 404 `{"code": "not_found"}`.
  - `POST /api/sessions/restore` body `{"session_id": int}` → busy (any active job) → 409 `{"code": "busy", "message": "Không thể restore khi đang có job chạy. Hãy chờ hoặc dừng job trước."}`; otherwise: `session.bump_generation()`; `session.channel_map = OrderedDict((row["channel_id"], dict_to_channel(row)) for row in load_session(id))`; `current_keyword = <saved session keyword>`; `current_scraper = None`; `current_scraper_keyword = None` → `{"ok": true}`. Unknown id → 404.
  - `POST /api/sessions/save` → no channels → 422 `{"code": "no_channels"}`; else `save_session(session.current_keyword, "Keyword Search", list(session.channel_map.values()))` → `{"session_id": <int>}`.
  - `DELETE /api/sessions/{session_id}` → `{"ok": true}` (delegating to `delete_session`; unknown id still ok).
  - `GET /api/watchlist` → `{"channels": [channel_dto(c) for c in load_watchlist()]}`.
  - `POST /api/watchlist` body `{"channel_id": str}` → channel not in `session.channel_map` → 422 `{"code": "validation", "message": "Channel ID chưa có trong kết quả hiện tại."}`; else `save_to_watchlist(info)` → `{"ok": true}`.
  - `DELETE /api/watchlist/{channel_id}` → `{"ok": true}`.

- [ ] **Step 1: Write the failing test** `tests/test_session_endpoints.py`: save→list→restore round-trip (seed a session via `POST /api/sessions/save` after injecting channels into the session state directly in the test, or via a fake keyword search; then restore into a SECOND session and assert channels restored, `current_scraper is None`, generation bumped); restore blocked while a fake job is busy (409); save with no channels → 422; watchlist add (existing channel → ok; unknown → 422 with the exact Vietnamese message), list, delete; saved-session delete.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the routes.
- [ ] **Step 4: Run** → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 8 line.

---

### Task 9: Export + cookie endpoints

**Files:**
- Modify: `web/server.py`
- Test: `tests/test_export_cookie_endpoints.py`

**Interfaces:**
- Consumes: Tasks 6–8; `web.domain.channel_frame`; `web.exports.csv_bytes/xlsx_bytes/html_bytes`; `config.UPLOAD_DIR`.
- Produces (routes):
  - `GET /api/export/csv` | `/xlsx` | `/html` → bytes from `channel_frame(session.channel_map)` through the matching `web.exports` function (done rows only; formula-sanitized — existing behavior); `Content-Disposition: attachment; filename="niche_analysis.<ext>"`; content types `text/csv; charset=utf-8`, `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `text/html; charset=utf-8`. Empty channel_map → still generates (headers only); no error.
  - `POST /api/cookies` multipart field `file`: must be a `.txt` filename, ≤ 1 MB, non-empty → else 422 `{"code": "validation", ...}` (Vietnamese messages: "Cookie phải là file TXT.", "Cookie tối đa 1 MB.", "Cookie rỗng."); save bytes to `UPLOAD_DIR / f"youtube-cookie-{uuid4().hex}.txt"`; if the session had a previous cookie file, delete it; set `cookie_path`/`cookie_digest` (sha256 of bytes), `cookie_job_id = None` → `{"uploaded": true}` — NEVER return the path or content.
  - `DELETE /api/cookies` → `session.clear_cookie()` → `{"ok": true}`.
  - Cookie auto-delete on terminal states is already wired in Task 7's handler (`cookie_job_id` match) — extend the same handler in this task for tool jobs only if needed (Task 10 does transcript/outlier binding).
  - Update the app-factory smoke: after registering this route, `create_app()` must still build (proves `python-multipart` is importable — FastAPI raises at route declaration otherwise). Add assertion to `tests/test_server_core.py::test_app_factory_builds` or here: constructing the app with `python-multipart` absent raises `RuntimeError` — simulate by asserting the route exists and `python_multipart` is importable (`importlib.util.find_spec("python_multipart") is not None`).

- [ ] **Step 1: Write the failing test** `tests/test_export_cookie_endpoints.py`:
  - `test_export_csv_sanitizes_formulas`: inject a channel named `"=HYPERLINK(\"http://evil\")"` into the session's channel_map (done status), GET `/api/export/csv` → body contains `'=HYPERLINK` (leading apostrophe) and NOT a raw `=HYPERLINK` cell; also GET xlsx/html → 200 with expected content types.
  - `test_cookie_upload_lifecycle`: upload a small TXT fixture → 200 `{"uploaded": true}`; exactly one `youtube-cookie-*.txt` exists in the temp `UPLOAD_DIR`; response body does NOT contain the path; `/api/session.cookie_uploaded is True`; uploading again replaces (old file gone, still one file); DELETE → file gone, `cookie_uploaded is False`.
  - `test_cookie_upload_validation`: non-txt name → 422; oversized (>1 MB) → 422; empty → 422.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the routes.
- [ ] **Step 4: Run** → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 9 line.

---

### Task 10: Tool endpoints (saturation, xray, monetization, transcript, outlier)

**Files:**
- Modify: `web/server.py` (extend `_handle_job_terminal` for tool jobs)
- Test: `tests/test_tool_endpoints.py`

**Interfaces:**
- Consumes: Tasks 6–9; `web.adapters` as module attributes (`adapters.run_saturation/run_xray/run_monetization/run_transcript/run_outlier`); `web.domain.repeated_keywords`; `web.exports.dataframe_xlsx_bytes`; `db.outlier_store` (`list_outlier_scans`, `load_outlier_scan`).
- Produces (routes; all submit with generation 0, store `session.tool_jobs[kind] = job_id`, busy → 409, validation → 422):
  - `POST /api/tools/saturation` `{target: str (non-empty), video_count: int = 5 (1..20), similarity: int = 50 (30..95)}` → `adapters.run_saturation(token, progress, target, video_count, similarity)`; result stored as-is in `session.tool_results["saturation"]`.
  - `POST /api/tools/xray` `{target: str (non-empty), video_count: int in {50,100,200} default 50, api_key: str = ""}` → job fn calls `adapters.run_xray(token, progress, target, video_count, api_key)` and returns ONLY `{"keyword_stats": r["keyword_stats"], "ai": r["ai"]}` (drop `videos`/`target`); the `api_key` value must never be written to session state, tool_results, logs, DB, or disk (it lives only in the job closure and the request body).
  - `POST /api/tools/monetization` `{target: str (non-empty)}` → `adapters.run_monetization(token, progress, target)`; result stored as returned (may contain an `error` key the UI displays).
  - `POST /api/tools/transcript` `{url: str (non-empty), mode: in {popular,latest,single}, content: in {all,long,shorts}, top_n: int = 10 (1..500), target_lang: in {orig,en,vi,ja,ko,zh,fr,es,de,ru}}` → job fn `adapters.run_transcript(token, progress, {"url": url, "mode": mode, "single_video": mode == "single", "content_filter": content, "top_n": top_n, "target_lang": target_lang}, session.cookie_path)`; when a cookie was passed, bind `session.cookie_job_id = job_id`. Terminal handler: move `zip_bytes` out of the JobStatus result into `session.tool_raw["transcript"] = {"bytes": ..., "filename": ...}` and store `{"files": [...], "filename": ...}` in `session.tool_results["transcript"]` (the frontend downloads via the dedicated route; `/api/session` never embeds bytes).
  - `GET /api/tools/transcript/download` → the stored ZIP (`application/zip`, `Content-Disposition` with the stored filename) or 404 `{"code": "no_result"}`.
  - `POST /api/tools/outlier` `{seeds: list[str] (at least one non-empty after strip), ratio: float = 3 (2..20), max_subscribers: int in {100000,500000,1000000,99999999} default 500000, language: in {all,vi,en,ja,ko}}` → job fn `adapters.run_outlier(token, progress, seeds_stripped, ratio, max_subscribers, language, session.cookie_path)`; bind cookie as above. Terminal handler stores `{"results": [<dict per OutlierVideo with keys video_id, title, channel_id, channel_name, subscriber_count, video_views, channel_avg_views, outlier_ratio, upload_date_text, video_url, channel_url, thumbnail_url>], "count": int, "repeated_keywords": repeated_keywords([titles])}` in `session.tool_results["outlier"]`.
  - `GET /api/outlier/history` → `{"scans": list_outlier_scans()}`; `GET /api/outlier/history/{scan_id}` → `{"videos": load_outlier_scan(id)}` (empty list for unknown id).
  - `GET /api/tools/outlier/export` → `dataframe_xlsx_bytes(pd.DataFrame(session.tool_results["outlier"]["results"]), "Outliers")` as `.xlsx` download, or 404 `{"code": "no_result"}`.

- [ ] **Step 1: Write the failing test** `tests/test_tool_endpoints.py` with fake adapters (instant results):
  - Validation: saturation `video_count=0` → 422; xray `video_count=150` → 422; transcript `top_n=0` → 422; outlier `seeds=["", "  "]` → 422; monetization empty target → 422.
  - `test_tool_results_round_trip`: run each tool (fakes), assert `/api/session.tools.<kind>.result` matches the stored shape; xray result has NO `videos` key.
  - `test_xray_key_never_persisted` (Review Focus #4): fake `run_xray` captures its `api_key` arg (assert it received `"SECRET-abc123"`), then assert the string `"SECRET-abc123"` appears NOWHERE in: `/api/session` JSON, `/api/jobs/{id}` JSON, the log buffer (`get_log_buffer().snapshot()` messages), and the temp data dir (walk files, no match).
  - `test_transcript_zip_download`: fake `run_transcript` returns `{"files": [{"name": "a.txt"}], "zip_bytes": b"PK\x03\x04fake", "filename": "youtube_transcripts.zip"}` → download route returns those bytes with `application/zip`; `/api/session` tools result has `files` but no bytes; before any run → 404.
  - `test_outlier_repeated_keywords_and_history`: fake results with titles repeating a phrase → stored `repeated_keywords` non-empty; `/api/outlier/history` lists the scan saved by the adapter fake (fake calls the real `save_outlier_scan` against the temp DB); `/api/tools/outlier/export` → 200 xlsx after a run, 404 before.
  - `test_outlier_cookie_binding`: cookie file + fake instant outlier job → file deleted after completion (extends Review Focus #3 to tools).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the routes + extend `_handle_job_terminal` (tool kinds: store result into `tool_results[kind]`, transcript byte-move, cookie cleanup for bound jobs).
- [ ] **Step 4: Run** → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 10 line.

---

### Task 11: SSE events + dashboard endpoints

**Files:**
- Modify: `web/server.py` (extend `_handle_job_terminal` to broadcast; add SSE route)
- Test: `tests/test_sse_dashboard.py`

**Interfaces:**
- Consumes: Tasks 1–10; `web.domain.job_dto`; `db.session_store.list_sessions`, `db.outlier_store.list_outlier_scans`, `db.blacklist_store.get_blacklist`.
- Produces (routes):
  - `GET /api/events` → `text/event-stream` with headers `Cache-Control: no-cache`, `X-Accel-Buffering: no`, `Connection: keep-alive`. On connect: `event: hello` with data `{"active_job": job_dto|None, "tool_jobs": {kind: job_dto|None}, "logs": [{"seq","timestamp","level","message"} — last up to 500 from the buffer], "last_seq": <max seq in buffer or 0>}`. Then stream: `event: status` (data = `job_dto` of the session's active job or the tool job that changed — published by `_handle_job_terminal` via `hub.publish_status(owner_session_id, dto)`), `event: log` (data = the log entry dict published through the Task 6 bridge), and a `: ping` comment line every 15 s. On disconnect: `hub.unsubscribe`. The generator must be an `async def` yielding SSE-formatted strings (`event: X\ndata: {...}\n\n`).
  - Broadcast wiring: in `_handle_job_terminal`, after updating session state, call `app.state.hub.publish_status(status.owner_session_id, job_dto_of_the_relevant_job)` (active job for keyword/deep_scan; the tool job for tool kinds). Keep it exception-safe.
  - `GET /api/dashboard` → `{"sessions": len(list_sessions(limit=1000)), "outlier_scans": len(list_outlier_scans(limit=1000)), "blacklist": len(get_blacklist())}`.

- [ ] **Step 1: Write the failing test** `tests/test_sse_dashboard.py`:
  - `test_sse_hello_and_log`: with `requests`, `session.get("/api/events", stream=True, timeout=10)`; read lines until an `event: hello` frame arrives (parse the `data:` JSON); assert `last_seq`/`logs` keys present; then trigger a log via a fake job run (or `log.info("sse-test")` directly in-process before connecting and assert the entry appears in hello logs); close the response.
  - `test_sse_status_on_completion`: fake blocking keyword job; open SSE in a thread; submit the job via API; release the fake; assert a `status` frame with the done JobDTO arrives for the owning session (timeout 10 s); a second session's SSE connection receives NO status frame for it.
  - `test_dashboard_counts`: seed one saved session + one outlier scan via DB helpers against the temp data dir; GET `/api/dashboard` → counts ≥ 1 each.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the SSE route + broadcast wiring + dashboard.
- [ ] **Step 4: Run** → PASS; full suite → PASS.
- [ ] **Step 5: Ledger** — append Task 11 line. Backend is now feature-complete; run the FULL suite one last time and note it in the ledger.

---

### Task 12: Frontend shell (theme, layout, API client, SSE store)

**Files:**
- Create: `frontend/index.html`, `frontend/css/theme.css`, `frontend/js/api.js`, `frontend/js/store.js`, `frontend/js/app.js`, `frontend/js/components/toast.js`, `frontend/js/components/modal.js`
- Test: syntax checks + served-asset checks + (if a browser tool is available) visual check.

**Interfaces:**
- Consumes: the full backend API (Tasks 6–11).
- Produces (contract the views in Tasks 13–14 build on):
  - `frontend/index.html`: `lang="vi"`, `<body class="app">`, `<div id="app">`, loads `/css/theme.css` and `<script type="module" src="/js/app.js"></script>`.
  - `frontend/css/theme.css`: CSS custom properties for EVERY token in spec §6.1 — `--bg:#08111F; --panel:#0D1728; --sidebar:#0B1525; --input:#101D31; --input-border:#24344E; --radius-input:10px; --border:#1C2940; --text:#E7EEF7; --muted:#8EA3BD; --accent:#F59E0B; --teal:#0EA5A4; --teal-bright:#2DD4BF; --orange:#C2410C; --orange-bright:#F97316; --stop:#3A1622; --stop-text:#FB7185; --table-bg:#091321; --table-alt:#0E1A2C; --table-head:#101D31; --log-bg:#050B14; --export:#14532D; --export-text:#22C55E; --report:#1D4ED8; --report-text:#60A5FA; --restore:#15304A; --restore-text:#38BDF8; --row-high:#113B4A; --row-high-text:#93F5E8; --row-med:#1A2944; --row-med-text:#C5D3E3; --row-inactive:#3B1820; --row-inactive-text:#FFC2CD`; base font `Segoe UI, system-ui, sans-serif` 13px; logs `Consolas, monospace`. Layout classes: `.tabbar`, `.topbar`, `.body` (grid: 300px sidebar | main), `.sidebar`, `.table-wrap`, `.logs`, `.bottombar`, `.modal-overlay`, `.toast`, `.warn-strip`; sidebar collapses behind a toggle below 1200px.
  - `frontend/js/api.js`: `fetchJson(path, {method, body} = {})` — JSON in/out, throws `ApiError {status, code, message}` from `{"error": {...}}` bodies; `openEvents({onHello, onStatus, onLog})` — `EventSource("/api/events")`, parses frames, returns a closer; auto-reconnect is EventSource's default.
  - `frontend/js/store.js`: `state = {bootstrap, session, logs: [], lastSeq: 0}`; `subscribe(fn)`/`emit()`; `async refreshSession()`; `applyHello(payload)`; `pushLog(entry)` (drop `seq <= lastSeq`); `pushStatus(dto)` (merge into `state.session.active_job`/`tools`, then `refreshSession()` when a terminal status arrives).
  - `frontend/js/app.js`: boot — `fetchJson("/api/bootstrap")` + `refreshSession()` + `openEvents(...)` wired to the store; render the tab bar with the 7 tabs (`📊 Dashboard`, `Trend Hunter`, `Standalone Saturation`, `Keyword X-Ray`, `Kiểm Tra Kiếm Tiền`, `Top Transcript Export`, `🎯 Outlier Hunter`); hash routing (`#dashboard`, `#trend`, `#saturation`, `#xray`, `#monetization`, `#transcript`, `#outlier`) switching views via a `VIEWS` registry (placeholder modules for Tasks 13–14 that render a titled panel); public warning strip (spec text, dismissible, remembered in `sessionStorage`); toast helper `toast(message, kind)` (bottom-right, auto-dismiss); modal helper `openModal({title, bodyNode, onClose})` (Esc/backdrop close).
  - XSS RULE (binding): every dynamic value is rendered via `textContent`/`createElement`; NEVER `innerHTML` with data (channel names, titles, logs, AI reports, error messages); external links only when the URL starts with `http://`/`https://`, with `target="_blank" rel="noopener noreferrer"`.

- [ ] **Step 1: Create** the files per the contract above. Views registry imports placeholder modules `frontend/js/views/dashboard.js` … `outlier.js` (each default-exports `{title, render(root, ctx)}` rendering a placeholder panel) so the shell boots before Tasks 13–14.
- [ ] **Step 2: Syntax-check** — Run `node --check frontend/js/api.js` (and each new .js file); Expected: no output, exit 0. (Node exists on this machine; if missing, skip with a ledger note.)
- [ ] **Step 3: Serve check** — run `python -m uvicorn web.server:app --host 127.0.0.1 --port 8501` in the background; `requests` GET `/` → 200 HTML containing `<div id="app">`; GET `/css/theme.css` → 200 containing `--bg`; GET `/js/app.js` → 200. Stop the server.
- [ ] **Step 4: Visual check (if a browser tool is available)** — open `http://127.0.0.1:8501`; Expected: dark navy UI, 7 tabs, amber warning strip, no console errors. Otherwise record in the ledger that the visual check is deferred to Task 15's live smoke.
- [ ] **Step 5: Ledger** — append Task 12 line.

---

### Task 13: Trend Hunter view (table, filters, logs, bottom bar, modals)

**Files:**
- Create: `frontend/js/views/trend_hunter.js`, `frontend/js/components/table.js`, `frontend/js/components/logs.js`
- Modify: `frontend/js/app.js` (wire the real view into the registry)
- Test: syntax checks + manual smoke checklist.

**Interfaces:**
- Consumes: Task 12 shell contract + Trend Hunter/session/watchlist/export/cookie endpoints (Tasks 7–9) + SSE (Task 11).
- Produces (behavior pinned by spec §6.1–6.2 item 2):
  - Top bar: app title + subtitle; keyword input with `<datalist>` fed by `session.keyword_history`; buttons `⭐ Watch List`, `Restore Session`, `Cookie`, `Stop`, `Start Scan`. `Start Scan` disabled while any job is busy; `Stop` enabled only while this session's keyword/deep-scan job runs; Stop calls `POST /api/jobs/{id}/cancel`.
  - Sidebar: SEARCH group — `Search Filters` (Duration select from bootstrap options, default `> 20 min (long)`; Upload Date, default `This year`), `Region and Language` (9 locales, default `Vietnam (vi)`), `Sort and Priority` (4 sorts, default `Relevance`); CHANNELS group — `Channel Filters`: Max Subscribers (default 500000, 0 = No limit), Min Spike Ratio (default 0, 0 = No filter), `Exclude channels with Shorts`, `Active only (< 30 days)`; `Apply Filters` + `Clear` buttons. Filters are CLIENT-SIDE only (port `filter_channel_frame` semantics to JS: falsy/0 = no filter; non-done rows always visible) and never affect exports.
  - Table (`components/table.js`): columns per `TABLE_COLUMNS` + Status: STT, Thumb (56×32 `<img loading="lazy">` with gradient placeholder on error), Channel, Video Title, Age (days), Subscribers, Total View, Avg View (Long), Spike Ratio, Niche Score (progress-bar cell 0–100), Has Shorts, Last Upload, Avg Length (min), View/Sub, Channel URL (link, new tab). Sticky header, horizontal scroll, alternating row bg. Header click sorts asc/desc (numeric for numeric columns; STT resets on re-sort). Row classes: done+inactive → `--row-inactive`; done+spike ≥ 1.5 → `--row-high`; done+spike ≥ 1.0 → `--row-med`; pending → muted placeholders + status `Chờ quét`; error → error text. Row `⋯` menu: `🔮 Phân Tích Keyword (X-Ray)` and `🔎 Thẩm định độ bão hòa ngách` — fill the respective tab's target input and switch tab.
  - Logs panel (`components/logs.js`): header `LOGS`, filter text input, `Clear` (client view only), lines `HH:MM:SS [LEVEL] message` colored by level (ERROR red-ish, SUCCESS teal, WARNING amber, INFO default), monospace, auto-scroll only when already at the bottom; fed from SSE log events + hello logs.
  - Bottom bar: progress bar + live message (from SSE status, no interaction needed); buttons: `Load More` (enabled when `session.has_more` and idle), `Deep Scan` (orange; shows pending count; workers `<select>` 1–4 default 2), `Save Session`, `Reset Sort`, `Export CSV`, `Export Excel`, `Export Report (HTML)` (exports disabled when no done rows; download via `window.location = "/api/export/<fmt>"`).
  - Modals: Watchlist Manager (search box, table of saved channels, add-by-channel-id input + button → `POST /api/watchlist`, per-row remove → `DELETE /api/watchlist/{id}`, count, close); Restore Session (rows `#id — keyword — scanned_at` + row count, `Restore` → `POST /api/sessions/restore`, `Delete` → `DELETE /api/sessions/{id}`, `Close`; Restore blocked with a toast while busy); Cookie popover (file input accepting `.txt`, upload → `POST /api/cookies`, remove → `DELETE /api/cookies`, status text only — never show path/content).
  - Live behavior: on SSE `status` terminal → `store.refreshSession()` → table/bottom bar re-render automatically (this replaces the old "bấm Reload" quirk).

- [ ] **Step 1: Implement** the files per the pinned behavior.
- [ ] **Step 2: Syntax-check** every new/modified JS file with `node --check`.
- [ ] **Step 3: Smoke** — start uvicorn locally; run through the checklist and record results in the ledger: (1) search `ai coding tools` → progress bar updates live without interaction; (2) table fills with thumbnails, row colors by spike; (3) sort by Spike Ratio desc; (4) filter Max Subscribers 100000 → rows hide, exports still full; (5) Save Session → appears in Restore modal → Restore works; (6) Export CSV downloads `niche_analysis.csv`; (7) Cookie upload → status shows uploaded → run deep scan on 1 channel → cookie auto-removed after job ends; (8) refresh the page mid-job → state and progress restore. If no browser automation is available, write the checklist results as "pending user verification" in the ledger.
- [ ] **Step 4: Ledger** — append Task 13 line.

---

### Task 14: Tool views (Dashboard + 5 tools)

**Files:**
- Create: `frontend/js/views/dashboard.js`, `saturation.js`, `xray.js`, `monetization.js`, `transcript.js`, `outlier.js`
- Modify: `frontend/js/app.js` (registry wiring)
- Test: syntax checks + manual smoke checklist.

**Interfaces:**
- Consumes: Task 12 shell + tool/dashboard endpoints (Tasks 10–11) + SSE.
- Produces (behavior pinned by spec §6.2 items 1, 3–7):
  - `dashboard.js`: title `📊 Dashboard & Thống Kê`; `Cập nhật` button re-fetches `GET /api/dashboard`; three stat cards — Trend Hunter (sessions, `#f39c12`), Outlier Scans (`#e84118`), Kênh Blacklist (`#718093`).
  - `saturation.js`: title `🎯 Thẩm Định Ngách Bão Hòa (Độc Lập)`; form: link input, VIDEO KT (1–20, default 5), NGƯỠNG (%) (30–95, default 50), `Thẩm Định` + `Dừng`; live status; result: category badge, saturation index, description, per-video competitor tables, inline CSS/SVG bar chart of competitor views (no chart library), `Download JSON` (client-side Blob of the stored result).
  - `xray.js`: target input; videos select 50/100/200; optional Gemini API key (`type="password"`, kept in JS memory only, `Clear key` button); `Run X-Ray`; results: Niche, niche potential, deep report rendered SAFELY (escape all text first, then minimal formatting: paragraphs, line breaks, bold, lists — never raw HTML), keyword stats table. Key input cleared when the job reaches a terminal state.
  - `monetization.js`: input (channel ID/handle/URL) + `Kiểm Tra`; result: profile header with avatar/banner when URLs present, status badge (`isMonetized`), stat cards for available fields (subscribers, totalViews, videoCount, monthlyRevenue, annualRevenue, viewsPerDay/Month, upload frequency, category, joinDate, country, language, tags, restrictions), collapsible raw JSON; `error` key → alert.
  - `transcript.js`: video/channel URL; mode select (popular/latest/single); content filter (all/long/shorts); count presets 10/20/50/Custom + custom number 1–500; language select (orig, en, vi, ja, ko, zh, fr, es, de, ru); `Export Transcript` + `Dừng`; result: `Download ZIP` (→ `GET /api/tools/transcript/download`) + files table.
  - `outlier.js`: title `🎯 Outlier Hunter — Săn Video Đột Biến`; seeds textarea (one URL/ID per line); ratio (2–20, default 3); max subscribers select (100K/500K/1M/No limit); language (all/vi/en/ja/ko); `Bắt Đầu Quét` + `Dừng` + `📥 Export Excel` (→ `GET /api/tools/outlier/export`) + `🕒 Lịch sử` (modal listing `GET /api/outlier/history`, load → table from `GET /api/outlier/history/{id}`); results table (video title, channel, subs, views, channel avg, outlier ratio, upload date, links, thumbnail) with per-row open-video and X-Ray handoff (prepare target + switch tab); repeated keywords table.
  - All views: busy state disables run buttons and enables `Dừng` (cancel via `/api/jobs/{id}/cancel`); results persist across tab switches and page reloads (from `session.tools[kind].result`).

- [ ] **Step 1: Implement** the six view modules per the pinned behavior.
- [ ] **Step 2: Syntax-check** every new/modified JS file with `node --check`.
- [ ] **Step 3: Smoke** — local uvicorn; checklist per tab (record in ledger): Dashboard counts render; Saturation run (fake or real) shows report + JSON download; X-Ray with a bogus key shows the upstream error as an alert, key input cleared after terminal; Monetization renders stat cards or error alert; Transcript run → ZIP downloads; Outlier run → table + repeated keywords + history modal + Excel export. Note any item pending user verification.
- [ ] **Step 4: Ledger** — append Task 14 line.

---

### Task 15: Deployment to Altare (new stack live, Streamlit still available as rollback)

**Files:**
- Modify: `requirements.txt`, `deploy/altare_bootstrap.py`, `Procfile`, `README.md`, `docs/ALTARE_DEPLOY.md`
- Test: live health + browser smoke.

**Interfaces:**
- Consumes: everything from Tasks 1–14.
- Produces: the new stack deployed at `http://sg-sgp11.altare.global:26074` with `/health`; rollback artifacts kept locally.

- [ ] **Step 1: requirements.txt** — add `fastapi>=0.115,<1.0`, `uvicorn>=0.30,<1.0`, `python-multipart>=0.0.9,<1.0`; KEEP `streamlit` for now (removed at cutover). Verify local resolution: `python -m pip install --dry-run -r requirements.txt` (or install into the local env) succeeds.
- [ ] **Step 2: deploy/altare_bootstrap.py** — changes: (a) unpack sentinel in `ensure_project()` becomes `os.path.join(PROJECT, "web", "server.py")` instead of `app.py`; (b) `DEPS_MARKER` stores the SHA-256 of `requirements.txt` and re-runs pip when the hash changes; (c) final exec becomes `python -m uvicorn web.server:app --host 0.0.0.0 --port <port> --proxy-headers --forwarded-allow-ips "*"` (port from `SERVER_PORT` or `PORT`, fallback 8501); (d) keep TMPDIR setup, backslash normalization, and the "root requirements.txt absent" rule.
- [ ] **Step 3: Procfile** — `web: python -m uvicorn web.server:app --host 0.0.0.0 --port $PORT` (documentation value; Altare ignores it).
- [ ] **Step 4: Local verification** — `python -m unittest discover -s tests -v` → all PASS; `python -m uvicorn web.server:app --host 127.0.0.1 --port 8501` → `/health` 200; GET `/` serves the SPA; browser spot-check of Trend Hunter + one tool (if browser tooling available).
- [ ] **Step 5: Backup for rollback** — copy the currently deployed artifacts (current deploy ZIP if kept locally, current `deploy/altare_bootstrap.py`) to `deploy/rollback-2026-12-20/` locally; note in `docs/ALTARE_DEPLOY.md`.
- [ ] **Step 6: Build clean ZIP** — from the project root, ZIP excluding: `data/`, `__pycache__/`, `*.pyc`, `.superpowers/`, `.streamlit/`, `deploy/rollback-*/`, any cookies/`.env`. Name it `youtube-niche-hunter-web.zip`.
- [ ] **Step 7: Upload + restart** — Altare Console → Files: upload the ZIP as `youtube-niche-hunter-web.zip` and `deploy/altare_bootstrap.py` as `app.py`; click Restart. (Use a browser tool if available; otherwise hand the exact steps to the user and wait.) First start reinstalls dependencies (hash changed) — allow ~1–2 min.
- [ ] **Step 8: Live verification** — `http://sg-sgp11.altare.global:26074/health` → `{"status": "ok"}`; GET `/` → SPA HTML; browser smoke: keyword search completes with live progress, one tool run, one export download. Update `docs/ALTARE_DEPLOY.md` (new health path `/health`, uvicorn exec, no manual-refresh note) and `README.md` (local run: `python -m uvicorn web.server:app --host 127.0.0.1 --port 8501`).
- [ ] **Step 9: Ledger** — append Task 15 line (include live smoke results; if smoke failed, roll back per ALTARE_DEPLOY and diagnose before proceeding).

---

### Task 16: Cutover cleanup (remove Streamlit)

**Files:**
- Delete: `app.py`, `web/pages/` (whole dir), `web/state.py`, `web/ui_common.py`, `.streamlit/` (whole dir), `tests/test_streamlit_regression.py`
- Modify: `requirements.txt` (remove `streamlit`), `README.md`, ledger
- Test: grep + full suite + redeploy.

- [ ] **Step 1: Verify no retained module imports Streamlit** — `grep -rn "import streamlit\|from streamlit" --include=*.py .` excluding deleted files → Expected: zero matches in the retained tree (`web/server.py`, `web/domain.py`, `web/sessions.py`, `web/events.py`, `web/jobs.py`, `web/logging.py`, `web/adapters.py`, `web/exports.py`, `web/saturation_cache.py`, `scrapers/`, `analysis/`, `api/`, `db/`, `utils/`, `models.py`, `config.py`, `tests/`).
- [ ] **Step 2: Delete** the files above; remove the `streamlit>=1.57.0` line from `requirements.txt`.
- [ ] **Step 3: Full verification** — `python -m unittest discover -s tests -v` → all PASS; `python -c "from web.server import create_app; create_app(); print('boot ok')"` → `boot ok`; uvicorn local run serves `/health` and the SPA.
- [ ] **Step 4: Redeploy** — rebuild the clean ZIP (same exclusions), upload + Restart on Altare; verify `/health` 200 and one live smoke (search + one tool).
- [ ] **Step 5: Docs + ledger** — update README/ALTARE_DEPLOY to state the Streamlit version is retired (rollback ZIP kept until the user confirms the new stack); append the final Task 16 ledger line with the full-suite result.

---

## Self-Review Notes (author)

- Spec coverage: §5.1 modules → Tasks 1–6; §5.2 sessions → Task 4 + Task 6 middleware; §5.3 job lifecycle/SSE → Tasks 2, 7, 11; §5.4 REST contract → Tasks 6–11 (bootstrap/session/events/cancel/export, keyword/load-more/deep-scan, sessions/watchlist, all five tools + outlier history/export + transcript download, dashboard, cookies); §6 UI → Tasks 12–14 (tokens, tabs, sidebar, table, logs, bottom bar, modals, toasts, safe markdown); §7 security → Tasks 4, 6, 9, 10 (cookie flags, same-origin, XSS rule, key non-persistence tests); §8 tests → per-task test files + Review Focus pins; §9 deploy/rollback → Tasks 15–16.
- Known intentional deviation recorded in the spec: multi-keyword accumulation (Task 7) and request-only Gemini key (Task 10).
- Task 3 keeps the Streamlit app working (regression test) so the anti-goal "don't leave the deployment broken" holds until Task 16.
