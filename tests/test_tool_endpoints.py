"""Tests for the five analysis-tool endpoints (plan Task 10).

Fake adapters keep every test offline. The Gemini key non-persistence check
(Review Focus #4) walks the temp data dir and every API response body.
"""

import os
import unittest
from unittest import mock

import requests

from config import DATA_DIR
from tests.api_helpers import get_server, wait_for
from web.logging import get_log_buffer


class _FakeVideoOutlier:
    def __init__(self, **kwargs):
        self.video_id = kwargs.get("video_id", "vid1")
        self.title = kwargs.get("title", "gpt tools money")
        self.channel_id = kwargs.get("channel_id", "UCout")
        self.channel_name = kwargs.get("channel_name", "Out")
        self.subscriber_count = kwargs.get("subscriber_count", 1000)
        self.video_views = kwargs.get("video_views", 50000)
        self.channel_avg_views = kwargs.get("channel_avg_views", 5000)
        self.outlier_ratio = kwargs.get("outlier_ratio", 10.0)
        self.upload_date_text = kwargs.get("upload_date_text", "3 days ago")
        self.video_url = kwargs.get("video_url", "https://www.youtube.com/watch?v=vid1")
        self.channel_url = kwargs.get("channel_url", "https://www.youtube.com/channel/UCout")
        self.thumbnail_url = kwargs.get("thumbnail_url", "")


class ToolEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = get_server()
        cls.base = cls.server.base

    def setUp(self):
        self.session = requests.Session()
        self.session.get(f"{self.base}/api/session", timeout=5)

    def _patch(self, name, fn):
        patcher = mock.patch(f"web.adapters.{name}", fn)
        fake = patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def _snapshot(self):
        return self.session.get(f"{self.base}/api/session", timeout=5).json()

    def _wait_tool_idle(self, kind: str, timeout: float = 10.0) -> dict:
        def done():
            data = self._snapshot()
            job = (data.get("tools", {}).get(kind) or {}).get("job")
            return job is None or job["state"] in {"done", "failed", "cancelled"}
        wait_for(done, timeout=timeout)
        return (self._snapshot().get("tools", {}).get(kind) or {})

    def _run_tool(self, kind: str, payload: dict):
        response = self.session.post(f"{self.base}/api/tools/{kind}", json=payload, timeout=5)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["job_id"]

    # --- validation ---
    def test_validation_ranges(self):
        cases = [
            ("saturation", {"target": "UC1", "video_count": 0}),
            ("saturation", {"target": "UC1", "similarity": 96}),
            ("saturation", {"target": ""}),
            ("xray", {"target": "UC1", "video_count": 150}),
            ("xray", {"target": ""}),
            ("monetization", {"target": ""}),
            ("transcript", {"url": "https://youtu.be/x", "top_n": 0}),
            ("transcript", {"url": "", "mode": "popular"}),
            ("transcript", {"url": "https://youtu.be/x", "mode": "weird"}),
            ("transcript", {"url": "https://youtu.be/x", "content": "weird"}),
            ("transcript", {"url": "https://youtu.be/x", "target_lang": "xx"}),
            ("outlier", {"seeds": ["", "  "]}),
            ("outlier", {"seeds": ["UC1"], "ratio": 1}),
            ("outlier", {"seeds": ["UC1"], "max_subscribers": 123}),
            ("outlier", {"seeds": ["UC1"], "language": "xx"}),
        ]
        for kind, payload in cases:
            with self.subTest(kind=kind, payload=payload):
                response = self.session.post(f"{self.base}/api/tools/{kind}", json=payload, timeout=5)
                self.assertEqual(response.status_code, 422, f"{kind} {payload} -> {response.text}")
                self.assertEqual(response.json()["error"]["code"], "validation")

    # --- result round trip ---
    def test_tool_results_round_trip(self):
        self._patch(
            "run_saturation",
            lambda token, progress, target, video_count=5, similarity_threshold=50: (
                progress(100, "done"),
                {
                    "category": "NORMAL",
                    "saturation_index": 0.5,
                    "description": "desc",
                    "videos": [],
                    "total_competitors": 0,
                },
            )[1],
        )
        self._run_tool("saturation", {"target": "UCsat", "video_count": 5, "similarity": 50})
        tool = self._wait_tool_idle("saturation")
        self.assertEqual(tool["job"]["state"], "done")
        self.assertEqual(tool["result"]["category"], "NORMAL")

        self._patch(
            "run_xray",
            lambda token, progress, target, video_count, api_key="": {
                "target": "https://x",
                "videos": [{"title": "raw"}],
                "keyword_stats": [{"word": "gpt", "count": 3}],
                "ai": {"niche": "AI", "niche_potential": "", "keywords": [], "deep_report": ""},
            },
        )
        self._run_tool("xray", {"target": "UCxray", "video_count": 50})
        tool = self._wait_tool_idle("xray")
        self.assertEqual(tool["job"]["state"], "done")
        self.assertIn("keyword_stats", tool["result"])
        self.assertNotIn("videos", tool["result"])  # raw videos stripped
        self.assertIn("ai", tool["result"])

        self._patch(
            "run_monetization",
            lambda token, progress, target: {"isMonetized": True, "subscribers": 10},
        )
        self._run_tool("monetization", {"target": "UCmon"})
        tool = self._wait_tool_idle("monetization")
        self.assertEqual(tool["result"]["isMonetized"], True)

    # --- Review Focus #4: Gemini key never persisted ---
    def test_xray_key_never_persisted(self):
        secret = "SECRET-abc123"
        seen_key = {}

        def fake_xray(token, progress, target, video_count, api_key=""):
            seen_key["value"] = api_key
            return {
                "target": "https://x",
                "videos": [],
                "keyword_stats": [],
                "ai": {"niche": "n", "niche_potential": "", "keywords": [], "deep_report": ""},
            }

        self._patch("run_xray", fake_xray)
        job_id = self._run_tool("xray", {"target": "UCkey", "video_count": 50, "api_key": secret})
        self._wait_tool_idle("xray")
        self.assertEqual(seen_key.get("value"), secret)  # adapter received the key

        # 1) not in /api/session
        session_json = self.session.get(f"{self.base}/api/session", timeout=5).text
        self.assertNotIn(secret, session_json)
        # 2) not in the job DTO
        job_json = self.session.get(f"{self.base}/api/jobs/{job_id}", timeout=5).text
        self.assertNotIn(secret, job_json)
        # 3) not in the log buffer
        log_text = "\n".join(entry.message for entry in get_log_buffer().snapshot())
        self.assertNotIn(secret, log_text)
        # 4) not on disk under the data dir
        for root, _dirs, files in os.walk(DATA_DIR):
            for name in files:
                path = os.path.join(root, name)
                try:
                    with open(path, "rb") as handle:
                        self.assertNotIn(secret.encode(), handle.read())
                except OSError:
                    continue

    # --- transcript zip download ---
    def test_transcript_zip_download(self):
        response = self.session.get(f"{self.base}/api/tools/transcript/download", timeout=5)
        self.assertEqual(response.status_code, 404)

        payload = b"PK\x03\x04fake-zip-bytes"

        def fake_transcript(token, progress, options, cookie_path=None):
            return {
                "files": [{"name": "a.txt", "video_title": "A"}],
                "zip_bytes": payload,
                "filename": "youtube_transcripts.zip",
            }

        self._patch("run_transcript", fake_transcript)
        self._run_tool(
            "transcript",
            {"url": "https://www.youtube.com/@x/videos", "mode": "popular", "content": "all", "top_n": 10, "target_lang": "orig"},
        )
        tool = self._wait_tool_idle("transcript")
        self.assertEqual(tool["job"]["state"], "done")
        self.assertEqual(tool["result"]["filename"], "youtube_transcripts.zip")
        self.assertNotIn("zip_bytes", str(tool["result"]))  # bytes not embedded in the snapshot

        downloaded = self.session.get(f"{self.base}/api/tools/transcript/download", timeout=5)
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.content, payload)
        self.assertIn("application/zip", downloaded.headers["content-type"])

    # --- outlier: repeated keywords, history, export, cookie binding ---
    def test_outlier_flow(self):
        # export before any run → 404
        response = self.session.get(f"{self.base}/api/tools/outlier/export", timeout=5)
        self.assertEqual(response.status_code, 404)

        saved_ids = {}

        def fake_outlier(token, progress, seed_channels, ratio=3, max_subscribers=500_000, language="all", cookie_path=None):
            results = [
                _FakeVideoOutlier(title="gpt tools money", video_id="v1"),
                _FakeVideoOutlier(title="gpt tools fast", video_id="v2"),
                _FakeVideoOutlier(title="banana news", video_id="v3"),
            ]
            from db.outlier_store import save_outlier_scan
            saved_ids["id"] = save_outlier_scan("seed_channel", "\n".join(seed_channels), results, float(ratio), int(max_subscribers))
            return {"results": results, "count": len(results)}

        self._patch("run_outlier", fake_outlier)
        self._run_tool("outlier", {"seeds": ["UCseed1"], "ratio": 3, "max_subscribers": 500_000, "language": "all"})
        tool = self._wait_tool_idle("outlier")
        self.assertEqual(tool["job"]["state"], "done")
        result = tool["result"]
        self.assertEqual(result["count"], 3)
        self.assertTrue(result["repeated_keywords"], "repeated keywords must be computed")
        phrases = {row["Keyword / phrase"] for row in result["repeated_keywords"]}
        self.assertIn("gpt tools", phrases)

        # history endpoints
        history = self.session.get(f"{self.base}/api/outlier/history", timeout=5).json()["scans"]
        self.assertIn(saved_ids["id"], [scan["id"] for scan in history])
        detail = self.session.get(f"{self.base}/api/outlier/history/{saved_ids['id']}", timeout=5).json()
        self.assertEqual(len(detail["videos"]), 3)

        # export
        exported = self.session.get(f"{self.base}/api/tools/outlier/export", timeout=5)
        self.assertEqual(exported.status_code, 200)
        self.assertIn("spreadsheetml", exported.headers["content-type"])

    def test_outlier_cookie_binding(self):
        import tempfile
        from pathlib import Path

        cookie_file = Path(tempfile.gettempdir()) / "ynh-test-tool-cookie.txt"
        cookie_file.write_text("netscape", encoding="utf-8")
        session_id = self.session.cookies.get("yn_session")
        session_state = self.server.app.state.sessions.get(session_id)
        self.assertIsNotNone(session_state)
        session_state.cookie_path = str(cookie_file)

        def fake_outlier(token, progress, seed_channels, ratio=3, max_subscribers=500_000, language="all", cookie_path=None):
            self.captured_cookie_path = cookie_path
            return {"results": [], "count": 0}

        self._patch("run_outlier", fake_outlier)
        self._run_tool("outlier", {"seeds": ["UC1"], "ratio": 3, "max_subscribers": 500_000, "language": "all"})
        self._wait_tool_idle("outlier")
        self.assertEqual(self.captured_cookie_path, str(cookie_file))
        self.assertFalse(cookie_file.exists(), "cookie file must be deleted after a cookie-bound tool job")
        self.assertFalse(self._snapshot()["cookie_uploaded"])


if __name__ == "__main__":
    unittest.main()
