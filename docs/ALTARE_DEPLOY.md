# Deploy to Altare

> **Combined Docker App deployed 2026-12-21:** `Dockerfile` runs YouTube Niche
> Hunter + FreeLLMAPI v0.16.80 behind Caddy on one Altare Docker App slot.
> YouTube is at <https://yt-niche.go.altare.global>; FreeLLMAPI is at
> <https://yt-niche-llm.go.altare.global> with OpenAI-compatible `/v1`.
> The app runs in Prague (`cz-prg`), image tag
> `sha-65077683f6dc7170b64dc9668cd8af9e881ce272`, with data folder `/data`.
> See `docs/COMBINED_DOCKER_DEPLOY.md` for the final architecture, variables,
> custom provider setup, smoke tests and rollback. The section below documents
> the previous direct Python server for rollback context.

## Deployed instance (2026-12-20)

- Server: `youtube-niche-hunter-web` (Singapore, Generic Python runtime, Python 3.14)
- App URL: http://sg-sgp11.altare.global:26074
- Health: http://sg-sgp11.altare.global:26074/health → `{"status": "ok"}`
- Stack since the 2026-12-20 cutover: FastAPI + uvicorn serving the vanilla
  HTML/CSS/JS SPA in `frontend/`. Live SSE progress/logs — no manual refresh.
- 8th tab `🎬 Tải Video` (updated 2026-12-21): yt-dlp-backed downloads for every
  site yt-dlp supports — YouTube, TikTok, Facebook, Instagram, X, Vimeo,
  Dailymotion, SoundCloud, direct media links, etc. (~1,800 extractors). The app
  validates pasted http/https links (YouTube links are canonicalised to a single
  watch URL), blocks localhost/private-network hosts and non-80/443 ports, and
  hands other links to yt-dlp (playlists resolve to their first entry). Video
  levels come from the real formats yt-dlp reports (separate-stream sites are
  merged to MP4 by the bundled `imageio-ffmpeg`; single muxed streams download as
  is); audio-only sources hide the video panel and sources without audio hide
  the audio panel. Audio: MP3 128–320 kbps, plus M4A (kept lossless when the
  source already is M4A/AAC, otherwise extracted/converted to M4A AAC by ffmpeg).
  The info card shows a platform badge and hides metadata the site does not
  provide. Limits: 60 min, 2 GB, 1 job per session (2 active per server), temp
  files under `data/downloads/<job>/` are deleted as soon as the browser
  finishes streaming the file (or after cancel / failed job / 10 min). Errors are
  mapped per platform: bot-check (YouTube, with Cookie hint), login/cookie
  required, unsupported URL, DRM, private/unavailable, HTTP 403 retry.
- The Streamlit UI is retired. Rollback snapshot (Streamlit-era code +
  bootstrap): `deploy/rollback-2026-12-20/`.

The free plan (4 GiB RAM, 125% CPU, 15 GiB disk) is sufficient. Account linking with Discord is required by Altare before a server can start; no paid plan is needed.

## How this server is deployed

The Altare direct Python server template ignores a custom startup command and always runs
`/usr/local/bin/python /home/container/app.py` on port `$SERVER_PORT` (not `$PORT`). It also
runs `pip install -r requirements.txt` from `/home/container` before `app.py` starts.

Deployment therefore uses `deploy/altare_bootstrap.py` uploaded as `/home/container/app.py`:

