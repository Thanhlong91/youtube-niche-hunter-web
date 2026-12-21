# YouTube Niche Hunter Web

Web port of YouTube Niche Hunter: FastAPI backend + a dependency-free
HTML/CSS/JS single-page app that mirrors the desktop PyQt6 look, with live
SSE job progress/logs.

## Scope

The web version keeps keyword search, deep scan, saturation, X-Ray,
monetization, transcript export, watchlist, sessions, and Outlier seed-channel
scans. Home Feed and automatic cookie refresh are removed.

## Local run

```powershell
python -m pip install -r requirements.txt
python -m uvicorn web.server:app --host 127.0.0.1 --port 8501
```

Then open http://127.0.0.1:8501. The app is designed for Altare App Hosting:
the bootstrap (`deploy/altare_bootstrap.py`, uploaded as `/home/container/app.py`)
reads `$SERVER_PORT`/`$PORT`, extracts the project ZIP into `project/`,
installs `requirements.txt` once (re-installs when the requirements hash
changes), and execs uvicorn. Runtime data lives under `data/`
(`YOUTUBE_NICHE_DATA_DIR` override).

Job progress and logs update live over SSE — no manual reload needed.

The hosted app is public. Do not enter a key or upload YouTube cookies if the
URL is shared. Cookie uploads are optional, session-only, and are used without
automatic login or refresh. The Gemini key for X-Ray is request-only: it is
never stored on the server, in the DB, or in logs.

No personal YouTube API key is required. Outlier Hunter and Deep Scan retain
the desktop scraper's public YouTube WEB client default, which is not an
operator secret or a YouTube Data API key. `INNERTUBE_API_KEY` is an optional
override only. Gemini is optional and used only for X-Ray's AI analysis;
local keyword analysis does not require a Gemini key.

## Tests

```powershell
python -m unittest discover -s tests -v
```

## Deployment

See `docs/ALTARE_DEPLOY.md` for the live Altare direct Python server. The
previous Streamlit UI is retired in this version; a rollback snapshot of the
Streamlit-era code is kept under `deploy/rollback-2026-12-20/`.

### Combined Docker App (YouTube app + FreeLLMAPI)

To run this app and a self-hosted FreeLLMAPI endpoint (OpenAI-compatible
`/v1`, custom OpenAI-compatible providers) on one Altare app slot, use the
combined image in `Dockerfile`: Caddy routes by Host header to the YouTube app
(`127.0.0.1:8501`) or FreeLLMAPI (`127.0.0.1:3001`). Build/publish, Altare
variables, FreeLLMAPI admin/provider setup, cutover and rollback are documented
in `docs/COMBINED_DOCKER_DEPLOY.md`. **Deployed 2026-12-21** on Altare:

- YouTube: <https://yt-niche.go.altare.global>
- FreeLLMAPI: <https://yt-niche-llm.go.altare.global> (`/v1`)
