# YouTube Niche Hunter Web — Desktop-like Web UI (FastAPI + HTML/CSS/JS)

- Date: 2026-12-20
- Status: Builder-checked; pending user approval
- Decision: Approach **B** chosen by the user on 2026-12-20 (custom web frontend, near 1:1 desktop look, reuse existing Python engine).
- Builder check (2026-12-20): reviewer verified visual tokens and behaviors against both codebases; findings resolved (`python-multipart` pinned, bootstrap sentinel → `web/server.py`, X-Ray cookie note corrected, Outlier export endpoint added, SSE anti-buffering headers). User decisions: multi-keyword results accumulate (desktop behavior) and the X-Ray Gemini key is request-only (no server fallback).

## 1. Intent & why

The current Streamlit web app works and is deployed on Altare, but its look and flow differ from the
desktop PyQt6 app (`D:\Antigravity\Tool youtube keyword search`). The user wants the web version to
feel like the desktop app: navy dark theme, amber/teal accents, horizontal tab bar, top bar with
keyword input + Start/Stop, left filter sidebar, a results table with thumbnails and spike-based row
colors, a Logs panel and a bottom action bar. The user also found it odd that job status only updates
after a manual interaction ("Bấm Reload hoặc tương tác với app…").

Approach B replaces only the presentation layer: a FastAPI backend exposes the existing Python engine
(`web/adapters.py`, `web/jobs.py`, `web/logging.py`, `web/exports.py`, `web/saturation_cache.py`,
`scrapers/*`, `analysis/*`, `api/*`, `utils/*`, `db/*`) over a small JSON + SSE API, and a
dependency-free HTML/CSS/JS single-page app renders the desktop layout. Progress and logs update live.

## 2. Goals / Non-goals / Anti-goals

### Goals
- Visual parity with the desktop theme tokens in `ui/styles.py` (colors, radii, typography, tab bar,
  top bar, sidebar groups, table row colors, log panel, bottom bar, dialogs/modal style).
- Feature parity with the **current web app**: Keyword Search (multiple keywords, comma-separated),
  Load More, Deep Scan, channel filters, per-session results, Save/Restore session, Watchlist,
  CSV/XLSX/HTML exports, Saturation, X-Ray, Monetization, Transcript export, Outlier seed-channel
  scanning + history + repeated keywords + X-Ray handoff, optional session-scoped cookie upload,
  optional Gemini key for X-Ray only. One intentional deviation: multi-keyword search accumulates
  all keywords' channels (desktop behavior), fixing the current web app's last-keyword-only result.
- Desktop-like tab layout: `📊 Dashboard`, `Trend Hunter`, `Standalone Saturation`,
  `Keyword X-Ray`, `Kiểm Tra Kiếm Tiền`, `Top Transcript Export`, `🎯 Outlier Hunter`.
- Live UI: SSE pushes job progress/messages and log lines; table/results refresh automatically when a
  job finishes. No manual reload needed.
- Runs on the existing Altare free server (one process, `SERVER_PORT`/`PORT`, disk under `data/`).
- Keep the public warning about not entering API keys/cookies on a shared URL.

### Non-goals (explicitly out of scope for this change)
- Home Feed mode, YouTube login, automatic cookie refresh (removed from web on purpose).
- Desktop-only niceties not present in the current web app: keyword autocomplete from Google Suggest,
  per-column filter row above the table, channel performance graph dialog, two-channel compare,
  watchlist "rescan/assess", Outlier "Hunt keyword → Trend Hunter", Trending tab, system tray,
  thumbnail hover floating preview, QShortcut bindings (Ctrl+R/S/L are browser-reserved).
- User accounts/auth. The URL remains public.
- Mobile-first layout (desktop-first, usable down to ~1024px wide; table scrolls horizontally).
- Changing scraping logic, scraper filter encoding, DB schema, export formats, the "public YouTube WEB
  client" default, or the innerTube key policy.
- Features checkboxes (4K/CC/Creative Commons) are hidden: `build_search_params()` ignores `features`
  and including non-working controls would be misleading. No scraper change.

### Anti-goals
- Regressing any retained feature or the existing `tests/test_innertube_defaults.py` behavior.
- Persisting Gemini keys, cookie contents, or logging secrets anywhere (server logs, DB, browser
  storage, session snapshots).
- Leaving the deployment broken: the current Streamlit deploy stays working until the new UI passes
  the smoke checklist; old ZIP + bootstrap are kept for rollback.
