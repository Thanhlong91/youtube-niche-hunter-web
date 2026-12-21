# YouTube Niche Hunter + FreeLLMAPI on one Altare slot (combined Docker App)

- Date: 2026-12-21
- Status: Approved and deployed 2026-12-21
- User decision (2026-12-21): use FreeLLMAPI's built-in custom provider
  (OpenAI-compatible) support, do not fork or modify FreeLLMAPI, and combine
  the two services now ("kết hợp luôn").
- Upstream FreeLLMAPI inspected: `v0.16.80` (commit `0e1bfea`, 2026-12-21),
  repo `https://github.com/tashfeenahmed/freellmapi`.

## 1. Intent & why

The YouTube Niche Hunter web app is live on Altare's Always Free plan, which
allows one app/server slot. We want a self-hosted FreeLLMAPI endpoint
(`https://<llm-host>/v1`, OpenAI-compatible) next to the existing public
YouTube app, without buying another slot, without rewriting the YouTube app,
and without maintaining a fork of FreeLLMAPI.

Both services run in one Docker image behind one public port. A tiny reverse
proxy (Caddy) in the container routes each HTTPS hostname to the right local
process. Each service keeps its own persistent folder under `/data`.

## 2. Goals / Non-goals / Anti-goals

### Goals
- One Altare Docker App (linux/amd64, one public port `$PORT`, one data folder
  `/data`) that serves both:
  - YouTube Niche Hunter web app at its own HTTPS hostname.
  - FreeLLMAPI dashboard + `/v1` API at its own HTTPS hostname.
- Keep the YouTube app feature-identical; no application feature edits beyond
  container packaging. Runtime data moves to `/data/youtube` via the existing
  `YOUTUBE_NICHE_DATA_DIR` env var.
- Run FreeLLMAPI `v0.16.80` **unmodified** from upstream source, with
  `ENCRYPTION_KEY`, SQLite DB and all persistent state under `/data/freellmapi`.
- Extra free providers / extra free models can be added in the FreeLLMAPI
  dashboard (or `FREEAPI_CONFIG_JSON`) as custom OpenAI-compatible providers and
  automatically take part in FreeLLMAPI's normal routing, scoring, cooldown and
  fallback chain. No code change is needed for those.
- Both hostnames get Altare-managed HTTPS (Docker Apps feature).
- Repeatable builds: Dockerfile + GitHub Actions publishing to GHCR; Altare
  "Update automatically" on.

### Non-goals (this change)
- In-app AI UI changes in the YouTube frontend (separate later feature; it will
  call FreeLLMAPI server-side at `http://127.0.0.1:3001/v1`).
- Automatically importing old sessions/watchlist into the new `/data` folder.
- Supporting non-OpenAI wire formats (native Gemini/Anthropic) or custom
  per-endpoint headers inside FreeLLMAPI. Those would need an adapter gateway or
  a code fork, explicitly out of scope.
- Buying Altare Plus / extra slots / extra ports.
- Changing YouTube scraper, downloader or export behavior.

### Anti-goals
- Exposing FreeLLMAPI port `3001` directly; only Caddy's public port is reachable.
- Baking a shared FreeLLMAPI unified key into the browser frontend.
- Leaving the old deployment unrecoverable: back up old data and keep the
  rollback ZIP + bootstrap before touching the server.
- Storing `ENCRYPTION_KEY` anywhere volatile (it must survive image updates).

## 3. Architecture

```
                         Altare HTTPS edge (per hostname)
                                          |
                      Docker App public port  $PORT  -> Caddy (0.0.0.0:$PORT)
                                          |
        Host = $LLM_HOST --------------->|-------------- Host = anything else
                 |                                        |
    127.0.0.1:3001 (node)                     127.0.0.1:8501 (uvicorn)
    FreeLLMAPI v0.16.80                       YouTube web.server:app
    server/dist/index.js                      /app/youtube
    DB+key: /data/freellmapi                  YOUTUBE_NICHE_DATA_DIR=/data/youtube
```

### 3.1 Image build (multi-stage, Debian bookworm everywhere)

- Final base: `python:3.12-slim-bookworm`.
- FreeLLMAPI stages: `node:24-bookworm-slim` (glibc, matching final base so
  `better-sqlite3`/`sharp` native modules load).
  - `git clone --depth 1 --branch v0.16.80 https://github.com/tashfeenahmed/freellmapi.git`
  - `npm ci` + `npm run build` (server, cli, client dist).
  - Production deps with the same workspace pruning as upstream Dockerfile
    (`npm pkg delete devDependencies workspaces`, keep `shared` + `server`
    workspaces, `npm ci --omit=dev`).
  - Runtime copies: `package.json`, `package-lock.json`, `node_modules`,
    `server/node_modules`, `shared`, `server/package.json`,
    `desktop/package.json` (version display), `server/dist`, `client/dist` to
    `/app`; node binary copied from the Node stage into `/usr/local/bin/node`.
