# Combined Docker App: YouTube Niche Hunter + FreeLLMAPI

> Status: **deployed 2026-12-21.** The combined app is live on Altare in the
> single free Docker App slot. Use this guide for the architecture, operations,
> custom provider setup and rollback details.

Live URLs:

- YouTube Niche Hunter: <https://yt-niche.go.altare.global>
- FreeLLMAPI dashboard/API: <https://yt-niche-llm.go.altare.global>
- Image: `ghcr.io/thanhlong91/youtube-niche-hunter-web:sha-92b6e176c3cdfb3b59c44c4ace330529665bf208`
- Altare location: `cz-prg` (Prague); data folder: `/data`

## What this image contains

One image (`Dockerfile`) runs three processes under `supervisord`:

| Process | Runs as | Listens on | Publicly reachable? |
| --- | --- | --- | --- |
| Caddy reverse proxy | `app` (uid 10001) | `$PORT` (default `8080`) | Yes, the only Altare app port |
| YouTube Niche Hunter (`web.server:app`, FastAPI + static SPA) | `app` | `127.0.0.1:8501` | Only through Caddy |
| FreeLLMAPI `v0.16.80` (unmodified upstream build) | `app` | `127.0.0.1:3001` | Only through Caddy |

The entrypoint starts as root only long enough to generate/read the encryption
key and chown `/data` to `app`; supervisord then drops privileges with
`user=app` for all three programs.

Caddy picks the backend from the public hostname. Altare's edge replaces
`Host` with its internal origin address and preserves the public name in
`X-Forwarded-Host`; Caddy matches that forwarded header and direct local
`Host` so production and local compose use the same routing rules:

- `$LLM_HOST` or `$LLM_HOST_ALT` -> FreeLLMAPI (dashboard `/`, admin API `/api/*`,
  OpenAI-compatible API `/v1/*`, `/v1beta/*`). For Altare-forwarded requests
  Caddy also rewrites `Host` to the public hostname and sets
  `X-Forwarded-Proto: https`, so FreeLLMAPI sees the real HTTPS public origin
  (secure-context headers, Secure cookies, OIDC redirects, Host allow-list).
- Anything else -> YouTube Niche Hunter (SPA, `/api/*`, `/health`, SSE jobs,
  video downloader). For Altare-forwarded requests Caddy rewrites `Host` and
  `X-Forwarded-Host` to the public hostname and sets
  `X-Forwarded-Proto: https`, so the app's same-origin guard accepts the
  browser's public `Origin` and session cookies are marked `Secure`. Direct
  local requests keep `Host` and the incoming scheme.

Host-based routing avoids the `/api/*` collision between the two apps: both
services keep their own paths unchanged and no FreeLLMAPI source code is
modified. Custom OpenAI-compatible providers use FreeLLMAPI's built-in
`customProviders` support, so they do not depend on catalog sync.

### Frontend cache busting

Altare's edge caches `.css`/`.js` by exact URL (24 hours without a query
string, 4 hours with one), including across an image redeploy. If a deploy kept
the old `/css/theme.css` or `/js/app.js` URL, the browser could pair new HTML
with an old stylesheet or module graph.

The Docker build therefore runs `deploy/combined/version_frontend.py` on a copy
of `frontend/` and installs only the versioned copy. It computes one 12-hex
SHA-256 prefix over all frontend source files and appends `?v=<version>` to:

- local `href`/`src` asset URLs in HTML, and
- every relative ES module import (`from`, bare `import`, dynamic `import()`)
  in JavaScript.

The version is global, so changing any frontend file changes every asset URL
and refreshes the whole module graph at once. Source files in git remain
unversioned for local development, and `tests/test_frontend_asset_versioning.py`
checks that every reference is versioned and resolves. Never remove the query
string manually or overwrite a previously cached plain asset URL in place.

## Files