- Touching the original desktop project (`D:\Antigravity\Tool youtube keyword search`).

## 3. Constraints

- Deployment: Altare direct Python server; template ignores custom startup command and always runs
  `/usr/local/bin/python /home/container/app.py`, then our bootstrap extracts the ZIP into `project/`,
  installs `requirements.txt` once, and `exec`s the app. Root `/home/container/requirements.txt` must
  stay absent so Altare's own pre-start pip step (tiny 100 MB `/tmp`) is skipped. Bootstrap must set
  `TMPDIR=/home/container/tmp` for pip. Python 3.14.10, 4 GiB RAM, 125% CPU, 15 GiB disk.
- New runtime dependencies: `fastapi`, explicit `uvicorn`, and `python-multipart` (FastAPI needs
  `python-multipart` at startup to declare the cookie-upload `UploadFile`/`Form` route; today it is
  only present as a transitive Streamlit dependency, so it must be pinned explicitly or the app
  fails to boot after `streamlit` is dropped at cutover). `httpx` stays `<0.24` because `innertube<3.0` requires it, so
  Starlette/FastAPI `TestClient` may be unusable; API tests use a real local uvicorn server with
  `requests` instead. Verify FastAPI resolves cleanly on Python 3.14 alongside existing pins.
- No Node.js build step at runtime. Frontend is vanilla ES modules + CSS checked into `frontend/`.
- Existing runtime data path `data/` (`YOUTUBE_NICHE_DATA_DIR` override) and existing SQLite schema
  remain. Runtime DB/caches/uploads/exports stay out of git.
- Public URL is plain HTTP (`http://sg-sgp11.altare.global:26074`); keep the existing warning and
  never persist secrets. Session cookie must be `HttpOnly; SameSite=Lax; Path=/` (add `Secure` only
  when the request is HTTPS).
- One process-wide top-level job at a time (existing `JobManager`, `max_workers=1`).

## 4. Approaches considered and decision

- **A — Streamlit reskin (~1 day, ~75–85% fidelity).** Cheapest; keeps current deployment. Rejected
  as the end state: Streamlit's widget/table model and rerun-driven updates keep it visibly different
  from desktop, and log/progress polling stays awkward.
- **B — Custom web frontend: FastAPI API + vanilla HTML/CSS/JS SPA, reuse engine (~2–4 days,
  ~95–100% fidelity). Chosen.** Near-identical look and behavior, live SSE updates, no Streamlit
  chrome. Trade-off: rebuild 7 tab views, dialogs and session handling, and re-verify everything.
- **C — Hybrid: Streamlit host + embedded custom HTML table/top bar (~1–2 days, ~85%).** Rejected:
  mixes two visual languages, brittle JS↔Streamlit bridge, other tool tabs stay non-desktop.

Why B wins: the Python logic is already separated from Streamlit (`web/adapters.py`, `web/jobs.py`,
`web/exports.py`, `db/*` are Streamlit-free). Only UI/session glue is Streamlit-bound, so replacing
the presentation layer is contained work with the biggest fidelity payoff and it removes the manual
refresh quirk.

## 5. Architecture

```
Browser SPA (frontend/index.html, css/theme.css, js modules; vanilla ES modules)
  │ fetch /api/* (JSON)                  │ EventSource /api/events (SSE: status + logs)
  ▼                                      ▼
FastAPI app  (web/server.py, uvicorn)
  ├─ SessionManager (web/sessions.py): in-memory per-browser SessionState keyed by yn_session cookie
  ├─ EventHub (web/events.py): thread-safe fan-out from JobManager + LogBuffer to SSE queues
  ├─ Pure domain helpers (web/domain.py): params, DTO/serializers, merge/filter/export-frame logic
  ├─ JobManager (web/jobs.py): one global job slot, ThreadPoolExecutor(1), retention 1h/64 jobs
  │     └─ adapters (web/adapters.py) → scrapers/*, analysis/*, api/*, utils/*
  ├─ DB stores (db/session_store.py, watchlist.py, outlier_store.py, blacklist_store.py)
  ├─ Exports (web/exports.py)
  └─ StaticFiles: frontend/ mounted at /
```