- Caddy: copy `/usr/bin/caddy` from `caddy:2-alpine` (static binary) to
  `/usr/local/bin/caddy`.
- YouTube app: copy project tree (excluding `data/`, `.venv`, caches,
  `.superpowers/`, `deploy/rollback-*`, ZIP, secrets) to `/app/youtube`; install
  `requirements.txt` with pip at build time.
- Frontend cache busting: Altare's edge caches `.css`/`.js` by exact URL (24h
  plain, 4h with a query string), including across redeploys. At build time
  `deploy/combined/version_frontend.py` copies `frontend/` to the image and
  appends one global content-hash `?v=<12 hex>` to local HTML asset URLs and
  every relative ES module import. Source files stay unversioned; any frontend
  edit changes every asset URL so cached old CSS/JS cannot be paired with new
  HTML.
- Add `supervisor` (pip) to run the three processes and log to stdout/stderr so
  Altare's app logs show everything.

### 3.2 Processes (`supervisord`)

| Program | Command | Bind | Env |
| --- | --- | --- | --- |
| `caddy` | `caddy run --config /etc/caddy/Caddyfile --adapter caddyfile` | `0.0.0.0:$PORT` | `PORT`, `LLM_HOST` |
| `youtube` | `python -m uvicorn web.server:app --host 127.0.0.1 --port 8501 --proxy-headers --forwarded-allow-ips 127.0.0.1` | `127.0.0.1:8501` | `YOUTUBE_NICHE_DATA_DIR=/data/youtube` |
| `freellmapi` | `/usr/local/bin/node server/dist/index.js` | `127.0.0.1:3001` | `NODE_ENV=production`, `PORT=3001`, `HOST=127.0.0.1`, `FREEAPI_DB_PATH=/data/freellmapi/freeapi.db`, `TRUST_PROXY=1`, `FREELLMAPI_INSTALL_METHOD=docker`, `ENCRYPTION_KEY` |

- `supervisord` runs with `nodaemon=true`, `autorestart=true`,
  `stopasgroup/killasgroup=true`. The container entrypoint starts as root only
  to repair `/data` ownership and create the encryption key; all three programs
  run as the unprivileged `app` user (`user=app`, uid 10001). A non-root
  container start strips the `user=` lines and runs as the current user.
- `entrypoint.sh`: create `/data/{youtube,freellmapi,tmp,caddy}`; if
  `ENCRYPTION_KEY` is empty, read `/data/freellmapi/.encryption-key` or
  generate a 64-hex key there (`chmod 600`) and export it, then chown `/data`
  to `app` and exec `supervisord`. A stable key in `/data` keeps stored
  provider keys decryptable across image updates and restarts.

### 3.3 Caddy routing

Caddyfile uses `{$PORT}`, `{$LLM_HOST}` and `{$LLM_HOST_ALT}` env substitution.
As built, it matches both the public hostname in `X-Forwarded-Host` (Altare's
edge replaces `Host` with an internal origin host) and a direct `Host` (local
compose):

```
{
    admin off
    auto_https off
}
:{$PORT:8080} {
    @freellmapi_forwarded header X-Forwarded-Host {$LLM_HOST:llm.invalid}
    @freellmapi_direct host {$LLM_HOST:llm.invalid}
    handle @freellmapi_forwarded {
        reverse_proxy 127.0.0.1:3001 {
            flush_interval -1
            header_up Host {$LLM_HOST:llm.invalid}
            header_up X-Forwarded-Proto https
            header_up X-Forwarded-Host {$LLM_HOST:llm.invalid}
        }
    }
    handle @freellmapi_direct {
        reverse_proxy 127.0.0.1:3001 { flush_interval -1 }
    }
    handle {
        reverse_proxy 127.0.0.1:8501 { flush_interval -1 }
    }
}
```

- `X-Forwarded-Host: $LLM_HOST` (or `$LLM_HOST_ALT`) or direct `Host:
  $LLM_HOST` → FreeLLMAPI (dashboard `/`, admin API `/api/*`, OpenAI `/v1/*`).
  Everything else → YouTube app.
- Forwarded FreeLLMAPI requests get `Host` rewritten to the public hostname
  and `X-Forwarded-Proto: https`, so secure-context headers, Secure cookies,
  OIDC redirect origins and `ALLOWED_HOSTS=$LLM_HOST,$LLM_HOST_ALT` all see the
  real public HTTPS origin.
