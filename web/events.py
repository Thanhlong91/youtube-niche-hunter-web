"""Thread-safe fan-out from job/log worker threads to asyncio SSE queues.

The EventHub bridges the sync JobManager/LogBuffer world and the async FastAPI
SSE routes. Publishers may run on any thread; events are delivered to bounded
asyncio queues (oldest dropped on overflow). Status events go to one session's
subscribers; log events go to everyone (the log buffer is process-wide).
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Optional


class EventHub:
    def __init__(self, max_queue: int = 256) -> None:
        self._queues: dict[str, list[asyncio.Queue]] = {}
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._max_queue = max_queue

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, session_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._max_queue)
        with self._lock:
            self._queues.setdefault(session_id, []).append(queue)
        return queue

    def unsubscribe(self, session_id: str, queue: asyncio.Queue) -> None:
        with self._lock:
            queues = self._queues.get(session_id, [])
            if queue in queues:
                queues.remove(queue)
            if not queues:
                self._queues.pop(session_id, None)

    def publish_status(self, session_id: str, dto: dict[str, Any]) -> None:
        self._deliver(session_id, {"event": "status", "data": dto})

    def publish_download(self, session_id: str, dto: dict[str, Any]) -> None:
        self._deliver(session_id, {"event": "download", "data": dto})

    def publish_log(self, entry: dict[str, Any]) -> None:
        with self._lock:
            session_ids = list(self._queues.keys())
        for session_id in session_ids:
            self._deliver(session_id, {"event": "log", "data": entry})

    def _deliver(self, session_id: str, item: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None:
            return  # hub not attached yet (or already closed): drop
        try:
            loop.call_soon_threadsafe(self._enqueue, session_id, item)
        except RuntimeError:
            pass  # loop closed during shutdown

    def _enqueue(self, session_id: str, item: dict[str, Any]) -> None:
        with self._lock:
            queues = list(self._queues.get(session_id, []))
        for queue in queues:
            try:
                while queue.full():
                    queue.get_nowait()  # drop oldest
                queue.put_nowait(item)
            except Exception:  # noqa: BLE001 - a dead consumer must never break delivery
                pass
