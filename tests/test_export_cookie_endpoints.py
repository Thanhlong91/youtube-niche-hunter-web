"""Tests for export + cookie endpoints (plan Task 9)."""

import csv
import importlib.util
import io
import unittest
from unittest import mock

import requests

from config import UPLOAD_DIR
from tests.api_helpers import get_server, wait_for


class _FakeScraper:
    has_more = False


class TestExportCookie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = get_server()
        cls.base = cls.server.base

    def setUp(self):
        self.session = requests.Session()
        self.session.get(f"{self.base}/api/session", timeout=5)

    def _snapshot(self):
        return self.session.get(f"{self.base}/api/session", timeout=5).json()

    def _wait_idle(self, timeout: float = 10.0) -> bool:
        def idle():
            job = self._snapshot().get("active_job")
            return job is None or job["state"] in {"done", "failed", "cancelled"}
        return wait_for(idle, timeout=timeout)

    def _seed_done_channel(self, channel_id: str, channel_name: str):
        class _Video:
            video_id = "v1"
            title = "T"
            thumbnail_url = ""

        video = _Video()
        video.channel_id = channel_id
        video.channel_name = channel_name

        def fake_search(token, progress, keyword, params, scraper=None):
            return {
                "keyword": keyword,
                "videos": [video],
                "scraper": _FakeScraper(),
                "has_more": False,
            }

        patcher = mock.patch("web.adapters.run_keyword_search", fake_search)
        patcher.start()
        self.addCleanup(patcher.stop)
        response = self.session.post(
            f"{self.base}/api/keyword/search", json={"keywords": "seed-form"}, timeout=5
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._wait_idle())
        # promote the stub to done so exports include it
        session_state = self.server.app.state.sessions.get(
            self.session.cookies.get("yn_session")
        )
        info = session_state.channel_map[channel_id]
        info.scan_status = "done"
        info.subscriber_count = 1000

    def test_export_csv_sanitizes_formulas(self):
        evil = '=HYPERLINK("http://evil")'
        self._seed_done_channel("UCform", evil)
        response = self.session.get(f"{self.base}/api/export/csv", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["content-type"])
        self.assertIn("niche_analysis.csv", response.headers["content-disposition"])
        text = response.content.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        header = rows[0]
        channel_index = header.index("Channel")
        data_rows = rows[1:]
        self.assertTrue(data_rows, "export must include the done channel")
        for row in data_rows:
            self.assertTrue(row[channel_index].startswith("'"), "formula must be prefixed with apostrophe")
            self.assertNotEqual(row[channel_index], evil)

    def test_export_empty_session_still_generates(self):
        response = self.session.get(f"{self.base}/api/export/csv", timeout=5)
        self.assertEqual(response.status_code, 200)
        response = self.session.get(f"{self.base}/api/export/xlsx", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response.headers["content-type"])
        response = self.session.get(f"{self.base}/api/export/html", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])

    def test_export_unknown_format(self):
        response = self.session.get(f"{self.base}/api/export/pdf", timeout=5)
        self.assertEqual(response.status_code, 404)

    def test_cookie_upload_lifecycle(self):
        before = set(UPLOAD_DIR.glob("youtube-cookie-*.txt"))
        content = b"# Netscape HTTP Cookie File\n"
        response = self.session.post(
            f"{self.base}/api/cookies",
            files={"file": ("cookies.txt", content, "text/plain")},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"uploaded": True})
        self.assertNotIn("youtube-cookie", response.text)  # path never returned
        self.assertNotIn(str(UPLOAD_DIR), response.text)
        after = set(UPLOAD_DIR.glob("youtube-cookie-*.txt"))
        self.assertEqual(len(after - before), 1)
        self.assertTrue(self._snapshot()["cookie_uploaded"])

        # re-upload replaces the previous file
        response = self.session.post(
            f"{self.base}/api/cookies",
            files={"file": ("cookies2.txt", b"# other\n", "text/plain")},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        after2 = set(UPLOAD_DIR.glob("youtube-cookie-*.txt"))
        self.assertEqual(len(after2 - before), 1)

        # delete removes it
        response = self.session.delete(f"{self.base}/api/cookies", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertFalse(set(UPLOAD_DIR.glob("youtube-cookie-*.txt")) - before)
        self.assertFalse(self._snapshot()["cookie_uploaded"])

    def test_cookie_upload_validation(self):
        wrong_type = self.session.post(
            f"{self.base}/api/cookies",
            files={"file": ("cookies.exe", b"x", "application/octet-stream")},
            timeout=5,
        )
        self.assertEqual(wrong_type.status_code, 422)
        self.assertEqual(wrong_type.json()["error"]["message"], "Cookie phải là file TXT.")

        oversized = self.session.post(
            f"{self.base}/api/cookies",
            files={"file": ("big.txt", b"0" * 1_000_001, "text/plain")},
            timeout=10,
        )
        self.assertEqual(oversized.status_code, 422)
        self.assertEqual(oversized.json()["error"]["message"], "Cookie tối đa 1 MB.")

        empty = self.session.post(
            f"{self.base}/api/cookies",
            files={"file": ("empty.txt", b"", "text/plain")},
            timeout=5,
        )
        self.assertEqual(empty.status_code, 422)
        self.assertEqual(empty.json()["error"]["message"], "Cookie rỗng.")

    def test_export_route_snapshots_channel_map(self):
        # Review finding (Important #2): the export route must pass an atomic
        # snapshot (list) of channel_map to channel_frame — a deep-scan merge
        # landing mid-iteration would raise RuntimeError on the live dict.
        from unittest import mock
        import web.server

        recorded = {}
        original = web.server.domain.channel_frame

        def recorder(mapping):
            recorded["type"] = type(mapping).__name__
            return original(mapping)

        with mock.patch.object(web.server.domain, "channel_frame", recorder):
            response = self.session.get(f"{self.base}/api/export/csv", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(recorded.get("type"), "list")

    def test_oversized_body_rejected_before_reading(self):
        # Review finding (Important #3): /api/cookies must reject on
        # Content-Length BEFORE buffering the multipart body. Send the headers
        # with a huge Content-Length and an incomplete body: a fixed server
        # answers 422 immediately; an unfixed one waits for the body.
        import socket

        host, port = self._host_port()
        sock = socket.create_connection((host, port), timeout=5)
        try:
            request = (
                "POST /api/cookies HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n"
                "Content-Type: multipart/form-data; boundary=----ynhboundary\r\n"
                "Content-Length: 5000000\r\n"
                "\r\n"
                "------ynhboundary\r\n"  # partial body, never completed
            )
            sock.sendall(request.encode())
            sock.settimeout(5)
            chunks = []
            try:
                # Read until the response body is complete (headers and body
                # may arrive in separate TCP segments).
                import re as _re
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    received = b"".join(chunks)
                    head, sep, body = received.partition(b"\r\n\r\n")
                    if sep:
                        match = _re.search(rb"content-length: (\d+)", head, _re.IGNORECASE)
                        if match and len(body) >= int(match.group(1)):
                            break
            except socket.timeout:
                pass
            data = b"".join(chunks)
        finally:
            sock.close()
        self.assertIn(b"422", data)
        self.assertIn("Cookie t\u1ed1i \u0111a 1 MB.".encode(), data)

    def _host_port(self):
        from urllib.parse import urlparse
        parsed = urlparse(self.base)
        return parsed.hostname, parsed.port

    def test_app_builds_with_multipart_available(self):
        self.assertIsNotNone(importlib.util.find_spec("python_multipart"))
        import web.server
        app = web.server.create_app()
        self.assertTrue(hasattr(app, "get"))


if __name__ == "__main__":
    unittest.main()
