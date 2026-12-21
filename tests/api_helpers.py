"""Process-level test server harness for API tests (plan Task 6).

httpx<0.24 (pinned by innertube) rules out Starlette's TestClient, so API tests
boot a real uvicorn server and talk to it with `requests`.

One server singleton serves all API test modules (mirroring production's
single-process topology); tests isolate via unique ids, fresh cookie jars, and
cleanup. The data dir override is set by `tests/__init__.py` before any project
import (see that module for why).
"""

from __future__ import annotations

import socket
import threading
import time
from typing import Callable, Optional

import requests
import uvicorn


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]

_SERVER: Optional["ApiServer"] = None
_LOCK = threading.Lock()


def wait_for(predicate: Callable[[], bool], timeout: float = 5.0, interval: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class ApiServer:
    def __init__(self) -> None:
        self.base: str = ""
        self.app = None  # the served FastAPI app (tests inspect sessions/hub in-process)
        self._server: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "ApiServer":
        import web.server  # noqa: PLC0415 - lazy so tests/__init__.py's env var wins
        app = web.server.create_app()
        self.app = app
        port = _free_port()
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, name="ynh-test-server", daemon=True)
        self.base = f"http://127.0.0.1:{port}"
        self._thread.start()
        if not wait_for(self._healthy, timeout=10):
            raise RuntimeError("test server did not become healthy")
        return self

    def _healthy(self) -> bool:
        try:
            return requests.get(f"{self.base}/health", timeout=1).status_code == 200
        except requests.RequestException:
            return False

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)


def get_server() -> ApiServer:
    global _SERVER
    with _LOCK:
        if _SERVER is None:
            _SERVER = ApiServer().start()
        return _SERVER
