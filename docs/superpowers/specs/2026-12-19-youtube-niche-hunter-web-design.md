# YouTube Niche Hunter Web App Design

**Date:** 2026-12-19  
**Source project:** `D:\Antigravity\Tool youtube keyword search`  
**Target project:** `D:\Antigravity\Tool youtube keyword search-Web app`

## Intent

Turn YouTube Niche Hunter from a PyQt6 desktop application into a Streamlit web application that can run on Altare App Hosting. The web version is for searching YouTube by keyword, identifying channels, deep scanning channels, and exporting the results from a phone or browser.

The existing scraping and analysis rules are the source of truth. The port replaces the desktop presentation and worker plumbing while keeping the useful Python logic.

## Goals

- Run as a Streamlit app on Altare using `0.0.0.0:$PORT`.
- Keep all currently exposed tools except Home Feed and cookie refresher: Keyword Search, multi-keyword queueing, Load More, Deep Scan, channel filters, sorting, session history, watchlist, exports, Saturation, X-Ray, Monetization Checker, Transcript Exporter, and Outlier Hunter.
- Preserve existing output fields, calculations, and scraper behavior as much as practical.
- Show progress, errors, and logs in the browser while long operations run in background threads.
- Allow CSV, XLSX, and HTML reports to download directly from the browser.
- Keep SQLite session/watchlist data and saturation cache inside the web project data directory.
- Provide a GitHub deploy shape for Altare: `requirements.txt`, `Procfile`, `.gitignore`, and a clean entrypoint.

## Non-goals

- Home Feed mode.
- Cookie refresh dialog, Selenium cookie refresh, and automatic cookie login.
- Shipping or committing `www.youtube.com_cookies.txt`.
- Recreating desktop-only system tray notifications, Qt dialogs, keyboard shortcuts, or thumbnail preview windows.
- Making YouTube scraping reliable against every datacenter IP. The app will report upstream `403`, `429`, timeout, and empty-result errors clearly.
- Adding a new scraping API or changing the existing scoring formula.

## Anti-goals

- Do not silently change the analysis thresholds or column meanings to make the web port easier.
- Do not put API keys or YouTube cookies in source files or Git. The public app may accept an operator-uploaded cookie file for the current browser session only.
- Do not run multiple independent Streamlit worker processes that can race on the same SQLite database.
- Do not block the Streamlit request thread while a deep scan is running.

## Current constraints found in the source project

- `main.py` starts `QApplication`; the current entrypoint cannot run as an HTTP app.
- Most reusable scraper and analysis modules are Python, but several call sites import `ui.log_panel.log` lazily. The web project needs a small logging compatibility layer or direct logger injection so it does not import PyQt.
- Workers are `QThread` subclasses. The web project will replace them with `concurrent.futures` jobs and a process-local job registry.
- `config.py` points paths relative to the source project, so the web copy needs an explicit web data directory.
- The source `requirements.txt` contains a mixed-encoding `pytrends` line with null bytes. The web requirements file will be recreated as valid UTF-8 and will omit desktop-only packages unless a retained feature needs them.
- The source folder contains a real `www.youtube.com_cookies.txt`; it must not enter the new repository. The web app will accept an optional uploaded cookie file into a runtime-only temporary path, with no automatic login or refresh.
- Altare's current free team allocation is 4 GiB RAM, 125% CPU, 15 GiB disk, and one app slot. This is enough for Streamlit and the Python analysis stack, but not for multiple heavy concurrent scans.

## Approaches considered

### 1. Streamlit port — selected

Use one Streamlit app with browser controls and a process-local background job manager. Copy and adapt the existing Python scraper, analysis, database, and export code. Render results with `st.dataframe`, tabs, expanders, progress indicators, and download buttons.

This fits Altare's native Python/Streamlit detection and reuses the most code. It also gives a usable browser UI quickly. The trade-off is that Streamlit reruns the script, so job state must live outside the immediate page function and long-running jobs are only resilient to page reruns, not an app restart.

### 2. FastAPI plus HTML/JavaScript

Expose each operation as an HTTP job API and build a separate frontend. This would provide stronger control over job ownership, polling, and concurrent users, but requires a larger rewrite and a separate frontend build. It is not needed for a single user on the current Altare allocation.

### 3. Remote PyQt session

Run the desktop app inside an Altare workstation and access it remotely. This preserves the current UI but does not produce a normal web app, adds remote desktop/session constraints, and is a poor fit for phone use. It is rejected.

## Proposed web layout

```text
Sidebar
  Search options
  Channel filters
  Session / watchlist actions

Main area
  Trend Hunter
    keyword input + search controls
    progress and status
    result table with channel links
    Load More / Deep Scan / exports
  Analysis tools
    Saturation
    X-Ray
    Monetization
    Transcript Export
    Outlier Hunter
  Logs and current job status
```

