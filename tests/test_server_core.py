"""Tests for the FastAPI skeleton: health, session cookie, bootstrap, origin guard (plan Task 6)."""

import unittest

import requests

from tests.api_helpers import get_server


class TestServerCore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = get_server()
        cls.base = cls.server.base

    def test_health_no_cookie(self):
        response = requests.get(f"{self.base}/health", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_cookie_issued_and_stable(self):
        first = requests.Session()
        response = first.get(f"{self.base}/api/bootstrap", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertIn("yn_session", response.cookies)
        set_cookie = response.headers.get("set-cookie", "").lower()
        self.assertIn("httponly", set_cookie)
        self.assertIn("samesite=lax", set_cookie)
        self.assertIn("max-age=28800", set_cookie)

        session_id = first.get(f"{self.base}/api/session", timeout=5).json()["session_id"]
        self.assertEqual(len(session_id), 32)
        same = first.get(f"{self.base}/api/session", timeout=5).json()["session_id"]
        self.assertEqual(session_id, same)

        other = requests.Session()
        other_id = other.get(f"{self.base}/api/session", timeout=5).json()["session_id"]
        self.assertNotEqual(session_id, other_id)
        self.assertEqual(
            other.get(f"{self.base}/api/session", timeout=5).json()["channels"], []
        )

    def test_sessions_isolated_between_cookie_jars(self):
        first = requests.Session()
        second = requests.Session()
        first.get(f"{self.base}/api/session", timeout=5)
        second.get(f"{self.base}/api/session", timeout=5)
        id_a = first.get(f"{self.base}/api/session", timeout=5).json()["session_id"]
        id_b = second.get(f"{self.base}/api/session", timeout=5).json()["session_id"]
        self.assertNotEqual(id_a, id_b)

    def test_bootstrap_payload(self):
        data = requests.get(f"{self.base}/api/bootstrap", timeout=5).json()
        self.assertIn("keyword_options", data)
        self.assertIn("defaults", data)
        self.assertEqual(data["defaults"]["duration"], "> 20 min (long)")
        self.assertIn("> 20 min (long)", data["keyword_options"]["duration"])
        self.assertIn("This year", data["keyword_options"]["upload_date"])
        self.assertIn("Vietnam (vi)", data["keyword_options"]["locales"])
        self.assertEqual(
            data["keyword_options"]["sort_by"],
            ["Relevance", "Popularity (Views)", "Upload Date", "Rating"],
        )
        self.assertIn("public_warning", data)
        self.assertIn("app", data)

    def test_origin_check(self):
        session = requests.Session()
        denied = session.post(
            f"{self.base}/api/does-not-exist",
            headers={"Origin": "https://evil.example"},
            timeout=5,
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "origin_denied")
        allowed = session.post(f"{self.base}/api/does-not-exist", timeout=5)
        # The guard must pass; the unknown path then 404s — or 405s when the
        # static SPA mount (registered last) claims the path prefix.
        self.assertIn(allowed.status_code, (404, 405))

    def test_origin_check_accepts_forwarded_public_origin(self):
        # Altare terminates HTTPS and sends the internal origin host in Host,
        # keeping the public hostname in X-Forwarded-Host. The browser's Origin
        # is the public HTTPS URL, so the guard must compare against the
        # forwarded host (first value) instead of the internal Host header.
        session = requests.Session()
        allowed = session.post(
            f"{self.base}/api/does-not-exist",
            headers={
                "Origin": "https://yt-niche.example",
                "X-Forwarded-Host": "yt-niche.example, edge.internal",
                "X-Forwarded-Proto": "https",
            },
            timeout=5,
        )
        self.assertIn(allowed.status_code, (404, 405))

        # Same when the proxy already rewrote Host to the public name but set
        # X-Forwarded-Host to its internal hop: either authority may match.
        allowed_host = session.post(
            f"{self.base}/api/does-not-exist",
            headers={
                "Host": "yt-niche.example",
                "Origin": "https://yt-niche.example",
                "X-Forwarded-Host": "edge.internal",
                "X-Forwarded-Proto": "https",
            },
            timeout=5,
        )
        self.assertIn(allowed_host.status_code, (404, 405))

        denied = session.post(
            f"{self.base}/api/does-not-exist",
            headers={
                "Origin": "https://evil.example",
                "X-Forwarded-Host": "yt-niche.example",
                "X-Forwarded-Proto": "https",
            },
            timeout=5,
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "origin_denied")

    def test_unknown_cookie_gets_fresh_id(self):
        # Review finding (Important #1): the server must re-issue a fresh id
        # instead of adopting an unknown-but-present cookie value.
        presented = "deadbeef" * 4
        session = requests.Session()
        response = session.get(
            f"{self.base}/api/session",
            headers={"Cookie": f"yn_session={presented}"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        issued = response.json()["session_id"]
        self.assertNotEqual(issued, presented)
        self.assertEqual(len(issued), 32)
        set_cookie = response.headers.get("set-cookie", "").lower()
        self.assertIn("yn_session=", set_cookie)  # cookie re-issued

    def test_app_factory_builds(self):
        import web.server
        app = web.server.create_app()
        self.assertTrue(hasattr(app, "get"))


if __name__ == "__main__":
    unittest.main()
