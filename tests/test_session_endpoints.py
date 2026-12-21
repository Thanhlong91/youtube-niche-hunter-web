"""Tests for saved-session + watchlist endpoints (plan Task 8)."""

import threading
import unittest
from unittest import mock

import requests

from tests.api_helpers import get_server, wait_for


class _FakeScraper:
    has_more = False


class _FakeVideo:
    def __init__(self, channel_id: str, video_id: str, title: str = "T"):
        self.channel_id = channel_id
        self.video_id = video_id
        self.title = title
        self.channel_name = "Ch"
        self.thumbnail_url = f"https://img/{video_id}.jpg"


class SessionEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = get_server()
        cls.base = cls.server.base

    def setUp(self):
        self.session = requests.Session()
        self.session.get(f"{self.base}/api/session", timeout=5)

    def _patch(self, name, fn):
        patcher = mock.patch(f"web.adapters.{name}", fn)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _snapshot(self, client=None):
        return (client or self.session).get(f"{self.base}/api/session", timeout=5).json()

    def _wait_idle(self, timeout: float = 10.0) -> bool:
        def idle():
            job = self._snapshot().get("active_job")
            return job is None or job["state"] in {"done", "failed", "cancelled"}
        return wait_for(idle, timeout=timeout)

    def _seed_channels(self, prefix: str, count: int = 2):
        def fake_search(token, progress, keyword, params, scraper=None):
            return {
                "keyword": keyword,
                "videos": [
                    _FakeVideo(f"{prefix}-{index}", f"v{prefix}-{index}", title=f"Video {index}")
                    for index in range(1, count + 1)
                ],
                "scraper": _FakeScraper(),
                "has_more": False,
            }

        self._patch("run_keyword_search", fake_search)
        response = self.session.post(
            f"{self.base}/api/keyword/search", json={"keywords": f"seed-{prefix}"}, timeout=5
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._wait_idle())

    def test_save_list_restore_round_trip(self):
        self._seed_channels("UCrt")
        save = self.session.post(f"{self.base}/api/sessions/save", timeout=5)
        self.assertEqual(save.status_code, 200)
        saved_id = save.json()["session_id"]

        listed = self.session.get(f"{self.base}/api/sessions", timeout=5).json()["sessions"]
        self.assertIn(saved_id, [row["id"] for row in listed])

        rows = self.session.get(f"{self.base}/api/sessions/{saved_id}", timeout=5).json()["channels"]
        self.assertEqual(len(rows), 2)

        other = requests.Session()
        other.get(f"{self.base}/api/session", timeout=5)
        before = self._snapshot(other)
        self.assertEqual(before["channels"], [])
        response = other.post(f"{self.base}/api/sessions/restore", json={"session_id": saved_id}, timeout=5)
        self.assertEqual(response.status_code, 200)
        after = self._snapshot(other)
        self.assertEqual({row["channel_id"] for row in after["channels"]}, {"UCrt-1", "UCrt-2"})
        self.assertEqual(after["current_keyword"], "seed-UCrt")
        self.assertGreater(after["generation_id"], before["generation_id"])

    def test_restore_unknown_id(self):
        response = self.session.post(
            f"{self.base}/api/sessions/restore", json={"session_id": 999999}, timeout=5
        )
        self.assertEqual(response.status_code, 404)

    def test_restore_blocked_when_busy(self):
        entered = threading.Event()
        release = threading.Event()

        def fake_search(token, progress, keyword, params, scraper=None):
            entered.set()
            release.wait(timeout=10)
            return {"keyword": keyword, "videos": [], "scraper": None, "has_more": False}

        self._patch("run_keyword_search", fake_search)
        response = self.session.post(
            f"{self.base}/api/keyword/search", json={"keywords": "blocking"}, timeout=5
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(entered.wait(timeout=5))
        try:
            other = requests.Session()
            other.get(f"{self.base}/api/session", timeout=5)
            blocked = other.post(
                f"{self.base}/api/sessions/restore", json={"session_id": 1}, timeout=5
            )
            self.assertEqual(blocked.status_code, 409)
            self.assertEqual(blocked.json()["error"]["code"], "busy")
            self.assertEqual(
                blocked.json()["error"]["message"],
                "Không thể restore khi đang có job chạy. Hãy chờ hoặc dừng job trước.",
            )
        finally:
            release.set()
            self.assertTrue(self._wait_idle())

    def test_save_requires_channels(self):
        response = self.session.post(f"{self.base}/api/sessions/save", timeout=5)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "no_channels")

    def test_delete_saved_session(self):
        self._seed_channels("UCdel")
        saved_id = self.session.post(f"{self.base}/api/sessions/save", timeout=5).json()["session_id"]
        deleted = self.session.delete(f"{self.base}/api/sessions/{saved_id}", timeout=5)
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["ok"])
        listed = self.session.get(f"{self.base}/api/sessions", timeout=5).json()["sessions"]
        self.assertNotIn(saved_id, [row["id"] for row in listed])

    def test_watchlist_lifecycle(self):
        self._seed_channels("UCwatch")
        added = self.session.post(
            f"{self.base}/api/watchlist", json={"channel_id": "UCwatch-1"}, timeout=5
        )
        self.assertEqual(added.status_code, 200)
        self.assertTrue(added.json()["ok"])

        unknown = self.session.post(
            f"{self.base}/api/watchlist", json={"channel_id": "UCnot-there"}, timeout=5
        )
        self.assertEqual(unknown.status_code, 422)
        self.assertEqual(
            unknown.json()["error"]["message"],
            "Channel ID không hợp lệ. Nhập ID dạng UC… hoặc dán URL kênh.",
        )

        listed = self.session.get(f"{self.base}/api/watchlist", timeout=5).json()["channels"]
        self.assertIn("UCwatch-1", {row["channel_id"] for row in listed})

        removed = self.session.delete(f"{self.base}/api/watchlist/UCwatch-1", timeout=5)
        self.assertEqual(removed.status_code, 200)
        listed = self.session.get(f"{self.base}/api/watchlist", timeout=5).json()["channels"]
        self.assertNotIn("UCwatch-1", {row["channel_id"] for row in listed})

    def test_watchlist_adds_arbitrary_channel_id_via_about_metadata(self):
        from models import ChannelInfo

        channel_id = "UCabcdefghijklmnopqrstuv"  # UC + 22 chars = valid shape
        captured = {}

        def fake_profile(cid, cookie_path=None):
            captured["channel_id"] = cid
            return ChannelInfo(
                channel_id=cid,
                channel_name="Kênh Ngoài Kết Quả",
                channel_url=f"https://www.youtube.com/channel/{cid}",
                subscriber_count=1234,
                total_videos=5,
                total_view=999,
                scan_status="done",
            )

        self._patch("fetch_channel_profile", fake_profile)
        response = self.session.post(
            f"{self.base}/api/watchlist", json={"channel_id": channel_id}, timeout=5
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(response.json()["channel_name"], "Kênh Ngoài Kết Quả")
        self.assertEqual(captured["channel_id"], channel_id)

        listed = self.session.get(f"{self.base}/api/watchlist", timeout=5).json()["channels"]
        self.assertIn(channel_id, {row["channel_id"] for row in listed})
        self.session.delete(f"{self.base}/api/watchlist/{channel_id}", timeout=5)

    def test_watchlist_unresolvable_channel_returns_validation_error(self):
        channel_id = "UCzzzzzzzzzzzzzzzzzzzzzz"
        self._patch("fetch_channel_profile", lambda cid, cookie_path=None: None)
        response = self.session.post(
            f"{self.base}/api/watchlist", json={"channel_id": channel_id}, timeout=5
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["error"]["message"],
            "Không lấy được thông tin kênh từ YouTube. Kiểm tra lại ID/URL.",
        )


if __name__ == "__main__":
    unittest.main()
