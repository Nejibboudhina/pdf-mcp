"""Tests for pdf_mcp.jobs_tools dispatch + path translation."""
from __future__ import annotations

import time
from pathlib import Path

import pymupdf
import pytest

from pdf_mcp import editor, jobs, jobs_tools
from pdf_mcp.config import PDFConfig


def _wait_for(predicate, timeout: float = 60.0, poll: float = 0.05) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(poll)
    raise AssertionError(f"timed out after {timeout}s")


@pytest.fixture
def pdf_config():
    return PDFConfig()


@pytest.fixture
def small_pdf(tmp_path):
    p = tmp_path / "small.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "page 1")
    doc.save(str(p))
    doc.close()
    return str(p)


@pytest.fixture(autouse=True)
def isolated_manager():
    """Reset the singleton before each test for clean state."""
    jobs.reset_manager_for_tests()
    yield
    jobs.reset_manager_for_tests()


# --- Dispatch -------------------------------------------------------------

class TestBuildRunner:
    def test_unknown_operation_raises(self, pdf_config):
        with pytest.raises(ValueError, match="unknown operation"):
            jobs_tools._build_runner("bogus", {}, pdf_config)

    def test_params_must_be_dict(self, pdf_config):
        with pytest.raises(ValueError, match="must be a dict"):
            jobs_tools._build_runner("ocr_pdf", "not a dict", pdf_config)

    def test_ocr_pdf_returns_runner_and_summary(self, pdf_config):
        runner, summary = jobs_tools._build_runner(
            "ocr_pdf",
            {"source": "/a.pdf", "output_path": "/b.pdf"},
            pdf_config,
        )
        assert callable(runner)
        assert summary == {"source": "/a.pdf", "output_path": "/b.pdf"}

    def test_compress_pdf_returns_runner_and_summary(self, pdf_config):
        runner, summary = jobs_tools._build_runner(
            "compress_pdf",
            {"source": "/a.pdf", "output_path": "/b.pdf"},
            pdf_config,
        )
        assert callable(runner)
        assert "source" in summary

    def test_batch_summary_has_job_count(self, pdf_config):
        runner, summary = jobs_tools._build_runner(
            "ocr_pdfs_batch",
            {
                "jobs": [
                    {"source": "/a.pdf", "output_path": "/a_o.pdf"},
                    {"source": "/b.pdf", "output_path": "/b_o.pdf"},
                ]
            },
            pdf_config,
        )
        assert summary == {"job_count": 2}


# --- Path translation in async ----------------------------------------------

class TestPathTranslation:
    def test_single_windows_path_translated_in_summary(self, pdf_config):
        _, summary = jobs_tools._build_runner(
            "ocr_pdf",
            {"source": "C:\\X\\a.pdf", "output_path": "C:\\X\\b.pdf"},
            pdf_config,
        )
        # Summary stores POSIX form (server-side path).
        assert summary["source"] == "/mnt/c/X/a.pdf"
        assert summary["output_path"] == "/mnt/c/X/b.pdf"

    def test_runner_round_trips_windows_paths_in_result(
        self, small_pdf, tmp_path, pdf_config
    ):
        # Stage src under /mnt/c/-style: simulate via a path the runner
        # will translate. We use a real POSIX path here but verify the
        # translation logic itself by faking with a mock fn.
        import unittest.mock as mock

        with mock.patch.object(editor, "ocr_pdf") as fake:
            fake.return_value = {
                "source": "/mnt/c/X/a.pdf",
                "output_path": "/mnt/c/X/b.pdf",
                "size_bytes": 0,
            }
            runner, _ = jobs_tools._build_runner(
                "ocr_pdf",
                {"source": "C:\\X\\a.pdf", "output_path": "C:\\X\\b.pdf"},
                pdf_config,
            )
            result = runner()
        assert result["source"] == "C:\\X\\a.pdf"
        assert result["output_path"] == "C:\\X\\b.pdf"

    def test_posix_paths_pass_through_unchanged(self, pdf_config):
        import unittest.mock as mock

        with mock.patch.object(editor, "ocr_pdf") as fake:
            fake.return_value = {
                "source": "/home/x/a.pdf",
                "output_path": "/home/x/b.pdf",
                "size_bytes": 0,
            }
            runner, _ = jobs_tools._build_runner(
                "ocr_pdf",
                {"source": "/home/x/a.pdf", "output_path": "/home/x/b.pdf"},
                pdf_config,
            )
            result = runner()
        # No round-trip when input wasn't Windows.
        assert result["source"] == "/home/x/a.pdf"
        assert result["output_path"] == "/home/x/b.pdf"


# --- End-to-end through JobManager -----------------------------------------

@pytest.mark.integration
class TestEndToEnd:
    def test_submit_ocr_pdf_runs_to_done(
        self, small_pdf, tmp_path, pdf_config
    ):
        out = tmp_path / "ocred.pdf"
        runner, _summary = jobs_tools._build_runner(
            "ocr_pdf",
            {
                "source": small_pdf,
                "output_path": str(out),
                "languages": "eng",
            },
            pdf_config,
        )
        mgr = jobs.get_manager()
        job_id = mgr.submit("ocr_pdf", runner)
        _wait_for(lambda: mgr.status(job_id)["status"] in {"done", "failed"})
        st = mgr.status(job_id)
        assert st["status"] == "done", st
        assert out.exists()
        assert "ocrmypdf_exit_code" in st["result"]

    def test_submit_failing_op_marks_failed(self, tmp_path, pdf_config):
        # Source doesn't exist — ocr_pdf raises FileNotFoundError.
        runner, _ = jobs_tools._build_runner(
            "ocr_pdf",
            {
                "source": str(tmp_path / "nope.pdf"),
                "output_path": str(tmp_path / "out.pdf"),
                "languages": "eng",
            },
            pdf_config,
        )
        mgr = jobs.get_manager()
        job_id = mgr.submit("ocr_pdf", runner)
        _wait_for(lambda: mgr.status(job_id)["status"] in {"done", "failed"})
        st = mgr.status(job_id)
        assert st["status"] == "failed"
        assert st["error_type"] == "FileNotFoundError"
        assert "PDF not found" in st["error"]
