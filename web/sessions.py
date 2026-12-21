"""In-memory per-browser session store (replaces st.session_state on the server).

Sessions are keyed by the `yn_session` cookie, live for a process lifetime with an
idle TTL, and are capped to bound memory. Uploaded cookie files are deleted when a
session is deleted or evicted. Nothing in here touches Streamlit.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from uuid import uuid4

from models import ChannelInfo

SESSION_COOKIE = "yn_session"
SESSION_MAX_AGE_SECONDS = 8 * 3600
SESSION_IDLE_TTL_SECONDS = 8 * 3600
MAX_SESSIONS = 200


@dataclass
class SessionState:
    session_id: str
    generation_id: int = 0
    active_job_id: Optional[str] = None
    last_job_id: Optional[str] = None
    last_job_kind: Optional[str] = None
    current_keyword: str = ""
    current_scraper: Any = None
    current_scraper_keyword: Optional[str] = None
    channel_map: "OrderedDict[str, ChannelInfo]" = field(default_factory=OrderedDict)
    cookie_path: Optional[str] = None
    cookie_digest: Optional[str] = None
    cookie_job_id: Optional[str] = None
    tool_jobs: dict = field(default_factory=dict)
    tool_results: dict = field(default_factory=dict)
    tool_raw: dict = field(default_factory=dict)
    last_seen: float = 0.0

    def bump_generation(self) -> int:
        self.generation_id += 1
        return self.generation_id

    def clear_search_state(self) -> None:
        self.channel_map = OrderedDict()
        self.current_scraper = None
        self.current_scraper_keyword = None
        self.active_job_id = None
        self.last_job_id = None
        self.last_job_kind = None

    def clear_cookie(self) -> None:
        if self.cookie_path:
            try:
                Path(self.cookie_path).unlink(missing_ok=True)
            except OSError:
                pass
        self.cookie_path = None
        self.cookie_digest = None
        self.cookie_job_id = None


class SessionManager:
    """Thread-safe registry of SessionState objects with TTL and cap eviction."""

    def __init__(
        self,
        idle_ttl_seconds: int = SESSION_IDLE_TTL_SECONDS,
        max_sessions: int = MAX_SESSIONS,
        active_job_owner: Callable[[], Optional[str]] = lambda: None,
    ) -> None:
        self._sessions: "OrderedDict[str, SessionState]" = OrderedDict()
        self._locks: dict[str, threading.RLock] = {}
        self._lock = threading.RLock()
        self._idle_ttl_seconds = idle_ttl_seconds
        self._max_sessions = max_sessions
        self._active_job_owner = active_job_owner

    def get_or_create(self, session_id: Optional[str]) -> tuple[str, SessionState]:
        with self._lock:
            if session_id and session_id in self._sessions:
                state = self._sessions[session_id]
            else:
                # Never adopt a client-supplied id: an attacker who plants a
                # known cookie on a plain-HTTP public app would otherwise
                # share the victim's session. Always issue a fresh id; the
                # middleware re-issues the cookie when the id differs.
                session_id = uuid4().hex
                state = SessionState(session_id=session_id)
                self._sessions[session_id] = state
            state.last_seen = time.time()
            return session_id, state

    def get(self, session_id: str) -> Optional[SessionState]:
        with self._lock:
            return self._sessions.get(session_id)

    def delete(self, session_id: str) -> None:
        with self._lock:
            state = self._sessions.pop(session_id, None)
            self._locks.pop(session_id, None)
        if state is not None:
            state.clear_cookie()

    def lock(self, session_id: str) -> threading.RLock:
        with self._lock:
            if session_id not in self._locks:
                self._locks[session_id] = threading.RLock()
            return self._locks[session_id]

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def evict_expired(self) -> list[str]:
        cutoff = time.time() - self._idle_ttl_seconds
        evicted: list[SessionState] = []
        with self._lock:
            for sid in [sid for sid, state in self._sessions.items() if state.last_seen < cutoff]:
                state = self._sessions.pop(sid)
                self._locks.pop(sid, None)
                evicted.append(state)
        for state in evicted:
            state.clear_cookie()
        return [state.session_id for state in evicted]

    def evict_for_cap(self) -> list[str]:
        # Read the job owner BEFORE taking the manager lock: the job listener runs
        # under the JobManager lock and takes the sessions lock, so calling back
        # into JobManager while holding it would invert the lock order.
        owner = self._active_job_owner()
        evicted: list[SessionState] = []
        with self._lock:
            while len(self._sessions) > self._max_sessions:
                victim = None
                for sid, state in self._sessions.items():  # oldest first (OrderedDict)
                    if sid != owner:
                        victim = (sid, state)
                        break
                if victim is None:
                    break  # every session owns a job slot (cannot happen: one job)
                sid, state = victim
                self._sessions.pop(sid, None)
                self._locks.pop(sid, None)
                evicted.append(state)
        for state in evicted:
            state.clear_cookie()
        return [state.session_id for state in evicted]