| File | Purpose |
| --- | --- |
| `Dockerfile` | Multi-stage image: Node 24 builds FreeLLMAPI from the pinned tag `v0.16.80` (commit `0e1bfea…`) and prunes production deps; Python 3.12 runtime adds the YouTube app, Node binary, Caddy and supervisor. |
| `.dockerignore` | Keeps data, caches, `.env`, tests, docs and old deploy folders out of the build context. |
| `deploy/combined/entrypoint.sh` | Creates `/data` subfolders, generates/loads the FreeLLMAPI encryption key, normalises `LLM_HOST`/`LLM_HOST_ALT`, chowns `/data` to `app`, exports env, starts `supervisord`. |
| `deploy/combined/supervisord.conf` | Starts Caddy, FreeLLMAPI (`PORT=3001 HOST=127.0.0.1`) and uvicorn (`127.0.0.1:8501`) as the unprivileged `app` user. |
| `deploy/combined/Caddyfile` | Host/forwarded-host routing, unbuffered SSE, rewrites `Host`/`X-Forwarded-Host` + `X-Forwarded-Proto: https` for Altare-forwarded requests (FreeLLMAPI and YouTube). |
| `deploy/combined/healthcheck.mjs` | `HEALTHCHECK`: checks YouTube `/health` and FreeLLMAPI `/api/ping` both directly and through Altare's `Host` + `X-Forwarded-Host` path, including `LLM_HOST_ALT` when set. |
| `deploy/combined/version_frontend.py` | Build step: copies `frontend/` into the image with `?v=<content hash>` on HTML asset URLs and relative JS module imports so edge caches refresh on every frontend change. |
| `deploy/combined/freellmapi.config.example.json` | Example `FREEAPI_CONFIG_JSON` with admin, two custom OpenAI-compatible providers and routing. |
| `deploy/combined/docker-compose.yml` | Local test only. |
| `.github/workflows/publish-image.yml` | Builds and pushes `linux/amd64` to GHCR on `main`, tags `v*`, or manual dispatch. |
| `docs/superpowers/specs/2026-12-21-combined-altare-docker-design.md` | Design rationale, cutover, rollback and verification plan. |

## Environment variables

All are optional except `LLM_HOST` (and the FreeLLMAPI admin choice below).
Altare stores variables encrypted; names cannot start with `ALTARE`, and all
variables together are limited to 200 entries / 32 KB.

| Variable | Default | Notes |
| --- | --- | --- |
| `LLM_HOST` | `llm.invalid` (warning; FreeLLMAPI unreachable) | Hostname that routes to FreeLLMAPI, e.g. `yt-llm.go.altare.global`. A scheme/path/port/trailing dot is tolerated and stripped. |
| `LLM_HOST_ALT` | `llm-alt.invalid` | Optional second hostname for FreeLLMAPI. |
| `ENCRYPTION_KEY` | auto-generated | 64 hex characters. If unset, the entrypoint creates `/data/freellmapi/.encryption-key` on first boot and reuses it. If you set it, set it **before** first boot and keep it; changing it makes stored provider keys unreadable. |
| `FREEAPI_CONFIG_JSON` | unset | Declarative FreeLLMAPI startup config (see below). Recommended on Altare because Docker Apps have no file upload API for `/data`. |
| `FREEAPI_CONFIG_PATH` | unset | Alternative config file path (useful locally with a mounted volume). |
| `ALLOWED_HOSTS` | unset (guard off) | Optional comma-separated Host allow-list for FreeLLMAPI; set to `$LLM_HOST` (+ `,$LLM_HOST_ALT` if used) to reject other Host headers. Caddy rewrites the upstream `Host` to the public hostname for Altare-forwarded requests, and FreeLLMAPI still allows its built-in loopback hosts (`127.0.0.1`, `localhost`) used by the YouTube app's internal calls. |
| `FREEAPI_BLOCK_PRIVATE_PROVIDER_URLS` | unset | Optional `true` to block custom provider URLs pointing at private/loopback networks. |
| `TRUST_PROXY` | `1` | Set by the entrypoint; Caddy is the single local proxy hop. |
| `PORT` | `8080` | Must match the Altare app port and the Caddy listen port. Leave both at `8080` unless you change them together. |
| `YOUTUBE_NICHE_DATA_DIR` | `/data/youtube` | YouTube SQLite sessions/watchlist/cache/cookies/download temp. |
| `FREEAPI_DB_PATH` | `/data/freellmapi/freeapi.db` | FreeLLMAPI SQLite database. |
| `YOUTUBE_LLM_BASE_URL` | `http://127.0.0.1:3001/v1` | Internal loopback base URL exported for optional use; not a public endpoint. |

