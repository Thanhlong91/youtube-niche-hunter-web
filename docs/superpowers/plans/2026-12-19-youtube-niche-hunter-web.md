# YouTube Niche Hunter Web App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Streamlit web port of YouTube Niche Hunter in `D:\Antigravity\Tool youtube keyword search-Web app`, removing Home Feed and cookie refresh while preserving the remaining desktop tools and analysis behavior.

**Architecture:** The new project copies the reusable Python scraper, analysis, database, and export logic into a PyQt-free layout. A web adapter layer turns each long operation into a process-local background job with immutable status snapshots; Streamlit renders forms, tables, progress, and browser downloads from those snapshots.

**Tech Stack:** Python 3.12+, Streamlit latest available in the deploy environment, pandas, yt-dlp, requests, curl-cffi, openpyxl, thefuzz, youtube transcript/export dependencies, SQLite, `concurrent.futures`.

**Spec:** `docs/superpowers/specs/2026-12-19-youtube-niche-hunter-web-design.md`

## Global Constraints

- Home Feed mode and cookie refresher are excluded.
- The app is public; never commit API keys or cookies, and show a warning before accepting session secrets.
- Cookie upload is optional, session-only, and must be deleted after the job or artifact TTL.
- No retained web module may import PyQt6, QThread, pyqtSignal, or a desktop dialog.
- Only one top-level job may run per app process; the busy slot remains occupied until cancellation actually exits.
- Deep Scan defaults to 2 workers for Altare's 125% CPU allocation.
- Use Streamlit native widgets, forms, fragments, `st.session_state`, and `st.dataframe`; do not use deprecated `use_container_width` or legacy custom components.
- Use `$PORT` and bind Streamlit to `0.0.0.0`.
- Keep table, internal, and export schemas distinct; exports use the existing desktop export subset.
- Do not add a broad test suite or install dependencies solely for tests; verification uses focused local smoke checks and source/import checks.

## Review Focus

- A rerun must not duplicate work, duplicate autosaves, or let a stale job overwrite a newer search. Verification: submit a job, rerun/poll repeatedly, then confirm one result generation and one session save.
- A stopped job may have one network request in flight but must keep the busy slot until the worker exits. Verification: stop a job and confirm the UI reaches `cancelled` only after the future completes.
- A public app must not expose committed secrets or persist uploaded cookies. Verification: inspect Git files, upload a cookie fixture, finish a job, and confirm the temporary file is removed.
- A multi-keyword search must preserve the current final-keyword-only Load More behavior. Verification: queue two keywords, finish the search, click Load More, and confirm the active scraper is the last keyword's scraper.
- Transcript output must download all generated files without exposing server paths. Verification: run the transcript adapter on a fixture result directory and confirm a ZIP contains the original TXT names and contents.

---

## File Map

### New project files

- `app.py` — Streamlit entrypoint, app initialization, global sidebar, current page routing.
- `web/jobs.py` — thread-safe job registry, one top-level slot, cancellation, bounded retention, status snapshots.
- `web/adapters.py` — PyQt-free adapters for keyword, deep scan, saturation, X-Ray, monetization, transcript, and Outlier operations.
- `web/state.py` — session-state initialization, result generation, channel map, pagination state, and idempotent completion acknowledgement.
- `web/logging.py` — thread-safe log buffer and source-compatible log facade.
- `web/exports.py` — CSV/XLSX/HTML byte generation and transcript ZIP packaging.
- `web/ui_common.py` — table schema, formatting, filters, progress/status, and secret/cookie helpers.
- `web/pages/trend_hunter.py` — keyword search, Load More, Deep Scan, filters, watchlist/session controls, and exports.
- `web/pages/analysis_tools.py` — Saturation, X-Ray, Monetization, Transcript, and Outlier views.
- `scrapers/`, `analysis/`, `db/`, `api/`, `utils/`, `models.py`, `config.py` — adapted source modules without desktop imports.
- `data/.gitkeep` — runtime data root placeholder.
- `.streamlit/config.toml` — server/theme settings that are safe to commit.
- `requirements.txt` — clean UTF-8 deploy dependencies.
- `Procfile` — Altare start command.
- `.gitignore` — secrets, cookies, SQLite sidecars, caches, outputs, and Python artifacts.
- `README.md` — local and Altare deployment instructions, known YouTube/IP limitations.