- Forwarded YouTube requests likewise get `Host`/`X-Forwarded-Host` set to the
  public hostname and `X-Forwarded-Proto: https`; the app's same-origin guard
  accepts an `Origin` matching the scheme + either authority, so browser POSTs
  (search, download, tools) pass behind Altare instead of returning 403
  `origin_denied`, and its session cookie is marked `Secure`.
- `flush_interval -1` keeps SSE (YouTube job progress) and streamed downloads /
  LLM streaming responses unbuffered.
- Hostnames planned (Altare `go.altare.global` subdomains, both pointing to the
  same Docker App; a taken name gets a random suffix):
  - YouTube: `youtube-niche-hunter.go.altare.global` (primary app address).
  - FreeLLMAPI: second Altare subdomain (e.g. `youtube-llm.go.altare.global`),
    added with `altr domains add <app> <name>` and stored in `LLM_HOST`.
- **Verified during cutover**: one Docker App holds two `*.go.altare.global`
  domains. Altare replaces the origin `Host` with an internal address and
  preserves the public hostname in `X-Forwarded-Host`; Caddy matches that
  header and direct `Host` for local compose.
  - If the second Altare subdomain is rejected: use a user-owned domain with
    two subdomains (CNAME to the app) as the hostnames; or, last resort,
    single-host path routing (`/v1/*` + FreeLLMAPI admin paths) with dashboard
    under a dedicated path — more fragile, needs re-planning.

### 3.4 Persistent data (`/data`)

```
/data/
  youtube/      channels.db, uploads/, sat_cache/, artifacts/, downloads/ (disposable)
  freellmapi/   freeapi.db (+ -wal/-shm), .encryption-key, optional config/backups
  caddy/        Caddy XDG config/data dirs
  tmp/
```

- Only `/data` survives an image redeploy (Altare contract).
- Env vars are stored encrypted by Altare and survive restarts/redeploys.

### 3.5 FreeLLMAPI first-run, security and custom providers

- First-run: FreeLLMAPI prints `First-run setup code: ...` to logs while no
  dashboard account exists. With `TRUST_PROXY=1`, requests arriving via Caddy
  are treated as remote and must present that code; the code is read from
  Altare app logs. User creates the admin account and changes nothing in code.
  (Alternative: declarative `admin` in `FREEAPI_CONFIG_JSON`; not required.)
- Dashboard + admin API reachable only through `https://$LLM_HOST` behind the
  admin login. `/v1/*` requires a unified `freellmapi-...` key created in the
  dashboard (server-side only for the YouTube app; external software uses it
  in `Authorization: Bearer`).
- Custom providers: dashboard **Keys → Custom provider** (chat, embedding,
  image, audio/transcription), base URL + API key + model IDs + optional tool/
  vision flags + budgets; or `FREEAPI_CONFIG_JSON.customProviders` for
  declarative, idempotent config. They register as normal models in the active
  fallback chain and use the same router, cooldown, key rotation and failover.
  Daily custom-model sync adds newly served chat models (only adds, never
  deletes); set `CUSTOM_MODEL_SYNC_FREE_PATTERNS` if an endpoint also serves
  paid models that must not be auto-added.
- Limits to document for the user: OpenAI-compatible endpoints only, no custom
  headers per endpoint, no video models, "auto" is bandit-scored (sticky 30 min)
  rather than strict round-robin; fixed order via `priority` strategy or named
  chain.
- Other env: `ALLOWED_HOSTS=$LLM_HOST` (plus `,$LLM_HOST_ALT` if used) is an
  optional hardening now that Caddy rewrites `Host` to the public hostname;
  FreeLLMAPI's built-in loopback defaults still allow the YouTube app's
  `127.0.0.1:3001` calls. As deployed,
  `FREEAPI_BLOCK_PRIVATE_PROVIDER_URLS=true` blocks custom provider URLs that
  target private/loopback ranges.

### 3.6 Resources

- Always Free pool: 4 GB RAM/125% CPU/15 GB disk (pricing page; docs page has
  conflicting older numbers — use the console values after login).
- Combined runtime memory estimate: YouTube ~0.4–0.8 GB + FreeLLMAPI
  ~0.15–0.3 GB + Caddy ~30 MB; fine in 4 GB. Image unpacked ~1–1.5 GB; disk
  15 GB leaves room for two image copies during update plus 2 GB download temp.
- Docker App defaults from `altr docker create`: `--memory 1024 --cpu 100`
  are too small; set memory ~3072 MB and CPU ~125% (adjust to what the pool
  allows) and a location close to the current Singapore instance (`sg-*`), if
  available in `altr server locations`.

