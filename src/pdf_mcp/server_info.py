"""
pdf_mcp.server_info: capability discovery for client agents.

Builds a single dict describing everything a client (typically another
AI agent) needs to know to use this pdf-mcp server effectively:

  - server version
  - filesystem visibility (visible roots, WSL distro, user)
  - path translation behaviors (Windows, UNC, URLs)
  - OCR engine + installed languages
  - transfer limits (inbox dir, max upload, TTL)

The exposed tool `pdf_server_info()` lets a client call this once at
session start instead of probing each behavior with trial-and-error.
"""
from __future__ import annotations

import os
import subprocess
from importlib import metadata
from typing import Any

from . import jobs
from .editor import SUPPORTED_OFFICE_EXTS, _ocr_jobs_cap
from .path_compat import visible_filesystem_roots
from .transfer import DEFAULT_TTL_SECONDS, inbox_dir, max_upload_bytes

# Subprocess timeout for tesseract / ocrmypdf probes (seconds).
# Probes are best-effort; treat any timeout/error as "unknown".
_PROBE_TIMEOUT = 5


def get_version() -> str:
    """Return the installed pdf-mcp version, or 'unknown' if not packaged."""
    try:
        return metadata.version("pdf-mcp")
    except metadata.PackageNotFoundError:
        return "unknown"


def detect_wsl() -> dict[str, Any]:
    """
    Best-effort WSL detection. Reads /proc/version and the
    WSL_DISTRO_NAME env var. Either signal alone is sufficient.
    """
    in_wsl = False
    distro = os.environ.get("WSL_DISTRO_NAME")
    if distro:
        in_wsl = True
    else:
        try:
            with open("/proc/version") as f:
                v = f.read().lower()
            if "microsoft" in v or "wsl" in v:
                in_wsl = True
        except OSError:
            pass
    return {"running_in_wsl": in_wsl, "wsl_distro": distro}


def get_user() -> str:
    """Return the OS user the server runs as. Falls back to $USER, then 'unknown'."""
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, OSError):
        return os.environ.get("USER", "unknown")


def detect_tesseract() -> dict[str, Any]:
    """
    List installed tesseract languages via `tesseract --list-langs`.

    Returns a dict with `available` (bool) and `languages` (list[str]).
    Best-effort: any subprocess error means `available=False`.
    """
    try:
        result = subprocess.run(
            ["tesseract", "--list-langs"],
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT,
        )
        if result.returncode == 0:
            # tesseract emits a header line like "List of available languages (4):"
            # then one language per line.
            lines = result.stdout.strip().splitlines()
            langs = sorted(
                line.strip()
                for line in lines[1:]
                if line.strip() and " " not in line.strip()
            )
            return {"available": True, "languages": langs}
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return {"available": False, "languages": []}


def detect_ocrmypdf_version() -> str | None:
    """Return the ocrmypdf version string, or None if not available."""
    try:
        result = subprocess.run(
            ["ocrmypdf", "--version"],
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT,
        )
        if result.returncode == 0:
            return result.stdout.strip().splitlines()[0]
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, IndexError):
        pass
    return None


def detect_libreoffice() -> dict[str, Any]:
    """
    Probe for LibreOffice headless. Returns
    {"available": bool, "version": str | None}.

    Best-effort: any subprocess error means available=False. Used to
    surface office-to-PDF capability in pdf_server_info().
    """
    try:
        result = subprocess.run(
            ["libreoffice", "--version"],
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT,
        )
        if result.returncode == 0:
            return {
                "available": True,
                "version": result.stdout.strip().splitlines()[0],
            }
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, IndexError):
        pass
    return {"available": False, "version": None}