### 5.1 Code changes in existing modules
- `web/domain.py` (new, Streamlit-free): move/extract pure logic currently living in Streamlit pages:
  - from `web/pages/trend_hunter.py`: `build_search_params`, `_dict_to_channel` → `dict_to_channel`,
    channel merge helpers for keyword results and deep-scan results.
  - from `web/ui_common.py`: `channel_frame`, `filter_channel_frame`.
  - from `web/pages/analysis_tools.py`: `_repeated_keywords`.
  - DTO serializers for `ChannelInfo`, `OutlierVideo`, job status and tool results.
  During transition the Streamlit pages import these helpers (single source of truth); after cutover
  the Streamlit page modules are removed.
- `web/jobs.py` (additive): status listener hook, e.g. `add_listener(fn)`; listener invoked after every
  status update with a `JobStatus` snapshot. Existing API/behavior unchanged.
- `web/logging.py` (additive): add a monotonically increasing `seq` to `LogEntry` and a subscriber
  hook on `LogBuffer`. `seq` lets SSE clients de-duplicate.
- `web/server.py` (new): FastAPI app factory, routes, static mount, lifespan (cleanup task, uploads).
- `web/sessions.py` (new): `SessionState`, `SessionManager` (lock per session, TTL, cap, cookie).
- `web/events.py` (new): EventHub bridging worker threads → asyncio queues (`call_soon_threadsafe`).
- `frontend/` (new): SPA assets (see §6).
- `requirements.txt`: add `fastapi`, `uvicorn`, and `python-multipart`; at cutover remove
  `streamlit` (pandas stays). Verify the app still boots with `streamlit` uninstalled (the
  cookie-upload route requires `python-multipart` at startup).
- `deploy/altare_bootstrap.py`: exec `python -m uvicorn web.server:app --host 0.0.0.0 --port <SERVER_PORT>`
  with `--proxy-headers --forwarded-allow-ips "*"`; `.deps_installed` stores SHA-256 of
  `requirements.txt` and re-runs pip when it changes. Change the `ensure_project()` unpack sentinel
  from `project/app.py` to `project/web/server.py` (the Streamlit `app.py` is deleted at cutover and
  the old sentinel would re-extract the archive on every restart). Also update `Procfile` and docs/README.
- Keep `web/adapters.py`, `web/exports.py`, `web/saturation_cache.py`, `scrapers/*`, `analysis/*`,
  `api/*`, `utils/*`, `db/*`, `models.py`, `config.py` functionally unchanged.

