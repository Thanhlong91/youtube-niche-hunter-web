#!/usr/bin/env python3
"""Register provider models that FreeLLMAPI's signed catalog does not carry yet.

FreeLLMAPI's model list comes from its signed catalog (curated upstream; a
free install receives the monthly snapshot), not from each provider's live
model list, so newly launched models can stay missing for weeks.  This script
uses FreeLLMAPI's own admin API (no upstream code or database changes) to add
the missing chat models for the built-in providers:

  nvidia      -> https://integrate.api.nvidia.com/v1/models (stored key)
  cloudflare  -> Workers AI model search, task "Text Generation" (stored key)

Each new model is created through ``POST /api/models`` (source='user', end of
the fallback chain) and verified with ``POST /api/models/{id}/test``; a model
that fails the test is disabled again so it never sits in front of working
rows.  Non-chat vendor entries (embeddings, rerankers, detectors, guardrails,
classifiers) are filtered out.

Run once (cron / Task Scheduler)::

    MODEL_SYNC_EMAIL=... MODEL_SYNC_PASSWORD=... \
        python scripts/sync_provider_models.py --base-url http://127.0.0.1:3001

or as the in-container worker: ``--loop`` (``[program:model_sync]`` in
``deploy/combined/supervisord.conf``).  Inside the container credentials are
read from ``FREEAPI_CONFIG_JSON`` (or ``FREEAPI_CONFIG_PATH``) ``admin`` block
when ``MODEL_SYNC_EMAIL`` / ``MODEL_SYNC_PASSWORD`` are not set.

Stdlib only, so it runs with the image's Python and with a bare Python 3 host.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

USER_AGENT = "youtube-niche-hunter-model-sync/1"

NVIDIA_MODELS_URL = "https://integrate.api.nvidia.com/v1/models"
CLOUDFLARE_MODELS_URL = (
    "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/models/search"
)
CLOUDFLARE_CHAT_TASK = "Text Generation"

# NVIDIA NIM lists embeddings, rerankers, detectors, PII extractors, guardrails
# and deciders on the same /v1/models endpoint.  None of those speak chat
# completions, so registering them as chat rows would only add always-failing
# entries to the fallback chain.
NVIDIA_NON_CHAT_RE = re.compile(
    r"(?:embed|rerank|nvclip|detector|gliner|pii|decid|decision|guard|moderation|classif|nemoretriever)",
    re.IGNORECASE,
)

DEFAULT_PLATFORMS = ("nvidia", "cloudflare")
DEFAULT_INTERVAL_HOURS = 12.0
DEFAULT_INITIAL_DELAY_SECONDS = 60.0
TEST_THROTTLE_RETRY_SECONDS = 6.0


# --------------------------------------------------------------------------
# HTTP plumbing (stdlib only)
# --------------------------------------------------------------------------


class HttpError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.message = message


class UrllibHttp:
    """Minimal JSON HTTP client returning ``(status, body_text)``."""

    def __init__(self, user_agent: str = USER_AGENT):
        self.user_agent = user_agent

    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60.0,
    ) -> tuple[int, dict[str, str], str]:
        req_headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        req_headers.update(headers or {})
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(resp.status)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                text = resp.read().decode("utf-8", errors="replace")
                return status, resp_headers, text
        except urllib.error.HTTPError as err:
            text = err.read().decode("utf-8", errors="replace") if err.fp else ""
            return int(err.code), {k.lower(): v for k, v in (err.headers or {}).items()}, text
        except urllib.error.URLError as err:
            raise HttpError(0, f"request failed: {err.reason}") from err
        except TimeoutError as err:
            raise HttpError(0, "request timed out") from err


def _short(text: str, limit: int = 240) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _error_message(text: str) -> str:
    """Extract a readable message from FreeLLMAPI's JSON error bodies."""
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return _short(text)
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err
            return _short(str(msg))
        if isinstance(err, str):
            return _short(err)
        for key in ("message", "detail"):
            if payload.get(key):
                return _short(str(payload[key]))
    return _short(text)


# --------------------------------------------------------------------------
# FreeLLMAPI admin API client
# --------------------------------------------------------------------------


