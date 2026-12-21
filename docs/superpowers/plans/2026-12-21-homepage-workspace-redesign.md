# Workspace Homepage Redesign — Implementation Plan

- **Date:** 2026-12-21
- **Approved concept:** `.superpowers/brainstorm/21864-1797883500/content/home-options-v2.html`
- **Goal:** Make the Dashboard tab the workspace entry point from the approved concept: a branded app header, a hero welcome area, six research-tool cards, a featured downloader strip, real workspace counts, and a real "Tiếp tục công việc" list. Remove the horizontal tab bar; the header's "Trang chủ" button and the browser Back/Forward buttons handle navigation between the home and the existing tool views.
- **Non-goals:** No changes to search/downloader engines, no new backend workflow, no data migration, no FreeLLMAPI changes. All eight existing views (`trend`, `saturation`, `xray`, `monetization`, `transcript`, `outlier`, `download`) stay intact and keep their current controls.

## Architecture / interfaces

- `GET /api/dashboard` keeps `sessions`, `outlier_scans`, `blacklist` and adds:
  - `recent_sessions`: latest 5 rows from `list_sessions(limit=1000)` (`id`, `keyword`, `mode`, `scanned_at`, `row_count`).
  - `recent_outlier_scans`: latest 5 rows from `list_outlier_scans(limit=1000)` (`id`, `mode`, `seed_url`, `scanned_at`, `row_count`, `min_ratio`, `max_subs`).
- `frontend/js/views/dashboard.js` is the home view. It renders only DOM nodes via `textContent` / `createElement` helpers from `util.js`; it never uses `innerHTML` with data. It calls `ctx.switchTab("trend" | "outlier" | "xray" | "saturation" | "monetization" | "transcript" | "download")`.
- `frontend/js/handoff.js` gets:
  - `outlierScanId: null` — home recent scan → Outlier view loads `/api/outlier/history/{id}` and renders it.
  - `trendHistory: false` — home "Mở lịch sử" → Trend view opens its existing Restore Session modal.
  - `trendCookie: false` — home footer "Cookie & phiên" → Trend view opens its existing Cookie modal.
- `frontend/js/app.js` keeps hash routing (`#dashboard`, `#trend`, …) and all eight TABS. The tab bar is replaced by `.app-header` containing a brand mark, the "Trang chủ" navigation button, and a live session status. `ctx.setTopbar/setSidebar/setBottombar` stay unchanged for tool views.

## Tasks

### Task 1 — Backend: recent workspace data in `/api/dashboard`

**Files:**
- Modify: `tests/test_sse_dashboard.py`
- Modify: `web/server.py`

1. Extend `TestSseDashboard.test_dashboard_counts` (after the existing assertions) to assert `recent_sessions` and `recent_outlier_scans` exist, have at least the seeded session/scan, and carry the expected summary fields.
2. Run `python -m unittest tests.test_sse_dashboard.TestSseDashboard.test_dashboard_counts -v` — expected: FAIL with `KeyError`/missing recent lists.
3. In `web/server.py`, change the dashboard route to reuse the two `limit=1000` lists and return `recent_sessions: sessions[:5]`, `recent_outlier_scans: scans[:5]`.
4. Re-run the test — expected: PASS.
5. Run `python -m unittest discover -s tests -v` — expected: all PASS.

### Task 2 — App shell: header + home navigation, no tab bar

**Files:**
- Modify: `frontend/js/app.js`
- Modify: `frontend/css/theme.css`

1. In `renderShell`, remove creation of `.tabbar` and its buttons. Prepend `.app-header` with:
   - brand button (brand mark SVG + "YouTube Niche Hunter") → `ctx.switchTab("dashboard")`;
   - "Trang chủ" button → `ctx.switchTab("dashboard")`, `aria-current="page"` when active;
   - live status (`dot` + label) updated from session/tool jobs via `subscribe`.
2. Keep `TABS` unchanged in count/order; `activate` toggles `mainScroll.classList.toggle("home-active", tab.id === "dashboard")`, clears the view slots, and renders the selected view. No `tab.button` references remain.
3. Add header/dot/status styles and `.main-scroll.home-active { padding: 0; }` to `theme.css`; hide status text below the mobile breakpoint.
4. Header status logic: terminal/none → "Phiên làm việc đang hoạt động"; main search or any tool job in a non-terminal state → "Đang xử lý tác vụ…" with busy dot. Unhappy-path: missing session fields fall back to active text, never throw.

### Task 3 — Home view UI

**Files:**
- Modify: `frontend/js/views/dashboard.js`
- Modify: `frontend/css/theme.css`