### 5.2 Session model (replaces `st.session_state`)
- Cookie `yn_session` = random 32-byte hex id; `HttpOnly; SameSite=Lax; Path=/`; `Secure` when HTTPS;
  `Max-Age` ≈ the 8h TTL so a returning browser restores its session (builder's call).
  Missing/unknown cookie → new `SessionState` created and cookie set.
- `SessionState` fields: `session_id`, `generation_id` (int), `active_job_id`, `last_job_id`,
  `last_job_kind`, `current_keyword`, `current_scraper` (`KeywordScraper|None` for Load More),
  `channel_map` (`OrderedDict[channel_id, ChannelInfo]`), `cookie_path` (uploaded Netscape file or
  None), `cookie_job_id`, `tool_jobs: {kind: job_id}`, `tool_results: {kind: serialized dict|None}`,
  `tool_raw: {transcript: {bytes, filename}|None}`, `last_seen`.
- Manager: dict `session_id → SessionState`, per-session `RLock`, idle TTL 8 hours, max 200 sessions
  (evict oldest idle non-job-owning session, deleting its cookie file). Expiry cleanup runs in a
  FastAPI lifespan background task every 10 minutes and calls `config.cleanup_orphan_uploads()`.
- Generation guard (preserved): new keyword search, deep scan and restore bump generation and ignore
  stale job completions; restore is rejected with 409 while any job is busy (existing behavior).
- Tool views (`saturation`, `xray`, `monetization`, `transcript`, `outlier`) submit with
  generation 0 and keep their own `tool_jobs[kind]`; results stay available per session across tab
  switches and reloads.

### 5.3 Job lifecycle & SSE
- `JobManager.submit(kind, owner_session_id, generation_id, fn)` unchanged. Server marks
  `session.active_job_id` (keyword/deep_scan) or `session.tool_jobs[kind]` (tools) at submit.
- On any status update, JobManager listener → EventHub broadcasts `status` event to the **owner
  session's** subscribers only. On terminal state:
  - `keyword`/`deep_scan`: if `status.state == "done"` and `generation_id` matches the session's
    current generation, merge results into `session.channel_map` (keyword: add new channels as
    pending stubs with trigger video title/id/thumb — the job result carries **all keywords'**
    channels, deduplicated by channel_id; deep_scan: replace pending entries keeping
    trigger fields). Always clear `session.active_job_id`, set `last_job_id`, and after deep_scan
    completion auto-save the session (desktop behavior; wrap in try/except and log warning on
    failure).
  - `transcript`/`outlier` with a session cookie bound (`cookie_job_id == job_id`): delete the
    cookie file and clear session cookie fields (existing binding rule; Deep Scan's cookie cleanup is
    handled in the `keyword`/`deep_scan` bullet above. X-Ray never binds a cookie — §5.4's cookie
    section is authoritative).
  - tools: store serialized result in `session.tool_results[kind]` (transcript zip bytes kept in
    `tool_raw`).
  - Then broadcast `status` (terminal) so the frontend fetches fresh state.
- `JobManager.is_busy()` remains the single guard; second submissions return 409 with a message like
  “Đang có job khác chạy…”.
- SSE endpoint `GET /api/events` (text/event-stream, no buffering): on connect sends
  `event: hello` with `{active_job: JobDTO|null, logs: [{seq,timestamp,level,message}], last_seq}`;
  then streams `event: status` (JobDTO for the session's active/tool jobs), `event: log` (new log
  entries with `seq > last_seq`), and a `: ping` comment every 15s. Subscriber queues are removed on
  disconnect. Logs are process-wide (as today, single global `LogBuffer`), capped at 500 entries.
  The response sets `X-Accel-Buffering: no` and `Cache-Control: no-cache`; if the Altare proxy still
  buffers the stream, short polling of `/api/session` + the active job DTO is the documented
  contingency.
- `GET /api/jobs/{job_id}` returns the JobDTO only if the job belongs to the calling session.

### 5.4 REST API (draft contract)

All JSON unless noted. Errors: HTTP 4xx/5xx with `{"error": {"code": "...", "message": "..."}}`.
State-changing requests enforce same-origin: if an `Origin` header is present it must match the
request host; no permissive CORS.

**System / session**
- `GET /health` → `{"status": "ok"}` (no cookie required).
- `GET /api/bootstrap` → `{keyword_options: {duration[], upload_date[], sort_by[], locales[]},
  app: {version}, public_warning}` (option labels mirror desktop sidebar; defaults: duration `long`,
  upload_date `year`, sort `relevance`, locale `Vietnam (vi)`).
- `GET /api/session` → full snapshot: `{generation_id, current_keyword, has_more, keyword_history[],
  active_job: JobDTO|null, last_job: JobDTO|null, channels: ChannelDTO[], cookie_uploaded: bool,
  tools: {kind: {job: JobDTO|null, result: object|null}}, tool_jobs...}`. Transcript result omits zip
  bytes and exposes `filename` + `files`.
- `GET /api/events` → SSE (see §5.3).
- `POST /api/jobs/{job_id}/cancel` → `{ok: true}` (owner only).
- `GET /api/export/{csv|xlsx|html}` → file download built from `channel_frame(session.channel_map)`
  through `web.exports` (done rows only, spreadsheet-formula sanitized; filename `niche_analysis.{ext}`).

**Trend Hunter**
- `POST /api/keyword/search` `{keywords, duration, upload_date, sort_by, locale}` → `{job_id}`.
  Validates non-empty keyword; splits by comma; adds keyword history; bumps generation; clears
  `channel_map`, `current_scraper`, `current_keyword = last keyword`; one job loops
  `run_keyword_search` per keyword (progress scaled) and **accumulates every keyword's results**
  into the job result (desktop behavior — user decision 2026-12-20; this intentionally fixes the
  current web app's last-keyword-only behavior), final keyword owns Load More (existing web
  semantics).
- `POST /api/keyword/load-more` `{}` → `{job_id}`; requires `session.current_scraper` with
  `has_more` (else 409/422) and idle manager; runs `run_keyword_search(..., scraper=scraper, params={})`
  without bumping generation.
- `POST /api/deep-scan` `{workers: 1..4}` → `{job_id}`; pending channels = `channel_map` entries with
  `scan_status != "done"`; error 422 if none; bumps generation; passes `session.cookie_path` if set.
- Sessions: `GET /api/sessions` (list), `GET /api/sessions/{id}` (rows),
  `POST /api/sessions/restore` `{session_id}` (409 if busy; maps rows with `dict_to_channel`; sets
  `channel_map`, `current_keyword`; clears `current_scraper`; bumps generation),
  `POST /api/sessions/save` (needs ≥1 channel; `save_session(current_keyword, "Keyword Search",
  channel_map.values())`), `DELETE /api/sessions/{id}` (allow, mirrors desktop restore dialog).
- Watchlist: `GET /api/watchlist` (list of ChannelDTO), `POST /api/watchlist` `{channel_id}` (must be
  in `session.channel_map`, else 422 with the existing Vietnamese message), `DELETE
  /api/watchlist/{channel_id}`.

**Tools** (each returns `{job_id}`; one global busy guard; validation mirrors Streamlit forms)
- `POST /api/tools/saturation` `{target, video_count 1..20, similarity 30..95}` → `run_saturation`.
  Result: the report dict (`category`, `saturation_index`, `description`, `videos[]`, counts…).
- `POST /api/tools/xray` `{target, video_count 50|100|200, api_key?}` → `run_xray`. `api_key` is used
  for this request only: never stored in session, DB, logs or disk; the UI clears the input when the
  job reaches a terminal state. There is **no server-side `GEMINI_API_KEY` fallback** (user decision
  2026-12-20; the 2026-12-19 spec's env-var fallback is intentionally dropped — do not re-add it for
  parity). Serialized result: `{keyword_stats, ai}` (raw `videos` omitted).
- `POST /api/tools/monetization` `{target}` → `run_monetization`. Result: dict as returned (may contain
  `error` key which the UI shows as an alert).
- `POST /api/tools/transcript` `{url, mode: popular|latest|single, content: all|long|shorts, top_n
  1..500, target_lang}` → `run_transcript` with session cookie; result `{files[], filename}`;
  `GET /api/tools/transcript/download` → the ZIP (`application/zip`) or 404.
- `POST /api/tools/outlier` `{seeds: string[] (non-empty lines), ratio 2..20, max_subscribers, language}`
  → `run_outlier` with session cookie; result `{results: [OutlierVideo dicts], count,
  repeated_keywords: [{keyword, videos}]}` (repeated keywords computed via `_repeated_keywords`).
  `GET /api/outlier/history` → list; `GET /api/outlier/history/{id}` → rows;
  `GET /api/tools/outlier/export` → XLSX bytes of the current session's outlier result (reuses
  `web.exports.dataframe_xlsx_bytes`; 404 when no result is stored).
