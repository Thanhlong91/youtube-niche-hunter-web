# syntax=docker/dockerfile:1.7
#
# Combined image for one Altare Docker App slot:
#   - YouTube Niche Hunter (FastAPI + static SPA) on 127.0.0.1:8501
#   - FreeLLMAPI v0.16.80 (unmodified upstream build) on 127.0.0.1:3001
#   - Caddy on the public port (default 8080) routing by Host header
#
# Only the Host header selects the service:
#   $LLM_HOST / $LLM_HOST_ALT -> FreeLLMAPI (dashboard, /api/*, /v1/*)
#   anything else             -> YouTube Niche Hunter
#
# Build: docker build -t youtube-niche-hunter-combined:local .
# Docs:  docs/COMBINED_DOCKER_DEPLOY.md

ARG NODE_IMAGE=node:24.22.2-bookworm-slim
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG CADDY_IMAGE=caddy:2.10-alpine
ARG FREELLMAPI_REPO=https://github.com/tashfeenahmed/freellmapi.git
ARG FREELLMAPI_REF=v0.16.80
ARG FREELLMAPI_COMMIT=0e1bfea4f0de89319bc45283bf824252a51af651

# ---------- Caddy (static binary) ----------
# hadolint ignore=DL3006
FROM ${CADDY_IMAGE} AS caddy

# ---------- FreeLLMAPI: build from pinned upstream source ----------
# hadolint ignore=DL3006
FROM ${NODE_IMAGE} AS freellmapi-build

ARG FREELLMAPI_REPO
ARG FREELLMAPI_REF
ARG FREELLMAPI_COMMIT

# git fetches the release tag; the toolchain is needed only if better-sqlite3
# has no prebuilt binary for this platform.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git python3 make g++ \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --depth 1 --branch "${FREELLMAPI_REF}" "${FREELLMAPI_REPO}" /src \
    && test "$(git -C /src rev-parse HEAD)" = "${FREELLMAPI_COMMIT}"

WORKDIR /src
RUN npm ci
# hadolint ignore=DL3059
RUN npm run build

# Production-only node_modules with the same manifest pruning as upstream's
# Dockerfile (server + shared workspaces; client/CLI dev deps are build-only).
FROM freellmapi-build AS freellmapi-prod-deps
WORKDIR /prod
COPY --from=freellmapi-build /src/package.json /src/package-lock.json ./
COPY --from=freellmapi-build /src/shared/package.json ./shared/
COPY --from=freellmapi-build /src/server/package.json ./server/
COPY --from=freellmapi-build /src/client/package.json ./client/
COPY --from=freellmapi-build /src/cli/package.json ./cli/
RUN npm pkg delete devDependencies workspaces \
    && npm pkg set 'workspaces[0]=shared' 'workspaces[1]=server' \
    && npm ci --omit=dev \
    && npm ls --omit=dev --all \
    && mkdir -p /prod/server/node_modules

# ---------- Final runtime ----------
# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE} AS runtime

ARG FREELLMAPI_COMMIT

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    NODE_ENV=production \
    PORT=8080

WORKDIR /app

# libstdc++6 covers the copied Node binary on the Debian slim base.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

# Internet-facing services run as this unprivileged user (supervisord user=).
# The entrypoint starts as root only long enough to repair /data ownership and
# generate the encryption key, then hands off to supervisord.
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --create-home --shell /usr/sbin/nologin app

# Node binary from the same Debian bookworm generation as the build stage, so
# the compiled better-sqlite3 native module loads against the matching glibc.
COPY --from=freellmapi-build /usr/local/bin/node /usr/local/bin/node

# FreeLLMAPI runtime layout mirrors its official image under /app/freellmapi.
COPY --from=freellmapi-prod-deps /prod/package.json /prod/package-lock.json ./freellmapi/
COPY --from=freellmapi-prod-deps /prod/node_modules ./freellmapi/node_modules
COPY --from=freellmapi-prod-deps /prod/server/node_modules ./freellmapi/server/node_modules
COPY --from=freellmapi-build /src/shared ./freellmapi/shared
COPY --from=freellmapi-build /src/server/package.json ./freellmapi/server/package.json
COPY --from=freellmapi-build /src/desktop/package.json ./freellmapi/desktop/package.json
COPY --from=freellmapi-build /src/server/dist ./freellmapi/server/dist
COPY --from=freellmapi-build /src/client/dist ./freellmapi/client/dist

# Same runtime self-check as upstream's Dockerfile, run against this image's
# layout: the native sqlite module, sharp and the nested undici dispatcher must
# load from the pruned production node_modules.
RUN --network=none set -eu \
    && test -f /app/freellmapi/server/dist/index.js \
    && test -f /app/freellmapi/client/dist/index.html \
    && node --input-type=module -e "\
import { createRequire } from 'node:module'; \
import { unlinkSync } from 'node:fs'; \
const require = createRequire('/app/freellmapi/server/package.json'); \
const Database = require('better-sqlite3'); \
const db = new Database('/tmp/.build-check.db'); \
if (db.prepare('select 1 as ok').get().ok !== 1) throw new Error('sqlite check failed'); \
db.close(); \
unlinkSync('/tmp/.build-check.db'); \
const sharp = require('sharp'); \
await sharp({ create: { width: 1, height: 1, channels: 3, background: '#000' } }).png().toBuffer(); \
require('undici'); \
console.log('freellmapi runtime deps ok'); \
"

COPY --from=caddy /usr/bin/caddy /usr/local/bin/caddy

# YouTube Niche Hunter (unchanged application code)
WORKDIR /app/youtube
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt supervisor

COPY config.py models.py ./
COPY analysis ./analysis
COPY api ./api
COPY db ./db
COPY scrapers ./scrapers
COPY utils ./utils
COPY web ./web
# Altare's edge caches CSS/JS by exact URL, so a deploy must use new URLs for
# changed assets. Emit a copy of the static frontend whose HTML references and
# relative ES module imports all carry ?v=<content hash> (source files stay
# unversioned for local development).
COPY deploy/combined/version_frontend.py /tmp/version_frontend.py
COPY frontend /tmp/frontend-src
RUN python /tmp/version_frontend.py /tmp/frontend-src /app/youtube/frontend \
    && rm -rf /tmp/frontend-src /tmp/version_frontend.py

# Vendor model sync worker: registers provider chat models that FreeLLMAPI's
# signed catalog does not carry yet through FreeLLMAPI's own admin API on
# loopback (supervisord [program:model_sync]). Stdlib only.
COPY scripts/sync_provider_models.py /app/model-sync/sync_provider_models.py

# Container process configuration
COPY deploy/combined/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY deploy/combined/healthcheck.mjs /usr/local/bin/healthcheck.mjs
COPY deploy/combined/supervisord.conf /etc/supervisor/supervisord.conf
COPY deploy/combined/Caddyfile /etc/caddy/Caddyfile

# Shown on FreeLLMAPI's dashboard as the running release.
ENV FREELLMAPI_COMMIT_SHA=${FREELLMAPI_COMMIT}

RUN chmod 755 /usr/local/bin/entrypoint.sh \
    && python -m py_compile /app/model-sync/sync_provider_models.py \
    && caddy version \
    && node --version \
    && python -c "import fastapi, uvicorn, yt_dlp, imageio_ffmpeg, pandas, supervisor; print('runtime imports ok')"

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=10s --start-period=45s --retries=3 \
    CMD ["node", "/usr/local/bin/healthcheck.mjs"]

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
