# YouTube Niche Hunter Web

Streamlit web port of YouTube Niche Hunter.

## Scope

The web version keeps keyword search, deep scan, saturation, X-Ray,
monetization, transcript export, watchlist, sessions, and Outlier seed-channel
scans. Home Feed and automatic cookie refresh are removed.

## Local run

```powershell
python -m pip install -r requirements.txt
$env:PORT = "8501"
python -m streamlit run app.py --server.address 0.0.0.0 --server.port $env:PORT --server.headless true
```

The app is designed for Altare App Hosting. It reads `$PORT` through the
Procfile and writes runtime data under `data/`.

The hosted app is public. Do not enter a key or upload YouTube cookies if the
URL is shared. Cookie uploads are optional, session-only, and are used without
automatic login or refresh.

No personal YouTube API key is required. Outlier Hunter and Deep Scan retain
the desktop scraper's public YouTube WEB client default, which is not an
operator secret or a YouTube Data API key. `INNERTUBE_API_KEY` is an optional
override only. Gemini is optional and used only for X-Ray's AI analysis;
local keyword analysis does not require a Gemini key.
