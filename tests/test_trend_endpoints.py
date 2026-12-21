"""Tests for Trend Hunter job endpoints (plan Task 7).

Fake adapters keep every test offline. The server calls adapters via module
attribute access (`adapters.run_*`), so patching `web.adapters.run_*` works.
"""

import threading
import unittest
from pathlib import Path
from unittest import mock

import requests

from tests.api_helpers import get_server, wait_for


class _FakeScraper:
    def __init__(self, has_more: bool = True):
        self.has_more = has_more


class _FakeVideo:
    def __init__(self, channel_id: str, video_id: str, title: str = "T"):
        self.channel_id = channel_id
        self.video_id = video_id
        self.title = title
        self.channel_name = "Ch"
        self.thumbnail_url = f"https://img/{video_id}.jpg"


class TrendEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = get_server()
        cls.base = cls.server.base

    def setUp(self):
        self.session = requests.Session()
        self.session.get(f"{self.base}/api/session", timeout=5)  # obtain cookie

    # --- helpers ---
    def _snapshot(self):
        return self.session.get(f"{self.base}/api/session", timeout=5).json()

    def _wait_idle(self, timeout: float = 10.0) -> bool:
        def idle():
            job = self._snapshot().get("active_job")
            return job is None or job["state"] in {"done", "failed", "cancelled"}
        return wait_for(idle, timeout=timeout)

    def _search(self, keywords: str):
        return self.session.post(
            f"{self.base}/api/keyword/search",
            json={"keywords": keywords},
            timeout=5,
        )

    def _patch(self, name, fn):
        patcher = mock.patch(f"web.adapters.{name}", fn)
        fake = patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    # --- tests ---
    def test_multi_keyword_accumulates(self):
        def fake_search(token, progress, keyword, params, scraper=None):
            progress(100, f"done {keyword}")
            return {
                "keyword": keyword,
                "videos": [
                    _FakeVideo(f"UC{keyword}-1", f"v{keyword}-1"),
                    _FakeVideo(f"UC{keyword}-2", f"v{keyword}-2"),
                ],
                "scraper": _FakeScraper(has_more=True),
                "has_more": True,
            }

        self._patch("run_keyword_search", fake_search)
        response = self._search("alpha, beta")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._wait_idle())
        data = self._snapshot()
        channel_ids = {row["channel_id"] for row in data["channels"]}
        self.assertEqual(channel_ids, {"UCalpha-1", "UCalpha-2", "UCbeta-1", "UCbeta-2"})
        self.assertEqual(data["current_keyword"], "beta")
        self.assertTrue(data["has_more"])
        self.assertEqual(data["active_job"], None)

    def test_search_validation_empty(self):
        response = self._search("  ,  ")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "validation")
        self.assertEqual(response.json()["error"]["message"], "Nhập ít nhất một keyword.")

    def test_busy_guard_returns_409(self):
        entered = threading.Event()
        release = threading.Event()

        def fake_search(token, progress, keyword, params, scraper=None):
            entered.set()
            release.wait(timeout=10)
            return {"keyword": keyword, "videos": [], "scraper": _FakeScraper(False), "has_more": False}

        self._patch("run_keyword_search", fake_search)
        first = self._search("blocking")
        self.assertEqual(first.status_code, 200)
        self.assertTrue(entered.wait(timeout=5))
        try:
            second = self._search("other")
            self.assertEqual(second.status_code, 409)
            self.assertEqual(second.json()["error"]["code"], "busy")
        finally:
            release.set()
            self.assertTrue(self._wait_idle())

    def test_stale_generation_does_not_merge(self):
        import web.server
        from models import ChannelInfo  # noqa: F401 (import sanity)
        from web.jobs import JobStatus

        app = web.server.create_app()
        # The server never adopts client-supplied ids (session-fixation fix),
        # so the job must be owned by the id the server actually issued.
        session_id, session = app.state.sessions.get_or_create("s-stale")
        session.generation_id = 6
        status = JobStatus(
            job_id="j-stale", owner_session_id=session_id, generation_id=5,
            kind="keyword", state="done", progress=100, message="",
            result={"videos": [_FakeVideo("UCx", "v1")], "keyword": "x", "scraper": None, "has_more": False},
        )
        web.server._handle_job_terminal(app, status)
        self.assertEqual(len(session.channel_map), 0)
        self.assertIsNone(session.active_job_id)
        self.assertEqual(session.last_job_id, "j-stale")

        # matching generation merges
        status_fresh = JobStatus(
            job_id="j-fresh", owner_session_id=session_id, generation_id=6,
            kind="keyword", state="done", progress=100, message="",
            result={"videos": [_FakeVideo("UCx", "v1")], "keyword": "x", "scraper": None, "has_more": False},
        )
        web.server._handle_job_terminal(app, status_fresh)
        self.assertEqual(list(session.channel_map.keys()), ["UCx"])

    def test_load_more_requires_scraper(self):
        response = self.session.post(f"{self.base}/api/keyword/load-more", timeout=5)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "no_more")

        calls = {"count": 0}

        def fake_search(token, progress, keyword, params, scraper=None):
            calls["count"] += 1
            if calls["count"] == 1:  # first search: no more pages
                return {
                    "keyword": keyword,
                    "videos": [_FakeVideo("UCone", "v1")],
                    "scraper": _FakeScraper(has_more=False),
                    "has_more": False,
                }
            if calls["count"] == 2:  # second search: more pages available
                return {
                    "keyword": keyword,
                    "videos": [_FakeVideo("UCtwo", "v2")],
                    "scraper": _FakeScraper(has_more=True),
                    "has_more": True,
                }
            return {  # load-more call: one extra channel
                "keyword": keyword,
                "videos": [_FakeVideo("UCextra", "vextra")],
                "scraper": _FakeScraper(has_more=False),
                "has_more": False,
            }

        self._patch("run_keyword_search", fake_search)
        self.assertEqual(self._search("one").status_code, 200)
        self.assertTrue(self._wait_idle())
        self.assertEqual(self._snapshot()["has_more"], False)
        # has_more False → load-more refused
        response = self.session.post(f"{self.base}/api/keyword/load-more", timeout=5)
        self.assertEqual(response.status_code, 422)

        # search again with has_more True → load-more accepted, merges without bumping generation
        self.assertEqual(self._search("two").status_code, 200)
        self.assertTrue(self._wait_idle())
        self.assertEqual(self._snapshot()["has_more"], True)
        generation_before = self._snapshot()["generation_id"]
        response = self.session.post(f"{self.base}/api/keyword/load-more", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._wait_idle())
        data = self._snapshot()
        self.assertIn("UCextra", {row["channel_id"] for row in data["channels"]})
        self.assertEqual(data["generation_id"], generation_before)

    def test_deep_scan_validation_and_flow(self):
        from models import ChannelInfo

        def fake_search(token, progress, keyword, params, scraper=None):
            return {
                "keyword": keyword,
                "videos": [_FakeVideo("UCpending1", "v1"), _FakeVideo("UCpending2", "v2")],
                "scraper": _FakeScraper(False),
                "has_more": False,
            }

        def fake_deep_scan(token, progress, channels, max_workers=2, cookie_path=None):
            results = [
                ChannelInfo(
                    channel_id=cid, channel_name=name, subscriber_count=100,
                    spike_ratio=2.0, scan_status="done",
                )
                for cid, name in channels
            ]
            return {"channels": results, "completed": len(results), "total": len(results)}

        # no channels yet
        response = self.session.post(f"{self.base}/api/deep-scan", json={"workers": 2}, timeout=5)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "no_pending")

        self._patch("run_keyword_search", fake_search)
        self.assertEqual(self._search("scanme").status_code, 200)
        self.assertTrue(self._wait_idle())

        # invalid workers
        response = self.session.post(f"{self.base}/api/deep-scan", json={"workers": 0}, timeout=5)
        self.assertEqual(response.status_code, 422)

        self._patch("run_deep_scan", fake_deep_scan)
        response = self.session.post(f"{self.base}/api/deep-scan", json={"workers": 2}, timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._wait_idle())
        data = self._snapshot()
        statuses = {row["channel_id"]: row["scan_status"] for row in data["channels"]}
        self.assertEqual(statuses, {"UCpending1": "done", "UCpending2": "done"})
        # auto-save after deep scan (desktop behavior)
        saved = self.session.get(f"{self.base}/api/sessions", timeout=5)
        if saved.status_code == 200:  # endpoint exists from Task 8; skip until then
            self.assertGreaterEqual(len(saved.json()["sessions"]), 1)

    def test_deep_scan_cookie_deleted_on_completion(self):
        from models import ChannelInfo

        self._patch(
            "run_keyword_search",
            lambda token, progress, keyword, params, scraper=None: {
                "keyword": keyword,
                "videos": [_FakeVideo("UCcook", "v1")],
                "scraper": _FakeScraper(False),
                "has_more": False,
            },
        )
        self.assertEqual(self._search("cookie").status_code, 200)
        self.assertTrue(self._wait_idle())

        import tempfile
        cookie_file = Path(tempfile.gettempdir()) / "ynh-test-cookie.txt"
        cookie_file.write_text("netscape cookie", encoding="utf-8")
        session_id = self.session.cookies.get("yn_session")
        session_state = self.server.app.state.sessions.get(session_id)
        self.assertIsNotNone(session_state)
        session_state.cookie_path = str(cookie_file)

        self._patch(
            "run_deep_scan",
            lambda token, progress, channels, max_workers=2, cookie_path=None: {
                "channels": [ChannelInfo(channel_id=cid, channel_name=name, scan_status="done") for cid, name in channels],
                "completed": len(channels),
                "total": len(channels),
            },
        )
        response = self.session.post(f"{self.base}/api/deep-scan", json={"workers": 1}, timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._wait_idle())
        self.assertFalse(cookie_file.exists(), "cookie file must be deleted after a cookie-bound job")
        self.assertFalse(self._snapshot()["cookie_uploaded"])

    def test_job_endpoint_owner_only(self):
        entered = threading.Event()
        release = threading.Event()

        def fake_search(token, progress, keyword, params, scraper=None):
            entered.set()
            release.wait(timeout=10)
            return {"keyword": keyword, "videos": [], "scraper": None, "has_more": False}

        self._patch("run_keyword_search", fake_search)
        owner = requests.Session()
        owner.get(f"{self.base}/api/session", timeout=5)
        outsider = requests.Session()
        outsider.get(f"{self.base}/api/session", timeout=5)

        response = owner.post(f"{self.base}/api/keyword/search", json={"keywords": "mine"}, timeout=5)
        self.assertEqual(response.status_code, 200)
        job_id = response.json()["job_id"]
        self.assertTrue(entered.wait(timeout=5))
        try:
            denied = outsider.get(f"{self.base}/api/jobs/{job_id}", timeout=5)
            self.assertEqual(denied.status_code, 404)
            denied_cancel = outsider.post(f"{self.base}/api/jobs/{job_id}/cancel", timeout=5)
            self.assertEqual(denied_cancel.status_code, 404)
            allowed = owner.get(f"{self.base}/api/jobs/{job_id}", timeout=5)
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(allowed.json()["job_id"], job_id)
            cancelled = owner.post(f"{self.base}/api/jobs/{job_id}/cancel", timeout=5)
            self.assertEqual(cancelled.status_code, 200)
            self.assertTrue(cancelled.json()["ok"])
        finally:
            release.set()
            self.assertTrue(self._wait_idle())


if __name__ == "__main__":
    unittest.main()