1. The project ZIP is uploaded to `/home/container/youtube-niche-hunter-web.zip`.
2. The bootstrap extracts the ZIP into `/home/container/project`, normalising Windows
   backslash entry names to POSIX paths (the uploaded archive can contain `\` separators).
   The unpack sentinel is `project/web/server.py` (changed from the old Streamlit
   `project/app.py`, which no longer exists after the cutover).
3. On first run — and whenever the `requirements.txt` SHA-256 changes — it sets
   `TMPDIR`/`TMP`/`TEMP` to `/home/container/tmp` and runs
   `pip install --no-cache-dir -r requirements.txt`, then records the hash in
   `.deps_installed`. This is required because the container's `/tmp` is only a
   100 MB tmpfs and pip runs out of space while downloading large wheels.
4. It then execs `python -m uvicorn web.server:app --host 0.0.0.0 --port $SERVER_PORT
   --proxy-headers --forwarded-allow-ips "*"`.
5. Keep `/home/container/requirements.txt` absent (it was renamed to `requirements-deploy.txt`
   on the server) so Altare's own pre-start pip step does not run against the tiny `/tmp`.

To redeploy after changing the project:

1. Rebuild the clean ZIP (exclude `data/`, caches, `.venv`, `.env`, secrets, cookies,
   `deploy/rollback-*/`).
2. Upload the ZIP and `deploy/altare_bootstrap.py` (as `app.py`) in Altare Console → Files.
3. Click **Restart** in Console. First start installs dependencies (~1–2 min); later
   starts take a few seconds.

## First smoke check

- `GET /health` → `{"status": "ok"}`.
- `GET /api/bootstrap` includes `download.ffmpeg_available: true`.
- The page opens showing the 8-tab desktop-like layout (the 8th tab is `🎬 Tải Video`).
- Enter a small keyword and run Keyword Search: progress and logs update live
  (SSE); results merge automatically when the job finishes.
- Run Deep Scan on a few results; rows turn coloured by spike ratio when done.
- Download CSV, XLSX, and HTML after a completed scan.
- Open the five tool tabs and run one of them.
- Confirm the app reports an upstream YouTube error clearly if Altare's datacenter IP is rate limited.

## Public app warning

This release is intentionally public. Anyone with the URL can use the app.
The Gemini key for X-Ray is request-only (never stored server-side). Cookie
uploads are optional, are not committed, and are deleted when the job reaches a
terminal state or the session expires. There is no automatic YouTube login or
cookie refresh.

## Persistence

`/home/container/project/data/` on the app volume stores SQLite sessions, watchlist, and
saturation cache. Treat them as disposable across a rebuild or host reset. In-memory
browser sessions (8h TTL) are lost on restart; saved sessions and the watchlist survive.

## Known limitation

YouTube may return `403`, `429`, incomplete data, or timeouts from a datacenter
IP. The app surfaces those failures; it does not promise the same success rate
as a residential connection.

In particular, the `🎬 Tải Video` tab's anonymous YouTube probes from the Altare
Singapore IP currently get `Sign in to confirm you're not a bot` for every
YouTube player client (25 configs tested: default, `tv_samsung`, `visionos`,
`tv`, `tv_simply`, `tv_downgraded`, `web`, `web_safari`, `web_embedded`,
`web_music`, `web_creator`, `mweb`, `android`, `android_vr`, `ios`, with and
without Chrome impersonation). The API answers 502 with a message telling the
user to retry later or upload browser cookies. Uploading a `cookies.txt` via the
toolbar **Cookie** modal attaches it to the current session and passes it to
yt-dlp; the same flow (probe → download → ffmpeg merge/MP3 → streaming response)
works end-to-end from a residential IP (verified locally on 2026-12-21).

Other platforms are not affected by YouTube's bot check. Verified end-to-end
locally from a residential IP on 2026-12-21 (probe + download + streaming
response through the API and the real UI):

- Dailymotion (`dailymotion.com/video/x8nd7z3`, muxed HLS only, no audio-only
  format): 288p/720p listed; 720p MP4 (67,253,345 bytes, `ftypisom`); M4A
  converted from the muxed stream (4,252,144 bytes, `ftypM4A`); MP3 192
  (6,300,253 bytes, `ID3`).
- SoundCloud (`soundcloud.com/forss/flickermood`, audio-only): video panel
  hidden, audio panel shown; MP3 128 (3,423,645 bytes) and M4A (4,315,789
  bytes).
- YouTube (`jNQXAC9IVRw`, residential IP): 144p MP4, M4A, MP3 192 all still
  work after the generic selector change.
- Validation: empty link, `http://127.0.0.1/...` (private host), `example.com`
  (unsupported URL → 422 `unsupported`) and a direct MP3 URL without duration
  metadata (rejected because the 60-minute limit cannot be verified) all return
  clear Vietnamese messages.

Not supported: DRM-protected streams (Netflix/Disney+…), multi-video playlists
(first entry only), sites requiring a logged-in session (clear error + Cookie
hint), and links whose extractor cannot report a duration (rejected by the
60-minute guard).

## Rollback

If the new stack fails smoke after a deploy:

1. Re-upload `deploy/rollback-2026-12-20/altare_bootstrap.py` as `app.py`.
2. Re-upload `deploy/rollback-2026-12-20/rollback-streamlit-snapshot.zip` as
   `youtube-niche-hunter-web.zip`.
3. Restart. The old bootstrap runs Streamlit again (its requirements include
   streamlit; the snapshot ZIP contains the full Streamlit-era tree).
