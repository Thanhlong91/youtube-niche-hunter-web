"""Tests for log sequence numbers and subscribers (plan Task 1)."""

import unittest

from web.logging import LogBuffer


def _collector(entry):
    _collector.seen.append(entry)


_collector.seen = []


class TestLogSeq(unittest.TestCase):
    def test_seq_increases_and_subscribers_fire(self):
        buf = LogBuffer()
        _collector.seen.clear()
        buf.subscribe(_collector)
        e1 = buf.append("info", "one")
        e2 = buf.append("error", "two")
        self.assertEqual((e1.seq, e2.seq), (1, 2))
        self.assertEqual([e.message for e in buf.snapshot()], ["one", "two"])
        self.assertEqual([e.message for e in _collector.seen], ["one", "two"])
        buf.unsubscribe(_collector)
        buf.append("info", "three")
        self.assertEqual(len(_collector.seen), 2)

    def test_raising_subscriber_does_not_break_append(self):
        buf = LogBuffer()
        buf.subscribe(lambda entry: 1 / 0)
        with self.assertLogs("web.logging", level="ERROR") as logs:
            entry = buf.append("info", "x")
        self.assertEqual(entry.message, "x")
        self.assertTrue(any("Log subscriber failed" in line for line in logs.output))

    def test_seq_survives_clear(self):
        buf = LogBuffer()
        buf.append("info", "a")
        buf.clear()
        e = buf.append("info", "b")
        self.assertEqual(e.seq, 2)
        self.assertEqual(len(buf.snapshot()), 1)


if __name__ == "__main__":
    unittest.main()