- `GET /api/dashboard` → `{sessions: len(list_sessions()), outlier_scans:
  len(list_outlier_scans()), blacklist: len(get_blacklist())}` (mirrors desktop Dashboard cards).
- Cookies: `POST /api/cookies` (multipart `file`, TXT, ≤1 MB) → save to existing
  `data/uploads/youtube-cookie-<rand>.txt` (replace & delete previous session file), bind to session,
  return `{uploaded: true}` (never return the path/content); `DELETE /api/cookies` → delete and
  clear. Cookie files are deleted on session expiry/eviction and on terminal state of a cookie-bound
  job (Deep Scan, Transcript, Outlier, when submitted with `cookie_job_id`).

**DTO notes**
- `ChannelDTO`: camel/snake keys mirroring `ChannelInfo.to_dict()`/`TABLE_COLUMNS` (channel_id,
  channel_name, channel_url, subscriber_count, total_videos, total_view, avg_view_recent10,
  avg_view_long, first_video_date, last_video_date, avg_video_length_min, has_shorts, spike_ratio,
  view_per_sub, channel_age_days, is_active, scan_status, error_message, trigger_video_title,
  trigger_video_id, trigger_video_thumb, niche_score). `niche_score` computed with
  `compute_niche_score` only for done rows (null otherwise), as today.
- `JobDTO`: `{job_id, kind, state, progress, message, error}` (`state` ∈ queued/running/cancelling/
  done/failed/cancelled).

## 6. UI specification