The image also sets `FREELLMAPI_INSTALL_METHOD=docker` (upstream behaviour) and
`NODE_ENV=production`, and displays `FREELLMAPI_COMMIT_SHA` on the dashboard.

The FreeLLMAPI unified API key is **not** part of this image. Never put it in
frontend files or public YouTube app assets. Only the loopback service sees
provider keys and the FreeLLMAPI database.

## 1. Local test (optional, needs Docker)

```powershell
cd deploy/combined
docker compose up --build
```

- <http://localhost:8080> -> YouTube Niche Hunter
- <http://llm.localhost:8080> -> FreeLLMAPI dashboard, <http://llm.localhost:8080/api/ping>
- `docker compose exec combined node /usr/local/bin/healthcheck.mjs`

Quick API checks:

- `GET http://llm.localhost:8080/api/ping` must return `{"status":"ok","timestamp":...}`;
  the same path on `http://localhost:8080` must return 404 from YouTube.
- `GET http://localhost:8080/health` must return `{"status":"ok"}` (no timestamp).
- `docker compose restart`, then confirm `/data/freellmapi/.encryption-key`
  and the DB persisted (provider keys remain decryptable).

The image is built on every push to `main` by GitHub Actions
(`.github/workflows/publish-image.yml`), which is the authoritative
`linux/amd64` build; the local compose test above is optional (no Docker engine
on the dev machine). The deployed image has passed the build and runtime
self-checks; run compose locally only if you change container wiring.

## 2. Publish the image

1. The repository is <https://github.com/Thanhlong91/youtube-niche-hunter-web>
   (`main`). Pushing to `main` triggers the workflow; it can also be run
   manually with `gh workflow run publish-image.yml`.
2. The workflow builds `linux/amd64` and pushes:
   - `ghcr.io/thanhlong91/youtube-niche-hunter-web:latest`
   - `ghcr.io/thanhlong91/youtube-niche-hunter-web:sha-<commit>`
   Image names are lowercased automatically.
3. Make the GHCR package pullable by Altare: either set the package visibility to
   **public** (GitHub → Packages → package → Settings), or keep it private and
   give Altare a registry username + PAT with `read:packages` when creating the
   Docker App (`--registry-user`, `--registry-token-stdin`). Altare only runs
   `linux/amd64`.
4. For reproducible deploys, prefer pinning the `:sha-<commit>` tag when creating
   the app; switch to `:latest` + **Update automatically** if you want the
   15-minute tag check.

The first build is the slow one (Node dependencies + Vite build + pip wheels).
The Dockerfile runs upstream's runtime self-check (`better-sqlite3`, `sharp`,
`undici`) so a broken native module fails the build, not the live app.

## 3. Create the Altare Docker App

Always Free has one app slot, so the old direct Python server
(`youtube-niche-hunter-web`) must be removed/replaced as part of the cutover.

### Console fields (`Apps → New app → Docker image`)

| Field | Value |
| --- | --- |
| Image | `ghcr.io/<owner>/<repo>:latest` (or `:sha-<commit>`) |
| Port | `8080` (the port the image exposes) |
| Data folder | `/data` (must be set in Settings → Image; there is no CLI flag) |
| Variables | `LLM_HOST`, optional `LLM_HOST_ALT`, `FREEAPI_CONFIG_JSON`, optional `ENCRYPTION_KEY`, `ALLOWED_HOSTS` |
| Region | closest to you, e.g. `cz-prg` (Prague) or another nearby location |
| Size | at least 1024 MB / 100% CPU (defaults); 2048 MB is safer for concurrent yt-dlp + Node + FastAPI |
| Update automatically | on only if you deploy `:latest` |

Equivalent CLI after `altr login`:

```sh
altr server locations                       # pick a location slug
altr docker create yt-niche ghcr.io/<owner>/<repo>:latest \
  --port 8080 --memory 2048 --cpu 100 --location <slug> --auto-update \
  -e LLM_HOST=<llm-host> \
  -e FREEAPI_CONFIG_JSON='<json>'
```

Then in the console **Settings → Image** set **Data folder** to `/data`.

### Hostnames

The app's automatic HTTPS address is `https://<name>.go.altare.global` (a
short suffix is added if the name is taken). Use it for **YouTube**, so its
Host never matches `LLM_HOST` and every request goes to the YouTube app.

