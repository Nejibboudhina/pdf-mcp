"""
pdf_mcp.transfer: sandbox-to-server file transfer over MCP.

Solves the case where a client agent (typically another AI) runs in an
isolated sandbox and has neither shared filesystem with the pdf-mcp
server nor a public URL for its files. The agent base64-encodes the
bytes, calls `pdf_upload`, gets back a server-side path, then passes
that path to any other pdf-mcp tool.

`pdf_upload` is intentionally generic — it accepts any binary blob (PDF,
JPEG, PNG, TIFF, ...). Content type is validated by the consuming tool
(`pdf_info`, `pdf_from_images`, etc.), not here. The "pdf_" prefix is
namespace convention.

Inbox layout:
    /home/<user>/pdf-workspace/inbox/<sha8>_<sanitized_filename>

Files older than 24 h are swept on each server startup (see
`cleanup_inbox`). Override location via `PDF_MCP_INBOX` env var, max
size via `PDF_MCP_MAX_UPLOAD_MB`.
"""
from __future__ import annotations

import base64
import hashlib
import os
import time
from pathlib import Path
from typing import Any

from .path_compat import not_found_hint, to_posix

DEFAULT_INBOX = Path.home() / "pdf-workspace" / "inbox"
DEFAULT_MAX_UPLOAD_MB = 50
DEFAULT_TTL_SECONDS = 24 * 60 * 60

# Characters allowed in sanitized filenames. Anything else becomes "_".
_FILENAME_KEEP = set(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789._-"
)


def inbox_dir() -> Path:
    """Return the upload inbox dir, creating it (and parents) if missing."""
    d = Path(os.environ.get("PDF_MCP_INBOX", str(DEFAULT_INBOX)))
    d.mkdir(parents=True, exist_ok=True)
    return d


def max_upload_bytes() -> int:
    """Resolve max upload size from PDF_MCP_MAX_UPLOAD_MB env var."""
    mb = int(os.environ.get("PDF_MCP_MAX_UPLOAD_MB", str(DEFAULT_MAX_UPLOAD_MB)))
    return mb * 1024 * 1024


def _sanitize_filename(name: str) -> str:
    """Strip directory components and replace unsafe chars with '_'."""
    base = os.path.basename(name.replace("\\", "/"))
    if not base:
        return "upload.bin"
    return "".join(c if c in _FILENAME_KEEP else "_" for c in base)


def upload_file(
    content_b64: str,
    filename: str | None = None,
) -> dict[str, Any]:
    """
    Decode a base64 blob and write it to the inbox. Returns the
    server-side path (and content hash for dedup verification).

    Args:
        content_b64: Standard base64 (RFC 4648) of the file bytes. Reject
            on bad encoding.
        filename: Optional original filename. Sanitized; only used for
            human readability of the server-side filename. Path
            components stripped.

    Returns:
        path: Absolute server-side path. Pass this to pdf_info, pdf_ocr,
            pdf_from_images, etc.
        size_bytes: Decoded byte count.
        sha256: SHA-256 of decoded bytes.
        filename: The sanitized filename used.

    Raises:
        ValueError: empty content, invalid base64, or size > limit.
    """
    if not content_b64:
        raise ValueError("content_b64 must not be empty")

    try:
        data = base64.b64decode(content_b64, validate=True)
    except Exception as exc:
        raise ValueError(
            f"content_b64 is not valid base64 ({type(exc).__name__}). "
            f"Use standard base64 (RFC 4648). For URL-safe variants, "
            f"convert '-_' to '+/' first."
        ) from exc

    limit = max_upload_bytes()
    if len(data) > limit:
        raise ValueError(
            f"upload exceeds limit: {len(data)} bytes > {limit} "
            f"(adjust via PDF_MCP_MAX_UPLOAD_MB env var, default 50)"
        )

    safe_name = _sanitize_filename(filename) if filename else "upload.bin"
    sha256 = hashlib.sha256(data).hexdigest()
    sha8 = sha256[:8]
    out_name = f"{sha8}_{safe_name}"
    out_path = inbox_dir() / out_name
    out_path.write_bytes(data)

    return {
        "path": str(out_path),
        "size_bytes": len(data),
        "sha256": sha256,
        "filename": safe_name,
    }


def download_file(path: str) -> dict[str, Any]:
    """
    Read a file from disk and return base64-encoded content.

    Used when a client running in a separate sandbox (no shared
    filesystem) needs the bytes of a file produced by other pdf-mcp
    tools (e.g. the merged PDF from pdf_merge).

    Args:
        path: Server-side path. Windows-form paths (`C:\\...`) are
            auto-translated.

    Returns:
        content_b64: Standard base64 of the file bytes.
        size_bytes: Byte count.
        sha256: SHA-256 of the bytes.
        filename: Basename of the path.
    """
    posix = to_posix(path)
    p = Path(posix)
    if not p.is_absolute():
        p = Path.cwd() / p
    p = p.resolve()

    if not p.exists():
        raise FileNotFoundError(
            not_found_hint(path, resolved=str(p), kind="file")
        )
    if not p.is_file():
        raise ValueError(f"path is not a regular file: {path}")

    data = p.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    return {
        "content_b64": base64.b64encode(data).decode("ascii"),
        "size_bytes": len(data),
        "sha256": sha256,
        "filename": p.name,
    }


def cleanup_inbox(ttl_seconds: int = DEFAULT_TTL_SECONDS) -> dict[str, Any]:
    """
    Remove inbox files older than ttl_seconds. Idempotent and cheap;
    safe to call on every server startup.

    Returns:
        removed_count, kept_count, freed_bytes.
    """
    inbox = inbox_dir()
    now = time.time()
    removed_count = 0
    kept_count = 0
    freed_bytes = 0
    for f in inbox.iterdir():
        if not f.is_file():
            continue
        try:
            stat = f.stat()
        except OSError:
            continue
        if now - stat.st_mtime > ttl_seconds:
            try:
                f.unlink()
                removed_count += 1
                freed_bytes += stat.st_size
            except OSError:
                pass
        else:
            kept_count += 1
    return {
        "removed_count": removed_count,
        "kept_count": kept_count,
        "freed_bytes": freed_bytes,
    }