Home Feed controls and Refresh Cookies controls are removed from the layout. The app is intentionally public, so the UI will warn that uploaded cookies and entered API keys are operator secrets and should only be used when the URL is not shared.

## Runtime and job design

The new project will have a small web-specific layer:

- `app.py`: Streamlit entrypoint and page composition.
- `web/jobs.py`: process-local job registry, background executors, status, progress, result, and error state.
- `web/adapters.py`: calls existing scraper/analysis functions without Qt signals.
- `web/logging.py`: thread-safe in-memory log buffer exposed to the page.
- `web/state.py`: session state conversion, current result set, selected channels, and active job ids.
- `web/exports.py`: CSV, XLSX, and HTML bytes for `st.download_button`.

The port will extract business logic currently embedded in Qt workers and widgets instead of importing those classes:

- saturation fetching, competitor search, scoring, and report assembly from `workers/saturation_worker.py`;
- X-Ray video fetching, local n-gram analysis, Gemini request, and JSON report parsing from `workers/xray_worker.py`;
- channel URL resolution from `ui/standalone_saturation.py`;
- monetization URL/handle/channel-id normalization from `ui/monetization_tab.py`;
- stub-row deduplication, trigger metadata preservation, session restore, and master result updates from `ui/main_window.py`;
- export column selection and HTML report generation from `ui/main_window.py`;
- Outlier seed scanning, history, repeated-keyword analysis, and export orchestration from `ui/outlier_tab.py`;
- transcript job output collection from `utils/transcript_exporter.py`.

The retained source modules will receive a non-Qt logging adapter. No web module will import `PyQt6`, `QThread`, `pyqtSignal`, or a desktop dialog.

Each job gets an id, an owner session id, an input generation id, and a status of `queued`, `running`, `cancelling`, `done`, `failed`, or `cancelled`. The registry and one executor are created once per app process and guarded by a lock. Submission and the one-top-level-job check are atomic. Streamlit reruns read immutable status snapshots and never call `st.*` or mutate `st.session_state` from worker threads.

When a job completes, its result is acknowledged once by the owning session. A generation id prevents an older job from overwriting a newer search or restored session. Completed jobs and logs have bounded retention; temporary transcript artifacts expire after download or a short TTL. A browser reload can reconnect to a still-running job only if its job id remains in session state; an app restart discards the process-local registry and the UI reports that the job was lost.

A stop request sets a cancellation event. The adapter stops scheduling new units and checks cancellation between network operations. Existing network calls may finish. The global busy slot remains occupied until the worker actually exits.

The first implementation uses one executor per app process with conservative concurrency. Deep Scan keeps a configurable worker count and defaults to 2 for Altare's 1.25-core allocation. Nested network pools are also capped. Only one top-level job runs at a time per app process, including Saturation, X-Ray, Transcript, Monetization, and Outlier jobs.

## Feature mapping

| Desktop behavior | Web behavior |
|---|---|
| Keyword Search | Keyword form with comma-separated keywords and the existing filters |
| Multi-keyword queue | One background job processes the queue in order |
| Load More | Button continues the existing keyword scraper pagination |
| Stub channel rows | Dataframe shows pending rows while deep scan progresses |
| Deep Scan | Background job updates channel results and progress |
| Channel filters | Sidebar controls filter the current master dataframe |
| Sort/reset sort | Dataframe sorting and a reset control |
| CSV/XLSX/HTML export | Browser download buttons |
| Session autosave/restore | SQLite backed sessions with explicit restore controls |
| Watchlist | Existing SQLite watchlist functions exposed in a web panel |
| Saturation | URL/channel input and report panel |
| X-Ray | URL/channel input, local keyword stats, optional Gemini key field |
| Monetization Checker | Existing scraper exposed as a web action |
| Transcript Exporter | URL/input form and downloadable output |
| Outlier Hunter | Bulk seed-channel input, ratio/subscriber/language controls, results table, history, XLSX export, repeated-keyword analysis, and X-Ray handoff |
| Home Feed | Removed |
| Cookie refresher | Removed |

### Parameters and defaults to preserve

| Feature | Web controls and defaults |
|---|---|
| Keyword Search | Duration, upload date, relevance/views/upload date/rating sort, nine existing region/language pairs |
| Channel filters | Max subscribers `500,000` default, minimum Spike Ratio `0`, exclude Shorts, active-only, clear/reset |
| Table filtering | Existing multi-column text/numeric filtering behavior where it can be represented by Streamlit controls |
| Deep Scan | Worker count default `2`, pending/error/done rows, selected/unscanned channel semantics |
| Saturation | Video count `1–20`, default `5`; similarity `30–95`, default `50`; channel ID, channel URL, or video URL |
| X-Ray | `50/100/200` videos, optional Gemini key, local keyword table, niche summary, detailed report |
| Transcript | Top/latest/single modes; all/long/Shorts; presets `10/20/50`; custom `1–500`; original or selected/custom language |
| Outlier | Multiple seed channels; ratio `2–20`, default `3`; subscriber threshold; language filter; history and XLSX export |

