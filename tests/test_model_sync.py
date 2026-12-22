"""Tests for scripts/sync_provider_models.py (vendor model sync worker).

The script runs either inside the combined image (supervised `--loop` worker)
or on demand against the admin API.  These tests exercise the filtering,
Cloudflare metadata parsing, the add/test/disable flow, idempotency and
credential resolution with an in-memory fake API; no network is used.
"""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync_provider_models.py"

_spec = importlib.util.spec_from_file_location("sync_provider_models", SCRIPT)
sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync)


class FakeApi:
    def __init__(self, existing, test_results=None):
        self.models = [dict(m) for m in existing]
        self.keys = [
            {"id": 9, "platform": "nvidia", "enabled": True, "status": "healthy"},
            {"id": 10, "platform": "cloudflare", "enabled": True, "status": "healthy"},
        ]
        self.secrets = {9: "nv-secret-1234567890", 10: "acct12345678:cf-token-abcdef123"}
        self.test_results = test_results or {}
        self.next_id = 500
        self.created = []
        self.updated = []
        self.tested = []
        self.revealed = []
        self.login_count = 0

    def login(self, email, password):
        self.login_count += 1

    def list_models(self):
        return list(self.models)

    def list_keys(self):
        return list(self.keys)

    def reveal_key(self, key_id, password):
        self.revealed.append(key_id)
        return self.secrets[key_id]

    def create_model(self, payload):
        allowed = {
            "platform", "modelId", "displayName", "contextWindow", "rpmLimit",
            "rpdLimit", "tpmLimit", "tpdLimit", "monthlyTokenBudget",
            "supportsVision", "supportsTools", "keyId", "endpointScope",
        }
        extra = set(payload) - allowed
        if extra:
            raise AssertionError(f"unexpected create-model fields: {sorted(extra)}")
        for row in self.models:
            if row["platform"] == payload["platform"] and row["modelId"] == payload["modelId"]:
                raise sync.ApiError(409, "already exists")
        db_id = self.next_id
        self.next_id += 1
        self.models.append(
            {
                "id": db_id,
                "platform": payload["platform"],
                "modelId": payload["modelId"],
                "enabled": True,
                "source": "user",
            }
        )
        self.created.append({"id": db_id, **payload})
        return {"success": True, "id": db_id, "model": {"id": db_id, **payload}}

    def test_model(self, model_id):
        self.tested.append(model_id)
        row = next(m for m in self.models if m["id"] == model_id)
        return self.test_results.get(
            row["modelId"], {"success": True, "modelId": row["modelId"], "latencyMs": 12}
        )

    def update_model(self, model_id, patch):
        self.updated.append((model_id, dict(patch)))
        for row in self.models:
            if row["id"] == model_id:
                row.update(patch)
        return {"success": True}


NVIDIA_VENDOR = [
    "qwen/qwen4-35b-a3b",
    "moonshotai/kimi-k3.1-pro",
    "nvidia/embed-qa-4",
    "fastino/gliner2-pii",
    "nvidia/ai-synthetic-video-detector",
]

CF_VENDOR = [
    {"modelId": "@cf/openai/gpt-oss-120b", "contextWindow": 131072, "supportsTools": True, "supportsVision": False},
    {"modelId": "@cf/deepseek-ai/deepseek-v4.1-flash-1214", "contextWindow": 262144, "supportsTools": True, "supportsVision": False},
    {"modelId": "@cf/zai-org/glm-4.7-flash", "contextWindow": 131072, "supportsTools": True, "supportsVision": False},
]


class TestNvidiaFilter(unittest.TestCase):
    def test_excludes_embedding_and_classifier_models(self):
        keep = ["qwen/qwen4-35b-a3b", "moonshotai/kimi-k3.1-pro", "bigcode/starcoder2-15b"]
        drop = [
            "nvidia/embed-qa-4",
            "nvidia/llama-3.2-nv-embedqa-1b-v1",
            "nvidia/nvclip",
            "nvidia/ai-synthetic-video-detector",
            "fastino/gliner2-pii",
            "perplexity-ai/pplx-decider-v1.3",
            "nvidia/nemotron-3.5-decision-8b",
            "nvidia/llama-3.1-nemoguard-8b-topic-control",
            "snowflake/arctic-embed-l",
        ]
        for model_id in keep:
            self.assertTrue(sync.nvidia_chat_candidate(model_id), model_id)
        for model_id in drop:
            self.assertFalse(sync.nvidia_chat_candidate(model_id), model_id)

    def test_fetch_nvidia_reads_data_ids(self):
        captured = {}

        def fake_get(url, headers, timeout=60.0):
            captured["url"] = url
            captured["headers"] = headers
            return {"data": [{"id": "b/model"}, {"id": "a/model"}, {"id": "b/model"}]}

        original = sync._vendor_get_json
        sync._vendor_get_json = fake_get
        try:
            ids = sync.fetch_nvidia_model_ids("key-123")
        finally:
            sync._vendor_get_json = original
        self.assertEqual(ids, ["a/model", "b/model"])
        self.assertEqual(captured["url"], sync.NVIDIA_MODELS_URL)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer key-123")