Add a second name for **FreeLLMAPI** on the app's **Network** page, or:

```sh
altr domains add yt-niche yt-niche-llm      # -> yt-niche-llm.go.altare.global
# or your own domain: altr domains add yt-niche llm.example.com  (CNAME where it prints)
altr domains ls yt-niche
```

Put that hostname (no `https://`) in `LLM_HOST` and redeploy/restart. If you
want a second alias for FreeLLMAPI, add it the same way and set `LLM_HOST_ALT`.
A Docker App can hold several names (up to 5 domains).

**Verify hostname routing right after the first deploy** (the public hostname
must be present in Altare's `X-Forwarded-Host` header):

```sh
curl -s https://<llm-host>/api/ping      # {"status":"ok","timestamp":"..."}
curl -s -o /dev/null -w "%{http_code}\n" https://<youtube-host>/api/ping   # 404 (YouTube FastAPI)
curl -s https://<youtube-host>/health    # {"status":"ok"} (no timestamp)
```

The container `HEALTHCHECK` performs the same checks locally every 30 s
against `127.0.0.1:$PORT`: YouTube `/health` directly and with Altare's
`Host` + `X-Forwarded-Host` shape, and FreeLLMAPI `/api/ping` both by direct
`Host` and via `X-Forwarded-Host` (plus `LLM_HOST_ALT` when set). If routing
fails while the dashboard works on loopback logs, inspect Caddy's
`X-Forwarded-Host` value and add a user-owned domain name via CNAME if needed
(still delivered to the same app port). Path-based routing is intentionally not
used because both services own `/api/*`.

## 4. FreeLLMAPI first boot: admin, custom providers, unified key

### Admin account

Pick one:

- **Declarative (recommended):** include `"admin": {"email": "...", "password": "..."}`
  in `FREEAPI_CONFIG_JSON`. FreeLLMAPI creates the first account on boot while
  its users table is empty. After an account exists, the `admin` block is
  ignored, so later config edits cannot reset the password.
- **First-run setup code:** leave `admin` out, then read the container logs
  (`altr logs <app> --tail 200`) for the setup code printed on boot and enter it
  in the dashboard's first-run screen. Because the image runs in Docker install
  mode, remote setup requires that code (`GET /api/auth/status` reports whether
  setup is needed). The code is regenerated on each boot until an admin exists.

Example `FREEAPI_CONFIG_JSON` with two custom OpenAI-compatible endpoints (copy
`deploy/combined/freellmapi.config.example.json` and replace placeholders):

```json
{
  "admin": { "email": "you@example.com", "password": "<long-password>" },
  "customProviders": [
    {
      "baseUrl": "https://api.example-free-endpoint.com/v1",
      "apiKey": "<that-endpoint's-api-key>",
      "label": "Free OpenAI-compatible endpoint A",
      "models": [
        { "model": "<model-id>", "displayName": "Endpoint A Model", "supportsTools": true, "supportsVision": false }
      ]
    }
  ],
  "routing": { "strategy": "balanced" }
}
```

- `baseUrl` must be the OpenAI-compatible root ending in `/v1` (chat,
  embeddings, images, audio supported; video is not). No per-endpoint custom
  headers. Custom models are stored as user models and join routing, bandit
  scoring, sticky sessions (30 min), cooldowns and failover.
- `routing.strategy` accepts `priority`, `balanced`, `smartest`, `fastest`,
  `reliable`, `custom` or `decision` (`balanced` is the default in the example);
  fixed order can also be expressed with `fallback` rows or a named chain
  (`auto:<name>`). See the design spec for the full schema notes.
- Invalid config stops FreeLLMAPI startup; individually invalid entries are
  skipped with `[config]` warnings in the logs. Check logs after changing it.
- If the JSON is too large for Altare's 32 KB variable budget, configure custom
  providers from the dashboard instead; the declarative config is a startup
  convenience, not a requirement.

### Unified API key and external use

In the dashboard, create/copy the unified API key. External OpenAI-compatible
clients use:

```text
Base URL: https://<llm-host>/v1
API key:  <FreeLLMAPI unified key>
```

Smoke call:

```sh
curl -s https://<llm-host>/v1/chat/completions \
  -H "Authorization: Bearer <unified-key>" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"ping"}],"max_tokens":16}'
```

`GET https://<llm-host>/v1/models` lists the selectable models. The public
YouTube host must never route to `/v1/*` or expose the unified key.

## 5. Cutover from the current Python server

1. **Back up first.** Download the old server's data
   (`/home/container/project/data`, ~0.6 MB: SQLite sessions, watchlist,
   saturation cache) and keep the current ZIP + `app.py` (or
   `deploy/rollback-2026-12-20/`) so the old server can be restored quickly.
2. **Approve the downtime window** and the new HTTPS URLs. Old
   `http://sg-sgp11.altare.global:26074` bookmarks stop working.
3. **Create the Docker App** as in section 3 while the old server still runs (if
   the free plan blocks a second app because the slot is occupied, take a final
   backup and remove the old server first). Watch `altr logs <app> --tail 100`
   until supervisord reports all three programs running.
4. **Smoke test** (section 6). Fix hostnames/env before deleting anything else.
5. **Remove the old Python server** once both services pass. No automatic
   migration is performed: old in-memory/DB sessions and the watchlist are not
   imported into `/data/youtube`; treat them as disposable or re-upload manually
   if you choose to later.

Rollback during cutover: keep the old server's backup ZIP and bootstrap; if the
Docker App cannot be made healthy, recreate the Python server from the backup
(`docs/ALTARE_DEPLOY.md`). After cutover, a new image that fails to install
makes Altare restart the previous image automatically.

## 6. Smoke checklist after deploy

YouTube host (`https://<name>.go.altare.global`):

- [ ] `/health` -> `{"status":"ok"}`.
- [ ] `/` HTML references `/css/theme.css?v=<hash>` and `/js/app.js?v=<hash>`;
      every `?v=` asset URL returns 200 and module imports keep the same
      version, so no release mixes cached CSS/JS with new HTML.
- [ ] `/` loads the workspace homepage: header with brand + `🏠 Trang chủ` +
      live session status, six tool cards, featured `🎬 Tải Video`, live stats
      and recent-work list; all 8 views (including the downloader) are reachable
      from the home cards/buttons and hash URLs.
- [ ] `/api/dashboard` returns `sessions`, `outlier_scans`, `blacklist`,
      `recent_sessions` and `recent_outlier_scans`.
- [ ] `/api/bootstrap` includes `download.ffmpeg_available: true`.
- [ ] One small Keyword Search streams progress/logs over SSE and merges results.
- [ ] A state-changing request carrying the browser's public `Origin` (for
      example starting a scan from the UI) succeeds instead of 403
      `origin_denied`.
