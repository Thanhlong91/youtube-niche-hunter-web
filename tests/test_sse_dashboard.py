"""Tests for the SSE event stream + dashboard endpoint (plan Task 11)."""

import json
import threading
import time
import unittest
from uuid import uuid4

import requests

from tests.api_helpers import get_server, wait_for
from web.logging import log


class _FakeScraper:
    has_more = False


class TestSseDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = get_server()
        cls.base = cls.server.base

    def setUp(self):
        self.session = requests.Session()
        self.session.get(f"{self.base}/api/session", timeout=5)

    def _spawn_reader(self, client, sink, timeout=10):
        """Open /api/events and collect parsed frames into `sink` on a thread."""
        response = client.get(f"{self.base}/api/events", stream=True, timeout=timeout)

        def reader():
            try:
                event = None
                for line in response.iter_lines(decode_unicode=True):
                    if line is None:
                        continue
                    if line.startswith("event: "):
                        event = line[len("event: "):]
                    elif line.startswith("data: ") and event:
                        try:
                            sink.append({"event": event, "data": json.loads(line[len("data: "):])})
                        except ValueError:
                            pass
                        event = None
            except Exception:  # noqa: BLE001 - connection closed by the test
                pass

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        return response, thread

    def test_sse_hello_includes_logs_and_state(self):
        marker = f"sse-marker-{uuid4().hex}"
        log.info(marker)  # process-wide buffer feeds the hello frame
        sink = []
        response, thread = self._spawn_reader(self.session, sink)
        try:
            hello = None
            deadline = time.time() + 8
            while time.time() < deadline:
                hello = next((f for f in sink if f["event"] == "hello"), None)
                if hello:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(hello, "no hello frame within 8s")
            data = hello["data"]
            for key in ("active_job", "tool_jobs", "logs", "last_seq"):
                self.assertIn(key, data)
            self.assertTrue(
                any(marker in entry["message"] for entry in data["logs"]),
                "hello logs must include the process-wide buffer",
            )
            self.assertEqual(response.headers.get("x-accel-buffering"), "no")
        finally:
            response.close()
            thread.join(timeout=2)

    def test_sse_status_owner_only(self):
        entered = threading.Event()
        release = threading.Event()

        def fake_search(token, progress, keyword, params, scraper=None):
            entered.set()
            release.wait(timeout=10)
            return {"keyword": keyword, "videos": [], "scraper": None, "has_more": False}

        from unittest import mock
        patcher = mock.patch("web.adapters.run_keyword_search", fake_search)
        patcher.start()
        self.addCleanup(patcher.stop)

        owner_sink = []
        other_sink = []
        owner_response, _ = self._spawn_reader(self.session, owner_sink)
        other = requests.Session()
        other.get(f"{self.base}/api/session", timeout=5)
        other_response, _ = self._spawn_reader(other, other_sink)
        try:
            response = self.session.post(
                f"{self.base}/api/keyword/search", json={"keywords": "sse-job"}, timeout=5
            )
            self.assertEqual(response.status_code, 200)
            job_id = response.json()["job_id"]
            self.assertTrue(entered.wait(timeout=5))
            release.set()

            done = None
            deadline = time.time() + 8
            while time.time() < deadline:
                done = next(
                    (
                        f for f in owner_sink
                        if f["event"] == "status" and f["data"].get("job_id") == job_id
                        and f["data"].get("state") == "done"
                    ),
                    None,
                )
                if done:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(done, "owner never received the done status frame")

            # the non-owner session must not receive status frames for it
            time.sleep(1.0)
            leaked = [
                f for f in other_sink
                if f["event"] == "status" and f["data"].get("job_id") == job_id
            ]
            self.assertEqual(leaked, [])
        finally:
            owner_response.close()
            other_response.close()

    def test_dashboard_counts(self):
        # seed: one saved session + one outlier scan against the temp DB
        def fake_search(token, progress, keyword, params, scraper=None):
            class _Video:
                video_id = "v1"
                title = "T"
                channel_id = "UCdash"
                channel_name = "Dash"
                thumbnail_url = ""

            return {"keyword": keyword, "videos": [_Video()], "scraper": _FakeScraper(), "has_more": False}

        from unittest import mock
        patcher = mock.patch("web.adapters.run_keyword_search", fake_search)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.session.post(f"{self.base}/api/keyword/search", json={"keywords": "dash-seed"}, timeout=5)
        wait_for(
            lambda: (self.session.get(f"{self.base}/api/session", timeout=5).json().get("active_job") or {}).get("state")
            in (None, "done", "failed", "cancelled"),
            timeout=10,
        )
        saved = self.session.post(f"{self.base}/api/sessions/save", timeout=5)
        self.assertEqual(saved.status_code, 200)

        def fake_outlier(token, progress, seed_channels, ratio=3, max_subscribers=500_000, language="all", cookie_path=None):
            from db.outlier_store import save_outlier_scan
            results = []
            save_outlier_scan("seed_channel", "\n".join(seed_channels), results, float(ratio), int(max_subscribers))
            return {"results": results, "count": 0}

        patcher = mock.patch("web.adapters.run_outlier", fake_outlier)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.session.post(
            f"{self.base}/api/tools/outlier",
            json={"seeds": ["UCdashseed"], "ratio": 3, "max_subscribers": 500_000, "language": "all"},
            timeout=5,
        )
        wait_for(
            lambda: "outlier" in self.session.get(f"{self.base}/api/session", timeout=5).json().get("tools", {}),
            timeout=10,
        )

        data = self.session.get(f"{self.base}/api/dashboard", timeout=5).json()
        self.assertGreaterEqual(data["sessions"], 1)
        self.assertGreaterEqual(data["outlier_scans"], 1)
        self.assertIsInstance(data["blacklist"], int)

        # Workspace homepage needs the latest saved work, not only totals.
        self.assertIn("recent_sessions", data)
        self.assertIn("recent_outlier_scans", data)
        self.assertGreaterEqual(len(data["recent_sessions"]), 1)
        self.assertGreaterEqual(len(data["recent_outlier_scans"]), 1)
        latest_session = data["recent_sessions"][0]
        self.assertEqual(latest_session["id"], saved.json()["session_id"])
        for key in ("keyword", "mode", "scanned_at", "row_count"):
            self.assertIn(key, latest_session)
        latest_scan = data["recent_outlier_scans"][0]
        self.assertEqual(latest_scan["seed_url"], "UCdashseed")
        self.assertEqual(latest_scan["mode"], "seed_channel")
        for key in ("scanned_at", "row_count", "min_ratio", "max_subs"):
            self.assertIn(key, latest_scan)


if __name__ == "__main__":
    unittest.main()
