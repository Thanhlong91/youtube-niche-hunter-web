"""Tests for the in-memory session store (plan Task 4)."""

import tempfile
import time
import unittest
from pathlib import Path

from web.sessions import (
    SESSION_COOKIE,
    SESSION_IDLE_TTL_SECONDS,
    SESSION_MAX_AGE_SECONDS,
    SessionManager,
    SessionState,
)


class TestSessionState(unittest.TestCase):
    def test_bump_generation(self):
        state = SessionState(session_id="s1")
        self.assertEqual(state.generation_id, 0)
        self.assertEqual(state.bump_generation(), 1)
        self.assertEqual(state.bump_generation(), 2)

    def test_clear_search_state(self):
        from collections import OrderedDict

        from models import ChannelInfo

        state = SessionState(session_id="s1")
        state.channel_map["UC1"] = ChannelInfo(channel_id="UC1")
        state.current_scraper = object()
        state.current_scraper_keyword = "kw"
        state.active_job_id = "j1"
        state.last_job_id = "j0"
        state.last_job_kind = "keyword"
        state.current_keyword = "keep-me"
        state.clear_search_state()
        self.assertEqual(state.channel_map, OrderedDict())
        self.assertIsNone(state.current_scraper)
        self.assertIsNone(state.current_scraper_keyword)
        self.assertIsNone(state.active_job_id)
        self.assertIsNone(state.last_job_id)
        self.assertIsNone(state.last_job_kind)
        self.assertEqual(state.current_keyword, "keep-me")

    def test_clear_cookie_deletes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "youtube-cookie-abc.txt"
            path.write_text("netscape cookie", encoding="utf-8")
            state = SessionState(session_id="s1")
            state.cookie_path = str(path)
            state.cookie_digest = "d"
            state.cookie_job_id = "j1"
            state.clear_cookie()
            self.assertFalse(path.exists())
            self.assertIsNone(state.cookie_path)
            self.assertIsNone(state.cookie_digest)
            self.assertIsNone(state.cookie_job_id)


class TestSessionManager(unittest.TestCase):
    def test_get_or_create(self):
        mgr = SessionManager()
        sid, state = mgr.get_or_create(None)
        self.assertEqual(len(sid), 32)
        int(sid, 16)  # valid hex
        self.assertIs(mgr.get(sid), state)
        sid2, state2 = mgr.get_or_create(sid)
        self.assertEqual(sid2, sid)
        self.assertIs(state2, state)
        self.assertIsNone(mgr.get("unknown-id"))
        self.assertEqual(mgr.count(), 1)

    def test_lock_is_stable(self):
        mgr = SessionManager()
        first = mgr.lock("s1")
        self.assertIs(mgr.lock("s1"), first)

    def test_delete_removes_session_and_cookie(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = SessionManager()
            sid, state = mgr.get_or_create(None)
            path = Path(tmp) / "cookie.txt"
            path.write_text("x", encoding="utf-8")
            state.cookie_path = str(path)
            mgr.delete(sid)
            self.assertIsNone(mgr.get(sid))
            self.assertFalse(path.exists())

    def test_evict_expired_deletes_cookie(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = SessionManager(idle_ttl_seconds=100)
            sid, state = mgr.get_or_create(None)
            path = Path(tmp) / "cookie.txt"
            path.write_text("x", encoding="utf-8")
            state.cookie_path = str(path)
            state.last_seen = time.time() - 1000
            evicted = mgr.evict_expired()
            self.assertEqual(evicted, [sid])
            self.assertIsNone(mgr.get(sid))
            self.assertFalse(path.exists())

    def test_evict_expired_keeps_fresh(self):
        mgr = SessionManager(idle_ttl_seconds=100)
        sid, state = mgr.get_or_create(None)
        self.assertEqual(mgr.evict_expired(), [])
        self.assertIsNotNone(mgr.get(sid))

    def test_evict_for_cap_keeps_active_job_owner(self):
        owner = [None]
        mgr = SessionManager(max_sessions=3, active_job_owner=lambda: owner[0])
        ids = []
        for index in range(4):
            sid, state = mgr.get_or_create(None)
            state.last_seen = time.time() - (100 - index)  # oldest = first created
            ids.append(sid)
        owner[0] = ids[1]  # second-oldest owns the active job
        evicted = mgr.evict_for_cap()
        self.assertEqual(evicted, [ids[0]])  # oldest non-owner evicted
        remaining = [sid for sid in ids if mgr.get(sid)]
        self.assertEqual(remaining, [ids[1], ids[2], ids[3]])

    def test_constants(self):
        self.assertEqual(SESSION_COOKIE, "yn_session")
        self.assertEqual(SESSION_MAX_AGE_SECONDS, 8 * 3600)
        self.assertEqual(SESSION_IDLE_TTL_SECONDS, 8 * 3600)

    def test_unknown_cookie_id_is_not_adopted(self):
        # Review finding (Important #1): a client-supplied unknown id must never
        # be adopted — that would allow session fixation on the plain-HTTP app.
        mgr = SessionManager()
        presented = "deadbeef" * 4
        sid, state = mgr.get_or_create(presented)
        self.assertNotEqual(sid, presented)
        self.assertEqual(len(sid), 32)
        self.assertEqual(state.session_id, sid)


if __name__ == "__main__":
    unittest.main()