class FreeLlmApi:
    def __init__(self, base_url: str, http: UrllibHttp | None = None, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.http = http or UrllibHttp()
        self.timeout = timeout
        self.token: str | None = None

    def _json(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        req_headers: dict[str, str] = {}
        if self.token:
            req_headers["Authorization"] = f"Bearer {self.token}"
        data: bytes | None = None
        if body is not None:
            req_headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req_headers.update(headers or {})
        status, _, text = self.http.request(
            method,
            self.base_url + path,
            req_headers,
            data,
            timeout if timeout is not None else self.timeout,
        )
        if status >= 400:
            raise ApiError(status, _error_message(text))
        if not text.strip():
            return None
        try:
            return json.loads(text)
        except ValueError as err:
            raise ApiError(status, f"invalid JSON response: {_short(text)}") from err

    # -- auth -------------------------------------------------------------
    def login(self, email: str, password: str) -> None:
        payload = self._json("POST", "/api/auth/login", {"email": email, "password": password})
        token = payload.get("token") if isinstance(payload, dict) else None
        if not token:
            raise ApiError(502, "login response did not include a token")
        self.token = token

    # -- reads ------------------------------------------------------------
    def list_models(self) -> list[dict[str, Any]]:
        payload = self._json("GET", "/api/models", timeout=max(self.timeout, 120.0))
        if isinstance(payload, dict):
            payload = payload.get("models") or payload.get("data") or []
        return payload if isinstance(payload, list) else []

    def list_keys(self) -> list[dict[str, Any]]:
        payload = self._json("GET", "/api/keys")
        if isinstance(payload, dict):
            payload = payload.get("keys") or []
        return payload if isinstance(payload, list) else []

    # -- key reveal (requires the dashboard password again) ---------------
    def reveal_key(self, key_id: int, password: str) -> str:
        payload = self._json(
            "POST",
            f"/api/keys/{int(key_id)}/reveal",
            headers={"X-Reauth-Password": password},
        )
        key = payload.get("key") if isinstance(payload, dict) else None
        if not key:
            raise ApiError(502, "key reveal returned no key")
        return str(key)

    # -- writes -----------------------------------------------------------
    def create_model(self, payload: dict[str, Any]) -> dict[str, Any]:
        created = self._json("POST", "/api/models", payload)
        return created if isinstance(created, dict) else {}

    def test_model(self, model_db_id: int) -> dict[str, Any]:
        result = self._json(
            "POST",
            f"/api/models/{int(model_db_id)}/test",
            {},
            timeout=max(self.timeout, 120.0),
        )
        return result if isinstance(result, dict) else {}

    def update_model(self, model_db_id: int, patch: dict[str, Any]) -> Any:
        return self._json("PATCH", f"/api/models/{int(model_db_id)}", patch)


# --------------------------------------------------------------------------
# Vendor model lists
# --------------------------------------------------------------------------


def _vendor_get_json(url: str, headers: dict[str, str], timeout: float = 60.0) -> Any:
    http = UrllibHttp()
    try:
        status, _, text = http.request("GET", url, headers, None, timeout)
    except Exception as err:  # urllib failures (URLError already wrapped)
        if isinstance(err, HttpError):
            raise RuntimeError(err.message) from err
        raise
    if status >= 400:
        raise RuntimeError(f"HTTP {status}: {_short(text)}")
    try:
        return json.loads(text)
    except ValueError as err:
        raise RuntimeError(f"invalid JSON: {_short(text)}") from err


def fetch_nvidia_model_ids(api_key: str, timeout: float = 60.0) -> list[str]:
    payload = _vendor_get_json(
        NVIDIA_MODELS_URL,
        {"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        timeout,
    )
    rows = payload.get("data") if isinstance(payload, dict) else payload
    ids = [str(row.get("id")) for row in rows or [] if isinstance(row, dict) and row.get("id")]
    return sorted(dict.fromkeys(ids))


def nvidia_chat_candidate(model_id: str) -> bool:
    return not NVIDIA_NON_CHAT_RE.search(model_id)


def _prop_map(properties: Any) -> dict[str, Any]:
    if isinstance(properties, dict):
        return properties
    props: dict[str, Any] = {}
    if isinstance(properties, list):
        for item in properties:
            if isinstance(item, dict) and item.get("property_id"):
                props[str(item["property_id"])] = item.get("value")
    return props


def _prop_flag(value: Any) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in ("", "false", "no", "0", "none")
    return bool(value)


def _prop_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(float(str(value).replace(",", "").strip()))
    except (ValueError, TypeError):
        return None
    return parsed if parsed > 0 else None


def parse_cloudflare_chat_models(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn Workers AI model-search rows into chat model metadata."""
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        task = row.get("task") if isinstance(row.get("task"), dict) else {}
        if not name or task.get("name") != CLOUDFLARE_CHAT_TASK or name in seen:
            continue
        seen.add(name)
        props = _prop_map(row.get("properties"))
        entries.append(
            {
                "modelId": str(name),
                "contextWindow": _prop_int(props.get("context_window")),
                "supportsTools": _prop_flag(props.get("function_calling")),
                "supportsVision": _prop_flag(props.get("vision")),
                "paidOnly": _prop_flag(props.get("require_workers_paid")),
            }
        )
    entries.sort(key=lambda entry: entry["modelId"])
    return entries


def fetch_cloudflare_models(
    account_id: str,
    api_token: str,
    timeout: float = 60.0,
    max_pages: int = 10,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    base = CLOUDFLARE_MODELS_URL.format(account_id=urllib.parse.quote(account_id, safe=""))
    for page in range(1, max_pages + 1):
        query = urllib.parse.urlencode({"per_page": 100, "page": page})
        payload = _vendor_get_json(
            f"{base}?{query}",
            {"Authorization": f"Bearer {api_token}", "Accept": "application/json"},
            timeout,
        )
        page_rows = payload.get("result") if isinstance(payload, dict) else None
        page_rows = page_rows or []
        fresh = [row for row in page_rows if isinstance(row, dict) and row.get("name") not in seen]
        for row in fresh:
            seen.add(str(row.get("name")))
            rows.append(row)
        if len(page_rows) < 100 or not fresh:
            break
    return parse_cloudflare_chat_models(rows)


# --------------------------------------------------------------------------
# Sync
# --------------------------------------------------------------------------


def redact(text: str, *secrets: str | None) -> str:
    """Remove secrets (and their colon-separated parts) from log text."""
    out = str(text)
    for secret in secrets:
        if not secret:
            continue
        for part in {secret, *secret.split(":")}:
            if len(part) >= 8:
                out = out.replace(part, "***")
    return out


def pick_key(keys: Iterable[dict[str, Any]], platform: str) -> dict[str, Any] | None:
    candidates = [
        key
        for key in keys
        if isinstance(key, dict)
        and key.get("platform") == platform
        and key.get("enabled", True)
        and str(key.get("status", "healthy")).lower() not in ("invalid", "disabled")
    ]
    for key in candidates:
        if str(key.get("status", "")).lower() == "healthy":
            return key
    return candidates[0] if candidates else None


def _candidate_payloads(
    platform: str,
    secret: str,
    nvidia_fetch: Callable[[str], list[str]],
    cf_fetch: Callable[[str, str], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    if platform == "nvidia":
        ids = nvidia_fetch(secret)
        return [
            {"platform": "nvidia", "modelId": model_id, "displayName": model_id}
            for model_id in ids
            if model_id and nvidia_chat_candidate(model_id)
        ]
    if platform == "cloudflare":
        sep = secret.find(":")
        if sep <= 0:
            raise ValueError('Cloudflare key is not in "account_id:api_token" format')
        entries = cf_fetch(secret[:sep], secret[sep + 1 :])
        payloads: list[dict[str, Any]] = []
        for entry in entries:
            payload: dict[str, Any] = {
                "platform": "cloudflare",
                "modelId": entry["modelId"],
                "displayName": entry["modelId"],
                "supportsTools": bool(entry.get("supportsTools")),
                "supportsVision": bool(entry.get("supportsVision")),
            }
            if entry.get("contextWindow"):
                payload["contextWindow"] = entry["contextWindow"]
            payloads.append(payload)
        return payloads
    raise ValueError(f"unsupported platform: {platform}")


def run_sync(
    api: FreeLlmApi,
    password: str,
    platforms: Iterable[str] = DEFAULT_PLATFORMS,
    *,
    do_test: bool = True,
    dry_run: bool = False,
    log: Callable[[str], Any] = print,
    sleep: Callable[[float], Any] = time.sleep,
    nvidia_fetch: Callable[[str], list[str]] | None = None,
    cf_fetch: Callable[[str, str], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Add missing provider chat models and test the newly created rows."""
    nvidia_fetch = nvidia_fetch or fetch_nvidia_model_ids
    cf_fetch = cf_fetch or fetch_cloudflare_models

    models = api.list_models()
    existing = {
        (str(model.get("platform")), str(model.get("modelId")))
        for model in models
        if isinstance(model, dict)
    }
    keys = api.list_keys()
    summary: dict[str, Any] = {
        "added": 0,
        "tested": 0,
        "passed": 0,
        "failed": 0,
        "disabled": 0,
        "known": 0,
        "errors": [],
    }

    for platform in platforms:
        key_row = pick_key(keys, platform)
        if key_row is None:
            log(f"[{platform}] no enabled stored API key; skipping")
            continue
        try:
            secret = api.reveal_key(int(key_row["id"]), password)
        except Exception as err:
            log(f"[{platform}] cannot reveal stored key #{key_row.get('id')}: {err}; skipping")
            continue
        try:
            candidates = _candidate_payloads(platform, secret, nvidia_fetch, cf_fetch)
        except Exception as err:
            log(f"[{platform}] vendor model list failed: {redact(str(err), secret)}")
            summary["errors"].append(f"{platform}: vendor list failed")
            continue

        missing = [c for c in candidates if (platform, str(c["modelId"])) not in existing]
        summary["known"] += len(candidates) - len(missing)
        log(
            f"[{platform}] vendor chat models: {len(candidates)}, "
            f"already known: {len(candidates) - len(missing)}, new: {len(missing)}"
        )

        for candidate in missing:
            model_id = str(candidate["modelId"])
            tag = f"[{platform}] {model_id}"
            if dry_run:
                extra = " (workers paid plan required)" if candidate.get("paidOnly") else ""
                log(f"would add {tag}{extra}")
                continue
            try:
                created = api.create_model(candidate)
            except ApiError as err:
                if err.status == 409:
                    log(f"{tag} already exists (409)")
                    existing.add((platform, model_id))
                    continue
                message = redact(err.message, secret)
                log(f"{tag} could not add: {message}")
                summary["errors"].append(f"{platform}/{model_id}: add failed ({err.status})")
                continue
            except Exception as err:
                message = redact(str(err), secret)
                log(f"{tag} could not add: {message}")
                summary["errors"].append(f"{platform}/{model_id}: add failed")
                continue

            summary["added"] += 1
            existing.add((platform, model_id))
            db_id = created.get("id")
            log(f"added {tag} (row {db_id})")

            if not do_test or not isinstance(db_id, int):
                continue
            summary["tested"] += 1
            sleep(0.2)
            result: dict[str, Any] = {}
            for attempt in range(2):
                try:
                    result = api.test_model(db_id)
                except ApiError as err:
                    result = {"success": False, "error": err.message, "status": err.status}
                    if err.status == 429 and attempt == 0:
                        sleep(TEST_THROTTLE_RETRY_SECONDS)
                        continue
                except Exception as err:
                    result = {"success": False, "error": str(err)}
                break
            if result.get("success"):
                summary["passed"] += 1
                log(f"test OK {tag} ({result.get('latencyMs', '?')} ms)")
                continue
            summary["failed"] += 1
            error_text = redact(str(result.get("error") or "unknown error"), secret)
            log(f"test FAILED {tag}: {_short(error_text, 200)}; disabling")
            try:
                api.update_model(db_id, {"enabled": False})
                summary["disabled"] += 1
            except Exception as err:
                log(f"could not disable {tag}: {redact(str(err), secret)}")
                summary["errors"].append(f"{platform}/{model_id}: disable failed")

    log(
        "summary: added={added} tested={tested} passed={passed} failed={failed} "
        "disabled={disabled} known={known} errors={errors}".format(
            **{**summary, "errors": len(summary["errors"])}
        )
    )
    return summary


# --------------------------------------------------------------------------
# Config / CLI
# --------------------------------------------------------------------------


def log_line(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"{stamp} [model-sync] {message}", flush=True)


def parse_config_credentials(raw: str | None) -> tuple[str | None, str | None]:
    """Read admin.email / admin.password from a FREEAPI_CONFIG_JSON value."""
    if not raw or not raw.strip():
        return None, None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None, None
    admin = payload.get("admin") if isinstance(payload, dict) else None
    if not isinstance(admin, dict):
        return None, None
    email = admin.get("email")
    password = admin.get("password")
    return (str(email) if email else None, str(password) if password else None)


def resolve_credentials(
    cli_email: str | None,
    cli_password: str | None,
    environ: dict[str, str] | None = None,
) -> tuple[str | None, str | None]:
    env = environ if environ is not None else dict(os.environ)
    email = cli_email or env.get("MODEL_SYNC_EMAIL")
    password = cli_password or env.get("MODEL_SYNC_PASSWORD")
    if email and password:
        return email, password
    raw = env.get("FREEAPI_CONFIG_JSON")
    if not raw:
        path = env.get("FREEAPI_CONFIG_PATH")
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    raw = handle.read()
            except OSError:
                raw = None
    cfg_email, cfg_password = parse_config_credentials(raw)
    return email or cfg_email, password or cfg_password


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    try:
        return float(raw) if raw not in (None, "") else default
    except ValueError:
        return default


def _env_platforms() -> list[str]:
    raw = os.environ.get("MODEL_SYNC_PLATFORMS", "")
    platforms = [part.strip().lower() for part in raw.split(",") if part.strip()]
    return [p for p in platforms if p in DEFAULT_PLATFORMS] or list(DEFAULT_PLATFORMS)


def _sync_enabled() -> bool:
    raw = os.environ.get("MODEL_SYNC_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "off", "no", "disabled")


def run_once(args: argparse.Namespace, email: str, password: str) -> dict[str, Any]:
    api = FreeLlmApi(args.base_url, timeout=args.timeout)
    api.login(email, password)
    return run_sync(
        api,
        password,
        platforms=args.platforms,
        do_test=not args.no_test,
        dry_run=args.dry_run,
        log=log_line,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--base-url",
        default=os.environ.get("MODEL_SYNC_BASE_URL") or os.environ.get("FREELLMAPI_URL") or "http://127.0.0.1:3001",
        help="FreeLLMAPI origin (default: env MODEL_SYNC_BASE_URL or http://127.0.0.1:3001)",
    )
    parser.add_argument("--email", default=None, help="FreeLLMAPI admin email (else MODEL_SYNC_EMAIL or FREEAPI_CONFIG_JSON)")
    parser.add_argument("--password", default=None, help="FreeLLMAPI admin password (else MODEL_SYNC_PASSWORD or FREEAPI_CONFIG_JSON)")
    parser.add_argument(
        "--platforms",
        default=",".join(_env_platforms()),
        help="comma-separated platforms to sync (default: env MODEL_SYNC_PLATFORMS or nvidia,cloudflare)",
    )
    parser.add_argument("--no-test", action="store_true", default=os.environ.get("MODEL_SYNC_TEST", "1").strip().lower() in ("0", "false", "off", "no"), help="skip the post-add model test")
    parser.add_argument("--dry-run", action="store_true", help="print what would be added, change nothing")
    parser.add_argument("--loop", action="store_true", help="run forever, every --interval-hours (in-container worker)")
    parser.add_argument(
        "--interval-hours",
        type=float,
        default=_env_float("MODEL_SYNC_INTERVAL_HOURS", DEFAULT_INTERVAL_HOURS),
        help="hours between runs in --loop mode (default 12)",
    )
    parser.add_argument(
        "--initial-delay",
        type=float,
        default=_env_float("MODEL_SYNC_INITIAL_DELAY_SECONDS", DEFAULT_INITIAL_DELAY_SECONDS),
        help="seconds to wait before the first --loop run (default 60)",
    )
    parser.add_argument("--timeout", type=float, default=60.0, help="HTTP timeout in seconds")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.platforms = [p.strip().lower() for p in str(args.platforms).split(",") if p.strip()]
    unknown = [p for p in args.platforms if p not in DEFAULT_PLATFORMS]
    if unknown:
        log_line(f"unsupported platform(s): {', '.join(unknown)}")
        return 2

    email, password = resolve_credentials(args.email, args.password)

    if not args.loop:
        if not email or not password:
            log_line(
                "missing admin credentials: set MODEL_SYNC_EMAIL and MODEL_SYNC_PASSWORD "
                "(or FREEAPI_CONFIG_JSON with an admin block)"
            )
            return 2
        try:
            run_once(args, email, password)
        except Exception as err:
            log_line(f"sync failed: {err}")
            return 1
        return 0

    if not _sync_enabled():
        log_line("disabled via MODEL_SYNC_ENABLED; idling")
        while True:
            time.sleep(3600)

    log_line(
        f"worker starting: base={args.base_url} platforms={','.join(args.platforms)} "
        f"interval={args.interval_hours:g}h test={'off' if args.no_test else 'on'}"
    )
    if args.initial_delay > 0:
        time.sleep(args.initial_delay)
    interval_seconds = max(300.0, args.interval_hours * 3600.0)
    retry_seconds = min(900.0, interval_seconds)
    while True:
        started = time.time()
        wait_seconds = interval_seconds
        if not email or not password:
            log_line(
                "no admin credentials (set FREEAPI_CONFIG_JSON admin block or "
                "MODEL_SYNC_EMAIL/MODEL_SYNC_PASSWORD); retrying in 1h"
            )
            wait_seconds = 3600.0
        else:
            try:
                run_once(args, email, password)
            except Exception as err:
                log_line(f"sync failed: {err}; retrying in {retry_seconds / 60:g} min")
                wait_seconds = retry_seconds
        elapsed = time.time() - started
        time.sleep(max(30.0, wait_seconds - elapsed))


if __name__ == "__main__":
    sys.exit(main())