## 4. Build, publish and deploy flow

1. Create a GitHub repo holding this project (source + new `Dockerfile`,
   `deploy/combined/*`, `.dockerignore`, `.github/workflows/publish-image.yml`).
   - No Docker, WSL, GitHub CLI login or registry credentials exist on this
     machine today. GitHub + Actions + GHCR is the lowest-friction route:
     device login for the user, Actions builds linux/amd64 and pushes
     `ghcr.io/<owner>/youtube-niche-hunter:latest` + `:<git-sha>`.
   - Package visibility: public GHCR package (no registry login to store in
     Altare) or private with a read token stored in Altare's private registry
     settings. Fallback: Altare Workstation with Docker + Docker Hub if the
     user prefers not to use GitHub.
2. `altr` (v0.8.1 Windows binary) device login (`altr login`) to manage the
   account from this machine.
3. Verify current account state: `altr servers`, `altr apps`, locations, free
   capacity, current server's data and env.
4. Build & push image; wait for the workflow to succeed.
5. Cutover (downtime expected; only one slot):
   - Back up `/home/container/project/data` from the old server with
     `altr files get` and record the old bootstrap/zip (rollback snapshot).
   - Create Docker App `<name>` with image, port = container `$PORT`, data
     folder `/data`, env (`LLM_HOST`, optional `ENCRYPTION_KEY`), memory/CPU,
     region, location, auto-update. If the one-slot limit blocks creation
     while the old server exists, delete the old server only after the image
     is confirmed pullable.
   - Add the two hostnames, set `LLM_HOST` to the FreeLLMAPI host, restart if
     needed, and point the YouTube host as default.
6. Smoke test on the new URLs (section 5), configure FreeLLMAPI admin, add one
   custom provider and one unified key, run a real `/v1` call.
7. Update `docs/ALTARE_DEPLOY.md` + `README.md` with new URLs, operation
   commands, backup/update steps. Keep old URL only as historical note.

### Rollback
- Before deleting the old server: snapshot data locally; keep old
  `deploy/altare_bootstrap.py` + project ZIP.
- If the Docker App fails smoke: delete the Docker App, recreate the Python
  server via `altr server create` + `altr files put` bootstrap/ZIP, restore the
  data folder. Data since cutover is lost; acceptable during migration.

### Data migration notes
- Old `/home/container/project/data` is small (~0.6 MB: SQLite, watchlist,
  session snapshots, saturation cache). No file API exists for Docker Apps'
  `/data`; old sessions are not auto-imported. The app stays usable with the
  fresh DB; users can re-save sessions. Backups are kept locally.

## 5. Verification / smoke checklist

- `GET https://<youtube-host>/health` → `{"status":"ok"}`; page loads, SSE job
  updates live, one small keyword search + export works. `/` references
  `/css/theme.css?v=<hash>` and `/js/app.js?v=<hash>`, and the versioned assets
  serve the current release rather than Altare's cached old plain URLs.
- Download tab unaffected: `/api/bootstrap` reports `ffmpeg_available: true`
  (non-YouTube probe works; YouTube from datacenter IP still needs cookies).
- `GET https://<youtube-host>/api/ping` (if routed) or any FreeLLMAPI-only path
  on the YouTube host does **not** reach FreeLLMAPI; `GET https://<llm-host>/`
  serves the FreeLLMAPI dashboard; `GET https://<llm-host>/api/ping` → ok.
- Create dashboard admin using setup code from logs; add a custom
  OpenAI-compatible provider and test model fetch; create unified key; call
  `POST https://<llm-host>/v1/chat/completions` with `model: "auto"` from
  outside; confirm it appears in dashboard analytics.
- Restart the Docker App (and redeploy same image): FreeLLMAPI account,
  provider keys, DB and YouTube DB survive (`/data` + stable `ENCRYPTION_KEY`).
- Logs: `altr logs <app> --tail 200` shows Caddy access/error, FreeLLMAPI,
  uvicorn startup without crash loops; memory/disk headroom OK.
- Security: port 3001/8501 not publicly reachable; dashboard requires admin
  login; `/v1` rejects missing/wrong key; no unified key in frontend code.

## 6. Open items for the user

1. Approve this design (especially: replace the current Python server with the
   Docker App; new HTTPS URLs; old sessions/watchlist not auto-migrated;
   short downtime).
2. Provide GitHub login (recommended, for Actions + GHCR) or choose another
   registry (Docker Hub + credentials).
3. `altr login` device-code approval (Altare account/team).
4. Optional: desired subdomain names and FreeLLMAPI admin email.