### 6.1 Visual system
- Tokens from `ui/styles.py`: bg `#08111F`; panels/top bar/bottom bar `#0D1728`; sidebar `#0B1525`;
  inputs `#101D31` border `#24344E` radius 10px; borders `#1C2940`; text `#E7EEF7`; muted `#8EA3BD`;
  section labels & active tab underline `#F59E0B`; primary teal `#0EA5A4`/`#2DD4BF`; deep-scan orange
  `#C2410C`/`#F97316`; stop `#3A1622`/`#FB7185`; table bg `#091321`/alt `#0E1A2C`, header `#101D31`;
  log bg `#050B14`; export Excel `#14532D`/`#22C55E`; report `#1D4ED8`/`#60A5FA`; restore
  `#15304A`/`#38BDF8`; row highlight high `#113B4A` (text `#93F5E8`), medium `#1A2944` (text
  `#C5D3E3`), inactive `#3B1820` (text `#FFC2CD`). Font stack Segoe UI/system-ui, base 13px,
  monospace Consolas for logs. Desktop app geometry as reference (tabs, top bar, 300px sidebar, table,
  log panel, bottom bar).
- Layout (Trend Hunter): tab bar; top bar (title+subtitle, keyword input, Watch List, Restore Session,
  Cookie upload button, Stop, Start Scan); body = 300px filter sidebar | main column (table, Logs
  panel, bottom bar). Sidebar collapses behind a toggle below 1200px. Table has sticky header,
  horizontal scroll, 56×32 thumbnails with lazy loading and gradient placeholder fallback.
- Public warning strip (amber, dismissible per tab session, same text as today) stays visible at the
  top of content on every tab until dismissed.
- Toasts bottom-right for success/error (replacement for QMessageBox); modal overlay styled with
  `#0D1728`, border `#1C2940`, radius 14px, close on Esc/backdrop.
- Markdown for X-Ray `deep_report`: escape all text first, then apply minimal safe formatting
  (paragraphs, line breaks, bold, lists) — never inject raw HTML.

### 6.2 Tabs
1. **📊 Dashboard** — title “📊 Dashboard & Thống Kê”, Cập nhật button, three stat cards: Trend Hunter
   (số phiên lưu), Outlier Scans, Kênh Blacklist (colors #f39c12, #e84118, #718093 like
   `dashboard_tab.py`).
2. **Trend Hunter (n)** — as in §6.1; count in tab label updates with filtered/all channels.
   - Top bar: keyword input with history `<datalist>` (last 15 from the existing global keyword
     history, `get_keyword_history`); no mode selector
     (Home Feed removed). `Start Scan` disabled while any job busy; `Stop` enabled while this
     session's keyword/deep-scan job is active. `⭐ Watch List` and `Restore Session` open modals.
     `Cookie` button opens a small popover/sheet with optional upload + remove (current cookie
     state, no cookie content/path shown).
   - Sidebar groups (desktop wording): SEARCH → “Search Filters” (Duration, Upload Date), “Region and
     Language” (Location), “Sort and Priority” (Sort By); CHANNELS → “Channel Filters” (Max
     Subscribers default 500,000 with 0 = No limit; Min Spike Ratio default 0 with 0 = No filter;
     Exclude channels with Shorts; Active only (< 30 days)); Apply Filters + Clear buttons. Channel
     filters apply immediately (client-side) and Clear resets them; they are view-only and do not
     change exports.
   - Table columns (from `TABLE_COLUMNS` + Status): STT, Thumb, Channel, Video Title, Age (days),
     Subscribers, Total View, Avg View (Long), Spike Ratio, Niche Score, Has Shorts, Last Upload,
     Avg Length (min), View/Sub, Channel URL. Click column header sorts (asc/desc), numeric columns
     sort numerically; Reset Sort in bottom bar. Row colors: scanned & inactive → inactive; scanned &
     spike ≥ 1.5 → high; scanned & spike ≥ 1.0 → medium; else default; pending rows show placeholders
     and a “Chờ quét” status; failed rows show error text. Channel URL opens in a new tab
     (`target=_blank rel=noopener`). Row action menu (⋯): “🔮 Phân Tích Keyword (X-Ray)” (fills X-Ray
     tab target + switches tab), “🔎 Thẩm định độ bão hòa ngách” (fills Saturation tab target +
     switches tab).
   - Logs panel: header `LOGS`, filter input, Clear (clears the client view only), monospace lines
     colored by level, auto-scroll when at bottom.
   - Bottom bar: progress bar + live status message; buttons: Load More (enabled when `has_more` and
     idle), Deep Scan (orange; pending count; workers select 1–4, default 2), Save Session, Reset
     Sort, Export CSV, Export Excel, Export Report (HTML). Exports disabled when no scanned channels;
     progress/status update from SSE.
   - Modals: Watchlist Manager (search box, table of saved channels, add-by-channel-id input + button,
     remove action per row, count, close), Restore Session (list `#id — keyword — scanned_at` + row
     count, Restore, Delete, Close; disabled/blocked while busy).