- [ ] Downloader probe works (non-YouTube source or cookie flow as before) and temp files are cleaned up.
- [ ] `/api/ping` returns 404 (does not leak FreeLLMAPI) and `/v1/models` is not served.

FreeLLMAPI host (`https://<llm-host>`):

- [ ] `/api/ping` -> `{"status":"ok","timestamp":"..."}` (proves Host routing).
- [ ] Dashboard loads; admin login works (declarative admin or setup code).
- [ ] Custom OpenAI-compatible providers appear and a test chat reaches them
      (failover/cooldown visible if one endpoint is intentionally broken).
- [ ] `/v1/models` and a `/v1/chat/completions` call work with the unified key;
      no key and a wrong key are rejected.
- [ ] Ports `3001` and `8501` are not reachable from the internet (single port only).

Persistence/ops:

- [ ] Redeploy or restart the app; `ENCRYPTION_KEY` is still the same (logs say
      "using ... from /data/freellmapi/.encryption-key"), provider keys still
      decrypt, YouTube watchlist/cache survive, and `.encryption-key` is mode 600.
- [ ] Container health status is healthy (Altare console app health / deploy status).
- [ ] Logs show no repeated `supervisord` restarts or `[config]` errors.

### Fix 2026-12-22: scan stuck at 20% after missed SSE frames (`sha-92b6e176c3cdfb3b59c44c4ace330529665bf208`)

- **Symptom:** after the previous deploy, a keyword scan stayed at
  `20% — Đang tìm kiếm: ...` indefinitely; a manual page reload showed the scan
  had actually finished and listed all merged channels.
