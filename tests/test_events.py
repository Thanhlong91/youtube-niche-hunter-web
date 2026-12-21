"""Tests for the SSE event hub (plan Task 5)."""

import asyncio
import threading
import unittest

from web.events import EventHub


class TestEventHub(unittest.TestCase):
    def test_status_goes_only_to_owner(self):
        async def scenario():
            hub = EventHub()
            hub.attach_loop(asyncio.get_running_loop())
            qa = hub.subscribe("a")
            qb = hub.subscribe("b")
            hub.publish_status("a", {"job_id": "1"})
            item = await asyncio.wait_for(qa.get(), timeout=2)
            self.assertEqual(item, {"event": "status", "data": {"job_id": "1"}})
            self.assertEqual(qb.qsize(), 0)
            hub.unsubscribe("a", qa)
            hub.unsubscribe("b", qb)

        asyncio.run(scenario())

    def test_log_goes_to_everyone(self):
        async def scenario():
            hub = EventHub()
            hub.attach_loop(asyncio.get_running_loop())
            qa = hub.subscribe("a")
            qb = hub.subscribe("b")
            hub.publish_log({"seq": 7, "message": "hi"})
            for q in (qa, qb):
                item = await asyncio.wait_for(q.get(), timeout=2)
                self.assertEqual(item["event"], "log")
                self.assertEqual(item["data"]["seq"], 7)

        asyncio.run(scenario())

    def test_publish_from_worker_thread(self):
        async def scenario():
            hub = EventHub()
            loop = asyncio.get_running_loop()
            hub.attach_loop(loop)
            q = hub.subscribe("a")

            def worker():
                hub.publish_status("a", {"job_id": "threaded"})

            thread = threading.Thread(target=worker)
            thread.start()
            item = await asyncio.wait_for(q.get(), timeout=2)
            thread.join(timeout=2)
            self.assertEqual(item["data"]["job_id"], "threaded")

        asyncio.run(scenario())

    def test_overflow_drops_oldest(self):
        async def scenario():
            hub = EventHub(max_queue=10)
            hub.attach_loop(asyncio.get_running_loop())
            q = hub.subscribe("a")
            for index in range(30):
                hub.publish_status("a", {"n": index})
            await asyncio.sleep(0.2)
            self.assertLessEqual(q.qsize(), 10)
            items = []
            while not q.empty():
                items.append(q.get_nowait()["data"]["n"])
            self.assertEqual(items[-1], 29)  # newest survives
            self.assertNotIn(0, items)  # oldest dropped

        asyncio.run(scenario())

    def test_unsubscribe_stops_delivery(self):
        async def scenario():
            hub = EventHub()
            hub.attach_loop(asyncio.get_running_loop())
            q = hub.subscribe("a")
            hub.unsubscribe("a", q)
            hub.publish_status("a", {"job_id": "x"})
            await asyncio.sleep(0.1)
            self.assertEqual(q.qsize(), 0)

        asyncio.run(scenario())

    def test_publish_without_loop_is_noop(self):
        hub = EventHub()
        q = hub.subscribe("a")
        hub.publish_status("a", {"job_id": "x"})
        hub.publish_log({"seq": 1})
        self.assertEqual(q.qsize(), 0)


if __name__ == "__main__":
    unittest.main()