3. **Standalone Saturation** — title “🎯 Thẩm Định Ngách Bão Hòa (Độc Lập)”; form: link input, VIDEO
   KT (1–20, default 5), NGƯỠNG (%) (30–95, default 50), Thẩm Định + Dừng buttons; live status;
   result report (category badge, saturation index, description, per-video competitor table, inline
   bar chart of competitor views — CSS/SVG, no chart library), Download JSON button (current web
   format).
4. **Keyword X-Ray** — target URL/ID input, videos select 50/100/200, optional Gemini API key
   (password input, not persisted, “Clear key” clears input), Run X-Ray; results: Niche, niche
   potential, safe-rendered deep report, keyword stats table.
5. **Kiểm Tra Kiếm Tiền** — input (channel ID/handle/URL) + Kiểm Tra button; result: profile header
   with avatar/banner if URLs present, status badge (`isMonetized`), stat cards for available fields
   (subscribers, totalViews, videoCount, monthlyRevenue, annualRevenue, viewsPerDay/Month, upload
   frequency, category, joinDate, country, language, tags, restrictions), plus collapsible raw JSON;
   error dict → alert.
6. **Top Transcript Export** — video or channel URL, mode (popular/latest/single), content filter
   (all/long/shorts), count preset (10/20/50/Custom) + custom number 1–500, language select (orig,
   en, vi, ja, ko, zh, fr, es, de, ru), Export Transcript + Dừng; result: Download ZIP button and
   files table.
7. **🎯 Outlier Hunter** — title “🎯 Outlier Hunter — Săn Video Đột Biến”; seed channels textarea (one
   URL/ID per line), ratio (2–20, default 3), max subscribers (100K/500K/1M/No limit), language
   (all/vi/en/ja/ko); buttons Bắt Đầu Quét + Dừng + 📥 Export Excel + 🕒 Lịch sử (opens history
   modal); live status; results table from OutlierVideo fields (video title, channel, subs, views,
   channel avg, outlier ratio, upload date, links, thumbnail) with per-row open-video, X-Ray handoff
   (prepare + switch to X-Ray tab), repeated keywords table; history modal lists saved scans + load.

## 7. Security & privacy
- No secrets committed; no Gemini key in server state/logs/DB; key only in JS memory and in the
  X-Ray request body, input cleared on terminal job. Public warning remains.
- Cookies stored only under `data/uploads/` with random names; never returned by API; deleted on
  replace, explicit remove, session expiry/eviction, cookie-bound job completion, and orphan sweep.
- XSS: render all dynamic text via `textContent`/DOM APIs; no `innerHTML` for channel names, titles,
  logs, AI report, or API errors; URL fields restricted to http(s) and opened with `noopener`.
- CSRF/same-origin: `SameSite=Lax` cookie + Origin check on POST/DELETE; no wildcard CORS.
- Input validation on every endpoint (ranges mirror client + existing validation); upload size capped.
- Error surfaces: upstream YouTube 403/429 etc. appear as `failed` job state + error toast, not 500.

## 8. Testing & verification
- Automated (stdlib `unittest`, run with `python -m unittest discover -s tests -v`; keep existing
  `tests/test_innertube_defaults.py` passing):
  - API tests against a real local uvicorn thread on an ephemeral port using `requests` (avoid
    TestClient/httpx version conflict), with a temp `YOUTUBE_NICHE_DATA_DIR` and monkeypatched
    adapters so no network is touched: session cookie issuance, `/api/session`, busy 409, keyword
    submit/merge/generation guard, deep scan pending selection, export bytes + sanitization, session
    save/restore/delete, watchlist add/remove, cookie upload + auto-delete on job end, tool
    validation + serialization (saturation/xray/monetization/transcript zip download/outlier +
    repeated keywords), dashboard counts, X-Ray key not persisted anywhere in session snapshot,
    SSE hello/status/log smoke, same-origin check.
  - Pure unit tests for `web/domain.py` (params, merges, filters, serializers).
  - App-factory smoke test: constructing the FastAPI app fails loudly if `python-multipart` is
    missing (FastAPI raises at route-declaration time for `UploadFile` routes).