def build_server_info() -> dict[str, Any]:
    """
    Build the comprehensive server-info dict for client discovery.

    All probes are best-effort — a missing tesseract or ocrmypdf
    yields `available: false` rather than raising. This keeps the
    tool callable in degraded environments.
    """
    wsl = detect_wsl()
    tess = detect_tesseract()
    ocrmypdf_ver = detect_ocrmypdf_version()
    lo = detect_libreoffice()

    return {
        "version": get_version(),
        "server_filesystem": {
            "visible_roots": visible_filesystem_roots(),
            "user": get_user(),
            **wsl,
        },
        "path_translation": {
            "windows_paths": True,
            "wsl_unc_paths": True,
            "urls": True,
            "examples": {
                "C:\\Users\\X\\f.pdf": "/mnt/c/Users/X/f.pdf",
                "C:/Users/X/f.pdf": "/mnt/c/Users/X/f.pdf",
                "\\\\wsl$\\<distro>\\home\\x\\f.pdf": "/home/x/f.pdf",
            },
        },
        "ocr": {
            "engine": "tesseract" if tess["available"] else None,
            "tesseract_available": tess["available"],
            "languages_installed": tess["languages"],
            "default_languages": "ara+fra+eng",
            "ocrmypdf_version": ocrmypdf_ver,
            "parallel_jobs_per_call": _ocr_jobs_cap(),
            "parallel_jobs_env_override": "PDF_MCP_OCR_JOBS",
        },
        "search": {
            "arabic_normalization": True,
            "arabic_normalization_auto_triggered": True,
            "arabic_handles": [
                "drop diacritics (tashkeel)",
                "drop tatweel",
                "fold alef variants (أ إ آ ٱ) -> ا",
                "fold alef maksura (ى) and persian yaa (ی) -> ي",
                "fold persian kaf (ک) -> ك",
            ],
        },
        "transfer": {
            "inbox_dir": str(inbox_dir()),
            "max_upload_bytes": max_upload_bytes(),
            "ttl_seconds": DEFAULT_TTL_SECONDS,
            "upload_tool": "pdf_upload",
            "download_tool": "pdf_download",
            "move_tool": "file_move",
        },
        "office_conversion": {
            "available": lo["available"],
            "engine": "libreoffice" if lo["available"] else None,
            "libreoffice_version": lo["version"],
            "convert_tool": "pdf_from_office",
            "batch_tool": "pdf_from_office_batch",
            "supported_extensions": sorted(SUPPORTED_OFFICE_EXTS),
        },
        "async_jobs": {
            "available": True,
            "submit_tool": "pdf_job_submit",
            "status_tool": "pdf_job_status",
            "list_tool": "pdf_job_list",
            "cancel_tool": "pdf_job_cancel",
            "clean_tool": "pdf_job_clean",
            "supported_operations": [
                "ocr_pdf",
                "ocr_pdfs_batch",
                "compress_pdf",
                "compress_pdfs_batch",
                "office_to_pdf",
                "office_to_pdfs_batch",
            ],
            "max_concurrent": jobs.get_manager().max_concurrent,
            "retention_seconds": jobs.DEFAULT_RETENTION_SECONDS,
        },
        "hints": [
            "Paths in any form work: POSIX (/home/...), Windows (C:\\Users\\...), "
            "WSL UNC (\\\\wsl$\\<distro>\\...), or HTTPS URL. Server auto-translates.",
            "If your environment can't share filesystem and has no public URL, "
            "use pdf_upload(content_b64, filename) and pass the returned path to "
            "any other tool (pdf_info, pdf_ocr, pdf_merge, pdf_from_images, ...).",
            "Use pdf_download(path) to retrieve bytes back when you can't read the "
            "server's filesystem directly.",
            "To rename or move files of any type (including non-PDF like .docx, "
            ".jpg) inside an organize-the-folder workflow, use "
            "file_move(source, destination). Unlike pdf_rename it doesn't enforce "
            "a .pdf extension.",
            "Office files (Word/Excel/PowerPoint/OpenDocument) can be converted "
            "to PDF via pdf_from_office(source, output_path) — uses LibreOffice "
            "headless, supported on this server when async_jobs.office_conversion."
            "available is true.",
            "Arabic queries to pdf_search are auto-normalized: diacritics "
            "(tashkeel) are stripped and alef/yaa variants are folded so "
            "OCR'd legal Arabic with inconsistent harakat still matches a "
            "clean query. Activated automatically when the query contains "
            "Arabic characters; no flag needed.",
            "pdf_ocr defaults to ara+fra+eng (Tunisian legal docs). Override via "
            "the `languages` parameter.",
            "For OCR on 5+ MB scans, force-OCR rebuilds, or large batches: use "
            "pdf_job_submit('ocr_pdf', params) and poll with pdf_job_status(job_id) "
            "instead of calling pdf_ocr directly. Avoids MCP transport timeouts.",
            "Use the standard MCP tools/list RPC to enumerate all available tools.",
        ],
    }