1. Build the page inside `.home-view > .home-inner` using the approved mockup structure:
   - welcome row: eyebrow `WORKSPACE`, h1 "Bắt đầu nghiên cứu kênh YouTube", lead, quick-tip note;
   - section head "Công cụ nghiên cứu" + "Tất cả công cụ →" (focuses the first tool's open button);
   - `.home-grid` with six cards in this exact mapping: Trend Hunter → `trend`, Outlier Hunter → `outlier`, Keyword X-Ray → `xray`, Standalone Saturation → `saturation`, Kiểm Tra Kiếm Tiền → `monetization`, Transcript Export → `transcript`;
   - featured "Tải Video" strip → `download`;
   - lower grid: workspace stats card + continue-work card;
   - footer with functional "Hướng dẫn", "Cookie & phiên", "Trợ giúp" controls.
2. Cards use `<article>` + a real `<button class="open">`; clicking either the button or the card's non-interactive area opens the mapped tab. All labels are Vietnamese UI copy matching the mockup; all text through `textContent`.
3. Inline SVG icons are built with `createElementNS` and static path data only.
4. CSS keywords: `.home-view` max-width 1110px, 3-column card grid, featured strip, 1.25fr/.75fr lower grid, hover lift, visible focus outline, 900px and 600px responsive breakpoints, `prefers-reduced-motion` respected.
5. Add a quick-guide/help modal using `ctx.openModal` (no HTML string injection) for the footer "Hướng dẫn"/"Trợ giúp"; "Cookie & phiên" sets `handoff.trendCookie = true` and opens `trend`.

### Task 4 — Live workspace stats and continue-work items

**Files:**
- Modify: `frontend/js/views/dashboard.js`
- Modify: `frontend/js/handoff.js`
- Modify: `frontend/js/views/outlier.js`
- Modify: `frontend/js/views/trend_hunter.js`

1. `loadWorkspace()` calls `ctx.fetchJson("/api/dashboard")` and updates three stat values (`sessions`, `outlier_scans`, `blacklist`) formatted as 2-digit strings; on error shows an inline message and re-enables "Cập nhật ↻".
2. Build recent items from `recent_sessions` + `recent_outlier_scans`, sorted by `scanned_at` descending then id descending, limited to 3. Session item text: keyword (fallback "(không có từ khóa)"), row count, time. Outlier item text: "Quét Outlier #<id>", video count, ratio, time.
3. Empty data → mockup empty state ("Chọn một công cụ để bắt đầu phiên nghiên cứu mới."). Load error → inline retry message. No recent items while loading → short "Đang tải…".
4. Session action "Khôi phục": `POST /api/sessions/restore {session_id}`, `await ctx.refreshSession()`, toast success, `ctx.switchTab("trend")`; on error toast the API message and leave the home visible. Disable the button while pending.
5. Outlier action "Mở": set `handoff.outlierScanId = id` then `ctx.switchTab("outlier")`. In `outlier.js`, consume the handoff once at render: fetch `/api/outlier/history/{id}`, feed `videos` into the existing saved-scan result renderer (move `renderSavedScan` to module scope so both the modal and the handoff use it), toast on failure.
6. "Mở lịch sử →" sets `handoff.trendHistory = true` and opens `trend`; `trend_hunter.js` consumes it after initial setup by calling the existing `openRestoreModal(ctx)`. It also consumes `handoff.trendCookie` to call `openCookieModal(ctx)`.
7. Refresh button reloads stats + recent items. Home view's `render` returns a cleanup function that ignores late responses after the user navigates away.

### Task 5 — Verification

1. `node --check` every modified JS file.
2. `python -m unittest discover -s tests -v` — all PASS.
3. Boot a local server with an isolated test data dir and run a Playwright Chromium check:
   - home renders all 7 tool entry points + stats + empty continue state;
   - each card opens the right view (check a view-specific title/control), header "Trang chủ" returns home, and browser Back/Forward works;
   - a saved session + outlier scan show in the continue card; session restore opens Trend with restored rows; recent outlier opens Outlier with the saved rows;
   - header status switches to busy while a mocked job is active;
   - desktop 1440×1000 and mobile 390×844 have no horizontal overflow; save screenshots outside the repo.
4. Live deployment: commit + push to `main`, wait for GHCR workflow, `altr docker set yt-niche --image ghcr.io/thanhlong91/youtube-niche-hunter-web:sha-<fullsha>`, wait for `status=live`, then verify the live home HTML/JS and browser-render the home page (cards, stats, no 404s), all behind the existing merged deployment. Record results in the deploy docs.
5. Keep the existing smoke checklist items in mind and record any new findings; do not print the FreeLLMAPI API key.

## Risks / rollback

- Visual-only changes are gated by static JS serving; if the new home has a regression, redeploy the previous pinned image `sha-886fd078ced9cb451f2eb54f616fe6607b9dfac0` with `altr docker set` (no data change).
- Restoring a session while a job is busy returns 409; the home surfaces the server message and stays on the page.
- Old sessions/watchlist live only in the external backup; new `/data` remains untouched by this work.