- Manual smoke on the running app (local uvicorn, then Altare): visual check of all 7 tabs against
  desktop; live log/progress updates without interaction; Keyword Search (real keyword, expect
  channels), Deep Scan 1–2 channels, sort/filter, save/restore, watchlist, exports, all five tools,
  cookie upload/remove; refresh mid-job reconnects and shows current status; no console errors; check
  layout at 1280px and 1536px widths.
- Local run command for docs: `python -m uvicorn web.server:app --host 127.0.0.1 --port 8501`.

## 9. Deployment, migration & rollback
1. Build and test the new stack locally alongside the existing Streamlit files (no behaviour change
   for current deploy).
2. Update `requirements.txt` (add fastapi/uvicorn; drop streamlit at cutover), `Procfile`,
   `deploy/altare_bootstrap.py` (uvicorn exec + requirements hash marker), README and
   `docs/ALTARE_DEPLOY.md`.
3. Rebuild the clean deployment ZIP (exclude `data/`, caches, uploads, DB, secrets), upload it to
   Altare as `youtube-niche-hunter-web.zip` and upload the new bootstrap as `app.py`; Restart.
   First start reinstalls dependencies because the requirements hash changed (TMPDIR set to
   `/home/container/tmp`). Verify `http://sg-sgp11.altare.global:26074/health` and browser smoke.
4. Rollback: keep the previous Streamlit ZIP and previous bootstrap (e.g. local backup) to re-upload
   and Restart if the new app fails smoke.
5. Cutover cleanup: delete Streamlit-only files (`app.py` Streamlit entry, `web/pages/`,
   `web/state.py`, `web/ui_common.py`) and remove `streamlit` from requirements (the unpack sentinel
   already points at `web/server.py` from step 2, so removing `app.py` does not trigger re-extraction;
   verify the app still boots without `streamlit` — `python-multipart` must be installed). Update
   README, `.superpowers` ledger, and redeploy once more. `web/adapters.py`, `web/exports.py`,
   `web/saturation_cache.py` stay.

## 10. Success criteria
- User reviews the running web app and agrees it looks/feels like the desktop app (palette, tabs,
  top bar, sidebar, table with thumbnails + row colors, logs, bottom bar, dialogs).
- All retained features work end-to-end in the browser; job progress/logs/results update without
  manual refresh; restart/reconnect restores current session state and job status.
- Cookie/API-key handling stays safe; no secrets persisted; public warning present.
- `python -m unittest discover -s tests -v` passes; Altare free deployment is healthy and smoke-tested.

## 11. Calls made by the agent (builder need not ask)
- Vanilla JS + CSS, no framework/bundler; SSE for live updates; FastAPI + uvicorn.
- In-memory sessions via HttpOnly cookie, 8h TTL, 200-session cap; server-side result merging with
  generation guard; auto-save after deep scan + explicit Save Session button.
- Cookie uploader is a shared session-scoped popover in the Trend Hunter top bar (replaces desktop
  Refresh Cookies / duplicated uploaders); transcript/outlier have no separate uploaders.
- Exports use all done channels (not the filtered view), matching current web behavior.
- Features checkboxes and mode selector are omitted (scraper ignores features; Home Feed excluded).
- Clear logs clears the client view only; dashboard mirrors desktop's 3 counters; `/health` is the
  new health path; bootstrap reinstalls when requirements hash changes.
- Tests use live local socket + `requests`, not Starlette TestClient.
- `python-multipart` is pinned explicitly in requirements (FastAPI needs it at startup for the
  cookie-upload route; today it rides in only as a transitive Streamlit dependency).
- The bootstrap unpack sentinel moves from `project/app.py` to `project/web/server.py` at cutover,
  so deleting the Streamlit `app.py` does not re-extract the archive on restart.
- X-Ray never binds a cookie; §5.4's cookie-bound list (Deep Scan, Transcript, Outlier) is
  authoritative.
- Outlier Excel export reuses the existing XLSX helper in `web/exports.py`.
- SSE sets `X-Accel-Buffering: no`; short polling is the fallback if the proxy buffers.
- `yn_session` carries `Max-Age` ≈ 8h so reconnects restore the session.

## 12. Left to the builder
- Module/file split inside `frontend/js/`, exact DOM structure, CSS spacing fine-tuning, icon
  choices (inline SVG/emoji per desktop labels), empty/loading/disabled state visuals, toast wording,
  test fixture details, and the exact shape of internal helper functions — as long as the contracts,
  behaviors, and visual tokens in this document hold.
