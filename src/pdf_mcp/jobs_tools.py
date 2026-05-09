"""
pdf_mcp.jobs_tools: MCP tool wrappers for the async job manager.

Five tools:
  - pdf_job_submit  — queue a long operation, get a job_id
  - pdf_job_status  — poll a single job
  - pdf_job_list    — list recent jobs
  - pdf_job_cancel  — best-effort cancellation
  - pdf_job_clean   — drop terminal jobs older than N hours

Operations supported by pdf_job_submit:
  - "ocr_pdf", "ocr_pdfs_batch"
  - "compress_pdf", "compress_pdfs_batch"

Path translation: Windows-form paths in `params` are auto-translated
to POSIX before the runner executes, and translated back to Windows in
the result — same semantics as sync calls.
"""
from __future__ import annotations

from typing import Any, Callable

from fastmcp import FastMCP

from . import editor, jobs
from .config import PDFConfig
from .edit_tools import _translate_jobs_in, _translate_results_out
from .path_compat import looks_windows, to_posix, to_windows


# --- Operation dispatch ----------------------------------------------------

def _wrap_single(
    fn: Callable[..., dict[str, Any]],
    params: dict[str, Any],
    pdf_config: PDFConfig,
    path_keys: tuple[str, ...] = ("source", "output_path"),
) -> tuple[Callable[[], dict[str, Any]], dict[str, Any]]:
    """
    Build a 0-arg runner for a single-source operation.

    Translates any Windows-form path keys to POSIX before calling fn,
    and round-trips them back in the result if any input was Windows.
    Returns (runner, params_summary).
    """
    had_windows = any(
        isinstance(params.get(k), str) and looks_windows(params[k])
        for k in path_keys
    )
    translated = dict(params)
    for k in path_keys:
        v = translated.get(k)
        if isinstance(v, str):
            translated[k] = to_posix(v)
    summary: dict[str, Any] = {k: translated[k] for k in path_keys if k in translated}

    def runner() -> dict[str, Any]:
        result = fn(pdf_config=pdf_config, **translated)
        if had_windows and isinstance(result, dict):
            for k in path_keys:
                v = result.get(k)
                if isinstance(v, str):
                    result[k] = to_windows(v)
        return result

    return runner, summary


def _wrap_batch(
    fn: Callable[..., dict[str, Any]],
    params: dict[str, Any],
    pdf_config: PDFConfig,
) -> tuple[Callable[[], dict[str, Any]], dict[str, Any]]:
    """Build a runner for a batch operation. Translates paths inside each job dict."""
    raw_jobs = params.get("jobs", [])
    translated_jobs, had_windows = _translate_jobs_in(raw_jobs)
    translated = dict(params)
    translated["jobs"] = translated_jobs
    summary: dict[str, Any] = {
        "job_count": len(translated_jobs) if isinstance(translated_jobs, list) else 0,
    }

    def runner() -> dict[str, Any]:
        result = fn(pdf_config=pdf_config, **translated)
        if had_windows:
            _translate_results_out(result, keys=("source", "output_path"))
        return result

    return runner, summary


def _build_runner(
    operation: str,
    params: dict[str, Any],
    pdf_config: PDFConfig,
) -> tuple[Callable[[], dict[str, Any]], dict[str, Any]]:
    if not isinstance(params, dict):
        raise ValueError(
            f"params must be a dict of kwargs, got {type(params).__name__}"
        )

    if operation == "ocr_pdf":
        return _wrap_single(editor.ocr_pdf, params, pdf_config)
    if operation == "ocr_pdfs_batch":
        return _wrap_batch(editor.ocr_pdfs_batch, params, pdf_config)
    if operation == "compress_pdf":
        return _wrap_single(editor.compress_pdf, params, pdf_config)
    if operation == "compress_pdfs_batch":
        return _wrap_batch(editor.compress_pdfs_batch, params, pdf_config)
    if operation == "office_to_pdf":
        return _wrap_single(editor.office_to_pdf, params, pdf_config)
    if operation == "office_to_pdfs_batch":
        return _wrap_batch(editor.office_to_pdfs_batch, params, pdf_config)

    raise ValueError(
        f"unknown operation: {operation!r}. Supported: "
        f"ocr_pdf, ocr_pdfs_batch, compress_pdf, compress_pdfs_batch, "
        f"office_to_pdf, office_to_pdfs_batch."
    )


