"""Tests for JobManager status listeners (plan Task 2)."""

import threading
import time
import unittest

from web.jobs import JobManager


class TestJobsListener(unittest.TestCase):
    def test_listener_sees_state_transitions(self):
        mgr = JobManager()
        seen = []
        done = threading.Event()

        def fn(token, progress):
            progress(50, "half")
            time.sleep(0.05)
            return "ok"

        def listener(status):
            seen.append((status.state, status.progress))
            if status.state == "done":
                done.set()

        mgr.add_listener(listener)
        job_id = mgr.submit("t", "s1", 0, fn)
        self.assertTrue(done.wait(timeout=5))
        states = [s for s, _ in seen]
        self.assertIn("queued", states)
        self.assertIn("running", states)
        self.assertEqual(states[-1], "done")
        self.assertTrue(any(p == 50 for _, p in seen))

    def test_remove_listener_stops(self):
        mgr = JobManager()
        seen = []

        def fn(token, progress):
            time.sleep(0.1)
            return None

        def listener(status):
            seen.append(status.state)

        mgr.add_listener(listener)
        job_id = mgr.submit("t", "s1", 0, fn)
        mgr.remove_listener(listener)
        for _ in range(100):
            snap = mgr.snapshot(job_id)
            if snap and snap.state in {"done", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        before = len(seen)
        time.sleep(0.1)
        self.assertEqual(len(seen), before)


if __name__ == "__main__":
    unittest.main()
