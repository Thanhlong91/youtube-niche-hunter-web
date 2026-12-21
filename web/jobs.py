"""Process-local background job manager for Streamlit reruns."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from uuid import uuid4

from web.logging import log


class JobBusyError(RuntimeError):
    """Raised when another top-level job is still active."""


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled:
            raise JobCancelled()


class JobCancelled(Exception):
    """Internal control flow for cooperative cancellation."""


ProgressCallback = Callable[[int, str], None]
JobFunction = Callable[[CancellationToken, ProgressCallback], Any]


def _now() -> float:
    return time.time()


def _iso(timestamp: Optional[float]) -> Optional[str]:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


@dataclass(frozen=True)
class JobStatus:
    job_id: str
    owner_session_id: str
    generation_id: int
    kind: str
    state: str
    progress: int
    message: str
    result: Any = None
    error: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    finished_at: Optional[str] = None


@dataclass
class _JobRecord:
    status: JobStatus
    token: CancellationToken
    future: Optional[Future[Any]] = None
    acknowledged: bool = False
    updated_epoch: float = 0.0


class JobManager:
    """One process-wide top-level job slot shared by all Streamlit sessions."""

    def __init__(self, max_retained: int = 64, retention_seconds: int = 3600) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="youtube-web-job")
        self._records: dict[str, _JobRecord] = {}
        self._active_job_id: Optional[str] = None
        self._lock = threading.RLock()
        self._listeners: list[Callable[[JobStatus], None]] = []
        self._max_retained = max_retained
        self._retention_seconds = retention_seconds

    def add_listener(self, fn: Callable[[JobStatus], None]) -> None:
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def remove_listener(self, fn: Callable[[JobStatus], None]) -> None:
        with self._lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    def _notify_locked(self, record: _JobRecord) -> None:
        """Notify listeners with a frozen snapshot. Called under the RLock so
        event order matches state-transition order; listeners must not block."""
        for listener in list(self._listeners):
            try:
                listener(replace(record.status))
            except Exception:  # noqa: BLE001 - a broken listener must never break jobs
                logging.getLogger(__name__).exception("Job listener failed")

    def submit(
        self,
        kind: str,
        owner_session_id: str,
        generation_id: int,
        fn: JobFunction,
    ) -> str:
        with self._lock:
            self._cleanup_locked()
            if self._active_job_id is not None:
                active = self._records.get(self._active_job_id)
                if active and active.future and not active.future.done():
                    raise JobBusyError(
                        f"Job '{active.status.kind}' đang chạy. Hãy chờ hoặc bấm Dừng trước."
                    )
                self._active_job_id = None

            job_id = uuid4().hex
            now = _now()
            status = JobStatus(
                job_id=job_id,
                owner_session_id=owner_session_id,
                generation_id=int(generation_id),
                kind=kind,
                state="queued",
                progress=0,
                message="Đang xếp hàng…",
                created_at=_iso(now),
                updated_at=_iso(now),
            )
            record = _JobRecord(
                status=status,
                token=CancellationToken(),
                updated_epoch=now,
            )
            self._records[job_id] = record
            self._active_job_id = job_id
            self._notify_locked(record)
            record.future = self._executor.submit(self._run, job_id, fn)
            return job_id

    def _run(self, job_id: str, fn: JobFunction) -> None:
        with self._lock:
            record = self._records.get(job_id)
            if record is None:
                return
            self._update_locked(record, state="running", message="Đang xử lý…")
            self._notify_locked(record)

        def progress(value: int, message: str) -> None:
            with self._lock:
                current = self._records.get(job_id)
                if current is None:
                    return
                state = "cancelling" if current.token.is_cancelled else current.status.state
                self._update_locked(
                    current,
                    progress=max(0, min(100, int(value))),
                    message=str(message),
                    state=state,
                )
                self._notify_locked(current)

        try:
            result = fn(record.token, progress)
            with self._lock:
                current = self._records.get(job_id)
                if current is None:
                    return
                if current.token.is_cancelled:
                    self._update_locked(
                        current,
                        state="cancelled",
                        message="Đã dừng sau khi hoàn tất request đang chạy.",
                        result=None,
                        finished_at=_iso(_now()),
                    )
                else:
                    self._update_locked(
                        current,
                        state="done",
                        progress=100,
                        message="Hoàn tất.",
                        result=result,
                        finished_at=_iso(_now()),
                    )
                self._notify_locked(current)
        except (JobCancelled, InterruptedError):
            with self._lock:
                current = self._records.get(job_id)
                if current is not None:
                    self._update_locked(
                        current,
                        state="cancelled",
                        message="Đã dừng.",
                        finished_at=_iso(_now()),
                    )
                    self._notify_locked(current)
        except Exception as exc:  # pragma: no cover - exercised by live jobs
            log.error(f"[Job:{job_id}] {type(exc).__name__}: {exc}")
            with self._lock:
                current = self._records.get(job_id)
                if current is not None:
                    self._update_locked(
                        current,
                        state="failed",
                        message="Job thất bại.",
                        error=str(exc),
                        finished_at=_iso(_now()),
                    )
                    self._notify_locked(current)
        finally:
            with self._lock:
                if self._active_job_id == job_id:
                    self._active_job_id = None

    def _update_locked(self, record: _JobRecord, **changes: Any) -> None:
        now = _now()
        changes["updated_at"] = _iso(now)
        record.status = replace(record.status, **changes)
        record.updated_epoch = now

    def snapshot(self, job_id: Optional[str]) -> Optional[JobStatus]:
        if not job_id:
            return None
        with self._lock:
            self._cleanup_locked()
            record = self._records.get(job_id)
            return replace(record.status) if record else None

    def active_snapshot(self) -> Optional[JobStatus]:
        with self._lock:
            job_id = self._active_job_id
        return self.snapshot(job_id)

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            record = self._records.get(job_id)
            if record is None or record.status.state in {"done", "failed", "cancelled"}:
                return False
            record.token.cancel()
            self._update_locked(record, state="cancelling", message="Đang dừng sau request hiện tại…")
            self._notify_locked(record)
            return True

    def acknowledge(self, job_id: str, session_id: str, generation_id: int) -> Any:
        with self._lock:
            record = self._records.get(job_id)
            if record is None or record.acknowledged:
                return None
            if record.status.owner_session_id != session_id:
                return None
            if record.status.generation_id != int(generation_id):
                return None
            if record.status.state != "done":
                return None
            record.acknowledged = True
            return record.status.result

    def is_busy(self) -> bool:
        with self._lock:
            if self._active_job_id is None:
                return False
            record = self._records.get(self._active_job_id)
            return bool(record and record.future and not record.future.done())

    def _cleanup_locked(self) -> None:
        now = _now()
        removable = [
            job_id
            for job_id, record in self._records.items()
            if record.status.state in {"done", "failed", "cancelled"}
            and record.status.finished_at
            and now - record.updated_epoch > self._retention_seconds
        ]
        for job_id in removable:
            self._records.pop(job_id, None)

        if len(self._records) <= self._max_retained:
            return
        inactive = sorted(
            (
                (record.updated_epoch, job_id)
                for job_id, record in self._records.items()
                if job_id != self._active_job_id
                and record.status.state in {"done", "failed", "cancelled"}
            ),
        )
        for _, job_id in inactive[: max(0, len(self._records) - self._max_retained)]:
            self._records.pop(job_id, None)


_MANAGER = JobManager()


def get_job_manager() -> JobManager:
    return _MANAGER