- **Root cause:** the backend job never hung (it finished in ~5s, 70+ channels;
  the job slot was free and internal logs showed no errors). The browser's
  `EventSource` connection stopped delivering frames (a silent stall/reconnect
  around a redeploy). The frontend only updated progress from SSE: `applyHello`
  ignored a reconnect `hello` whose `active_job` was `null` (leaving the stale
  `running / 20%` snapshot in place), never refreshed `/api/session` on
  reconnect, had no polling fallback while a job was active, and a failed
  refresh after a terminal status was never retried. The server heartbeat was an
  SSE comment (`: ping`), invisible to `EventSource`, so a dead stream could not
  be detected.
- **Fix:** all client-side reconciliation (`frontend/js/store.js`,
  `app.js`, `api.js`) plus a named heartbeat in `web/server.py`:
  - `applyHello` refreshes the full session snapshot on every SSE connect /
    reconnect (also clearing stale `active_job: null`).
  - `refreshSession` ignores out-of-order (older) responses; failed refreshes
    retry with backoff (terminal status retries up to 5 times).
  - `pushStatus` triggers a snapshot refresh for unknown job ids instead of
    dropping early frames.
  - While any job is active, `/api/session` is polled every 3s, and on tab
    visibility/focus/pageshow, as a safety net.
  - Heartbeat is now a named `event: ping` frame every ~15s; a watchdog replaces
    the stream if no frame (including pings) arrives for 40s.
  - New `tests/test_frontend_store.py` runs a Node harness covering these four
    regressions (skipped when Node is unavailable).
- **Deployed:** GitHub Actions run `50928518056` succeeded; pinned deploy
  `sha-92b6e176c3cdfb3b59c44c4ace330529665bf208` went live at
  `2026-12-21T23:49:45Z`. Startup logs show key reuse, `data ownership: app`,
  all three supervisord programs `RUNNING`.
- **Live verification (2026-12-22 06:50–07:00 UTC+7):** the Playwright repro
  that previously stayed at `20%` after killing the SSE stream now self-heals
  to `Hoàn tất.` with 72 rows before any reconnect (backend `last_job_state=done,
  progress=100`), survives the reconnect `hello`, and logs no console errors.
  Live `#trend` search `python` passed 8/8 (59 rows, no toast/console/HTTP
  errors); basic smoke 18/18; versioned assets 19/19 match local bytes
  (`?v=d0c3015cb965`); `GET /api/events` delivered `hello` and the named `ping`
  event at 15.0s. Origin guard unchanged: public `Origin` passes (405 on an
  unknown POST route), `https://evil.example` stays 403 `origin_denied`.
  Unit suite: 134 tests OK.

### Fix 2026-12-22: same-origin guard behind Altare (`sha-9a2fe816f7eb8844446e243b9bc75277ab242335`)

- **Symptom:** browser searches on the live YouTube host failed with the toast
  `Origin không hợp lệ.` (403 `origin_denied`).
- **Root cause:** Altare terminates HTTPS and sends the internal origin host in
  `Host` with `X-Forwarded-Proto: http`, keeping the public hostname only in
  `X-Forwarded-Host`. The app compared the browser's public HTTPS `Origin`
  (`https://yt-niche.go.altare.global`) against `http://<internal-host>`. The
  YouTube Caddy route also forwarded those headers unchanged.
- **Fix:** Caddy now rewrites `Host` and `X-Forwarded-Host` to the incoming
  forwarded hostname and sets `X-Forwarded-Proto: https` for forwarded YouTube
  requests (same as FreeLLMAPI); direct local requests are unchanged. The app's
  same-origin middleware accepts an `Origin` matching the scheme plus either
  `Host` or any `X-Forwarded-Host` value (first hop list is handled). Unit test
  `test_origin_check_accepts_forwarded_public_origin` covers allowed forwarded
  origins and still rejects `https://evil.example`.
- **Deployed:** GitHub Actions run `50923963684` succeeded; pinned deploy
  `sha-9a2fe816f7eb8844446e243b9bc75277ab242335` went live at
  `2026-12-21T23:23:46Z`. Startup logs show key reuse, `data ownership: app`,
  all three supervisord programs `RUNNING`, and no errors.
