"""Node-based tests for frontend/js/store.js state reconciliation.

The browser must not get stuck showing a running job when an SSE status frame is
missed (for example after a container deploy silently breaks the EventSource
connection).  These tests exercise the plain ES module with Node's built-in
runner; the test is skipped when Node is not installed.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND_JS = ROOT / "frontend" / "js"

HARNESS = r"""
import assert from "node:assert/strict";
import { state, applyHello, pushStatus, refreshSession } from "./store.mjs";

let fetchImpl = async () => { throw new Error("fetch stub not configured"); };
globalThis.fetch = (...args) => fetchImpl(...args);

function response(payload) {
  return {
    ok: true,
    status: 200,
    json: async () => payload,
  };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 25));

// 1. A reconnect hello with active_job: null must reconcile stale local state.
// This is the production regression: backend finished while the stream was
// dead, hello carries active_job=null, and the old code ignored it.
let calls = 0;
const finished = {
  active_job: null,
  last_job: { job_id: "job-1", state: "done", progress: 100 },
  channels: [{ channel_id: "UC1" }],
  tools: {},
};
state.session = {
  active_job: { job_id: "job-1", state: "running", progress: 20 },
  last_job: null,
  channels: [],
  tools: {},
};
fetchImpl = async (path) => {
  assert.equal(path, "/api/session");
  calls += 1;
  return response(finished);
};
applyHello({ logs: [], last_seq: 0, active_job: null, tool_jobs: {}, download: null });
await tick();
assert.ok(calls >= 1, "applyHello must refresh the session snapshot");
assert.equal(state.session.active_job, null, "stale active_job must be cleared");
assert.equal(state.session.channels.length, 1, "finished channels must be loaded");

// 2. A status frame for a job the local snapshot does not know yet (status can
// arrive before the POST handler's refreshSession resolves) must reconcile.
state.session = { active_job: null, last_job: null, channels: [], tools: {} };
let statusCalls = 0;
fetchImpl = async () => {
  statusCalls += 1;
  return response({
    active_job: { job_id: "job-2", state: "running", progress: 20 },
    last_job: null,
    channels: [],
    tools: {},
  });
};
pushStatus({ job_id: "job-2", state: "running", progress: 20 });
await tick();
assert.ok(statusCalls >= 1, "unknown status frame must trigger a session refresh");

// 3. Terminal status refreshes; if that refresh fails, it retries.
state.session = {
  active_job: { job_id: "job-3", state: "running", progress: 20 },
  last_job: null,
  channels: [],
  tools: {},
};
let attempts = 0;
fetchImpl = async () => {
  attempts += 1;
  if (attempts === 1) throw new TypeError("Failed to fetch");
  return response({
    active_job: null,
    last_job: { job_id: "job-3", state: "done", progress: 100 },
    channels: [{ channel_id: "UC3" }],
    tools: {},
  });
};
pushStatus({ job_id: "job-3", state: "done", progress: 100 });
await new Promise((resolve) => setTimeout(resolve, 2300));
assert.ok(attempts >= 2, "failed terminal refresh must be retried");
assert.equal(state.session.channels.length, 1, "retry must load merged channels");

// 4. Out-of-order refresh responses must not overwrite newer state.
const resolvers = [];
fetchImpl = () => new Promise((resolve) => resolvers.push(resolve));
const first = refreshSession();
const second = refreshSession();
resolvers[1](response({ channels: [{ channel_id: "NEW" }], active_job: null, last_job: null, tools: {} }));
await second;
resolvers[0](response({ channels: [{ channel_id: "OLD" }], active_job: null, last_job: null, tools: {} }));
await first;
await tick();
assert.equal(state.session.channels[0].channel_id, "NEW", "older refresh must not win");

console.log("STORE_OK");
"""


class TestFrontendStoreResilience(unittest.TestCase):
    def test_store_reconciles_missed_sse_updates(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = (FRONTEND_JS / "store.js").read_text(encoding="utf-8").replace(
                'from "./api.js"', 'from "./api.mjs"'
            )
            (root / "store.mjs").write_text(store, encoding="utf-8")
            (root / "api.mjs").write_text(
                (FRONTEND_JS / "api.js").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (root / "harness.mjs").write_text(HARNESS, encoding="utf-8")
            result = subprocess.run(
                [node, str(root / "harness.mjs")],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("STORE_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
