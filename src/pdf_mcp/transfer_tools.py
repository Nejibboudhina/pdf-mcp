"""
pdf_mcp.transfer_tools: MCP tool wrappers for sandbox-to-server transfer.

Registered via register_transfer_tools(mcp), called from server.py.
Mirrors the structure of edit_tools.py.
"""
from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from . import transfer
from .path_compat import translate_paths


def register_transfer_tools(mcp: FastMCP) -> None:
    """Register pdf_upload, pdf_download, file_move on the given FastMCP server."""

    @mcp.tool()
    def pdf_upload(
        content_b64: str,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """
        Upload a file to the pdf-mcp server's inbox.

        Use this when your environment has no shared filesystem with the
        server and no public URL for the file. Encode the bytes in
        standard base64 (RFC 4648) and call this tool. The returned
        `path` is the server-side path you then pass to any other
        pdf-mcp tool (`pdf_info`, `pdf_ocr`, `pdf_merge`,
        `pdf_from_images`, etc.).

        Files older than 24 hours are cleaned up on each server start.
        Override the inbox location via `PDF_MCP_INBOX`, max size via
        `PDF_MCP_MAX_UPLOAD_MB` (default 50 MB).

        Accepts any binary blob — content type is validated by the
        consuming tool, not here. Use this for PDFs and for source
        images (JPEG/PNG/TIFF) that you'll feed to pdf_from_images.

        Args:
            content_b64: Standard base64 of the file bytes.
            filename: Optional original filename for traceability.
                Path components are stripped; unsafe chars replaced.

        Returns:
            - path: Absolute server-side path. Pass this to any other tool.
            - size_bytes: Decoded byte count.
            - sha256: SHA-256 of the bytes (verifies upload integrity).
            - filename: Sanitized filename used on disk.
        """
        try:
            return transfer.upload_file(
                content_b64=content_b64,
                filename=filename,
            )
        except (ValueError, OSError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    def pdf_download(path: str) -> dict[str, Any]:
        """
        Download a file from the pdf-mcp server as base64.

        Use this when you need the bytes of a server-side file in a
        sandbox that can't read the filesystem (e.g. to retrieve a PDF
        produced by pdf_merge / pdf_ocr / pdf_from_images and write it
        somewhere on your side).

        Windows-form paths (`C:\\...`) are auto-translated.

        Args:
            path: Server-side path to a regular file.

        Returns:
            - content_b64: Standard base64 of the file bytes.
            - size_bytes: Byte count.
            - sha256: SHA-256 of the bytes.
            - filename: Basename of the path.
        """
        try:
            return transfer.download_file(path=path)
        except (FileNotFoundError, ValueError, OSError) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}

    @mcp.tool()
    @translate_paths(
        inputs=["source", "destination"],
        outputs=["source", "destination"],
    )
    def file_move(
        source: str,
        destination: str,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Move or rename a file (any extension) on the server's filesystem.

        Unlike pdf_rename, this does not enforce a .pdf extension.
        Useful for organizing folders that mix PDFs with Word documents,
        images, or other types — a typical legal-case folder.

        Cross-filesystem moves are supported: moving from /home into
        /mnt/c/... falls back to copy + delete automatically.

        Does NOT create destination parent directories. The caller must
        create them first.

        Windows-form paths (`C:\\...`) are auto-translated; if any input
        was Windows-form, the returned `source` and `destination` are
        rendered back in Windows form.

        Args:
            source: existing file path. Symlinks are resolved.
            destination: new file path. Parent directory must already
                exist.
            overwrite: if False (default), raises if destination exists.

        Returns:
            - source: original absolute path
            - destination: new absolute path
            - size_bytes: file size after move
        """
        try:
            return transfer.move_file(
                source=source,
                destination=destination,
                overwrite=overwrite,
            )
        except (
            FileNotFoundError,
            FileExistsError,
            ValueError,
            OSError,
        ) as exc:
            return {"error": str(exc), "error_type": type(exc).__name__}