class TestCloudflareParsing(unittest.TestCase):
    def test_parses_properties_and_keeps_only_text_generation(self):
        rows = [
            {
                "name": "@cf/deepseek-ai/deepseek-v4.1-flash-1214",
                "task": {"name": "Text Generation"},
                "properties": [
                    {"property_id": "context_window", "value": "262144"},
                    {"property_id": "function_calling", "value": True},
                    {"property_id": "require_workers_paid", "value": True},
                ],
            },
            {
                "name": "@cf/swiss-ai/apertus-v1.5-8b",
                "task": {"name": "Text Generation"},
                "properties": [
                    {"property_id": "context_window", "value": "131072"},
                    {"property_id": "vision", "value": "true"},
                    {"property_id": "function_calling", "value": "false"},
                ],
            },
            {
                "name": "@cf/baai/bge-large-en-v1.5",
                "task": {"name": "Text Embeddings"},
                "properties": [{"property_id": "context_window", "value": "512"}],
            },
            {
                "name": "@cf/meta/novita-mystery",
                "task": {"name": "Text Generation"},
                "properties": [],
            },
            {
                "name": "@cf/deepseek-ai/deepseek-v4.1-flash-1214",
                "task": {"name": "Text Generation"},
                "properties": [],
            },
        ]
        entries = sync.parse_cloudflare_chat_models(rows)
        by_id = {entry["modelId"]: entry for entry in entries}
        self.assertEqual(len(entries), 3)
        deepseek = by_id["@cf/deepseek-ai/deepseek-v4.1-flash-1214"]
        self.assertEqual(deepseek["contextWindow"], 262144)
        self.assertTrue(deepseek["supportsTools"])
        self.assertFalse(deepseek["supportsVision"])
        self.assertTrue(deepseek["paidOnly"])
        apertus = by_id["@cf/swiss-ai/apertus-v1.5-8b"]
        self.assertEqual(apertus["contextWindow"], 131072)
        self.assertFalse(apertus["supportsTools"])
        self.assertTrue(apertus["supportsVision"])
        self.assertFalse(apertus["paidOnly"])
        mystery = by_id["@cf/meta/novita-mystery"]
        self.assertIsNone(mystery["contextWindow"])
        self.assertFalse(mystery["supportsTools"])
        self.assertEqual([e["modelId"] for e in entries], sorted(by_id))

    def test_fetch_paginates_and_deduplicates(self):
        pages = {
            1: [
                {"name": f"@cf/a/model-{i:03d}", "task": {"name": "Text Generation"}, "properties": []}
                for i in range(99)
            ]
            + [{"name": "@cf/embed/x", "task": {"name": "Text Embeddings"}, "properties": []}],
            2: [
                {"name": "@cf/a/two", "task": {"name": "Text Generation"}, "properties": []},
            ],
        }
        calls = []

        def fake_get(url, headers, timeout=60.0):
            calls.append(url)
            page = int(url.rsplit("page=", 1)[1])
            return {"result": pages.get(page, []), "success": True}

        original = sync._vendor_get_json
        sync._vendor_get_json = fake_get
        try:
            entries = sync.fetch_cloudflare_models("acct", "tok")
        finally:
            sync._vendor_get_json = original
        ids = [e["modelId"] for e in entries]
        self.assertEqual(len(ids), 100)
        self.assertIn("@cf/a/model-000", ids)
        self.assertIn("@cf/a/two", ids)
        self.assertNotIn("@cf/embed/x", ids)
        self.assertTrue(calls[0].startswith("https://api.cloudflare.com/client/v4/accounts/acct/ai/models/search?"))
        # page 2 returned fewer than per_page rows, so pagination stopped there
        self.assertEqual(len(calls), 2)