- **Live verification:** `POST /api/does-not-exist` with the public `Origin`
  returned 405 (guard passed) while `https://evil.example` stayed 403; a real
  Chromium run on `#trend` searching `python` passed 8/8 (POST
  `/api/keyword/search` 200, job done, 64 table rows, no toast, no console/HTTP
  errors). Basic smoke re-passed 18/18; versioned assets still 19/19 and match
  local bytes (`?v=f61da26e6472`). The Playwright search left its channels in
  the in-memory session only; the app DB just gained the usual keyword-history
  entry (`python`), and no saved session or watchlist entry was created.

### Verification record (2026-12-21, image `sha-65077683f6dc7170b64dc9668cd8af9e881ce272`)

- Image built by GitHub Actions `publish-image.yml` run `50828047361`, then
  deployed pinned with `altr docker set yt-niche --image ...:sha-6507768...`.
  `altr docker redeploy yt-niche` on the same tag at `2026-12-21T15:08:02Z`
  completed with app/deploy status `live` (used for the persistence check).
- Frontend assets: `/` serves `theme.css` / `app.js?v=f61da26e6472`; 19/19
  versioned assets return 200 and match the local build bytes; live Chromium
  homepage check 22/22 (6 tool cards, featured downloader, 3 stats, mobile
  390x844, no horizontal overflow, zero console/page/network errors).
- YouTube host: `/health` 200; `/api/bootstrap` has
  `download.ffmpeg_available: true`; `/api/dashboard` exposes `sessions`,
  `outlier_scans`, `blacklist`, `recent_sessions`, `recent_outlier_scans`;
  `/api/ping` and `/v1/models` return 404.
- Keyword Search: `/api/events` streamed `hello` + 5 `status` + 10 `log`
  events; job finished `done` with 100 videos merged into 52 channels in the
  session. A second run saved a 61-channel session and passed the same flow.
- Downloader: YouTube probe (`jNQXAC9IVRw`) returned 200; a 144p download
  completed (506,017 bytes), `/api/download/{id}/file` streamed exactly
  506,017 bytes, then the job was released (`GET /api/download/{id}` 404 and
  `/api/session.download` null; `release()` removes the job temp directory).
  Direct non-YouTube MP4 probe candidates failed upstream (403 or unknown
  duration), so YouTube was the verified path. No cleanup-failure warning in
  logs.
- FreeLLMAPI host: `/api/ping` 200; dashboard loads with secure-context headers;
  `/v1/models` rejects missing/wrong key (401) and returns 354 models with the
  unified key; `POST /v1/chat/completions` with `model: "auto"` returned 200
  (`Qwen3.5-397B-A17B`, 33 tokens). Admin login works; `/api/keys/providers`
  lists 112 catalog providers (7 keyless ones configured, 105 unconfigured, no
  custom provider left configured).
- Persistence across the 15:08 redeploy: logs show
  `using FreeLLMAPI encryption key from /data/freellmapi/.encryption-key` (not
  regenerated) and `data ownership: app; starting supervisord`; a saved YouTube
  session (61 channels) and a watchlist entry survived, then were deleted; a
  temporary custom provider (`https://api.openai.com/v1`, dummy key,
  `gpt-4o-mini`, id 8) added before the redeploy survived, its stored key
  decrypted via `/api/keys/8/reveal` (matched the dummy key), and it was then
  deleted (keys back to 7, custom 0, models back to 354). Dashboard counts
  returned to `sessions: 0, outlier_scans: 0, blacklist: 0`.
- Ops/logs: supervisord spawned `caddy`, `freellmapi`, `youtube` and all
  entered `RUNNING`; FreeLLMAPI DB initialized at
  `/data/freellmapi/freeapi.db`; only expected startup lines (`[config] admin:
  a dashboard account already exists — entry ignored`, `[db] leaving
  permissions ...`), no restart loop or `[config]` error.
- Not directly observable from this environment: container `stat`/uid and
  `.encryption-key` mode `600` (no `altr` exec command). The entrypoint logs
  ownership, applies `chmod 700`/`chmod 600`, and `supervisord.conf` runs all
  programs as `user=app`; FreeLLMAPI startup logs are consistent with that.

## 7. Security notes

- The YouTube URL is public; its existing warning about cookies and the
  request-only Gemini key still applies. Never add FreeLLMAPI's key to it.
