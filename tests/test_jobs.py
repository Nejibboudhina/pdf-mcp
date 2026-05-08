"""Tests for pdf_mcp.jobs module (JobManager mechanics)."""
from __future__ import annotations

import threading
import time

import pytest

from pdf_mcp import jobs


# --- Helpers --------------------------------------------------------------

def _wait_for(predicate, timeout: float = 5.0, poll: float = 0.02) -> None:
    """Spin until predicate() is truthy or timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(poll)
    raise AssertionError(f"timed out waiting for predicate after {timeout}s")


@pytest.fixture
def manager():
    """Fresh manager per test, max 2 concurrent like default."""
    m = jobs.JobManager(max_concurrent=2)
    yield m
    m.shutdown(wait=False)


@pytest.fixture
def fast_runner():
    def _make(value: int = 42) -> "callable":
        def runner():
            return {"value": value}

        return runner

    return _make


# --- JobState -------------------------------------------------------------

class TestJobStateToDict:
    def test_required_keys_present(self):
        s = jobs.JobState(job_id="x", operation="op")
        d = s.to_dict()
        for k in (
            "job_id",
            "operation",
            "status",
            "submitted_at",
            "started_at",
            "completed_at",
            "elapsed_seconds",
            "result",
            "error",
            "error_type",
            "params_summary",
        ):
            assert k in d

    def test_status_serialized_as_string(self):
        s = jobs.JobState(job_id="x", operation="op")
        assert s.to_dict()["status"] == "queued"

    def test_elapsed_seconds_none_when_not_started(self):
        s = jobs.JobState(job_id="x", operation="op")
        assert s.to_dict()["elapsed_seconds"] is None

    def test_elapsed_seconds_computed_for_running(self):
        s = jobs.JobState(job_id="x", operation="op")
        s.started_at = time.time() - 1.5
        d = s.to_dict()
        assert d["elapsed_seconds"] is not None
        assert d["elapsed_seconds"] >= 1.0


# --- submit / status / list -----------------------------------------------

class TestSubmitAndStatus:
    def test_submit_returns_uuid_string(self, manager, fast_runner):
        job_id = manager.submit("noop", fast_runner())
        # UUID4 strings are 36 chars with dashes.
        assert isinstance(job_id, str)
        assert len(job_id) == 36
        assert job_id.count("-") == 4

    def test_status_starts_queued_or_running(self, manager, fast_runner):
        job_id = manager.submit("noop", fast_runner())
        st = manager.status(job_id)
        assert st["status"] in {"queued", "running", "done"}
        assert st["operation"] == "noop"

    def test_status_unknown_raises(self, manager):
        with pytest.raises(KeyError):
            manager.status("nope")

    def test_runs_to_completion(self, manager, fast_runner):
        job_id = manager.submit("noop", fast_runner(value=100))
        _wait_for(lambda: manager.status(job_id)["status"] == "done")
        st = manager.status(job_id)
        assert st["status"] == "done"
        assert st["result"] == {"value": 100}
        assert st["error"] is None
        assert st["completed_at"] is not None
        assert st["elapsed_seconds"] is not None

    def test_failed_runner_captured(self, manager):
        def boom():
            raise ValueError("kaboom")

        job_id = manager.submit("noop", boom)
        _wait_for(lambda: manager.status(job_id)["status"] in {"done", "failed"})
        st = manager.status(job_id)
        assert st["status"] == "failed"
        assert st["error"] == "kaboom"
        assert st["error_type"] == "ValueError"
        assert st["result"] is None

    def test_params_summary_round_trip(self, manager, fast_runner):
        summary = {"source": "/x.pdf", "output_path": "/y.pdf"}
        job_id = manager.submit("ocr_pdf", fast_runner(), params_summary=summary)
        st = manager.status(job_id)
        assert st["params_summary"] == summary


class TestListJobs:
    def test_empty_initially(self, manager):
        assert manager.list_jobs() == []

    def test_newest_first(self, manager, fast_runner):
        a = manager.submit("a", fast_runner())
        time.sleep(0.01)
        b = manager.submit("b", fast_runner())
        ls = manager.list_jobs()
        ids = [j["job_id"] for j in ls]
        assert ids == [b, a]

    def test_limit_respected(self, manager, fast_runner):
        for i in range(5):
            manager.submit(f"op{i}", fast_runner())
        assert len(manager.list_jobs(limit=3)) == 3
        assert len(manager.list_jobs(limit=0)) == 0


# --- cancel / clean -------------------------------------------------------

class TestCancel:
    def test_unknown_raises(self, manager):
        with pytest.raises(KeyError):
            manager.cancel("nope")

    def test_done_job_unchanged(self, manager, fast_runner):
        job_id = manager.submit("op", fast_runner())
        _wait_for(lambda: manager.status(job_id)["status"] == "done")
        result = manager.cancel(job_id)
        assert result["status"] == "done"
        assert result["cancellation_requested"] is False

    def test_running_job_marked_cancelled(self, manager):
        gate = threading.Event()

        def slow():
            gate.wait(timeout=2.0)
            return {"ok": True}

        job_id = manager.submit("op", slow)
        # Make sure it actually started.
        _wait_for(lambda: manager.status(job_id)["status"] == "running")
        result = manager.cancel(job_id)
        assert result["status"] == "cancelled"
        assert result["cancellation_requested"] is True
        gate.set()  # let the runner finish; result should be dropped


class TestClean:
    def test_removes_old_terminal(self, manager, fast_runner):
        job_id = manager.submit("op", fast_runner())
        _wait_for(lambda: manager.status(job_id)["status"] == "done")
        # Force completion timestamp into the past.
        with manager._lock:  # noqa: SLF001 — test reaches in deliberately
            manager._jobs[job_id].completed_at = time.time() - 7200
        result = manager.clean(older_than_seconds=3600)
        assert result["removed_count"] == 1
        assert result["remaining_count"] == 0
        with pytest.raises(KeyError):
            manager.status(job_id)

    def test_keeps_recent(self, manager, fast_runner):
        job_id = manager.submit("op", fast_runner())
        _wait_for(lambda: manager.status(job_id)["status"] == "done")
        result = manager.clean(older_than_seconds=3600)
        assert result["removed_count"] == 0
        assert result["remaining_count"] == 1

    def test_keeps_running(self, manager):
        gate = threading.Event()

        def slow():
            gate.wait(timeout=2.0)
            return {"ok": True}

        job_id = manager.submit("op", slow)
        _wait_for(lambda: manager.status(job_id)["status"] == "running")
        result = manager.clean(older_than_seconds=0.0)
        # Running job not removed regardless of threshold.
        assert result["remaining_count"] == 1
        gate.set()


# --- Concurrency ----------------------------------------------------------

class TestConcurrency:
    def test_max_concurrent_reflected(self, manager):
        assert manager.max_concurrent == 2

    def test_third_job_queues_when_pool_full(self):
        m = jobs.JobManager(max_concurrent=1)
        try:
            gate = threading.Event()

            def slow():
                gate.wait(timeout=3.0)
                return {"ok": True}

            id1 = m.submit("op", slow)
            id2 = m.submit("op", slow)
            _wait_for(lambda: m.status(id1)["status"] == "running")
            # Second job shouldn't be running while pool slot is held.
            assert m.status(id2)["status"] == "queued"
            gate.set()
            _wait_for(lambda: m.status(id2)["status"] in {"running", "done"})
        finally:
            m.shutdown(wait=False)


# --- Singleton ------------------------------------------------------------

class TestSingleton:
    def test_get_manager_returns_same_instance(self):
        jobs.reset_manager_for_tests()
        try:
            a = jobs.get_manager()
            b = jobs.get_manager()
            assert a is b
        finally:
            jobs.reset_manager_for_tests()

    def test_reset_creates_new_instance(self):
        jobs.reset_manager_for_tests()
        a = jobs.get_manager()
        jobs.reset_manager_for_tests()
        b = jobs.get_manager()
        assert a is not b
        jobs.reset_manager_for_tests()