class TestRunSync(unittest.TestCase):
    def _run(self, fake, logs, **kwargs):
        kwargs.setdefault("platforms", ("nvidia", "cloudflare"))
        kwargs.setdefault("nvidia_fetch", lambda secret: list(NVIDIA_VENDOR))
        kwargs.setdefault("cf_fetch", lambda acct, tok: [dict(e) for e in CF_VENDOR])
        kwargs.setdefault("sleep", lambda seconds: None)
        return sync.run_sync(fake, "admin-password", log=logs.append, **kwargs)

    def test_adds_missing_tests_and_disables_failed_rows(self):
        logs = []
        fake = FakeApi(
            existing=[
                {"id": 1, "platform": "nvidia", "modelId": "qwen/qwen4-35b-a3b", "enabled": True},
                {"id": 2, "platform": "cloudflare", "modelId": "@cf/openai/gpt-oss-120b", "enabled": True},
            ],
            test_results={
                "@cf/deepseek-ai/deepseek-v4.1-flash-1214": {
                    "success": False,
                    "error": "403 paid plan required for token cf-token-abcdef123",
                },
            },
        )
        summary = self._run(fake, logs)

        created_ids = [(c["platform"], c["modelId"]) for c in fake.created]
        self.assertEqual(
            created_ids,
            [
                ("nvidia", "moonshotai/kimi-k3.1-pro"),
                ("cloudflare", "@cf/deepseek-ai/deepseek-v4.1-flash-1214"),
                ("cloudflare", "@cf/zai-org/glm-4.7-flash"),
            ],
        )
        cf_deepseek = next(c for c in fake.created if c["modelId"].endswith("1214"))
        self.assertEqual(cf_deepseek["contextWindow"], 262144)
        self.assertTrue(cf_deepseek["supportsTools"])
        self.assertEqual(summary["added"], 3)
        self.assertEqual(summary["tested"], 3)
        self.assertEqual(summary["passed"], 2)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["disabled"], 1)
        self.assertEqual(len(fake.updated), 1)
        failed_id, patch = fake.updated[0]
        self.assertEqual(patch, {"enabled": False})
        self.assertEqual(next(m for m in fake.models if m["id"] == failed_id)["enabled"], False)

        joined = "\n".join(logs)
        self.assertNotIn("cf-token-abcdef123", joined, "provider token must be redacted from logs")
        self.assertNotIn("nv-secret-1234567890", joined)
        self.assertNotIn("admin-password", joined)
        self.assertIn("added [nvidia] moonshotai/kimi-k3.1-pro", joined)
        self.assertIn("test FAILED [cloudflare] @cf/deepseek-ai/deepseek-v4.1-flash-1214", joined)

    def test_second_run_is_idempotent(self):
        logs = []
        fake = FakeApi(
            existing=[
                {"id": 1, "platform": "nvidia", "modelId": "qwen/qwen4-35b-a3b", "enabled": True},
                {"id": 2, "platform": "cloudflare", "modelId": "@cf/openai/gpt-oss-120b", "enabled": True},
            ]
        )
        first = self._run(fake, logs)
        self.assertEqual(first["added"], 3)
        created_after_first = len(fake.created)
        second = self._run(fake, logs)
        self.assertEqual(second["added"], 0)
        self.assertEqual(second["tested"], 0)
        self.assertEqual(len(fake.created), created_after_first)
        # vendor lists: 2 chat NVIDIA rows (3 non-chat filtered) + 3 Cloudflare rows
        self.assertEqual(second["known"], 5)

    def test_dry_run_changes_nothing(self):
        logs = []
        fake = FakeApi(existing=[])
        summary = self._run(fake, logs, dry_run=True)
        self.assertEqual(fake.created, [])
        self.assertEqual(fake.updated, [])
        self.assertEqual(summary["added"], 0)
        self.assertTrue(any(line.startswith("would add [nvidia] qwen/qwen4-35b-a3b") for line in logs))
        self.assertTrue(any("would add [cloudflare] @cf/deepseek-ai/deepseek-v4.1-flash-1214" in line for line in logs))
        self.assertFalse(any("embed-qa-4" in line for line in logs))

    def test_conflict_on_create_is_not_an_error(self):
        logs = []
        fake = FakeApi(existing=[])
        original_create = fake.create_model

        def create_with_conflict(payload):
            if payload["platform"] == "nvidia" and payload["modelId"] == "qwen/qwen4-35b-a3b":
                raise sync.ApiError(409, 'Model "qwen/qwen4-35b-a3b" already exists for platform "nvidia"')
            return original_create(payload)

        fake.create_model = create_with_conflict
        summary = self._run(fake, logs)
        self.assertEqual(summary["errors"], [])
        self.assertTrue(any("already exists (409)" in line for line in logs))
        self.assertEqual(summary["added"], 4)

    def test_missing_platform_key_is_skipped(self):
        logs = []
        fake = FakeApi(existing=[])
        fake.keys = [k for k in fake.keys if k["platform"] == "nvidia"]
        summary = self._run(fake, logs)
        self.assertEqual(summary["added"], 2)  # only NVIDIA rows
        self.assertTrue(any("[cloudflare] no enabled stored API key; skipping" in line for line in logs))

    def test_test_failure_does_not_disable_when_testing_disabled(self):
        logs = []
        fake = FakeApi(existing=[], test_results={"@cf/zai-org/glm-4.7-flash": {"success": False, "error": "boom"}})
        summary = self._run(fake, logs, do_test=False)
        self.assertEqual(summary["tested"], 0)
        self.assertEqual(fake.tested, [])
        self.assertEqual(fake.updated, [])