- FreeLLMAPI's admin password, unified key and provider keys live in `/data`
  (SQLite, encrypted with `ENCRYPTION_KEY`) or Altare encrypted variables.
  `/data/freellmapi` is mode 700 and `.encryption-key` mode 600. Protect the
  FreeLLMAPI hostname; optionally restrict it in Altare DNS firewall or set
  `ALLOWED_HOSTS` so an unexpected Host header cannot reach it.
- All three services run as the unprivileged `app` user (uid 10001); only the
  short-lived entrypoint runs as root to chown `/data` and generate the key.
- `FREEAPI_BLOCK_PRIVATE_PROVIDER_URLS=true` prevents a custom provider URL from
  targeting loopback/private ranges inside the container.
- Caddy matches Altare's `X-Forwarded-Host` for service routing. For forwarded
  requests to either service it rewrites `Host`/`X-Forwarded-Host` to the public
  hostname and sets `X-Forwarded-Proto: https`. FreeLLMAPI therefore emits its
  secure-context headers and marks OIDC cookies `Secure`; YouTube Niche Hunter's
  same-origin guard accepts the browser's public `Origin` (it also accepts a
  match against either `Host` or `X-Forwarded-Host`) and marks its session
  cookie `Secure`. In local HTTP compose (direct `Host` match) headers are left
  as received and both apps treat the request as plain HTTP.

## 8. Updating and troubleshooting

- **Update the combined image:** change code, push to `main` (new `:sha` and
  `:latest`), then `altr docker redeploy <app>` or let the 15-minute auto-update
  pull `:latest`. For a pinned deploy use
  `altr docker set <app> --image ghcr.io/thanhlong91/youtube-niche-hunter-web:sha-<full-commit>`
  and confirm via `altr docker info <app>` (avoid printing full JSON on shared
  screens because it includes encrypted env values).
- **UI looks stale or unstyled after a deploy:** confirm `/` serves the new
  HTML and that `theme.css` / `app.js` URLs include `?v=<new hash>`. Altare
  caches plain static URLs for 24 hours, so opening `/css/theme.css` without the
  query string can show the previous release even though the app is updated.
- **Update FreeLLMAPI:** bump `FREELLMAPI_REF` and `FREELLMAPI_COMMIT` build args
  in `Dockerfile`; the build fails if the tag no longer resolves to that commit.
- **Changing port/variables/data folder restarts the app;** changing the image
  tag/login redeploys it. Files outside `/data` are replaced on redeploy.
- **`LLM_HOST` unset warning:** the entrypoint logs a warning and only YouTube is
  reachable. Set `LLM_HOST` and restart.
- **`ENCRYPTION_KEY must be 64 hex characters`:** the variable is malformed;
  unset it to use the generated key file or supply a valid 64-hex value.
- **`/api/ping` on the LLM host returns 404 / YouTube page:** hostname routing
  did not match. Confirm the name is attached to the app, equals `LLM_HOST`
  (lowercased), and that Altare sends it in `X-Forwarded-Host`; fall back to an
  own-domain CNAME name as described in section 3.
- **Keyword scan progress stuck at `20%` / results missing until reload:** the
  browser's SSE stream was not delivering frames. Since `sha-92b6e17` the
  frontend reconciles `/api/session` on SSE (re)connect, polls every 3s while a
  job is active, and replaces a stream that misses 40s of named `ping`
  heartbeats. If it still happens, check the browser Network tab for
  `/api/events` and `/api/session`; no backend change is normally needed since
  `GET /api/session` shows the true job state.
- **`Origin không hợp lệ.` (403 `origin_denied`) on search/download/tool
  actions:** the browser sent a public `Origin` that did not match the scheme +
  host the app saw. Behind Altare, Caddy must forward the `X-Forwarded-Host`
  path for YouTube requests with `header_up Host` + `header_up X-Forwarded-Host`
  set to the forwarded host and `X-Forwarded-Proto https` (see
  `deploy/combined/Caddyfile`). Do not disable the origin guard.
- **Config JSON ignored at startup:** check logs for `[config]` warnings; if an
  admin already exists the `admin` block is skipped by design.
- **YouTube bot-check on downloads:** unchanged from `docs/ALTARE_DEPLOY.md`;
  datacenter IPs may require browser cookies for YouTube.