### Intentionally excluded from the new project

- `main.py` and the full PyQt `ui/` tree.
- Home Feed worker/scraper.
- Cookie refresher and its Selenium/Qt dialog.
- Desktop startup-time `pip install --upgrade yt-dlp` logic.
- The source `www.youtube.com_cookies.txt`, `channels.db`, and existing runtime cache files.

---

### Task 1: Create the PyQt-free project foundation

**Files:**
- Create: `config.py`, `models.py`, `scrapers/`, `analysis/`, `db/`, `api/`, `utils/`
- Create: `web/__init__.py`, `web/logging.py`, `web/state.py`, `data/.gitkeep`
- Create: `.gitignore`, `requirements.txt`, `.streamlit/config.toml`, `Procfile`, `README.md`

**Interfaces:**
- `config.DATA_DIR: Path`, `config.DB_PATH: Path`, `config.SAT_CACHE_DIR: Path`, and `config.COOKIE_PATH: Path` are the only runtime paths.
- `web.logging.get_log_buffer() -> LogBuffer` returns a thread-safe bounded buffer.
- `web.state.init_session_state() -> None` initializes all web keys without importing Streamlit in business modules.

- [ ] Copy the reusable source modules and remove Home Feed, cookie refresher, and desktop-only files.
- [ ] Replace all hard-coded source-relative database/cache paths with the centralized web data paths, including the independent watchlist path.
- [ ] Replace lazy `ui.log_panel.log` imports with the web logging facade or an injected logger.
- [ ] Recreate `requirements.txt` as valid UTF-8; omit PyQt6, Selenium, Playwright, and dormant `pytrends` unless a retained adapter proves it needs them.
- [ ] Add `.gitignore` entries for `*.env`, `.streamlit/secrets.toml`, `*.cookies.txt`, `data/*.db*`, `data/sat_cache/`, `data/uploads/`, `data/artifacts/`, `outputs/`, `__pycache__/`, and `.pytest_cache/`.
- [ ] Add the Altare `Procfile` with `--server.address 0.0.0.0 --server.port $PORT --server.headless true --browser.gatherUsageStats false`.
- [ ] Run an import scan that imports all retained modules on the local Python interpreter and fails if a retained module imports `PyQt6`.

**Verification:**

Run `python -c "import config, models; import scrapers.keyword_scraper, analysis.deep_analyzer, db.session_store"` from the new project. Expected: exit 0 without a Qt import error. Run a repository search for `PyQt6` under retained directories. Expected: no matches.

---

### Task 2: Implement the background job contract

**Files:**
- Create: `web/jobs.py`
- Modify: `web/logging.py`, `web/state.py`

**Interfaces:**
- `JobStatus` contains `job_id`, `owner_session_id`, `generation_id`, `kind`, `state`, `progress`, `message`, `result`, `error`, `created_at`, `updated_at`, and `finished_at`.
- `JobManager.submit(kind: str, owner_session_id: str, generation_id: int, fn: Callable[[CancellationToken, Callable[[int,str],None]], Any]) -> str` atomically rejects a second top-level job and returns a job id.
- `JobManager.snapshot(job_id: str) -> JobStatus | None` returns an immutable copy suitable for Streamlit rendering.
- `JobManager.cancel(job_id: str) -> bool` changes state to `cancelling` and signals the token.
- `JobManager.acknowledge(job_id: str, session_id: str, generation_id: int) -> Any | None` returns a result once and refuses stale ownership/generation.