class TestCredentialsAndHttp(unittest.TestCase):
    def test_resolves_admin_block_from_config_json(self):
        env = {
            "FREEAPI_CONFIG_JSON": json.dumps(
                {"admin": {"email": "admin@example.com", "password": "s3cret-pass"}, "routing": {"strategy": "balanced"}}
            )
        }
        self.assertEqual(sync.resolve_credentials(None, None, env), ("admin@example.com", "s3cret-pass"))
        env["MODEL_SYNC_EMAIL"] = "env@example.com"
        env["MODEL_SYNC_PASSWORD"] = "env-pass"
        self.assertEqual(sync.resolve_credentials(None, None, env), ("env@example.com", "env-pass"))
        self.assertEqual(sync.resolve_credentials("cli@example.com", "cli-pass", env), ("cli@example.com", "cli-pass"))
        self.assertEqual(sync.resolve_credentials(None, None, {"FREEAPI_CONFIG_JSON": "not json"}), (None, None))
        self.assertEqual(sync.resolve_credentials(None, None, {}), (None, None))

    def test_api_client_login_reveal_and_error_mapping(self):
        calls = []

        class FakeHttp:
            def request(self, method, url, headers=None, body=None, timeout=60.0):
                calls.append((method, url, dict(headers or {}), body))
                if url.endswith("/api/auth/login"):
                    return 200, {}, json.dumps({"token": "tok-abc"})
                if url.endswith("/api/keys/9/reveal"):
                    return 200, {}, json.dumps({"key": "nv-secret"})
                if url.endswith("/api/models"):
                    return 200, {}, json.dumps([{"platform": "nvidia", "modelId": "x"}])
                if url.endswith("/api/models/5/test"):
                    return 200, {}, json.dumps({"success": False, "error": "nope"})
                if url.endswith("/api/models/6"):
                    return 400, {}, json.dumps({"error": {"message": "bad model"}})
                return 404, {}, "{}"

        api = sync.FreeLlmApi("http://127.0.0.1:3001/", http=FakeHttp())
        api.login("a@b.c", "pw")
        self.assertEqual(api.token, "tok-abc")
        self.assertEqual(api.list_models(), [{"platform": "nvidia", "modelId": "x"}])
        self.assertEqual(api.reveal_key(9, "pw"), "nv-secret")
        self.assertEqual(api.test_model(5)["error"], "nope")
        with self.assertRaises(sync.ApiError) as ctx:
            api.update_model(6, {"enabled": False})
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("bad model", ctx.exception.message)

        login = calls[0]
        self.assertEqual(login[0], "POST")
        self.assertEqual(login[1], "http://127.0.0.1:3001/api/auth/login")
        reveal = next(c for c in calls if c[1].endswith("/reveal"))
        self.assertEqual(reveal[2].get("X-Reauth-Password"), "pw")
        self.assertEqual(reveal[2].get("Authorization"), "Bearer tok-abc")
        models_call = next(c for c in calls if c[1].endswith("/api/models") and c[0] == "GET")
        self.assertEqual(models_call[2].get("Authorization"), "Bearer tok-abc")


if __name__ == "__main__":
    unittest.main()
