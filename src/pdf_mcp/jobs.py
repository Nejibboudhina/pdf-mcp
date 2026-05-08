"""
pdf_mcp.jobs: async job manager for long-running operations.

Solves the recurring problem where an OCR or compression call exceeds
the MCP transport timeout (~30-60 s typical) on large PDFs (e.g. 5+ MB
scans). The agent sees "timeout" while the work is actually finishing
in the background — wasted compute, ambiguous state.

Design:
- Jobs run in a small ThreadPoolExecutor (default 2 concurrent). The
  workload is mostly subprocess (ocrmypdf, ghostscript) which releases
  the GIL, so threads are sufficient.
- State lives in-memory in a JobManager singleton. Lost on server
  restart — by design for v1; persistent state can be added later.
- Job IDs are UUID4 strings.
- Status states: queued, running, done, failed, cancelled.
- Cleanup of completed jobs runs on each submit (cheap) and is also
  exposed via pdf_job_clean for explicit calls.

The MCP tool wrappers live in jobs_tools.py — this module is pure
mechanism, no MCP coupling.
"""
from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

DEFAULT_MAX_CONCURRENT = 2
DEFAULT_RETENTION_SECONDS = 24 * 60 * 60  # 24 h


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


_TERMINAL = {JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED}


@dataclass
class JobState:
    job_id: str
    operation: str
    status: JobStatus = JobStatus.QUEUED
    submitted_at: float = field(default_factory=time.time)
    started_at: float | None = None
    completed_at: float | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    error_type: str | None = None
    params_summary: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        elapsed: float | None = None
        if self.started_at is not None:
            end = self.completed_at if self.completed_at else time.time()
            elapsed = round(end - self.started_at, 3)
        return {
            "job_id": self.job_id,
            "operation": self.operation,
            "status": self.status.value,
            "submitted_at": self.submitted_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "elapsed_seconds": elapsed,
            "result": self.result,
            "error": self.error,
            "error_type": self.error_type,
            "params_summary": self.params_summary,
        }


class JobManager:
    """
    Thread-safe registry of background jobs.

    Construct once (the module exposes a process-wide singleton via
    `get_manager`). Each call to `submit` returns immediately with a
    job_id; the work runs in the executor pool.
    """

    def __init__(self, max_concurrent: int = DEFAULT_MAX_CONCURRENT) -> None:
        self._jobs: dict[str, JobState] = {}
        self._futures: dict[str, Future] = {}
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrent, thread_name_prefix="pdf-mcp-job"
        )
        self._max_concurrent = max_concurrent

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    def submit(
        self,
        operation: str,
        runner: Callable[[], dict[str, Any]],
        params_summary: dict[str, Any] | None = None,
    ) -> str:
        """
        Queue a runner callable. Returns the new job_id.

        `runner` is a 0-arg function returning a dict. It is invoked in
        a worker thread; exceptions are captured and reported via
        status as `failed` with `error` + `error_type`.

        `params_summary` is a small dict (path strings, counts, etc.)
        included in status responses so callers know which job is which
        without storing the original full params.
        """
        job_id = str(uuid.uuid4())
        state = JobState(
            job_id=job_id,
            operation=operation,
            params_summary=params_summary,
        )
        with self._lock:
            self._jobs[job_id] = state

        def wrapper() -> None:
            with self._lock:
                # Cancellation may have happened while queued.
                if state.status == JobStatus.CANCELLED:
                    return
                state.status = JobStatus.RUNNING
                state.started_at = time.time()
            try:
                result = runner()
                with self._lock:
                    if state.status != JobStatus.CANCELLED:
                        state.status = JobStatus.DONE
                        state.completed_at = time.time()
                        state.result = result
            except BaseException as exc:  # noqa: BLE001 — capture all failures
                with self._lock:
                    if state.status != JobStatus.CANCELLED:
                        state.status = JobStatus.FAILED
                        state.completed_at = time.time()
                        state.error = str(exc)
                        state.error_type = type(exc).__name__

        future = self._executor.submit(wrapper)
        with self._lock:
            self._futures[job_id] = future
        return job_id

    def status(self, job_id: str) -> dict[str, Any]:
        """Return the current state of a job. Raises KeyError if unknown."""
        with self._lock:
            state = self._jobs.get(job_id)
            if state is None:
                raise KeyError(f"job not found: {job_id}")
            return state.to_dict()

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return recent jobs, newest first. limit caps the response size."""
        with self._lock:
            states = list(self._jobs.values())
        states.sort(key=lambda s: s.submitted_at, reverse=True)
        return [s.to_dict() for s in states[: max(0, int(limit))]]

    def cancel(self, job_id: str) -> dict[str, Any]:
        """
        Best-effort cancellation.

        Queued jobs become CANCELLED. Already-running jobs cannot be
        interrupted (subprocess is opaque to the executor) — they're
        marked `cancellation_requested=True` in the response, but the
        runner is allowed to finish. The result is then dropped.
        """
        with self._lock:
            state = self._jobs.get(job_id)
            future = self._futures.get(job_id)
            if state is None:
                raise KeyError(f"job not found: {job_id}")

            if state.status in _TERMINAL:
                d = state.to_dict()
                d["cancellation_requested"] = False
                return d

            cancelled_in_executor = future.cancel() if future else False
            if cancelled_in_executor or state.status == JobStatus.QUEUED:
                state.status = JobStatus.CANCELLED
                state.completed_at = time.time()
                d = state.to_dict()
                d["cancellation_requested"] = True
                return d

            # Running job — mark intent; runner check on completion will
            # see CANCELLED and drop the result.
            state.status = JobStatus.CANCELLED
            d = state.to_dict()
            d["cancellation_requested"] = True
            return d

    def clean(
        self, older_than_seconds: float = DEFAULT_RETENTION_SECONDS
    ) -> dict[str, Any]:
        """Remove terminal jobs older than `older_than_seconds`."""
        now = time.time()
        removed_ids: list[str] = []
        with self._lock:
            for job_id, state in list(self._jobs.items()):
                if state.status not in _TERMINAL:
                    continue
                completed = state.completed_at or state.submitted_at
                if now - completed > older_than_seconds:
                    del self._jobs[job_id]
                    self._futures.pop(job_id, None)
                    removed_ids.append(job_id)
            remaining = len(self._jobs)
        return {
            "removed_count": len(removed_ids),
            "remaining_count": remaining,
        }

    def shutdown(self, wait: bool = False) -> None:
        """Cleanup helper for tests; not invoked at server shutdown
        (daemon threads exit with the process)."""
        self._executor.shutdown(wait=wait)


# Process-wide singleton accessor.
_manager: JobManager | None = None
_singleton_lock = threading.Lock()


def get_manager() -> JobManager:
    global _manager
    with _singleton_lock:
        if _manager is None:
            _manager = JobManager()
        return _manager


def reset_manager_for_tests() -> None:
    """Drop the singleton so tests can install a fresh one."""
    global _manager
    with _singleton_lock:
        if _manager is not None:
            _manager.shutdown(wait=False)
            _manager = None
