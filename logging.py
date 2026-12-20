"""Thread-safe logging facade used by retained source modules."""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class LogEntry:
    timestamp: str
    level: str
    message: str


class LogBuffer:
    def __init__(self, max_entries: int = 500) -> None:
        self._entries: deque[LogEntry] = deque(maxlen=max_entries)
        self._lock = threading.Lock()

    def append(self, level: str, message: str) -> None:
        entry = LogEntry(
            timestamp=datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"),
            level=level.upper(),
            message=str(message),
        )
        with self._lock:
            self._entries.append(entry)

    def snapshot(self) -> list[LogEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_BUFFER = LogBuffer()


class WebLog:
    def _write(self, level: str, message: str) -> None:
        _BUFFER.append(level, message)
        getattr(logging.getLogger("youtube_niche_hunter"), level.lower(), logging.info)(message)

    def debug(self, message: str) -> None:
        self._write("DEBUG", message)

    def info(self, message: str) -> None:
        self._write("INFO", message)

    def success(self, message: str) -> None:
        self._write("SUCCESS", message)

    def warning(self, message: str) -> None:
        self._write("WARNING", message)

    def error(self, message: str) -> None:
        self._write("ERROR", message)


log = WebLog()


def get_log_buffer() -> LogBuffer:
    return _BUFFER