- [ ] Create the singleton manager through a cached resource or module-level process singleton, with a lock around submission, status transitions, and bounded cleanup.
- [ ] Ensure worker threads only update job snapshots/logs and never call Streamlit APIs or mutate `st.session_state`.
- [ ] Implement cooperative cancellation checks and keep the global slot occupied until the worker future has exited.
- [ ] Add bounded retention for completed jobs/logs and expiry for abandoned artifacts.
- [ ] Add generation checks so an old job cannot replace a newer search or restored session.
- [ ] Add a small status renderer using `st.status`/progress values and a timed `st.fragment` poll where supported.

**Verification:**

Run a small in-process script that submits one job, rejects a second, polls snapshots, cancels it, and confirms the final state is `cancelled` only after the worker returns. Submit a newer generation and confirm an older completion is not acknowledged.

---

### Task 3: Adapt the retained analysis operations

**Files:**
- Create/modify: `web/adapters.py`
- Modify: adapted `scrapers/`, `analysis/`, `api/`, `utils/`

**Interfaces:**
- `run_keyword_search(token, progress, keyword, params, scraper=None) -> KeywordBatchResult`
- `run_deep_scan(token, progress, channels, max_workers=2) -> DeepScanResult`
- `run_saturation(token, progress, target, video_count=5, similarity_threshold=50) -> dict`
- `run_xray(token, progress, target, video_count, api_key="") -> dict`
- `run_monetization(token, progress, target) -> dict`
- `run_transcript(token, progress, options, cookie_path=None) -> TranscriptArtifact`
- `run_outlier(token, progress, seed_channels, ratio=3, max_subscribers=40, language="") -> OutlierResult`

- [ ] Extract saturation, X-Ray, monetization normalization, Outlier seed scanning, and transcript output collection from Qt classes into plain functions.
- [ ] Pass cancellation checks between network calls and units; accurately allow in-flight requests to finish.
- [ ] Preserve existing formulas and defaults; cap Deep Scan default at 2 workers and retain the desktop final-keyword-only pagination behavior.
- [ ] Make the Saturation cache key include channel, video count, and similarity threshold.
- [ ] Keep the existing optional cookie behavior for Deep Scan, Transcript, and Outlier using a job-scoped temporary file only.
- [ ] Return structured results, not server-local output paths; transcript results must include a job-specific ZIP artifact.
- [ ] Distinguish empty success, partial failure, and upstream `403`/`429`/timeout errors in returned status.

**Verification:**

Run adapters against mocked/fixed inputs where network calls are not required. Confirm the returned shapes contain channel ids, pending/error/done statuses, saturation threshold, X-Ray report fields, and transcript ZIP bytes. Run the existing scraper import path with no cookie file and confirm anonymous features fail visibly rather than silently becoming a successful empty job.

---

### Task 4: Build the Trend Hunter page

**Files:**
- Create: `web/pages/trend_hunter.py`
- Modify: `web/ui_common.py`, `web/state.py`, `app.py`

**Interfaces:**
- `render_trend_hunter() -> None`
- `build_search_params(form_values: Mapping[str, Any]) -> dict`
- `filter_channel_frame(frame: pd.DataFrame, filters: Mapping[str, Any]) -> pd.DataFrame`
- `channel_frame(channel_map: Mapping[str, ChannelInfo]) -> pd.DataFrame`

- [ ] Create a form for comma-separated keywords, duration, upload date, sort, locale, and the existing supported search controls; omit 4K/CC/Creative Commons.
- [ ] Submit a keyword job with a new generation id, display status/logs, and merge stub rows and deep-scan results by channel id while preserving trigger metadata.
- [ ] Add Load More that reuses the last keyword scraper and cannot run concurrently with another job.
- [ ] Add sidebar filters: max subscribers `500,000`, min Spike Ratio `0`, exclude Shorts, active-only, clear/reset.
- [ ] Render a numeric browser table with links, status/error, Niche Score, and stable insertion order; keep pending/error rows visible.
- [ ] Add Deep Scan selection semantics for unscanned rows and a worker count default of 2.
- [ ] Add session restore, watchlist view/delete/rescan actions, and CSV/XLSX/HTML download buttons.
- [ ] Render the public-app warning and optional session cookie uploader without retaining cookie contents in `st.session_state` after job completion.

