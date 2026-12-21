#!/bin/sh
set -eu

log() {
    printf '[entrypoint] %s\n' "$*"
}

DATA_ROOT="${DATA_ROOT:-/data}"
YOUTUBE_DATA="${YOUTUBE_NICHE_DATA_DIR:-$DATA_ROOT/youtube}"
LLM_DATA="$DATA_ROOT/freellmapi"
LLM_DB="${FREEAPI_DB_PATH:-$LLM_DATA/freeapi.db}"
LLM_KEY_FILE="$LLM_DATA/.encryption-key"
TMP_ROOT="${TMPDIR:-$DATA_ROOT/tmp}"

mkdir -p "$YOUTUBE_DATA" "$LLM_DATA" "$TMP_ROOT" "$(dirname "$LLM_DB")"
chmod 700 "$LLM_DATA" 2>/dev/null || true

export PORT="${PORT:-8080}"
export YOUTUBE_NICHE_DATA_DIR="$YOUTUBE_DATA"
export FREEAPI_DB_PATH="$LLM_DB"
export TMPDIR="$TMP_ROOT"
export TMP="$TMP_ROOT"
export TEMP="$TMP_ROOT"
export NODE_ENV="${NODE_ENV:-production}"
export TRUST_PROXY="${TRUST_PROXY:-1}"
export FREELLMAPI_INSTALL_METHOD="${FREELLMAPI_INSTALL_METHOD:-docker}"
export YOUTUBE_LLM_BASE_URL="${YOUTUBE_LLM_BASE_URL:-http://127.0.0.1:3001/v1}"

# ---------------------------------------------------------------------------
# FreeLLMAPI encryption key.
# FreeLLMAPI refuses to start with NODE_ENV=production unless ENCRYPTION_KEY is
# set. When no env var is supplied, persist a 32-byte hex key under /data so
# provider keys stored in SQLite stay decryptable after restarts and redeploys.
# The env var wins if explicitly set (set it before first boot if you use one).
# ---------------------------------------------------------------------------
case "${ENCRYPTION_KEY:-}" in
    "" | "your-64-char-hex-key-here")
        if [ ! -s "$LLM_KEY_FILE" ]; then
            log "generating FreeLLMAPI encryption key at $LLM_KEY_FILE"
            (
                umask 077
                node -e "process.stdout.write(require('crypto').randomBytes(32).toString('hex'))" > "$LLM_KEY_FILE"
            )
        fi
        ENCRYPTION_KEY="$(tr -d '\r\n' < "$LLM_KEY_FILE")"
        export ENCRYPTION_KEY
        chmod 600 "$LLM_KEY_FILE" 2>/dev/null || true
        log "using FreeLLMAPI encryption key from $LLM_KEY_FILE"
        ;;
    *)
        log "using FreeLLMAPI encryption key from the ENCRYPTION_KEY variable"
        ;;
esac

case "$ENCRYPTION_KEY" in
    *[!0-9a-fA-F]*)
        log "ENCRYPTION_KEY must contain only hex characters (64 of them)"
        exit 1
        ;;
esac
if [ "${#ENCRYPTION_KEY}" -ne 64 ]; then
    log "ENCRYPTION_KEY must be 64 hex characters (32 bytes); got ${#ENCRYPTION_KEY}"
    exit 1
fi

# ---------------------------------------------------------------------------
# Hostnames routed to FreeLLMAPI. Accepts a bare hostname (recommended) and
# tolerates an accidental scheme, path, port or trailing dot.
# ---------------------------------------------------------------------------
normalize_host() {
    printf '%s' "$1" \
        | tr '[:upper:]' '[:lower:]' \
        | sed -e 's#^[a-z][a-z0-9+.-]*://##' -e 's#/.*$##' -e 's#\.$##' -e 's#:[0-9]*$##' -e 's#\.$##'
}

LLM_HOST="$(normalize_host "${LLM_HOST:-}")"
LLM_HOST_ALT="$(normalize_host "${LLM_HOST_ALT:-}")"
export LLM_HOST="${LLM_HOST:-llm.invalid}"
export LLM_HOST_ALT="${LLM_HOST_ALT:-llm-alt.invalid}"

log "public port: $PORT; FreeLLMAPI host: $LLM_HOST (alias: $LLM_HOST_ALT)"
log "YouTube data: $YOUTUBE_NICHE_DATA_DIR; FreeLLMAPI DB: $FREEAPI_DB_PATH"
if [ "$LLM_HOST" = "llm.invalid" ]; then
    log "WARNING: LLM_HOST is not set; only the YouTube app is reachable until it is configured"
fi

exec /usr/local/bin/supervisord -n -c /etc/supervisor/supervisord.conf