# --- MCP registration ------------------------------------------------------

def register_jobs_tools(mcp: FastMCP, pdf_config: PDFConfig) -> None:
    """Register pdf_job_* tools on the given FastMCP server."""

    @mcp.tool()
    def pdf_job_submit(
        operation: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Queue a long-running operation as an async job and return a job_id.

        Use this when the operation might exceed the MCP transport
        timeout (~30-60 s typical). Common cases: OCR on a 5+ MB scan,
        OCR on a batch of 10+ PDFs, large compression jobs.

        The call returns immediately. Poll pdf_job_status(job_id) to
        track state until status='done' or 'failed', then read
        `result` (same shape as the sync tool would return).

        Operations and their `params` shapes:
          - "ocr_pdf": {source, output_path, languages?, force_ocr?,
                        overwrite?, preserve_metadata?}
          - "ocr_pdfs_batch": {jobs, languages?, force_ocr?, overwrite?,
                               preserve_metadata?, continue_on_error?}
          - "compress_pdf": {source, output_path, quality?, overwrite?}
          - "compress_pdfs_batch": {jobs, quality?, overwrite?,
                                    continue_on_error?}
          - "office_to_pdf": {source, output_path, overwrite?}
          - "office_to_pdfs_batch": {jobs, overwrite?, continue_on_error?}

        Windows paths inside `params` (top-level or inside jobs[]) are
        auto-translated, just like sync tools.

        Returns:
          job_id, status (initially "queued"), submitted_at,
          params_summary (path strings or job count for traceability).
        """
        try:
            runner, summary = _build_runner(operation, params, pdf_config)
        except (ValueError, TypeError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

        mgr = jobs.get_manager()
        # Opportunistic cleanup of stale terminal jobs at submit time.
        try:
            mgr.clean(jobs.DEFAULT_RETENTION_SECONDS)
        except Exception:  # noqa: BLE001
            pass

        job_id = mgr.submit(operation, runner, params_summary=summary)
        return mgr.status(job_id)

    @mcp.tool()
    def pdf_job_status(job_id: str) -> dict[str, Any]:
        """
        Poll a single job's state.

        Returns the same dict shape for all states. When status='done',
        the operation's full result is in `result`. When status='failed',
        `error` + `error_type` describe the failure. `elapsed_seconds`
        is computed live for running jobs.

        Returns an error envelope if job_id is unknown (e.g. expired).
        """
        try:
            return jobs.get_manager().status(job_id)
        except KeyError as exc:
            return {"error": str(exc), "error_type": "KeyError"}

    @mcp.tool()
    def pdf_job_list(limit: int = 100) -> dict[str, Any]:
        """
        List recent jobs, newest first.

        Args:
            limit: max number of jobs to return (default 100).

        Returns:
            jobs: list of job-state dicts (same shape as pdf_job_status).
            count: number returned.
        """
        ls = jobs.get_manager().list_jobs(limit=limit)
        return {"count": len(ls), "jobs": ls}

    @mcp.tool()
    def pdf_job_cancel(job_id: str) -> dict[str, Any]:
        """
        Cancel a queued job, or request cancellation of a running one.

        Queued jobs are cancelled immediately. Already-running jobs
        cannot be interrupted (the underlying ocrmypdf/ghostscript
        subprocess is opaque to the executor) — they're marked
        cancelled and the runner's eventual result is dropped, but
        the work itself continues to completion in the background.
        Use this fact to size max_concurrent appropriately.

        Returns the job's state, plus `cancellation_requested: bool`.
        """
        try:
            return jobs.get_manager().cancel(job_id)
        except KeyError as exc:
            return {"error": str(exc), "error_type": "KeyError"}

    @mcp.tool()
    def pdf_job_clean(older_than_hours: float = 24.0) -> dict[str, Any]:
        """
        Drop terminal jobs (done/failed/cancelled) older than the
        threshold. Idempotent and safe to call frequently. Also runs
        opportunistically at each pdf_job_submit.

        Returns:
            removed_count, remaining_count.
        """
        seconds = max(0.0, float(older_than_hours)) * 3600.0
        return jobs.get_manager().clean(older_than_seconds=seconds)