The source's 4K, CC, and Creative Commons controls are deliberately omitted because the current `build_search_params()` path does not encode them into the YouTube request.

### Result schemas

- **Master channel state:** canonical `channel_id → ChannelInfo` map with insertion order, trigger video fields, pending/error/done status, and scanned metrics.
- **Displayed table:** the existing `config.TABLE_COLUMNS`, plus a numeric Niche Score column and a status/error column needed by the browser.
- **Export:** the existing desktop export subset (`Channel`, `Channel URL`, `Subscribers`, `Age (days)`, `Total View`, `Spike Ratio`, `Has Shorts`, `Last Upload`, `Avg Length (min)`, `View/Sub`) for CSV/XLSX/HTML. Export uses all completed master results, matching the desktop behavior, rather than only the currently filtered view.
- **Pending/error rows:** keep visible with null metrics and an explanatory status; they are excluded from completed-result exports until scanned successfully.

## Data and secrets

- `www.youtube.com_cookies.txt` is excluded from the new project and Git. An optional cookie uploader writes to a job-scoped temporary file and deletes it when the job finishes or expires; there is no cookie refresh or login flow.
- Gemini keys and optional API settings are read from Streamlit secrets or Altare environment variables where available, with a password field fallback for a single session. Because the app is public, the UI will not claim that this is private hosting and will clear session-only entered values when the session is reset.
- `channels.db` and `data/sat_cache/` are runtime data. They are not committed as user state.
- Exports are generated in memory for download rather than relying on a persistent browser-facing file path.
- If a user chooses to keep a session on the host, SQLite writes remain on the app disk. A later deployment policy can add U3 storage; it is outside this port.
- No access-control layer is added in this release because the user selected a public app. The app must not expose preloaded cookies or committed secrets, and the deployment notes will state that anyone with the URL can spend any key entered into the UI and view data in that browser session.

## Deployment shape

The repository will contain:

- `app.py`
- adapted non-UI source modules under `scrapers/`, `analysis/`, `db/`, `api/`, `utils/`, and `web/`
- `requirements.txt` with valid UTF-8 and no PyQt/Selenium/Playwright unless a retained feature requires them
- `Procfile`:

  ```text
  web: streamlit run app.py --server.address 0.0.0.0 --server.port $PORT --server.headless true --browser.gatherUsageStats false
  ```

- `.gitignore` excluding secrets, cookies, runtime databases, caches, outputs, and Python artifacts
- deployment notes describing Altare variables and the expected first smoke test

## Verification

Verification will focus on the requested behavior without adding a broad test suite:

- launch the Streamlit app locally through the Altare-style `$PORT` command;
- open the page and confirm the Keyword Search form renders;
- run a small keyword search and confirm results appear;
- run a small Deep Scan and confirm progress/results update;
- generate each export format from a sample dataframe;
- confirm no Home Feed or cookie refresh controls remain;
- inspect the deploy files for secrets and the malformed requirements line.
- import the retained Python modules on Linux without importing PyQt6;
- verify duplicate job submission is rejected, Stop remains busy until the worker exits, and a stale generation cannot replace current results;
- verify Load More, session restore, SQLite writes, and one smoke path for each retained analysis tool;
- verify transcript outputs are zipped for browser download and temporary files are removed;
- verify the public-session warning and cookie upload cleanup behavior.

## Open implementation calls

- Use Streamlit's built-in rerun/polling pattern rather than adding a frontend framework.
- Keep the first web release single-user oriented; the app process registry is not a multi-tenant queue.
- Preserve the source output columns and calculations, while presenting them in browser-friendly tables. The table schema, internal channel schema, and export schema remain distinct: table columns follow `config.TABLE_COLUMNS`, exports follow the desktop export subset, and Niche Score is computed as a numeric web column rather than a Qt progress widget.
- Treat datacenter-IP failures as visible job errors and keep retry behavior from the existing scraper where available.
- Preserve the current final-keyword-only Load More behavior after a multi-keyword queue, because changing it would alter pagination semantics.
- Retain Outlier's existing seed-channel workflow; do not invent keyword-based discovery.
- Hide the source 4K, CC, and Creative Commons controls because the current scraper does not encode them into the request.
- Centralize all database and cache paths under the web project's data directory, including the watchlist path, and include the Saturation similarity threshold in its cache key.
- Convert transcript result files to a job-scoped ZIP download while preserving the original TXT file names and contents.