**Verification:**

Start the page with a local `$PORT`, open it in a browser, confirm Home Feed and Refresh Cookies are absent, submit a small keyword, confirm the results table and filters render, click Load More, and export all three report formats.

---

### Task 5: Build the analysis tools page

**Files:**
- Create: `web/pages/analysis_tools.py`
- Modify: `web/ui_common.py`, `web/exports.py`, `app.py`

**Interfaces:**
- `render_analysis_tools() -> None`
- `render_saturation_tool() -> None`
- `render_xray_tool() -> None`
- `render_monetization_tool() -> None`
- `render_transcript_tool() -> None`
- `render_outlier_tool() -> None`

- [ ] Implement Saturation controls for channel/video URL, video count 1–20 default 5, and similarity 30–95 default 50; render report/history/chart/export where the source exposes them.
- [ ] Implement X-Ray controls for 50/100/200 videos, optional session Gemini key, local keyword stats, niche summary, and detailed report.
- [ ] Implement Monetization URL/handle/channel-id input and results.
- [ ] Implement Transcript top/latest/single modes, all/long/Shorts, 10/20/50/custom 1–500, original/selected/custom language, and ZIP browser download.
- [ ] Implement Outlier bulk seed-channel input, ratio 2–20 default 3, subscriber threshold, language filter, history, XLSX export, repeated-keyword analysis, and X-Ray handoff.
- [ ] Use the same one-job manager and generation rules as Trend Hunter.

**Verification:**

Open each tool section and confirm its controls match the preserved defaults. Run a fixture/mocked operation for each adapter, verify visible error states for missing inputs/upstream failures, and verify transcript ZIP download and Outlier XLSX export.

---

### Task 6: Finalize Altare deployment and clean handoff

**Files:**
- Modify: `README.md`, `.streamlit/config.toml`, `requirements.txt`, `Procfile`, `.gitignore`
- Create: `docs/ALTARE_DEPLOY.md`

**Interfaces:**
- `app.py` must launch with the Procfile and use `PORT`.
- Deployment documentation must state that the app is public and that cookies/API keys entered in a public session are operator secrets.

- [ ] Pin or minimum-specify the latest compatible Streamlit release and all retained runtime dependencies.
- [ ] Confirm no PyQt/Selenium/Playwright packages remain unless a retained feature explicitly needs them.
- [ ] Add the Altare health/start command, expected URL, resource assumptions, and first smoke checklist.
- [ ] Document optional cookie upload, no automatic login/refresh, datacenter-IP limitations, and session/database persistence limits.
- [ ] Run a clean local launch using `python -m streamlit run app.py --server.address 0.0.0.0 --server.port <port> --server.headless true`.
- [ ] Inspect the final tree for cookie files, `.env` files, API keys, SQLite sidecars, and malformed dependency encoding.

**Verification:**

The app starts on a non-default port, responds to the Streamlit health endpoint, renders the main page, and the deployment tree contains no source cookie or secret file. The final report must distinguish local smoke success from an unverified live Altare deploy.

---

## Execution Notes

- Implement tasks in order because Tasks 2 and 3 define the interfaces used by both UI pages.
- Keep the source desktop project untouched. The target project is the only implementation workspace.
- Do not commit or upload the source cookie file, existing SQLite database, or cached results.
- If an existing retained feature cannot be made PyQt-free without changing its output, stop at that feature boundary and report the limitation rather than silently dropping it.
